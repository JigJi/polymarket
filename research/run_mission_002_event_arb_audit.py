"""Mission 002: event_arb — arbitrage จริงหรือ longshot ปลอม?

จาก Mission 001 พบ:
- calibration_fade BUY_YES longshot zone (0.10-0.40) ขาดทุน 0/5
- calibration_fade BUY_NO favorite zone (0.50-0.85) ทำเงิน
- volume_spike BUY_NO 4/4 ที่ราคา 0.59-0.88

หลัง Mission 001 มี 2 strategy ใหม่เข้ามา: event_arb (34 trade เปิด avg price $0.0074)
และ mean_reversion (2 trade) → คำถาม Mission 002:

  event_arb เป็น "arbitrage" จริง หรือเป็น "longshot ปลอม" ที่หลอกมาในชุด arb?

วิเคราะห์ 3 ขั้น:

1) **Audit open trades** — กี่ group เต็ม (basket complete = arb จริง),
   กี่ group ที่ฟิลเศษส่วน (partial fill = ไม่ใช่ arb แล้ว),
   กี่ group ที่ MIN_GROUP_SUM=0.85 พลาดให้ผ่าน (bogus pseudo-group)

2) **Partial-fill EV math** — ถ้า basket ไม่ครบ EV เป็นเท่าไหร่?
   - Buy ALL N legs ที่ sum S → guaranteed $1 → profit = (1-S)/S
   - Buy k of N legs ที่ sum P_partial → P(any wins) ≈ P_partial/S_total
   - EV per dollar = (P_partial/S_total) / P_partial − 1 = 1/S_total − 1 = (1-S_total)/S_total
   - ทฤษฎี: EV per dollar เหมือนกัน IF probabilities เป็นแบบ market-implied

3) **Calibration extension < 0.02** — Mission 001 ไม่มี data ใน < 0.02 zone (event_arb เกือบทั้งหมดอยู่ตรงนี้)
   → ใช้ Gamma + CLOB ดึง resolved markets ที่ราคา < 0.05 มา validate

วิธีที่ประหยัด: ใช้ free Gamma + CLOB, ไม่เรียก LLM
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import DB_PATH, TZ_BKK  # noqa: E402

GAMMA = "https://gamma-api.polymarket.com/markets"
CLOB_HIST = "https://clob.polymarket.com/prices-history"


def part1_audit_open_trades():
    """Audit ของจริง: ทุก trade event_arb ที่เปิดอยู่"""
    print("=" * 70)
    print("PART 1: AUDIT event_arb OPEN TRADES")
    print("=" * 70)

    conn = sqlite3.connect(DB_PATH)
    sql = """
    SELECT t.id, t.market_id, t.question, t.entry_price, t.shares, t.cost, t.fee,
           t.edge_at_entry, t.confidence, t.entry_ts, s.metadata
    FROM trades t LEFT JOIN signal_log s ON t.signal_id = s.id
    WHERE t.status='open' AND t.strategy='event_arb'
    ORDER BY t.entry_ts
    """
    df = pd.read_sql(sql, conn)
    df["md"] = df.metadata.map(lambda x: json.loads(x) if x else {})
    df["group_key"] = df.md.map(lambda d: d.get("group_key"))
    df["group_size"] = df.md.map(lambda d: d.get("group_size"))
    df["group_sum"] = df.md.map(lambda d: d.get("group_sum"))
    df["deviation"] = df.md.map(lambda d: d.get("deviation"))

    g = df.groupby("group_key").agg(
        legs_filled=("market_id", "count"),
        group_size=("group_size", "first"),
        group_sum=("group_sum", "first"),
        deviation=("deviation", "first"),
        cost_paid=("cost", "sum"),
        sample_q=("question", "first"),
    ).reset_index()
    g["fill_ratio"] = (g.legs_filled / g.group_size).round(3)
    g["fully_filled"] = g.legs_filled == g.group_size
    # bogus check: MIN_GROUP_SUM=0.85
    g["below_min_group_sum"] = g.group_sum < 0.85
    g["valid_arb_premise"] = g.fully_filled & (~g.below_min_group_sum)

    print("\nGroup breakdown:")
    for _, r in g.iterrows():
        flag = []
        if r.below_min_group_sum:
            flag.append("BOGUS_PSEUDO_GROUP (sum<0.85)")
        if not r.fully_filled:
            flag.append(f"PARTIAL ({r.legs_filled}/{r.group_size})")
        if r.valid_arb_premise:
            flag.append("VALID_ARB")
        print(f"  {r.group_key:20s} | size {r.group_size:3d} legs filled {r.legs_filled:3d}/{r.group_size:3d} "
              f"({r.fill_ratio*100:5.1f}%) | sum={r.group_sum:.4f} dev={r.deviation:.4f} | "
              f"cost=${r.cost_paid:6.2f} | {' / '.join(flag)}")
        print(f"      -> {r.sample_q[:80]}")

    summary = {
        "total_trades": int(len(df)),
        "total_cost": round(float(df.cost.sum()), 2),
        "groups": int(len(g)),
        "fully_filled_groups": int(g.fully_filled.sum()),
        "partial_filled_groups": int((~g.fully_filled).sum()),
        "bogus_groups_below_min_sum": int(g.below_min_group_sum.sum()),
        "valid_arb_groups": int(g.valid_arb_premise.sum()),
        "capital_in_bogus": round(float(g.loc[g.below_min_group_sum, "cost_paid"].sum()), 2),
        "capital_in_partial": round(float(g.loc[~g.fully_filled, "cost_paid"].sum()), 2),
        "capital_in_valid_arb": round(float(g.loc[g.valid_arb_premise, "cost_paid"].sum()), 2),
        "group_detail": g.to_dict(orient="records"),
    }

    # Also check signal_log to see how many event_arb signals dropped due to DUPLICATE_MARKET
    dup = pd.read_sql(
        "SELECT COUNT(*) FROM signal_log WHERE strategy='event_arb' AND reject_reason='DUPLICATE_MARKET'",
        conn,
    ).iloc[0, 0]
    placed = pd.read_sql(
        "SELECT COUNT(*) FROM signal_log WHERE strategy='event_arb' AND action='BET_PLACED'",
        conn,
    ).iloc[0, 0]
    summary["signal_log"] = {
        "bet_placed": int(placed),
        "filtered_duplicate_market": int(dup),
        "filtered_pct": round(dup / (dup + placed) * 100, 1),
    }
    print(
        f"\nSignal pipeline: {placed} BET_PLACED, {dup} FILTERED as DUPLICATE_MARKET "
        f"({summary['signal_log']['filtered_pct']}% of would-be legs eaten by dup-filter)"
    )

    conn.close()
    return summary


def part2_partial_fill_ev_math(audit: dict):
    """Model EV ของ partial-fill ภายใต้สมมติฐานต่างๆ"""
    print("\n" + "=" * 70)
    print("PART 2: PARTIAL-FILL EV MATH")
    print("=" * 70)

    results = []
    for grp in audit["group_detail"]:
        gs = grp["group_sum"]
        gz = grp["group_size"]
        kf = grp["legs_filled"]
        cost = grp["cost_paid"]

        # Scenario A: market-implied, sum-deviation = real mispricing
        # Buying ALL N legs at sum S → cost S → payout 1.00 → EV per $ = (1-S)/S
        full_basket_ev_per_dollar = (1 - gs) / gs if gs > 0 else 0
        full_basket_expected_payout = cost / gs if gs > 0 else 0  # IF we owned full basket scaled to our cost share
        # NOTE: this scales — actual full basket cost would be different

        # Scenario B: partial fill — own k of N legs
        # Assume each leg's true prob = market_price / group_sum (one-must-win normalization)
        # Sum of true probs in our k legs = (sum of our prices) / group_sum
        # But we paid (sum of our prices) total
        # Expected payout = sum over i of (true_prob_i * shares_i)
        #                 = sum (price_i/group_sum) * (cost_i / price_i)
        #                 = (1/group_sum) * sum(cost_i)
        #                 = cost / group_sum
        partial_expected_payout = cost / gs if gs > 0 else 0
        partial_ev_dollars = partial_expected_payout - cost
        partial_ev_per_dollar = partial_ev_dollars / cost if cost > 0 else 0

        # Scenario C: pseudo-group (group_sum << 1, e.g. 0.02)
        # → market does NOT believe sum-to-1 (there are unlisted candidates)
        # → "true" prob of each leg ≈ market price (no arb edge)
        # → expected payout ≈ cost → EV ≈ 0 (lose fees)
        pseudo_ev_per_dollar = 0 - (grp.get("fee", 0) or 0) / cost if cost > 0 else 0

        results.append({
            "group_key": grp["group_key"],
            "valid_arb_premise": grp["valid_arb_premise"],
            "fill_ratio": grp["fill_ratio"],
            "group_sum": gs,
            "cost_paid": round(cost, 2),
            "ev_per_dollar_if_arb_real": round(partial_ev_per_dollar, 3),
            "expected_payout_if_arb_real": round(partial_expected_payout, 2),
            "expected_profit_if_arb_real": round(partial_ev_dollars, 2),
            "ev_if_pseudo_group": round(pseudo_ev_per_dollar, 3),
        })

    print(f"\n{'Group':22} {'Premise':14} {'Cost':>8} {'EV_arb':>10} {'ExpProfit':>10} {'EV_pseudo':>10}")
    for r in results:
        premise = "VALID_ARB" if r["valid_arb_premise"] else "BOGUS/PARTIAL"
        print(
            f"  {r['group_key']:20s} {premise:14s} ${r['cost_paid']:>6.2f}  "
            f"{r['ev_per_dollar_if_arb_real']*100:>7.1f}%  "
            f"${r['expected_profit_if_arb_real']:>7.2f}   "
            f"{r['ev_if_pseudo_group']*100:>7.1f}%"
        )

    total_cost = sum(r["cost_paid"] for r in results)
    total_ev_optimistic = sum(r["expected_profit_if_arb_real"] for r in results)
    valid_cost = sum(r["cost_paid"] for r in results if r["valid_arb_premise"])
    valid_ev = sum(r["expected_profit_if_arb_real"] for r in results if r["valid_arb_premise"])
    bogus_cost = sum(r["cost_paid"] for r in results if not r["valid_arb_premise"])

    print(f"\n  Total deployed: ${total_cost:.2f}")
    print(f"  Expected profit if EVERY group's arb thesis holds: ${total_ev_optimistic:.2f} "
          f"({total_ev_optimistic/total_cost*100:.1f}% return)")
    print(f"  Capital in VALID-ARB groups: ${valid_cost:.2f} → expected +${valid_ev:.2f}")
    print(f"  Capital in BOGUS/PARTIAL groups: ${bogus_cost:.2f} → expected ≈ $0 (lose fees only)")

    return {
        "per_group_ev": results,
        "total_cost_deployed": round(total_cost, 2),
        "expected_profit_optimistic": round(total_ev_optimistic, 2),
        "valid_arb_cost": round(valid_cost, 2),
        "valid_arb_expected_profit": round(valid_ev, 2),
        "bogus_cost": round(bogus_cost, 2),
        "bogus_expected_profit": 0.0,
    }


def fetch_closed_markets(limit_total: int = 2000) -> list[dict]:
    out: list[dict] = []
    offset = 0
    page = 100
    while len(out) < limit_total:
        try:
            r = httpx.get(
                GAMMA,
                params={
                    "limit": page,
                    "offset": offset,
                    "closed": True,
                    "active": False,
                    "order": "volume",
                    "ascending": False,
                },
                timeout=30,
            )
            r.raise_for_status()
            batch = r.json() or []
        except Exception as e:
            print(f"  Gamma error at offset {offset}: {e}")
            break
        if not batch:
            break
        out.extend(batch)
        offset += page
        time.sleep(0.15)
    return out[:limit_total]


def fetch_price_history(token_id: str) -> list[dict]:
    try:
        r = httpx.get(
            CLOB_HIST,
            params={"market": token_id, "interval": "1w", "fidelity": 60},
            timeout=20,
        )
        r.raise_for_status()
        return r.json().get("history", [])
    except Exception:
        return []


def get_entry_price_and_outcome(m: dict) -> list[tuple[float, int]] | None:
    """Take MULTIPLE samples from price history to enrich extreme longshot data.

    For each binary market we resolve, we sample 5 evenly-spaced points in the
    first 70% of price history (each becomes one (entry_price, outcome) datapoint).
    This boosts our sample count and surfaces low-price episodes that the
    median-only approach misses.

    Returns list of (entry_price_yes, outcome_yes_won) or None.
    """
    try:
        token_ids = json.loads(m.get("clobTokenIds") or "[]")
        outcomes = json.loads(m.get("outcomePrices") or "[]")
    except Exception:
        return None
    if not token_ids or not outcomes or len(outcomes) < 2 or len(token_ids) < 1:
        return None
    yes_token = token_ids[0]
    yes_outcome_won = 1 if float(outcomes[0]) > 0.5 else 0
    history = fetch_price_history(yes_token)
    if len(history) < 10:
        return None
    cutoff = max(5, int(len(history) * 0.7))
    early = [h.get("p") for h in history[:cutoff] if h.get("p") is not None]
    if len(early) < 5:
        return None
    # Take 5 evenly-spaced samples
    idxs = np.linspace(0, len(early) - 1, 5, dtype=int)
    sampled = [float(early[i]) for i in idxs]
    return [(p, yes_outcome_won) for p in sampled]


def part3_extreme_longshot_calibration(target_n: int = 200) -> dict:
    """Mission 001 didn't have data for prices < 0.02 — extend it."""
    print("\n" + "=" * 70)
    print("PART 3: EXTREME-LONGSHOT CALIBRATION (< 0.05)")
    print("=" * 70)
    print("\nFetching closed markets from Gamma...")
    markets = fetch_closed_markets(limit_total=2000)
    print(f"  Got {len(markets)} closed markets")

    # Filter: binary 2-outcome
    bins_for_low = []
    skipped_no_outcomes = 0
    candidates = []
    for m in markets:
        try:
            outcomes = json.loads(m.get("outcomes") or "[]")
            token_ids = json.loads(m.get("clobTokenIds") or "[]")
        except Exception:
            continue
        if len(outcomes) != 2 or len(token_ids) != 2:
            continue
        candidates.append(m)
    print(f"  Binary 2-outcome: {len(candidates)}")

    # Sample for price history — limit to control time
    samples = candidates[: min(len(candidates), 1200)]
    print(f"  Pulling price history for {len(samples)} markets (parallelized)...")

    records = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = {pool.submit(get_entry_price_and_outcome, m): m for m in samples}
        for i, fut in enumerate(as_completed(futs)):
            res = fut.result()
            if res is None:
                continue
            records.extend(res)
            if i % 100 == 0:
                print(f"    progress {i}/{len(samples)}, records so far: {len(records)}")

    if not records:
        print("  No usable records")
        return {"error": "no records"}

    df = pd.DataFrame(records, columns=["entry_price", "yes_won"])
    print(f"\n  Usable: n={len(df)}")
    # Focus on extreme-longshot zone
    bins = [0, 0.005, 0.01, 0.02, 0.03, 0.05, 0.10, 0.20, 1.0]
    df["band"] = pd.cut(df.entry_price, bins=bins, include_lowest=True)
    agg = df.groupby("band", observed=False).agg(
        n=("yes_won", "count"),
        yes_wins=("yes_won", "sum"),
        avg_entry=("entry_price", "mean"),
    ).reset_index()
    agg["empirical_yes_rate"] = (agg.yes_wins / agg.n).round(3)
    agg["empirical_yes_rate"] = agg["empirical_yes_rate"].where(agg.n > 0, np.nan)
    agg["implied_minus_empirical"] = (agg.avg_entry - agg.empirical_yes_rate).round(3)

    print("\n  Extreme longshot calibration (extends Mission 001):")
    print(agg.to_string())

    extreme = agg[agg.band.astype(str).isin(["(-0.001, 0.005]", "(0.005, 0.01]", "(0.01, 0.02]", "(0.02, 0.03]"])]
    return {
        "sample_n": int(len(df)),
        "bins": agg.assign(band=agg.band.astype(str)).to_dict(orient="records"),
        "extreme_zone_n": int(extreme.n.sum() if not extreme.empty else 0),
    }


def main():
    started = datetime.now(TZ_BKK).isoformat(timespec="seconds")
    audit = part1_audit_open_trades()
    ev = part2_partial_fill_ev_math(audit)
    calib = part3_extreme_longshot_calibration()
    finished = datetime.now(TZ_BKK).isoformat(timespec="seconds")

    out = {
        "mission_id": "mission_002_event_arb_audit",
        "started_at": started,
        "finished_at": finished,
        "part1_audit": audit,
        "part2_partial_fill_ev": ev,
        "part3_extreme_longshot_calibration": calib,
    }
    out_path = BASE_DIR / "missions" / "mission_002_event_arb_audit.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n✓ Saved {out_path}")
    return out


if __name__ == "__main__":
    main()
