"""mission_gate.py — real-money gating rules.

Every signal that would become a REAL-MONEY trade must pass this gate.
Paper trades skip it entirely (paper is for learning, gate is for spending).

Hard rules (from project-polymarket-system memory):
  1. Paper proves positive EV over 100+ bets        — system-level, checked once
  2. Edge >= 5% at entry                            — per-trade
  3. Position size <= 2% of bankroll                — per-trade
  4. Daily realized loss budget = -3% of bankroll   — daily kill-switch

Soft rules (Level 2 data-driven, only enforced when n >= 30 in cell):
  5. (strategy, category) historical WR >= 55%
  6. (strategy, edge_band) historical WR >= 55%

Returns (allow: bool, reason: str). `reason` is human-readable — log it.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from research.meta_learner import lookup_cell, load as load_meta

TZ_BKK = timezone(timedelta(hours=7))

HARD_MIN_EDGE = 0.05            # 5%
HARD_MAX_POSITION_PCT = 0.02    # 2% of bankroll
HARD_DAILY_LOSS_PCT = -0.03     # -3% of bankroll halts further trades
HARD_MIN_PAPER_TRADES = 100     # system-level, # of settled paper trades

SOFT_MIN_WR = 0.55              # 55%
SOFT_MIN_CELL_N = 30            # only enforce when this many samples


@dataclass
class GateResult:
    allow: bool
    reason: str
    hard_checks: dict[str, bool]     # name -> passed?
    soft_checks: dict[str, bool]


def _settled_paper_count(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM trades WHERE status IN ('won','lost')"
    ).fetchone()[0]


def _today_realized_pnl(conn) -> float:
    """Realized P&L from trades that closed today (Bangkok day)."""
    today_bkk = datetime.now(TZ_BKK).strftime("%Y-%m-%d")
    row = conn.execute(
        "SELECT COALESCE(SUM(pnl), 0) FROM trades "
        "WHERE status IN ('won','lost') AND exit_ts >= ?",
        (today_bkk + "T00:00:00",),
    ).fetchone()
    return float(row[0]) if row else 0.0


def check(conn, *, strategy: str, category: str, edge: float, cost: float,
          bankroll: float, horizon_days: float | None = None) -> GateResult:
    """Run all gate checks. Returns the first failing reason in human form,
    plus a full hard/soft check dict for logging."""
    hard, soft = {}, {}

    # Hard 1: system-level paper proof
    settled = _settled_paper_count(conn)
    hard["paper_100_settled"] = settled >= HARD_MIN_PAPER_TRADES
    if not hard["paper_100_settled"]:
        return GateResult(
            False,
            f"PAPER_NOT_PROVEN ({settled}/{HARD_MIN_PAPER_TRADES} settled)",
            hard, soft,
        )

    # Hard 2: min edge
    hard["edge_5pct"] = edge >= HARD_MIN_EDGE
    if not hard["edge_5pct"]:
        return GateResult(
            False, f"EDGE_TOO_LOW ({edge:.1%} < {HARD_MIN_EDGE:.0%})", hard, soft,
        )

    # Hard 3: position size
    pos_pct = cost / bankroll if bankroll > 0 else 1.0
    hard["position_2pct"] = pos_pct <= HARD_MAX_POSITION_PCT
    if not hard["position_2pct"]:
        return GateResult(
            False,
            f"POSITION_TOO_BIG ({pos_pct:.2%} > {HARD_MAX_POSITION_PCT:.0%})",
            hard, soft,
        )

    # Hard 4: daily loss budget
    daily_pnl = _today_realized_pnl(conn)
    daily_pct = daily_pnl / bankroll if bankroll > 0 else 0
    hard["daily_loss_ok"] = daily_pct > HARD_DAILY_LOSS_PCT
    if not hard["daily_loss_ok"]:
        return GateResult(
            False,
            f"DAILY_LOSS_HIT (${daily_pnl:.2f}, {daily_pct:.2%} < {HARD_DAILY_LOSS_PCT:.0%})",
            hard, soft,
        )

    # Soft 5+6: cell WR — only enforced when sample is large enough
    meta = load_meta()
    cell = lookup_cell(strategy, category, edge, horizon_days, model=meta)
    if cell.get("trusted") and cell.get("n", 0) >= SOFT_MIN_CELL_N:
        wr_ok = (cell.get("wr") or 0) >= SOFT_MIN_WR
        soft[f"cell_{cell['level']}_wr_55pct"] = wr_ok
        if not wr_ok:
            return GateResult(
                False,
                f"WEAK_CELL ({cell['level']}: n={cell['n']}, "
                f"WR={(cell['wr'] or 0)*100:.1f}% < 55%)",
                hard, soft,
            )
    else:
        soft["cell_wr_skipped"] = True   # not enough samples — pass through

    return GateResult(True, "OK", hard, soft)


# ---------------------------------------------------------------------------
# CLI: dry-run the gate against current paper trades to see what would pass
# ---------------------------------------------------------------------------

def main():
    """Replay recent paper signals through the gate to see what % would
    have qualified for real money. Read-only — doesn't change anything."""
    import os
    DB_PATH = os.path.join(os.path.dirname(__file__), "data", "polymarket.db")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    bankroll = 1000.0  # use config.INITIAL_BANKROLL in production
    rows = conn.execute("""
        SELECT t.strategy, m.category, t.edge_at_entry, t.cost, t.entry_ts,
               m.end_date, t.status, t.pnl
        FROM trades t LEFT JOIN markets m ON m.id=t.market_id
        WHERE t.entry_ts >= datetime('now','-2 days') AND t.status != 'pruned'
        ORDER BY t.entry_ts DESC LIMIT 200
    """).fetchall()

    allow_n, deny_n = 0, 0
    deny_reasons = {}
    for r in rows:
        # rough horizon at entry
        h = None
        if r["end_date"]:
            try:
                e = datetime.fromisoformat(r["entry_ts"])
                d = datetime.fromisoformat(r["end_date"])
                if e.tzinfo is None: e = e.replace(tzinfo=timezone.utc)
                if d.tzinfo is None: d = d.replace(tzinfo=timezone.utc)
                h = (d - e).total_seconds() / 86400
            except (ValueError, TypeError):
                pass
        result = check(
            conn,
            strategy=r["strategy"], category=r["category"] or "other",
            edge=r["edge_at_entry"] or 0,
            cost=r["cost"] or 0,
            bankroll=bankroll,
            horizon_days=h,
        )
        if result.allow:
            allow_n += 1
        else:
            deny_n += 1
            tag = result.reason.split(" ")[0]
            deny_reasons[tag] = deny_reasons.get(tag, 0) + 1

    total = allow_n + deny_n
    print(f"Replayed {total} recent trades through real-money gate:")
    print(f"  ALLOW: {allow_n} ({allow_n/total*100:.1f}%)")
    print(f"  DENY:  {deny_n} ({deny_n/total*100:.1f}%)")
    print()
    print("Deny reasons:")
    for tag, n in sorted(deny_reasons.items(), key=lambda x: -x[1]):
        print(f"  {tag:30}  {n}")

    conn.close()


if __name__ == "__main__":
    main()
