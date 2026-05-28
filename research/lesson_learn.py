"""Counterfactual post-mortem on losses — Jig's lesson-learn loop.

For each settled loss, asks: "what if a different filter / threshold /
strategy were in place — would the loss have been avoided?" Plus a
price-evolution view from snapshots (entry vs worst-point vs exit) to
spot bets that swung against us early and never recovered (= early-exit
counterfactual candidates).

Output is a printable report ordered by P&L impact (biggest losses first).
Run as: `python -m research.lesson_learn [--limit N] [--days N]`

This is a READ-ONLY research tool — it does not touch live filters or
trades. Insight feeds back into mission narratives and filter tuning
proposals, not auto-changes.
"""

import argparse
import os
import sqlite3
from dataclasses import dataclass

from research.meta_learner import lookup_cell, load as load_meta

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "polymarket.db")

KELLY_FRACTION = 0.25   # fractional Kelly — full Kelly is too aggressive
                        # when our model_prob is suspect (which it often is)


def kelly_size(model_prob: float, entry_price: float) -> float:
    """Kelly fraction of bankroll for a binary outcome paying $1 per share.

    For BUY_YES at price p with model belief q of winning:
      payout odds b = (1 - p) / p   (win $b for every $1 risked)
      f* = (q*b - (1-q)) / b
    Negative → don't bet. Clamped to [0, 1].
    """
    if model_prob is None or entry_price is None or entry_price <= 0 or entry_price >= 1:
        return 0.0
    p, q = entry_price, model_prob
    b = (1 - p) / p
    if b <= 0:
        return 0.0
    f = (q * b - (1 - q)) / b
    return max(0.0, min(1.0, f))


@dataclass
class PriceEvolution:
    snapshots: int
    entry_price: float
    worst_price: float | None       # most adverse price after entry
    worst_ts: str | None
    worst_drawdown_pct: float | None  # vs entry, in our direction
    final_price: float | None
    avg_spread_during: float | None
    entry_liquidity: float | None   # liquidity at entry-time, from snapshots
    entry_spread: float | None      # spread at entry-time, from snapshots


def _price_evolution(conn, trade: dict) -> PriceEvolution:
    """Pull snapshots between entry_ts and exit_ts, compute drawdown in
    the direction of our bet (BUY_YES = lower yes_price = bad).

    Also pulls the entry-time snapshot (closest to entry_ts) for accurate
    liquidity/spread at decision time — market.liquidity is mutated after
    resolution and lies about the state when the bet was placed.
    """
    rows = conn.execute(
        "SELECT ts, yes_price, no_price, spread, liquidity FROM snapshots "
        "WHERE market_id=? AND ts >= ? AND ts <= ? ORDER BY ts",
        (trade["market_id"], trade["entry_ts"], trade["exit_ts"] or "9999"),
    ).fetchall()

    # Entry-time snapshot: closest snapshot to entry_ts (could be slightly
    # before or after — both are fine for "state at decision").
    entry_snap = conn.execute(
        "SELECT liquidity, spread FROM snapshots WHERE market_id=? "
        "ORDER BY ABS(julianday(ts) - julianday(?)) ASC LIMIT 1",
        (trade["market_id"], trade["entry_ts"]),
    ).fetchone()
    entry_liq = entry_snap[0] if entry_snap else None
    entry_spr = entry_snap[1] if entry_snap else None

    if not rows:
        return PriceEvolution(0, trade["entry_price"], None, None, None, None, None,
                              entry_liq, entry_spr)

    our_field = "yes_price" if trade["direction"] == "BUY_YES" else "no_price"
    entry = trade["entry_price"]
    worst_p, worst_ts, worst_dd = entry, trade["entry_ts"], 0.0
    spreads = []
    for r in rows:
        p = r[1] if our_field == "yes_price" else r[2]
        s = r[3]
        if s is not None:
            spreads.append(s)
        if p is None:
            continue
        dd = (p - entry) / entry if entry else 0
        if dd < worst_dd:
            worst_dd = dd
            worst_p, worst_ts = p, r[0]
    final = rows[-1][1] if our_field == "yes_price" else rows[-1][2]
    avg_spread = sum(spreads) / len(spreads) if spreads else None
    return PriceEvolution(
        snapshots=len(rows), entry_price=entry,
        worst_price=worst_p, worst_ts=worst_ts,
        worst_drawdown_pct=worst_dd * 100,
        final_price=final, avg_spread_during=avg_spread,
        entry_liquidity=entry_liq, entry_spread=entry_spr,
    )


def _horizon_days(entry_ts: str, end_date: str) -> float | None:
    if not entry_ts or not end_date:
        return None
    try:
        from datetime import datetime, timezone
        e = datetime.fromisoformat(entry_ts)
        if e.tzinfo is None:
            e = e.replace(tzinfo=timezone.utc)
        d = datetime.fromisoformat(end_date)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return (d - e).total_seconds() / 86400
    except (ValueError, TypeError):
        return None


