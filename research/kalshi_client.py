"""Kalshi public-data async client — READ-ONLY.

Kalshi is a CFTC-registered prediction market in the US. Their public
market-data endpoints serve unauthenticated (no key, no JWT) and are
NOT geo-blocked, so we can pull market state from Thailand for use as
a cross-venue signal even though we can't trade there.

Endpoints used:
  GET /trade-api/v2/series              list series (event groupings)
  GET /trade-api/v2/events               list events (each = a question)
  GET /trade-api/v2/markets              list markets (binary contracts)
  GET /trade-api/v2/markets/{t}/orderbook  bid/ask stack for a ticker

Docs: https://docs.kalshi.com/getting_started/quick_start_market_data

Price fields are in DOLLARS (0.0–1.0 like Polymarket), suffix `_dollars`.
Sizes are floating-point with `_fp` suffix.

Rate-limit: keep <10 req/sec to stay safely below 429 trigger.
"""

import httpx

KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"


class KalshiClient:

    def __init__(self, timeout: float = 15):
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self):
        await self._client.aclose()

    async def fetch_markets(self, limit: int = 100, status: str = "open",
                            series_ticker: str | None = None,
                            event_ticker: str | None = None,
                            cursor: str | None = None) -> dict:
        params = {"limit": limit, "status": status}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if event_ticker:
            params["event_ticker"] = event_ticker
        if cursor:
            params["cursor"] = cursor
        resp = await self._client.get(f"{KALSHI_API}/markets", params=params)
        resp.raise_for_status()
        return resp.json()

    async def fetch_market(self, ticker: str) -> dict | None:
        resp = await self._client.get(f"{KALSHI_API}/markets/{ticker}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json().get("market")

    async def fetch_events(self, limit: int = 100, status: str = "open",
                           series_ticker: str | None = None,
                           cursor: str | None = None) -> dict:
        params = {"limit": limit, "status": status}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if cursor:
            params["cursor"] = cursor
        resp = await self._client.get(f"{KALSHI_API}/events", params=params)
        resp.raise_for_status()
        return resp.json()

    async def fetch_series(self, limit: int = 100,
                           category: str | None = None,
                           cursor: str | None = None) -> dict:
        params = {"limit": limit}
        if category:
            params["category"] = category
        if cursor:
            params["cursor"] = cursor
        resp = await self._client.get(f"{KALSHI_API}/series", params=params)
        resp.raise_for_status()
        return resp.json()

    async def fetch_orderbook(self, ticker: str, depth: int = 10) -> dict | None:
        resp = await self._client.get(
            f"{KALSHI_API}/markets/{ticker}/orderbook",
            params={"depth": depth},
        )
        if resp.status_code != 200:
            return None
        return resp.json().get("orderbook")

    @staticmethod
    def normalize_market(m: dict) -> dict:
        """Flatten a Kalshi market response into our schema fields."""
        return {
            "ticker": m.get("ticker"),
            "event_ticker": m.get("event_ticker"),
            "title": m.get("title"),
            "yes_sub_title": m.get("yes_sub_title"),
            "status": m.get("status"),
            "close_time": m.get("close_time"),
            "open_time": m.get("open_time"),
            "expiration_time": m.get("expiration_time"),
            "yes_bid": m.get("yes_bid_dollars"),
            "yes_ask": m.get("yes_ask_dollars"),
            "no_bid": m.get("no_bid_dollars"),
            "no_ask": m.get("no_ask_dollars"),
            "yes_bid_size": m.get("yes_bid_size_fp"),
            "yes_ask_size": m.get("yes_ask_size_fp"),
            "last_price": m.get("last_price_dollars"),
            "volume": m.get("volume_fp"),
            "volume_24h": m.get("volume_24h_fp"),
            "liquidity": m.get("liquidity_dollars"),
            "open_interest": m.get("open_interest_fp"),
            "rules_primary": m.get("rules_primary"),
            "rules_secondary": m.get("rules_secondary"),
            "strike_type": m.get("strike_type"),
            "market_type": m.get("market_type"),
        }
