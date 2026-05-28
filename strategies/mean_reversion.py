"""Mean Reversion — bet against sharp moves that exceed long-run volatility.

Hypothesis: prediction markets that swing ≥ 20% in 24h are often overshooting
on news. The shock pushes price toward an extreme, but if the underlying
probability hasn't fundamentally changed, price drifts back toward prior.

Logic per market:
1. Read 24h price stats from snapshots (min/max/first/last).
2. swing = max - min over the window (intra-day range).
3. If swing < THRESHOLD → no signal.
4. Direction = AGAINST the recent move:
   - last > first by SWING_THRESHOLD/2 → market drifted up → bet BUY_NO
   - last < first by SWING_THRESHOLD/2 → market drifted down → bet BUY_YES
5. Edge = portion of swing we expect to revert (~25% rule of thumb).

Markets enriched by scanner with key "price_stats_24h" before strategy.scan().
If stats absent (new market, first day), strategy returns no signal — that's fine.
"""

from strategies import StrategyBase, StrategySignal, register


class MeanReversion(StrategyBase):
    name = "mean_reversion"

    SWING_THRESHOLD = 0.20    # 20% range in 24h = "sharp" market
    MIN_DRIFT = 0.10          # last-first must differ by 10% to call a direction
    REVERT_FRACTION = 0.25    # expect ~25% of the move to revert
    MIN_SNAPSHOTS = 4         # need ≥4 snapshots for stats to be meaningful

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        signals = []
        for m in markets:
            result = self._check_market(m)
            if result:
                signals.append(result)
        return signals

    def _check_market(self, m: dict) -> StrategySignal | None:
        stats = m.get("price_stats_24h")
        if not stats or stats.get("n", 0) < self.MIN_SNAPSHOTS:
            return None

        first = stats.get("first")
        last = stats.get("last")
        lo = stats.get("min")
        hi = stats.get("max")
        if None in (first, last, lo, hi):
            return None

        swing = hi - lo
        if swing < self.SWING_THRESHOLD:
            return None

        drift = last - first
        if abs(drift) < self.MIN_DRIFT:
            return None

        # Fade the drift. Reversion target = first + (1 - REVERT_FRACTION) * drift.
        expected_revert = drift * self.REVERT_FRACTION
        edge = abs(expected_revert)
        if edge < 0.01:
            return None

        if drift > 0:
            direction = "BUY_NO"
            entry_price = 1.0 - last
            model_prob = max(0.01, last - expected_revert)
        else:
            direction = "BUY_YES"
            entry_price = last
            model_prob = min(0.99, last - expected_revert)  # drift negative → revert is positive

        confidence = min(1.0, swing * 2.0)  # bigger swing = more conviction

        return StrategySignal(
            market_id=m["id"],
            question=m.get("question", ""),
            direction=direction,
            entry_price=entry_price,
            model_prob=round(model_prob, 4),
            edge=round(edge, 4),
            strategy=self.name,
            confidence=round(confidence, 3),
            category=m.get("category", "default"),
            metadata={
                "swing_24h": round(swing, 4),
                "drift_24h": round(drift, 4),
                "first_24h": round(first, 4),
                "last_24h": round(last, 4),
                "snapshots_n": stats["n"],
            },
        )


register(MeanReversion())
