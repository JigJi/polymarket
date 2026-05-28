"""Near Expiry — markets resolving in 24-72h have amplified mispricing.

Research: Polymarket accuracy jumps to 95% within 4 hours of resolution,
but 24-72h out there's still 6-10% overconfidence at extremes.
Late flow (last 30-60 min) carries informed signal.

Logic: Near-expiry markets with extreme prices (>80% or <20%)
tend to be over-/underpriced. Combine with volume confirmation.
"""

from datetime import datetime, timezone

from strategies import StrategyBase, StrategySignal, register


class NearExpiry(StrategyBase):
    name = "near_expiry"

    MAX_HOURS = 72
    MIN_HOURS = 1
    MIN_VOLUME = 5000

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        signals = []
        for m in markets:
            result = self._check_market(m)
            if result:
                signals.append(result)
        return signals

    def _check_market(self, m: dict) -> StrategySignal | None:
        yes_price = m.get("yes_price")
        end_date_str = m.get("end_date", "")
        vol_24h = m.get("volume_24h", 0) or 0

        if yes_price is None or not end_date_str:
            return None
        if vol_24h < self.MIN_VOLUME:
            return None

        try:
            end_date = datetime.fromisoformat(end_date_str).replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            hours_left = (end_date - now).total_seconds() / 3600
        except (ValueError, TypeError):
            return None

        if hours_left < self.MIN_HOURS or hours_left > self.MAX_HOURS:
            return None

        # Time decay multiplier: closer to expiry = stronger bias correction
        # 72h → 1.0x, 24h → 1.5x, 6h → 2.5x, 1h → 4.0x
        time_mult = 1.0 + (3.0 * (1.0 - hours_left / self.MAX_HOURS))

        # Overconfidence fade at extremes
        if yes_price >= 0.85:
            # Market says 90% → research says ~84-86% near expiry
            base_correction = 0.04 + (yes_price - 0.85) * 0.3
            correction = base_correction * time_mult
            true_prob = yes_price - correction
            direction = "BUY_NO"
            entry_price = 1.0 - yes_price
            edge = correction
        elif yes_price <= 0.15:
            # Market says 10% → research says ~12-14% near expiry
            base_correction = 0.02 + (0.15 - yes_price) * 0.2
            correction = base_correction * time_mult
            true_prob = yes_price + correction
            direction = "BUY_YES"
            entry_price = yes_price
            edge = correction
        elif 0.65 <= yes_price < 0.85:
            # Moderate overconfidence near expiry
            base_correction = 0.02 + (yes_price - 0.65) * 0.1
            correction = base_correction * time_mult
            true_prob = yes_price - correction
            direction = "BUY_NO"
            entry_price = 1.0 - yes_price
            edge = correction
        elif 0.15 < yes_price <= 0.35:
            # Moderate longshot near expiry
            base_correction = 0.02 + (0.35 - yes_price) * 0.1
            correction = base_correction * time_mult
            true_prob = yes_price + correction
            direction = "BUY_YES"
            entry_price = yes_price
            edge = correction
        else:
            return None

        edge = min(edge, 0.15)
        if edge < 0.02:
            return None

        confidence = min(1.0, edge * 6 * (1.0 + (72 - hours_left) / 72))

        return StrategySignal(
            market_id=m["id"],
            question=m.get("question", ""),
            direction=direction,
            entry_price=entry_price,
            model_prob=round(true_prob, 4),
            edge=round(edge, 4),
            strategy=self.name,
            confidence=round(min(1.0, confidence), 3),
            category=m.get("category", "default"),
            metadata={
                "hours_left": round(hours_left, 1),
                "time_mult": round(time_mult, 2),
                "market_yes_price": round(yes_price, 4),
            },
        )


register(NearExpiry())
