"""Mission 001: Calibration Validation -- Are Polymarket longshots really underpriced?

Hypothesis sourced from settled paper trades (n=19):
- calibration_fade BUY_YES (longshot fade): 0/5 won, -$36.75 P&L
- calibration_fade BUY_NO  (favorite fade): 5/10, +$4.17 P&L
- volume_spike BUY_NO at high prices: 4/4, +$96.34 P&L

The strategy's CALIBRATION_TABLE is hardcoded from external research that claims
longshots at 0.02-0.20 are underpriced (true_prob > market). We test this on a
LARGE sample of recently resolved Polymarket binary markets using the FREE Gamma
+ CLOB price-history APIs (no auth, no cost).

For each resolved binary market we pull the CLOB price ~24h before resolution
(the calibration_fade entry-time window) and bucket by price band, then compute
empirical resolution rate. If hardcoded calibration is wrong, BUY_YES signal
direction is broken and we should restrict the strategy.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import TZ_BKK  # noqa: E402

GAMMA = "https://gamma-api.polymarket.com/markets"
CLOB_HIST = "https://clob.polymarket.com/prices-history"


def fetch_closed_markets(limit_total: int = 1500) -> list[dict]:
    """Paginate Gamma for closed markets, sorted by volume desc.

    Gamma caps page size at 100, so use that and paginate by offset.
    """
    out: list[dict] = []
    offset = 0
    page = 100
    while len(out) < limit_total:
        r = httpx.get(
            GAMMA,
            params={
                "limit": page,
                "closed": True,
                "active": False,
                "order": "volume24hr",
                "ascending": False,
                "offset": offset,
            },
            timeout=30,
        )
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        out.extend(batch)
        offset += page
        if len(batch) < page:
            break
    return out[:limit_total]


def infer_category(m: dict) -> str:
    """Categories on recent Gamma markets are often null. Infer from
    sportsMarketType / feeType / slug fallback."""
    c = (m.get("category") or "").strip()
    if c:
        return c.lower()
    sport = (m.get("sportsMarketType") or "").strip().lower()
    fee = (m.get("feeType") or "").strip().lower()
    if sport:
        return "sports"
    if fee:
        # fee types: sports_fees_v2, crypto_fees, default_fees
        if "sport" in fee:
            return "sports"
        if "crypto" in fee:
            return "crypto"
        if "politic" in fee:
            return "politics"
    slug = (m.get("slug") or "").lower()
    for key, cat in [
        ("nba", "basketball"), ("nfl", "football"), ("mlb", "baseball"),
        ("nhl", "hockey"), ("ufc", "mma"), ("atp", "tennis"), ("wta", "tennis"),
        ("roland-garros", "tennis"), ("dota", "esports"), ("csgo", "esports"),
        ("cs2", "esports"), ("league-of-legends", "esports"), ("valorant", "esports"),
        ("bitcoin", "crypto"), ("ethereum", "crypto"), ("btc", "crypto"),
        ("election", "politics"), ("trump", "politics"), ("biden", "politics"),
        ("fed", "finance"), ("rate-cut", "finance"), ("inflation", "finance"),
        ("oscar", "entertainment"), ("grammy", "entertainment"),
        ("tweet", "social"), ("musk", "social"),
        ("game-", "esports"),
    ]:
        if key in slug:
            return cat
    return "default"


def is_binary_resolved(m: dict) -> bool:
    """Keep only 2-outcome markets with clear 0/1 resolution."""
    try:
        outcomes = json.loads(m.get("outcomes") or "[]")
        prices = json.loads(m.get("outcomePrices") or "[]")
    except json.JSONDecodeError:
        return False
    if len(outcomes) != 2 or len(prices) != 2:
        return False
    try:
        p0, p1 = float(prices[0]), float(prices[1])
    except (TypeError, ValueError):
        return False
    if not ((p0 == 0 and p1 == 1) or (p0 == 1 and p1 == 0)):
        return False
    if not m.get("clobTokenIds"):
        return False
    return True


def yes_token_id(m: dict) -> str | None:
    try:
        tids = json.loads(m["clobTokenIds"])
        return tids[0]
    except Exception:
        return None


def yes_resolution(m: dict) -> int:
    """Did outcome[0] (YES side) resolve as winner?"""
    prices = json.loads(m["outcomePrices"])
    return 1 if float(prices[0]) == 1.0 else 0


def fetch_history(token_id: str, retries: int = 2) -> list[dict]:
    for i in range(retries + 1):
        try:
            r = httpx.get(
                CLOB_HIST,
                params={"market": token_id, "interval": "1w", "fidelity": 60},
                timeout=20,
            )
            if r.status_code == 200:
                return r.json().get("history", []) or []
        except Exception:
            pass
        time.sleep(0.5 + i)
    return []


def entry_price_stable(history: list[dict]) -> float | None:
    """Use the MEDIAN price of the first 60% of history (the stable window
    before resolution pins the price to 0 or 1).

    Skip markets with <10 datapoints. Filter degenerate prices outside (0.01, 0.99).
    """
    if len(history) < 10:
        return None
    cutoff = max(1, int(len(history) * 0.6))
    try:
        prices = [float(h["p"]) for h in history[:cutoff] if 0.0 < float(h["p"]) < 1.0]
    except (KeyError, TypeError, ValueError):
        return None
    if len(prices) < 5:
        return None
    p = float(np.median(prices))
    if not (0.01 < p < 0.99):
        return None
    return p


# Backwards-compat alias used by process_market
entry_price_24h_before = entry_price_stable


def process_market(m: dict) -> dict | None:
    if not is_binary_resolved(m):
        return None
    tid = yes_token_id(m)
    if not tid:
        return None
    hist = fetch_history(tid)
    price = entry_price_24h_before(hist)
    if price is None:
        return None
    return {
        "market_id": m["id"],
        "question": m.get("question", "")[:120],
        "category": infer_category(m),
        "volume_total": float(m.get("volumeNum") or 0),
        "entry_price_24h": price,
        "yes_resolved": yes_resolution(m),
        "history_len": len(hist),
    }


def build_calibration_table(df: pd.DataFrame, bins: list[float]) -> pd.DataFrame:
    df = df.copy()
    df["band"] = pd.cut(df["entry_price_24h"], bins=bins, include_lowest=True)
    out = (
        df.groupby("band", observed=False)
        .agg(
            n=("yes_resolved", "count"),
            yes_rate=("yes_resolved", "mean"),
            avg_implied=("entry_price_24h", "mean"),
        )
        .round(4)
    )
    out["expected_rate_mid"] = [
        (i.left + i.right) / 2 if isinstance(i, pd.Interval) else np.nan for i in out.index
    ]
    out["bias"] = (out["yes_rate"] - out["avg_implied"]).round(4)
    return out


# --- Strategy's hardcoded calibration (mirrors strategies/calibration_fade.py) ---
HARDCODED = [
    (0.02, 0.06, 0.05),
    (0.06, 0.10, 0.09),
    (0.10, 0.15, 0.13),
    (0.15, 0.20, 0.18),
    (0.20, 0.25, 0.23),
    (0.25, 0.30, 0.28),
    (0.30, 0.35, 0.33),
    (0.35, 0.40, 0.37),
    (0.40, 0.45, 0.42),
    (0.45, 0.50, 0.47),
    (0.50, 0.55, 0.52),
    (0.55, 0.60, 0.57),
    (0.60, 0.65, 0.62),
    (0.65, 0.70, 0.66),
    (0.70, 0.75, 0.71),
    (0.75, 0.80, 0.76),
    (0.80, 0.85, 0.78),
    (0.85, 0.90, 0.82),
    (0.90, 0.95, 0.86),
    (0.95, 0.98, 0.89),
]


def hardcoded_compare(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for lo, hi, claimed in HARDCODED:
        sub = df[(df["entry_price_24h"] >= lo) & (df["entry_price_24h"] < hi)]
        if len(sub) == 0:
            rows.append(
                {
                    "band": f"[{lo:.2f},{hi:.2f})",
                    "n": 0,
                    "empirical": None,
                    "hardcoded_true_prob": claimed,
                    "midpoint": (lo + hi) / 2,
                    "hardcoded_says": "BUY_YES" if claimed > (lo + hi) / 2 else "BUY_NO",
                    "empirical_says": None,
                    "agree": None,
                }
            )
            continue
        emp = float(sub["yes_resolved"].mean())
        mid = (lo + hi) / 2
        hc_dir = "BUY_YES" if claimed > mid else "BUY_NO"
        emp_dir = "BUY_YES" if emp > mid else "BUY_NO"
        rows.append(
            {
                "band": f"[{lo:.2f},{hi:.2f})",
                "n": int(len(sub)),
                "empirical": round(emp, 3),
                "hardcoded_true_prob": claimed,
                "midpoint": mid,
                "hardcoded_says": hc_dir,
                "empirical_says": emp_dir,
                "agree": hc_dir == emp_dir,
            }
        )
    return pd.DataFrame(rows)


def main():
    print("== Mission 001: Calibration Validation ==")
    print(f"Started: {datetime.now(TZ_BKK).isoformat(timespec='seconds')}")
    print()
    print("[1/4] Fetching closed markets from Gamma API...")
    raw = fetch_closed_markets(limit_total=1500)
    print(f"      Got {len(raw)} closed markets")

    # Filter for binary resolved
    binary = [m for m in raw if is_binary_resolved(m)]
    print(f"      Binary 2-outcome resolved markets: {len(binary)}")

    # Limit to top 800 by volume for CLOB calls
    binary = binary[:800]
    print(f"      Processing top {len(binary)} by volume...")

    print()
    print("[2/4] Fetching CLOB price histories (parallel x8)...")
    results = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(process_market, m): m for m in binary}
        for i, fut in enumerate(as_completed(futures)):
            r = fut.result()
            if r is not None:
                results.append(r)
            if (i + 1) % 50 == 0:
                print(f"      {i+1}/{len(binary)} done -> {len(results)} usable so far")

    print(f"      Total usable markets: {len(results)}")
    if len(results) < 50:
        print("FAIL: Sample too small for calibration analysis")
        return None

    df = pd.DataFrame(results)
    df = df[(df["entry_price_24h"] > 0.01) & (df["entry_price_24h"] < 0.99)]
    print(f"      Filtered to mid-range (0.01-0.99): n={len(df)}")
    print()

    print("[3/4] Building empirical calibration table...")
    bins = [0, 0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.95, 1.0]
    cal = build_calibration_table(df, bins)
    print(cal.to_string())
    print()

    print("[4/4] Comparing to strategy's hardcoded calibration...")
    cmp = hardcoded_compare(df)
    print(cmp.to_string(index=False))
    print()

    # Per-category breakdown
    print("=== Per-category calibration (longshot zone vs favorite zone) ===")
    df["zone"] = pd.cut(
        df["entry_price_24h"],
        bins=[0, 0.20, 0.45, 0.55, 0.80, 1.0],
        labels=["longshot", "low-mid", "neutral", "high-mid", "favorite"],
    )
    cat = (
        df.groupby(["category", "zone"], observed=False)
        .agg(n=("yes_resolved", "count"), yes_rate=("yes_resolved", "mean"))
        .round(3)
    )
    print(cat.to_string())
    print()

    # Aggregate Brier
    brier = float(np.mean((df["entry_price_24h"] - df["yes_resolved"]) ** 2))
    print(f"Aggregate Brier score (24h-before-close prices): {brier:.4f}")
    print(f"  -- Polymarket published Brier ~0.08, ours: {brier:.4f}")
    print()

    # Filter ranges: agreement on hardcoded direction
    cmp_with_n = cmp[cmp["n"] >= 5].copy()
    if len(cmp_with_n) > 0:
        agree_rate = cmp_with_n["agree"].mean()
        print(f"Bands with n>=5: {len(cmp_with_n)}/{len(cmp)}")
        print(f"Hardcoded direction agrees with empirical: {agree_rate*100:.1f}%")
        disagree = cmp_with_n[cmp_with_n["agree"] == False]
        print(f"DISAGREE bands ({len(disagree)}):")
        if len(disagree) > 0:
            print(disagree.to_string(index=False))
    print()

    # Per-strategy actionable: longshot zone empirical check
    longshot = df[(df["entry_price_24h"] >= 0.02) & (df["entry_price_24h"] < 0.20)]
    fav = df[(df["entry_price_24h"] >= 0.55) & (df["entry_price_24h"] <= 0.95)]
    ls_implied = float(longshot["entry_price_24h"].mean()) if len(longshot) else None
    ls_actual = float(longshot["yes_resolved"].mean()) if len(longshot) else None
    fav_implied = float(fav["entry_price_24h"].mean()) if len(fav) else None
    fav_actual = float(fav["yes_resolved"].mean()) if len(fav) else None
    print(f"LONGSHOT zone (0.02-0.20) n={len(longshot)}: implied={ls_implied}, actual={ls_actual}")
    print(f"FAVORITE zone (0.55-0.95) n={len(fav)}: implied={fav_implied}, actual={fav_actual}")

    # ---------------- Save ----------------
    out = {
        "mission_id": "mission_001_calibration_validation",
        "ts": datetime.now(TZ_BKK).isoformat(timespec="seconds"),
        "sample_size": {
            "closed_fetched": len(raw),
            "binary_resolved": len(binary),
            "usable_with_history": len(df),
        },
        "aggregate_brier": brier,
        "empirical_calibration": cal.reset_index().to_dict(orient="records"),
        "hardcoded_vs_empirical": cmp.to_dict(orient="records"),
        "longshot_zone": {
            "n": int(len(longshot)),
            "avg_implied": ls_implied,
            "actual_yes_rate": ls_actual,
            "miscalibration_pct": (
                round((ls_actual - ls_implied) * 100, 2)
                if ls_actual is not None and ls_implied is not None
                else None
            ),
        },
        "favorite_zone": {
            "n": int(len(fav)),
            "avg_implied": fav_implied,
            "actual_yes_rate": fav_actual,
            "miscalibration_pct": (
                round((fav_actual - fav_implied) * 100, 2)
                if fav_actual is not None and fav_implied is not None
                else None
            ),
        },
        "category_zone_breakdown": cat.reset_index().to_dict(orient="records"),
    }

    out_dir = BASE_DIR / "missions"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "mission_001_calibration_validation.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    print(f"\nSaved JSON: {out_path}")

    return out


if __name__ == "__main__":
    main()
