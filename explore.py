"""Polymarket data explorer — ดึง market data มาวิเคราะห์."""

import json
import httpx
import pandas as pd
from datetime import datetime, timezone

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"


def fetch_markets(
    limit: int = 50,
    active: bool = True,
    order: str = "volume24hr",
    tag: str | None = None,
    query: str | None = None,
) -> list[dict]:
    params = {
        "limit": limit,
        "active": active,
        "closed": False,
        "order": order,
        "ascending": False,
    }
    if tag:
        params["tag_slug"] = tag

    if query:
        resp = httpx.get(f"{GAMMA}/public-search", params={"query": query, "limit": limit})
        resp.raise_for_status()
        data = resp.json()
        return data.get("markets", data) if isinstance(data, dict) else data

    resp = httpx.get(f"{GAMMA}/markets", params=params)
    resp.raise_for_status()
    return resp.json()


def fetch_events(limit: int = 50, active: bool = True) -> list[dict]:
    params = {"limit": limit, "active": active, "closed": False}
    resp = httpx.get(f"{GAMMA}/events", params=params)
    resp.raise_for_status()
    return resp.json()


def fetch_price_history(token_id: str, interval: str = "1w", fidelity: int = 60) -> list[dict]:
    resp = httpx.get(
        f"{CLOB}/prices-history",
        params={"market": token_id, "interval": interval, "fidelity": fidelity},
    )
    resp.raise_for_status()
    return resp.json().get("history", [])


def markets_to_df(markets: list[dict]) -> pd.DataFrame:
    rows = []
    for m in markets:
        outcomes = m.get("outcomes", [])
        if isinstance(outcomes, str):
            outcomes = json.loads(outcomes)
        prices = m.get("outcomePrices", [])
        if isinstance(prices, str):
            prices = json.loads(prices)
        outcome_str = " / ".join(
            f"{o}={float(p):.1%}" for o, p in zip(outcomes, prices)
        ) if outcomes and prices else ""

        rows.append({
            "question": m.get("question", "")[:80],
            "odds": outcome_str,
            "vol_24h": round(m.get("volume24hr", 0)),
            "vol_total": round(m.get("volumeNum", 0)),
            "liquidity": round(m.get("liquidityNum", 0)),
            "spread": m.get("spread"),
            "end_date": m.get("endDate", "")[:10],
            "token_yes": (m.get("clobTokenIds") or [""])[0][:20] + "...",
            "id": m.get("id"),
        })
    return pd.DataFrame(rows)


def show_top_markets(limit: int = 30):
    print(f"\n{'='*100}")
    print(f"  POLYMARKET — Top {limit} markets by 24h volume")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*100}\n")

    markets = fetch_markets(limit=limit)
    df = markets_to_df(markets)
    print(df.to_string(index=False))

    total_vol = df["vol_24h"].sum()
    total_liq = df["liquidity"].sum()
    print(f"\n  Total 24h volume: ${total_vol:,.0f}  |  Total liquidity: ${total_liq:,.0f}")
    print(f"  Markets fetched: {len(df)}")
    return df, markets


def search_markets(query: str, limit: int = 20):
    print(f"\n  Search: '{query}'\n")
    markets = fetch_markets(query=query, limit=limit)
    if not markets:
        print("  No results.")
        return None, []
    df = markets_to_df(markets)
    print(df.to_string(index=False))
    return df, markets


def show_price_chart(token_id: str, interval: str = "1w"):
    history = fetch_price_history(token_id, interval=interval)
    if not history:
        print("  No history data.")
        return

    prices = [h["p"] for h in history]
    times = [datetime.fromtimestamp(h["t"], tz=timezone.utc) for h in history]

    min_p, max_p = min(prices), max(prices)
    last_p = prices[-1]
    first_p = prices[0]
    change = last_p - first_p

    print(f"\n  Price history ({interval}) — {len(history)} points")
    print(f"  Range: {min_p:.1%} — {max_p:.1%}")
    print(f"  Current: {last_p:.1%}  (Δ {change:+.1%})")

    chart_height = 15
    chart_width = min(len(prices), 60)
    step = max(1, len(prices) // chart_width)
    sampled = prices[::step]

    for row in range(chart_height, -1, -1):
        threshold = min_p + (max_p - min_p) * row / chart_height
        line = "  "
        for p in sampled:
            line += "█" if p >= threshold else " "
        if row == chart_height:
            line += f"  {max_p:.1%}"
        elif row == 0:
            line += f"  {min_p:.1%}"
        print(line)

    print(f"  {'─' * len(sampled)}")
    print(f"  {times[0].strftime('%m/%d')}{' ' * (len(sampled) - 11)}{times[-1].strftime('%m/%d')}")


if __name__ == "__main__":
    df, markets = show_top_markets(30)
