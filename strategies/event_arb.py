"""Event Arbitrage — group markets sharing the same event and detect sum != 1.0.

Polymarket "events" bundle related binary markets (e.g. "Who wins 2028 election"
has separate markets for Trump/Vance/Newsom/...). If we sum YES prices across all
markets in the event, the result should equal 1.0 (exactly one option wins).

When sum < 0.98 → arbitrage: buying YES on every market in the group locks in
guaranteed profit (cost = sum, payout = 1.0, profit ≈ 1.0 - sum).
When sum > 1.02 → overpriced; can't short on Polymarket, skip (but worth logging).

We propose BUY_YES on each individual market in an under-priced event group.
The model_prob for each market is its fair share = price / sum (so they sum to 1).

Grouping order:
1. raw.events[0].id  — Gamma API canonical event grouping (most accurate)
2. raw.groupItemTitle — fallback when events array is empty
"""

from collections import defaultdict

from strategies import StrategyBase, StrategySignal, register


class EventArb(StrategyBase):
    name = "event_arb"

    DEV_THRESHOLD = 0.02      # require |1 - sum| >= 2% to log a signal
    MIN_GROUP_SIZE = 2        # need at least 2 related markets to call it a group
    MIN_GROUP_SUM = 0.85      # below this → group isn't truly "choose one" (long-tail)
    MAX_GROUP_SUM = 1.15      # above this → also not a proper exclusive event

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        groups = self._group_markets(markets)

        signals = []
        for key, group in groups.items():
            if len(group) < self.MIN_GROUP_SIZE:
                continue
            signals.extend(self._scan_group(key, group))
        return signals

    @staticmethod
    def _group_key(market: dict) -> str | None:
        raw = market.get("raw") or {}
        events = raw.get("events") or []
        if isinstance(events, list) and events:
            first = events[0]
            if isinstance(first, dict):
                eid = first.get("id") or first.get("slug")
                if eid:
                    return f"event:{eid}"
        group = raw.get("groupItemTitle")
        if group:
            return f"group:{group}"
        return None

    def _group_markets(self, markets: list[dict]) -> dict[str, list[dict]]:
        groups = defaultdict(list)
        for m in markets:
            key = self._group_key(m)
            if key is None:
                continue
            if m.get("yes_price") is None:
                continue
            groups[key].append(m)
        return groups

    def _scan_group(self, key: str, group: list[dict]) -> list[StrategySignal]:
        prices = [m["yes_price"] for m in group]
        total = sum(prices)
        deviation = 1.0 - total

        # Group must look like a proper "exactly-one-wins" event.
        # If sum is way off (e.g. 0.02 for an event with most candidates near zero,
        # or 1.5 for non-exclusive groupings), the arb math breaks.
        if total < self.MIN_GROUP_SUM or total > self.MAX_GROUP_SUM:
            return []

        if abs(deviation) < self.DEV_THRESHOLD:
            return []

        # Overpriced (sum > 1) can't be shorted on Polymarket; skip silently.
        if deviation < 0:
            return []

        # Underpriced: each market's fair share = price / total (sums to 1.0).
        # Edge per market = fair_share - market_price.
        signals = []
        confidence = min(1.0, abs(deviation) * 10)
        for m in group:
            price = m["yes_price"]
            if price <= 0:
                continue
            fair = price / total
            edge = fair - price
            if edge <= 0:
                continue
            signals.append(StrategySignal(
                market_id=m["id"],
                question=m.get("question", ""),
                direction="BUY_YES",
                entry_price=price,
                model_prob=round(fair, 4),
                edge=round(edge, 4),
                strategy=self.name,
                confidence=round(confidence, 3),
                category=m.get("category", "default"),
                metadata={
                    "group_key": key,
                    "group_size": len(group),
                    "group_sum": round(total, 4),
                    "deviation": round(deviation, 4),
                },
            ))
        return signals


register(EventArb())
