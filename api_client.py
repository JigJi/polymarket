"""Async Polymarket API client — Gamma + CLOB endpoints."""

import json
import httpx

from config import GAMMA_API, CLOB_API


CATEGORY_RULES = [
    # (keywords_in_question, category)
    # Sports
    (["FIFA World Cup", "win the 2026 FIFA", "World Cup"], "football"),
    (["NBA", "Spurs", "Thunder", "Knicks", "Lakers", "Celtics", "Finals"], "basketball"),
    (["F1", "Drivers' Champion", "Formula 1", "Grand Prix"], "f1"),
    (["Roland Garros", "Wimbledon", "US Open", "ATP", "WTA", "tennis"], "tennis"),
    (["UFC", "fighter", "MMA", "ranked first"], "mma"),
    (["LoL", "Dota 2", "Esports", "BLAST", "BO5", "BO3", "BO1", "Game Winner",
      "Game 2 Winner", "Game 3 Winner", "Match Winner"], "esports"),
    (["MLB", "baseball", "Home Run"], "baseball"),
    # Sports catch-all
    (["vs.", "Spurs vs", "winner"], "other"),
    # Geopolitics
    (["Iran", "ceasefire", "airspace", "regime fall", "Strait of Hormuz",
      "Kharg Island", "enriched uranium", "Iranian"], "geopolitics"),
    (["peace deal", "agreement", "war", "invasion", "NATO", "sanction"], "geopolitics"),
    # Crypto
    (["Bitcoin", "BTC", "Ethereum", "ETH", "crypto", "$150k", "$100k", "$200k"], "crypto"),
    # Finance
    (["Fed ", "interest rate", "bps", "inflation", "GDP", "recession", "S&P", "Nasdaq"], "finance"),
    # Politics
    (["Trump", "Biden", "election", "president", "Congress", "Senate", "governor",
      "Vance", "DeSantis", "vote"], "politics"),
    # Tech
    (["Apple", "Tesla", "Google", "Meta", "AI ", "OpenAI", "SpaceX", "Nvidia"], "tech"),
    # Weather
    (["temperature", "weather", "hurricane", "tornado", "rainfall", "snow"], "weather"),
    # Entertainment
    (["Oscar", "Grammy", "album", "movie", "Netflix", "Rihanna", "GTA"], "entertainment"),
]


def classify_market(question: str, raw: dict = None) -> str:
    q = question or ""
    for keywords, cat in CATEGORY_RULES:
        for kw in keywords:
            if kw.lower() in q.lower():
                return cat
    group = (raw or {}).get("groupItemTitle", "") if raw else ""
    if group:
        for keywords, cat in CATEGORY_RULES:
            for kw in keywords:
                if kw.lower() in group.lower():
                    return cat
    return "other"


