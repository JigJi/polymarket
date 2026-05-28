"""REST API endpoints for dashboard."""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import Blueprint, jsonify, request
import state_db
from config import INITIAL_BANKROLL
from api_client import classify_market
from research.missions import MissionEngine, read_mission_md

api_bp = Blueprint("api", __name__)


@api_bp.route("/stats")
def stats():
    conn = state_db.get_db()
    s = state_db.get_trade_stats(conn)
    balance = state_db.get_balance(conn)
    open_count = state_db.count_open_trades(conn)
    sig_count = conn.execute("SELECT COUNT(*) FROM signal_log").fetchone()[0]
    market_count = conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
    snap_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    # Capital deployed in open bets (not a loss)
    open_cost = conn.execute(
        "SELECT COALESCE(SUM(cost + fee), 0) FROM trades WHERE status='open'"
    ).fetchone()[0]
    # Settled P&L only
    settled_pnl = conn.execute(
        "SELECT COALESCE(SUM(pnl), 0) FROM trades WHERE status IN ('won','lost')"
    ).fetchone()[0]
    conn.close()

    # True equity = cash + capital locked in open bets
    equity = balance + open_cost
    # ROI based on settled trades only (open bets haven't won/lost yet)
    roi_settled = (settled_pnl / INITIAL_BANKROLL * 100) if INITIAL_BANKROLL > 0 else 0
    # Equity-based ROI (includes deployed capital as neutral)
    roi_equity = ((equity - INITIAL_BANKROLL) / INITIAL_BANKROLL * 100) if INITIAL_BANKROLL > 0 else 0

    return jsonify({
        **s,
        "balance": round(balance, 2),
        "equity": round(equity, 2),
        "deployed": round(open_cost, 2),
        "settled_pnl": round(settled_pnl, 2),
        "initial": INITIAL_BANKROLL,
        "roi": round(roi_equity, 2),
        "roi_settled": round(roi_settled, 2),
        "open_positions": open_count,
        "signals_logged": sig_count,
        "markets_cached": market_count,
        "snapshots": snap_count,
    })


@api_bp.route("/trades")
def trades():
    status = request.args.get("status", "all")
    conn = state_db.get_db()
    if status == "open":
        rows = [dict(r) for r in conn.execute(
            "SELECT t.*, m.end_date as market_end_date, m.resolved as market_resolved, "
            "json_extract(m.raw_json, '$.umaResolutionStatus') as market_uma "
            "FROM trades t LEFT JOIN markets m ON m.id = t.market_id "
            "WHERE t.status='open' ORDER BY m.end_date ASC"
        ).fetchall()]
    elif status in ("won", "lost"):
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trades WHERE status=? ORDER BY exit_ts DESC", (status,)
        ).fetchall()]
    else:
        rows = state_db.get_all_trades(conn)
    conn.close()
    return jsonify(rows)


@api_bp.route("/equity")
def equity():
    limit = int(request.args.get("limit", 500))
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT * FROM equity_curve ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()
    # Get current deployed to compute equity for each point
    # (simplified: use current deployed for all — accurate enough for display)
    open_cost = conn.execute(
        "SELECT COALESCE(SUM(cost + fee), 0) FROM trades WHERE status='open'"
    ).fetchone()[0]
    conn.close()
    result = []
    for r in reversed(rows):
        d = dict(r)
        d["equity"] = round(d["balance"] + open_cost, 2)
        result.append(d)
    return jsonify(result)


@api_bp.route("/signals")
def signals():
    limit = int(request.args.get("limit", 200))
    strategy = request.args.get("strategy")
    action = request.args.get("action")
    conn = state_db.get_db()
    q = "SELECT * FROM signal_log WHERE 1=1"
    params = []
    if strategy:
        q += " AND strategy=?"
        params.append(strategy)
    if action:
        q += " AND action=?"
        params.append(action)
    q += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@api_bp.route("/signals/breakdown")
