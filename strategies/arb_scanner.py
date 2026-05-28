"""Arbitrage Scanner — detect YES+NO price sum != 1.00.

Deterministic, no model needed. If sum < 0.98 → buy the cheaper side (guaranteed profit).
If sum > 1.02 → overpriced (note for monitoring but can't short on Polymarket).

Research: 41% of markets have mispricing, but executable window ~4 seconds.
In paper trading, we log all detections regardless of speed.
"""

import json

from strategies import StrategyBase, StrategySignal, register


class ArbScanner(StrategyBase):
    name = "arb_scanner"

    ARB_THRESHOLD = 0.02  # sum must deviate > 2% from 1.00

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        signals = []
        for m in markets:
            result = self._check_market(m)
            if result:
                signals.append(result)
        return signals

    def _check_market(self, m: dict) -> StrategySignal | None:
        yes_price = m.get("yes_price")
        no_price = m.get("no_price")
        if yes_price is None or no_price is None:
            return None
        if yes_price <= 0 or no_price <= 0:
            return None

        total = yes_price + no_price
        deviation = 1.0 - total

        if abs(deviation) < self.ARB_THRESHOLD:
            return None

        if deviation > 0:
            # Underpriced: total < 0.98 → buy cheaper side = guaranteed profit
            if yes_price <= no_price:
                direction = "BUY_YES"
                entry_price = yes_price
                model_prob = yes_price + deviation * (yes_price / total)
            else:
                direction = "BUY_NO"
                entry_price = no_price
                model_prob = no_price + deviation * (no_price / total)
            edge = deviation
            confidence = min(1.0, deviation * 10)
        else:
            # Overpriced: total > 1.02 → can't short on Polymarket, skip
            return None

        return StrategySignal(
            market_id=m["id"],
            question=m.get("question", ""),
            direction=direction,
            entry_price=entry_price,
            model_prob=model_prob,
            edge=edge,
            strategy=self.name,
            confidence=confidence,
            category=m.get("category", "default"),
            metadata={
                "yes_price": yes_price,
                "no_price": no_price,
                "total": round(total, 4),
                "deviation": round(deviation, 4),
            },
        )


register(ArbScanner())