def analyze_loss(conn, trade_id: int, meta_model: dict | None,
                 bankroll: float = 1000.0) -> dict:
    """Build counterfactual report for one losing trade."""
    t = conn.execute(
        "SELECT t.*, m.category, m.end_date, m.liquidity as market_liquidity, "
        "       sl.model_prob "
        "FROM trades t LEFT JOIN markets m ON m.id=t.market_id "
        "LEFT JOIN signal_log sl ON sl.id=t.signal_id "
        "WHERE t.id=?", (trade_id,)
    ).fetchone()
    if t is None:
        return {}
    t = dict(t)

    horizon_days = _horizon_days(t["entry_ts"], t["end_date"])
    cell = lookup_cell(
        strategy=t["strategy"],
        category=t["category"] or "other",
        edge=t["edge_at_entry"] or 0,
        horizon_days=horizon_days,
        model=meta_model,
    )
    price = _price_evolution(conn, t)

    edge = t["edge_at_entry"] or 0
    # Prefer entry-time liquidity from snapshots over markets.liquidity
    # which reflects post-resolve state.
    liq = price.entry_liquidity if price.entry_liquidity is not None else (t["market_liquidity"] or 0)

    # Other strategies that ALSO emitted a signal for this market — same
    # cycle (same minute is good enough). Were any contrary direction?
    peer_signals = conn.execute(
        "SELECT strategy, action, edge, final_signal FROM signal_log "
        "WHERE market_id=? AND ts BETWEEN datetime(?, '-2 minutes') AND datetime(?, '+2 minutes')",
        (t["market_id"], t["entry_ts"], t["entry_ts"])
    ).fetchall()
    contrary = [dict(zip(["strategy", "action", "edge", "final_signal"], r))
                for r in peer_signals
                if r[3] and r[3] != t["direction"] and r[1] == "BET_PLACED"]

    # Kelly counterfactual — if we'd sized with fractional Kelly using the
    # strategy's reported model_prob, how big would the bet (and the loss)
    # have been?
    kelly_f = kelly_size(t.get("model_prob"), t["entry_price"])
    kelly_cost = bankroll * kelly_f * KELLY_FRACTION   # 25% Kelly
    # The loss scales with size — since this trade resolved to $0, the
    # loss is (kelly_cost + fee_at_that_size). Approximate fee at same rate.
    fee_rate = (t["fee"] or 0) / (t["cost"] or 1) if t["cost"] else 0
    kelly_loss = -(kelly_cost * (1 + fee_rate))
    actual_loss = t["pnl"] or 0
    kelly_saving = actual_loss - kelly_loss   # negative if Kelly saves; positive if worse
    # Note: this assumes the same outcome (lost). Kelly's edge is in COMPOUND
    # growth across many trades — single-trade comparison is incomplete but
    # still informative for "were we over-sizing this one?"

    return {
        "trade": t,
        "horizon_days": horizon_days,
        "cell": cell,
        "price": price,
        "kelly": {
            "fraction": kelly_f,
            "cost": kelly_cost,
            "loss": kelly_loss,
            "actual_loss": actual_loss,
            "saving": kelly_saving,    # positive = Kelly would have lost less
        },
        "counterfactuals": {
            "skip_if_min_edge_5pct": edge < 0.05,
            "skip_if_min_edge_3pct": edge < 0.03,
            "skip_if_max_horizon_30d": horizon_days is not None and horizon_days > 30,
            "skip_if_min_liquidity_10k": liq < 10_000,
            "skip_if_min_liquidity_5k": liq < 5_000,
            "skip_if_cell_wr_under_55_trusted": (
                cell.get("trusted") and (cell.get("wr") or 0) < 0.55
            ),
            "early_exit_at_minus5_would_save": (
                (price.worst_drawdown_pct is not None and price.worst_drawdown_pct < -5)
                and (t["pnl"] or 0) < (-t["cost"] * 0.05)
            ),
            "kelly_would_size_smaller": kelly_cost < (t["cost"] or 0),
            "kelly_would_skip_zero_f": kelly_f == 0,
        },
        "contrary_peer_signals": contrary,
    }