def signal_breakdown():
    conn = state_db.get_db()
    action_rows = conn.execute(
        "SELECT action, COUNT(*) as cnt FROM signal_log GROUP BY action"
    ).fetchall()
    reject_rows = conn.execute(
        "SELECT reject_reason, COUNT(*) as cnt FROM signal_log "
        "WHERE reject_reason IS NOT NULL GROUP BY reject_reason ORDER BY cnt DESC"
    ).fetchall()
    strategy_rows = conn.execute(
        "SELECT strategy, action, COUNT(*) as cnt FROM signal_log "
        "GROUP BY strategy, action ORDER BY strategy"
    ).fetchall()
    conn.close()
    return jsonify({
        "by_action": {r["action"]: r["cnt"] for r in action_rows},
        "by_reject": [{
            "reason": r["reject_reason"].split(" (")[0] if r["reject_reason"] else "",
            "count": r["cnt"],
        } for r in reject_rows],
        "by_strategy": [dict(r) for r in strategy_rows],
    })


@api_bp.route("/strategy_perf")
def strategy_perf():
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT * FROM trades WHERE status IN ('won','lost') ORDER BY entry_ts"
    ).fetchall()
    conn.close()
    strats = {}
    for r in rows:
        s = r["strategy"]
        if s not in strats:
            strats[s] = {"strategy": s, "trades": 0, "wins": 0, "losses": 0,
                         "total_pnl": 0, "total_edge": 0}
        strats[s]["trades"] += 1
        if r["status"] == "won":
            strats[s]["wins"] += 1
        else:
            strats[s]["losses"] += 1
        strats[s]["total_pnl"] += r["pnl"] or 0
        strats[s]["total_edge"] += r["edge_at_entry"] or 0
    result = []
    for v in strats.values():
        v["win_rate"] = round(v["wins"] / v["trades"] * 100, 1) if v["trades"] else 0
        v["avg_edge"] = round(v["total_edge"] / v["trades"], 4) if v["trades"] else 0
        v["total_pnl"] = round(v["total_pnl"], 2)
        result.append(v)
    return jsonify(result)


@api_bp.route("/trades/grouped")
def trades_grouped():
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT t.*, m.category as market_cat, m.end_date as market_end_date, "
        "m.resolved as market_resolved, "
        "json_extract(m.raw_json, '$.umaResolutionStatus') as market_uma "
        "FROM trades t LEFT JOIN markets m ON t.market_id = m.id "
        "ORDER BY t.entry_ts DESC"
    ).fetchall()
    conn.close()
    groups = {}
    for r in rows:
        r = dict(r)
        cat = r.get("market_cat") or "other"
        cat = classify_market(r.get("question", ""), None) if cat in ("default", "") else cat
        if cat not in groups:
            groups[cat] = {"category": cat, "trades": [], "total_cost": 0,
                           "total_pnl": 0, "open": 0, "won": 0, "lost": 0}
        groups[cat]["trades"].append(r)
        groups[cat]["total_cost"] += r.get("cost", 0) or 0
        groups[cat]["total_pnl"] += r.get("pnl", 0) or 0
        if r["status"] == "open":
            groups[cat]["open"] += 1
        elif r["status"] == "won":
            groups[cat]["won"] += 1
        elif r["status"] == "lost":
            groups[cat]["lost"] += 1
    return jsonify(list(groups.values()))


@api_bp.route("/markets")
def markets():
    limit = int(request.args.get("limit", 100))
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT * FROM markets WHERE active=1 AND resolved=0 "
        "ORDER BY volume_24h DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


# ---------------------------------------------------------------------------
# Missions (Research Agent reports)
# ---------------------------------------------------------------------------

@api_bp.route("/missions")
def missions_list():
    """Return meta (XP, streak, level) + list of mission summaries."""
    engine = MissionEngine()
    return jsonify({
        "meta": engine.meta,
        "missions": list(reversed(engine.missions)),  # newest first
    })


@api_bp.route("/missions/<mission_id>")
def mission_detail(mission_id):
    """Return raw markdown body for a mission report."""
    md = read_mission_md(mission_id)
    if md is None:
        return jsonify({"error": "not_found", "mission_id": mission_id}), 404
    return jsonify({"mission_id": mission_id, "markdown": md})
