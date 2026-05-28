"""Volume Spike Detector — informed money detection.

v2: Dynamic edge based on spike ratio instead of fixed 5%.
Higher spike = higher conviction = bigger edge estimate.
"""

from datetime import datetime

from strategies import StrategyBase, StrategySignal, register


class VolumeSpike(StrategyBase):
    name = "volume_spike"

    SPIKE_MULT = 2.0       # lower for paper trading (explore more)
    MIN_VOLUME = 5000

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        signals = []
        for m in markets:
            result = self._check_market(m)
            if result:
                signals.append(result)
        return signals

    def _check_market(self, m: dict) -> StrategySignal | None:
        vol_24h = m.get("volume_24h", 0) or 0
        vol_total = m.get("volume_total", 0) or 0
        yes_price = m.get("yes_price")

        if vol_24h < self.MIN_VOLUME or yes_price is None:
            return None
        if vol_total <= 0:
            return None

        end_date_str = m.get("end_date", "")
        if not end_date_str:
            return None

        try:
            end_date = datetime.fromisoformat(end_date_str)
            now = datetime.now()
            est_age_days = max(7, vol_total / max(vol_24h, 1))
            daily_avg = vol_total / est_age_days
        except (ValueError, TypeError):
            return None

        if daily_avg <= 0:
            return None

        spike_ratio = vol_24h / daily_avg
        if spike_ratio < self.SPIKE_MULT:
            return None

        # Dynamic edge: scale with spike ratio
        # 3x spike = 3% edge, 5x = 5%, 10x = 8%, capped at 12%
        base_edge = min(0.12, 0.01 * spike_ratio)

        # Direction: follow momentum — spike confirms current trend
        if yes_price >= 0.50:
            direction = "BUY_YES"
            model_prob = min(0.95, yes_price + base_edge)
            edge = model_prob - yes_price
        else:
            direction = "BUY_NO"
            model_prob = max(0.05, yes_price - base_edge)
            edge = yes_price - model_prob

        # Confidence scales with spike ratio
        confidence = min(1.0, (spike_ratio - self.SPIKE_MULT) / 7.0)

        return StrategySignal(
            market_id=m["id"],
            question=m.get("question", ""),
            direction=direction,
            entry_price=yes_price if direction == "BUY_YES" else (1.0 - yes_price),
            model_prob=model_prob,
            edge=round(edge, 4),
            strategy=self.name,
            confidence=confidence,
            category=m.get("category", "default"),
            metadata={
                "vol_24h": round(vol_24h),
                "daily_avg": round(daily_avg),
                "spike_ratio": round(spike_ratio, 2),
                "base_edge": round(base_edge, 4),
            },
        )


register(VolumeSpike())