class PolymarketClient:

    def __init__(self, timeout: float = 30):
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self):
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Gamma API
    # ------------------------------------------------------------------

    async def fetch_active_markets(self, limit: int = 200,
                                   order: str = "volume24hr") -> list[dict]:
        resp = await self._client.get(
            f"{GAMMA_API}/markets",
            params={
                "limit": limit,
                "active": True,
                "closed": False,
                "order": order,
                "ascending": False,
            },
        )
        resp.raise_for_status()
        return [self._normalize_market(m) for m in resp.json()]

    async def fetch_market_by_id(self, market_id: str) -> dict | None:
        resp = await self._client.get(f"{GAMMA_API}/markets/{market_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return self._normalize_market(resp.json())

    async def search_markets(self, query: str, limit: int = 20) -> list[dict]:
        resp = await self._client.get(
            f"{GAMMA_API}/public-search",
            params={"query": query, "limit": limit},
        )
        resp.raise_for_status()
        data = resp.json()
        markets = data.get("markets", data) if isinstance(data, dict) else data
        return [self._normalize_market(m) for m in markets]

    # ------------------------------------------------------------------
    # CLOB API (public, no auth)
    # ------------------------------------------------------------------

    async def fetch_price(self, token_id: str) -> float | None:
        resp = await self._client.get(
            f"{CLOB_API}/price", params={"token_id": token_id}
        )
        if resp.status_code != 200:
            return None
        return float(resp.json().get("price", 0))

    async def fetch_price_history(self, token_id: str, interval: str = "1w",
                                  fidelity: int = 60) -> list[dict]:
        resp = await self._client.get(
            f"{CLOB_API}/prices-history",
            params={"market": token_id, "interval": interval, "fidelity": fidelity},
        )
        if resp.status_code != 200:
            return []
        return resp.json().get("history", [])

    async def fetch_orderbook(self, token_id: str) -> dict | None:
        resp = await self._client.get(
            f"{CLOB_API}/book", params={"token_id": token_id}
        )
        if resp.status_code != 200:
            return None
        return resp.json()

    @staticmethod
    def normalize_orderbook(book: dict, market_id: str, side: str) -> dict:
        """Parse a raw CLOB /book response into a flat record with derived
        microstructure metrics. `side` = 'yes' or 'no' — which token this is."""
        if not book:
            return None
        bids_raw = book.get("bids", []) or []
        asks_raw = book.get("asks", []) or []

        def _parse(level: dict) -> tuple[float, float]:
            try:
                return float(level.get("price", 0)), float(level.get("size", 0))
            except (TypeError, ValueError):
                return 0.0, 0.0

        bids = [_parse(b) for b in bids_raw]
        asks = [_parse(a) for a in asks_raw]
        # Sort: bids descending by price (highest = best), asks ascending
        bids.sort(key=lambda x: -x[0])
        asks.sort(key=lambda x: x[0])

        best_bid = bids[0][0] if bids else None
        best_ask = asks[0][0] if asks else None
        mid = ((best_bid + best_ask) / 2) if (best_bid is not None and best_ask is not None) else None
        spread = (best_ask - best_bid) if (best_bid is not None and best_ask is not None) else None

        bid_top5 = sum(s for _, s in bids[:5])
        ask_top5 = sum(s for _, s in asks[:5])
        total_bid = sum(s for _, s in bids)
        total_ask = sum(s for _, s in asks)
        imbalance = ((bid_top5 - ask_top5) / (bid_top5 + ask_top5)
                     if (bid_top5 + ask_top5) > 0 else None)

        try:
            last_trade = float(book.get("last_trade_price")) if book.get("last_trade_price") else None
        except (TypeError, ValueError):
            last_trade = None
        try:
            poly_ts = int(book.get("timestamp")) if book.get("timestamp") else None
        except (TypeError, ValueError):
            poly_ts = None

        return {
            "market_id": market_id,
            "token_id": book.get("asset_id", ""),
            "side": side,
            "bids_json": json.dumps(bids_raw[:10]),
            "asks_json": json.dumps(asks_raw[:10]),
            "best_bid": best_bid, "best_ask": best_ask,
            "mid": mid, "spread": spread,
            "bid_depth_top5": bid_top5, "ask_depth_top5": ask_top5,
            "total_bid_depth": total_bid, "total_ask_depth": total_ask,
            "depth_imbalance": imbalance,
            "last_trade_price": last_trade,
            "poly_ts": poly_ts,
            "book_hash": book.get("hash"),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_market(m: dict) -> dict:
        """Parse JSON-string fields and flatten useful attributes."""
        outcomes = m.get("outcomes", [])
        if isinstance(outcomes, str):
            outcomes = json.loads(outcomes)
        prices = m.get("outcomePrices", [])
        if isinstance(prices, str):
            prices = json.loads(prices)
        token_ids = m.get("clobTokenIds", [])
        if isinstance(token_ids, str):
            token_ids = json.loads(token_ids)

        yes_price = float(prices[0]) if prices else None
        no_price = float(prices[1]) if len(prices) > 1 else None

        category = classify_market(m.get("question", ""), m)

        # Resolution detection (Gamma API uses closed + umaResolutionStatus,
        # NOT a top-level 'resolved' field). The 'outcome'/'resolution' fields
        # are also not populated — winner is read from outcomePrices:
        #   ["1","0"] → YES wins, ["0","1"] → NO wins.
        closed = bool(m.get("closed", False))
        uma_status = m.get("umaResolutionStatus")
        is_resolved = closed and uma_status == "resolved"
        resolution = None
        if is_resolved and prices and len(prices) >= 2:
            try:
                if float(prices[0]) == 1.0:
                    resolution = "Yes"
                elif float(prices[1]) == 1.0:
                    resolution = "No"
            except (ValueError, TypeError):
                pass

        return {
            "id": str(m.get("id", m.get("conditionId", ""))),
            "question": m.get("question", ""),
            "slug": m.get("slug", ""),
            "category": category.lower() if category else "default",
            "outcomes": json.dumps(outcomes),
            "clob_token_ids": json.dumps(token_ids),
            "end_date": (m.get("endDate") or "")[:10],
            "active": m.get("active", True),
            "volume_total": m.get("volumeNum", 0) or 0,
            "volume_24h": m.get("volume24hr", 0) or 0,
            "liquidity": m.get("liquidityNum", 0) or 0,
            "spread": m.get("spread"),
            "yes_price": yes_price,
            "no_price": no_price,
            "resolved": is_resolved,
            "resolution": resolution,
            "raw": m,
        }