def _fmt_loss(report: dict) -> str:
    t = report["trade"]
    p = report["price"]
    cf = report["counterfactuals"]
    cell = report["cell"]
    h = report["horizon_days"]

    lines = []
    lines.append(f"\n#{t['id']}  {t['question'][:70]}")
    lines.append(f"  strategy={t['strategy']:18}  edge_entry={(t['edge_at_entry'] or 0)*100:+.2f}%  "
                 f"horizon={'?' if h is None else f'{h:.1f}d'}  cost=${t['cost']:.2f}  pnl=${t['pnl']:+.2f}")
    lines.append(f"  category={t['category'] or '?':12}  liquidity=${t['market_liquidity'] or 0:,.0f}")

    if p.snapshots:
        lines.append(f"  price: entry={p.entry_price:.3f} -> worst={p.worst_price:.3f} "
                     f"({p.worst_drawdown_pct:+.1f}% @ {(p.worst_ts or '?')[:16]}) "
                     f"-> final={p.final_price:.3f}  [{p.snapshots} snapshots]")
    else:
        lines.append(f"  price: no snapshots between entry and exit")
    if p.entry_liquidity is not None:
        lines.append(f"  entry-time liquidity=${p.entry_liquidity:,.0f}  spread={p.entry_spread:.3f}"
                     if p.entry_spread is not None
                     else f"  entry-time liquidity=${p.entry_liquidity:,.0f}")

    k = report["kelly"]
    if k["fraction"] > 0:
        save_str = f"would-save ${k['saving']:+.2f}" if abs(k['saving']) > 0.01 else "same-loss"
        lines.append(f"  kelly: f*={k['fraction']:.4f}  size=${k['cost']:.2f}  "
                     f"vs actual=${t['cost']:.2f}  ({save_str})")
    else:
        lines.append(f"  kelly: f*=0 -> would have SKIPPED (model_prob doesn't justify bet)")

    if cell.get("trusted"):
        lines.append(f"  cell ({cell['level']}): n={cell['n']}  WR={cell['wr']*100:.1f}%  trusted")
    else:
        lines.append(f"  cell ({cell['level']}): n={cell['n']}  WR={cell['wr']*100:.1f}% "
                     f"(not trusted, n<threshold)" if cell.get("wr") is not None
                     else f"  cell: no data yet")

    skips = [name.replace("skip_if_", "") for name, v in cf.items() if v]
    if skips:
        lines.append(f"  WOULD-AVOID-IF: {', '.join(skips)}")
    else:
        lines.append(f"  WOULD-AVOID-IF: none — current filters can't catch this")

    if report["contrary_peer_signals"]:
        lines.append(f"  contrary peer signals: {len(report['contrary_peer_signals'])} — "
                     "another strategy saw the OPPOSITE direction this cycle")
        for c in report["contrary_peer_signals"][:3]:
            lines.append(f"      [{c['strategy']}] {c['final_signal']} edge={c['edge']:+.3f}")

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10,
                    help="show top N losses by absolute P&L (default 10)")
    ap.add_argument("--days", type=int, default=None,
                    help="only losses from last N days")
    args = ap.parse_args()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    meta_model = load_meta()

    q = "SELECT id, pnl FROM trades WHERE status='lost'"
    params = []
    if args.days:
        q += f" AND exit_ts >= datetime('now', '-{int(args.days)} days')"
    q += " ORDER BY pnl ASC LIMIT ?"
    params.append(args.limit)
    ids = [r[0] for r in conn.execute(q, params).fetchall()]

    if not ids:
        print("No losses to analyze.")
        return

    # Aggregate counterfactual hit-rates across the analyzed set
    cf_counts = {}
    reports = []
    for tid in ids:
        rep = analyze_loss(conn, tid, meta_model)
        if not rep:
            continue
        reports.append(rep)
        for name, hit in rep["counterfactuals"].items():
            cf_counts.setdefault(name, [0, 0])
            cf_counts[name][1] += 1
            if hit:
                cf_counts[name][0] += 1

    total_pnl = sum(r["trade"]["pnl"] or 0 for r in reports)
    total_kelly_saving = sum(r["kelly"]["saving"] for r in reports)
    kelly_skip_n = sum(1 for r in reports if r["kelly"]["fraction"] == 0)
    kelly_oversize_n = sum(1 for r in reports if r["kelly"]["cost"] > (r["trade"]["cost"] or 0))
    kelly_smaller_n = sum(1 for r in reports
                          if 0 < r["kelly"]["cost"] < (r["trade"]["cost"] or 0))
    print(f"Analyzed {len(reports)} losses, combined P&L = ${total_pnl:+.2f}\n")
    print("Kelly counterfactual (LOSSES only — wins not in this view):")
    print(f"  net delta vs current sizing: ${total_kelly_saving:+.2f}  "
          f"(positive = current sizing lost LESS than Kelly would)")
    print(f"  Kelly would: skip {kelly_skip_n}, size-smaller {kelly_smaller_n}, "
          f"size-LARGER {kelly_oversize_n}")
    print(f"  caveat: Kelly is meant to maximize compound growth across WINS+LOSSES.")
    print(f"  Losses-only view is biased — large Kelly bets on extreme-edge signals look bad here,")
    print(f"  but the same sizing also wins big on real edges. Need full P&L analysis to judge.\n")

    print("=== Counterfactual hit rate across analyzed losses ===")
    for name, (hits, tot) in sorted(cf_counts.items(), key=lambda x: -x[1][0]):
        pct = hits / tot * 100 if tot else 0
        print(f"  {name.replace('skip_if_', '').replace('_', ' '):42}  "
              f"{hits:>3}/{tot}  ({pct:5.1f}%)")

    print("\n=== Per-loss detail ===")
    for rep in reports:
        print(_fmt_loss(rep))

    conn.close()


if __name__ == "__main__":
    main()
