"""Strategy engine — base class + registry.

Pattern: trade_crypto/research/factor_registry.py
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class StrategySignal:
    market_id: str
    question: str
    direction: str          # BUY_YES / BUY_NO / NONE
    entry_price: float      # market probability used as entry
    model_prob: float       # strategy's estimated true probability
    edge: float             # |model_prob - market_price|
    strategy: str
    confidence: float       # 0.0 - 1.0
    category: str
    metadata: dict = field(default_factory=dict)


class StrategyBase(ABC):
    name: str = "base"

    @abstractmethod
    def scan(self, markets: list[dict]) -> list[StrategySignal]:
        """Scan markets and return actionable signals."""
        ...


STRATEGY_REGISTRY: dict[str, StrategyBase] = {}


def register(strategy: StrategyBase):
    STRATEGY_REGISTRY[strategy.name] = strategy
    return strategy


def scan_all(markets: list[dict]) -> list[StrategySignal]:
    """Run all registered strategies against markets."""
    signals = []
    for strategy in STRATEGY_REGISTRY.values():
        signals.extend(strategy.scan(markets))
    return signals
