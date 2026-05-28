"""Cross-venue divergence analyzer: Polymarket vs Kalshi on curated pairs.

For each pair in market_pairs.json, compute the current spread between
the two venues' YES prices and roll up stats (max / min / mean / last).
Read-only. No live filter / strategy uses this yet — pure observatory.

Run: `python -m research.kalshi_divergence`
"""

import json
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "polymarket.db")
PAIRS_PATH = os.path.join(os.path.dirname(__file__), "market_pairs.json")


def _ts_delta_sec(a: str, b: str) -> float:
    """Seconds difference between two ISO-8601 timestamps (handles ±00:00 / +07:00)."""
    from datetime import datetime
    try:
        da = datetime.fromisoformat(a.replace("Z", "+00:00"))
        db = datetime.fromisoformat(b.replace("Z", "+00:00"))
        return (da - db).total_seconds()
    except (ValueError, TypeError):
        return 1e9


def _load_pairs() -> list[dict]:
    with open(PAIRS_PATH, "r", encoding="utf-8") as f:
        return json.load(f).get("pairs", [])


def _latest_poly_price(conn, market_id: str) -> tuple[float | None, str | None]:
    row = conn.execute(
        "SELECT last_yes_price, last_scanned_at FROM markets WHERE id=?", (market_id,)
    ).fetchone()
    return (row[0], row[1]) if row else (None, None)


def _latest_kalshi(conn, ticker: str) -> dict | None:
    row = conn.execute(
        "SELECT ts, yes_bid, yes_ask, no_bid, no_ask, last_price, liquidity, "
        "bid_depth_top5, ask_depth_top5 FROM kalshi_snapshots "
        "WHERE ticker=? ORDER BY ts DESC LIMIT 1", (ticker,)
    ).fetchone()
    if not row:
        return None
    keys = ["ts","yes_bid","yes_ask","no_bid","no_ask","last_price","liquidity",
            "bid_depth_top5","ask_depth_top5"]
    return dict(zip(keys, row))


def _rolling_divergence_stats(conn, market_id: str, ticker: str,
                              direction: str = "aligned") -> dict:
    """Compute divergence stats over last 7 days where we have both snapshots.

    Iterate KALSHI snapshots (sparser source) and find the nearest Polymarket
    snapshot within a ±15min tolerance — gives one pair per Kalshi sample.
    """
    poly = conn.execute(
        "SELECT ts, yes_price FROM snapshots "
        "WHERE market_id=? AND ts >= datetime('now','-7 days') AND yes_price IS NOT NULL "
        "ORDER BY ts", (market_id,)
    ).fetchall()
    kalshi = conn.execute(
        "SELECT ts, yes_bid, yes_ask FROM kalshi_snapshots "
        "WHERE ticker=? AND ts >= datetime('now','-7 days') ORDER BY ts", (ticker,)
    ).fetchall()
    if not poly or not kalshi:
        return {"n_pairs": 0}

    # Build sorted poly timestamps for binary search
    from bisect import bisect_left
    poly_ts_list = [p[0] for p in poly]
    diffs = []
    for k_ts, k_yb, k_ya in kalshi:
        if k_yb is None or k_ya is None:
            continue
        # Find closest poly snapshot in time
        idx = bisect_left(poly_ts_list, k_ts)
        candidates = []
        if idx > 0:
            candidates.append(poly[idx - 1])
        if idx < len(poly):
            candidates.append(poly[idx])
        if not candidates:
            continue
        # Pick the one whose ts is closest (lexicographic compare of ISO strings works)
        best = min(candidates, key=lambda x: abs(_ts_delta_sec(x[0], k_ts)))
        if abs(_ts_delta_sec(best[0], k_ts)) > 900:   # >15min tolerance
            continue
        p_yes = best[1]
        k_mid = (k_yb + k_ya) / 2
        kalshi_compare = (1.0 - k_mid) if direction == "inverted" else k_mid
        diffs.append(p_yes - kalshi_compare)

    if not diffs:
        return {"n_pairs": 0}

    return {
        "n_pairs": len(diffs),
        "last_bp": diffs[-1] * 10000,
        "mean_bp": (sum(diffs) / len(diffs)) * 10000,
        "max_bp": max(diffs) * 10000,
        "min_bp": min(diffs) * 10000,
        "abs_mean_bp": (sum(abs(d) for d in diffs) / len(diffs)) * 10000,
    }


def main():
    pairs = _load_pairs()
    conn = sqlite3.connect(DB_PATH)
    print(f"Cross-venue divergence: {len(pairs)} pairs\n")

    headers = ["pair", "poly_yes", "kalshi_mid", "diff_bp", "k_liq",
               "7d_n", "7d_mean_bp", "7d_max_bp", "lead"]
    print("  " + "  ".join(f"{h:>14}" for h in headers))
    print("  " + "  ".join("-" * 14 for _ in headers))

    for p in pairs:
        mid, name = p["polymarket_id"], p["name"]
        ticker = p["kalshi_ticker"]
        direction = p.get("direction", "aligned")
        lead = p.get("lead_lag_bias", "?")

        poly_yes, _ = _latest_poly_price(conn, mid)
        k = _latest_kalshi(conn, ticker)
        if k and k["yes_bid"] is not None and k["yes_ask"] is not None:
            k_mid = (k["yes_bid"] + k["yes_ask"]) / 2
            k_compare = (1.0 - k_mid) if direction == "inverted" else k_mid
            diff_bp = ((poly_yes or 0) - k_compare) * 10000 if poly_yes is not None else None
            k_liq = k.get("liquidity") or 0
        else:
            k_mid, k_compare, diff_bp, k_liq = None, None, None, 0

        stats = _rolling_divergence_stats(conn, mid, ticker, direction)

        def _fmt(v, decimals=3):
            if v is None: return "--"
            return f"{v:.{decimals}f}" if abs(v) < 100 else f"{v:.0f}"

        row = [
            name[:14],
            _fmt(poly_yes),
            _fmt(k_compare),
            _fmt(diff_bp, 0),
            f"${k_liq:,.0f}",
            str(stats.get("n_pairs", 0)),
            _fmt(stats.get("mean_bp"), 0),
            _fmt(stats.get("max_bp"), 0),
            lead[:14],
        ]
        print("  " + "  ".join(f"{v:>14}" for v in row))

    print()
    print("diff_bp = (polymarket_yes - kalshi_compare) * 10000")
    print("positive = Polymarket priced HIGHER than Kalshi  ->  Kalshi cheap (if Kalshi leads, fade Polymarket)")
    print("negative = Polymarket priced LOWER  than Kalshi  ->  Polymarket cheap")
    print()
    print("7d_n shows how many time-aligned snapshot pairs we have so far.")
    print("Wait for 7d_n >= 50 before trusting rolling stats.")

    conn.close()


if __name__ == "__main__":
    main()
