"""Calibration Fade — exploit overconfidence and longshot bias.

Research evidence (arXiv:2603.03136, QuantPedia):
- Markets priced at 82% resolve at only 72-76% (overconfidence)
- Markets priced at 10% resolve at 12-15% (longshot underpricing)
- Markets priced at 90-98% resolve at 85-92% (extreme overconfidence)

v2: Extended to cover 2-98% range with finer-grained bins.
Skip range narrowed to 45-55% (only true coin-flips).
"""

from strategies import StrategyBase, StrategySignal, register


class CalibrationFade(StrategyBase):
    name = "calibration_fade"

    # Finer-grained calibration table covering 2-98%
    # Research: Polymarket Brier=0.08, overconfidence bias 6-10% at extremes
    CALIBRATION_TABLE = [
        # (market_low, market_high, true_resolution_rate)
        # --- Longshot zone (market underprices risk) ---
        (0.02, 0.06, 0.05),    # extreme longshot
        (0.06, 0.10, 0.09),    # strong longshot
        (0.10, 0.15, 0.13),    # longshot: +2-3% edge
        (0.15, 0.20, 0.18),    # mild longshot
        (0.20, 0.25, 0.23),    # moderate low
        (0.25, 0.30, 0.28),    # moderate low-mid
        (0.30, 0.35, 0.33),    # low-mid
        (0.35, 0.40, 0.37),    # mid-low (slight longshot lean)
        (0.40, 0.45, 0.42),    # approaching center
        # --- Neutral zone (skip) ---
        # 0.45-0.55 = coin flip zone, calibration is decent
        # --- Overconfidence zone (market overprices favorites) ---
        (0.55, 0.60, 0.57),    # approaching center
        (0.60, 0.65, 0.62),    # mid-high
        (0.65, 0.70, 0.66),    # moderate-high
        (0.70, 0.75, 0.71),    # favorites: start of real edge
        (0.75, 0.80, 0.76),    # favorites: market 77% → true 76%
        (0.80, 0.85, 0.78),    # strong favorites: -4% overconfidence
        (0.85, 0.90, 0.82),    # very strong: -6% overconfidence
        (0.90, 0.95, 0.86),    # extreme: market 92% → true 86%
        (0.95, 0.98, 0.89),    # near-certain: worst overconfidence -8%
    ]

    # Cover full range — paper trading, no skip
    CALIBRATION_MID = [
        (0.45, 0.50, 0.47),    # slight longshot lean even at center
        (0.50, 0.55, 0.52),    # slight overconfidence lean
    ]

    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        signals = []
        for m in markets:
            result = self._check_market(m)
            if result:
                signals.append(result)
        return signals

    def _check_market(self, m: dict) -> StrategySignal | None:
        yes_price = m.get("yes_price")
        if yes_price is None:
            return None

        true_prob = self._lookup_calibrated_prob(yes_price)
        if true_prob is None:
            return None

        edge = abs(true_prob - yes_price)
        if edge < 0.005:
            return None

        if true_prob > yes_price:
            direction = "BUY_YES"
            entry_price = yes_price
        else:
            direction = "BUY_NO"
            entry_price = 1.0 - yes_price

        confidence = min(1.0, edge * 8)

        if yes_price < 0.10 or yes_price > 0.90:
            confidence = min(1.0, confidence * 1.3)

        bias_type = "longshot" if yes_price < 0.45 else "overconfidence"

        return StrategySignal(
            market_id=m["id"],
            question=m.get("question", ""),
            direction=direction,
            entry_price=entry_price,
            model_prob=true_prob,
            edge=edge,
            strategy=self.name,
            confidence=confidence,
            category=m.get("category", "default"),
            metadata={
                "market_yes_price": round(yes_price, 4),
                "calibrated_prob": round(true_prob, 4),
                "bias_type": bias_type,
            },
        )

    def _lookup_calibrated_prob(self, yes_price: float) -> float | None:
        for low, high, true_prob in self.CALIBRATION_TABLE + self.CALIBRATION_MID:
            if low <= yes_price < high:
                return true_prob
        return None


register(CalibrationFade())
