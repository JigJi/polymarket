"""Signal core — single source of truth for edge calculation + filter pipeline.

Pattern: trade_crypto/signal_core.py
"""

import json
from datetime import datetime, timezone
from config import (
    MIN_EDGE, MIN_LIQUIDITY, MIN_VOLUME_24H, MAX_SPREAD, STRATEGY_CAPS,
    MAX_OPEN_POSITIONS, CATEGORY_CONFIGS, TAKER_FEES,
)


# ---------------------------------------------------------------------------
# Edge calculation
# ---------------------------------------------------------------------------

def compute_edge(market_yes_price: float, model_prob: float) -> tuple[str, float]:
    """
    Compare model's estimated probability with market price.
    Returns (direction, edge).

    - If model thinks YES is more likely than market → BUY_YES
    - If model thinks NO is more likely than market → BUY_NO
    """
    if model_prob is None or market_yes_price is None:
        return "NONE", 0.0

    yes_edge = model_prob - market_yes_price
    no_edge = (1 - model_prob) - (1 - market_yes_price)

    if yes_edge > abs(no_edge) and yes_edge > 0:
        return "BUY_YES", yes_edge
    elif no_edge < 0 and abs(no_edge) > yes_edge:
        return "BUY_NO", abs(no_edge)

    if model_prob > market_yes_price:
        return "BUY_YES", model_prob - market_yes_price
    elif model_prob < market_yes_price:
        return "BUY_NO", market_yes_price - model_prob

    return "NONE", 0.0


def get_fee_rate(category: str) -> float:
    return TAKER_FEES.get(category, TAKER_FEES["default"])


def get_category_config(category: str) -> dict:
    base = {
        "min_edge": MIN_EDGE,
        "min_liquidity": MIN_LIQUIDITY,
        "min_volume_24h": MIN_VOLUME_24H,
        "max_spread": MAX_SPREAD,
    }
    override = CATEGORY_CONFIGS.get(category, {})
    base.update(override)
    return base


# ---------------------------------------------------------------------------
# Filter pipeline (pattern: trade_forex strategies.py filter chain)
# ---------------------------------------------------------------------------

def evaluate_signal(
    market: dict,
    strategy_result: dict,
    open_count: int,
    traded_market_ids: set[str],
) -> dict:
    """
    Apply filter pipeline to a raw strategy signal.
    Returns dict with final_signal, reject_reason, action.

    Filter order:
    1. raw_signal check
    2. minimum edge
    3. liquidity
    4. volume
    5. spread
    6. max open positions
    7. no duplicate market
    """
    direction = strategy_result.get("direction", "NONE")
    edge = strategy_result.get("edge", 0)
    model_prob = strategy_result.get("model_prob")
    confidence = strategy_result.get("confidence", 0)
    metadata = strategy_result.get("metadata", {})
    strategy = strategy_result.get("strategy", "")
    caps = STRATEGY_CAPS.get(strategy, {})

    result = {
        "raw_signal": direction,
        "final_signal": "NONE",
        "reject_reason": None,
        "action": "NO_SIGNAL",
        "model_prob": model_prob,
        "edge": edge,
        "confidence": confidence,
        "metadata": json.dumps(metadata) if metadata else None,
    }

    if direction == "NONE":
        return result

    category = market.get("category", "default")
    cfg = get_category_config(category)

    # Filter 1: minimum edge (use <= so boundary values pass)
    if edge < cfg["min_edge"] and not (abs(edge - cfg["min_edge"]) < 0.001):
        result["reject_reason"] = f"EDGE_TOO_LOW ({edge:.3f} < {cfg['min_edge']})"
        result["action"] = "FILTERED"
        return result

    # Filter 2: liquidity — per-strategy floor overrides global min_liquidity
    liq = market.get("liquidity", 0) or 0
    min_liq = caps.get("min_liquidity", cfg["min_liquidity"])
    if liq < min_liq:
        result["reject_reason"] = f"LOW_LIQUIDITY (${liq:,.0f} < ${min_liq:,.0f}) [{strategy}]"
        result["action"] = "FILTERED"
        return result

    # Filter 3: volume
    vol = market.get("volume_24h", 0) or 0
    if vol < cfg.get("min_volume_24h", MIN_VOLUME_24H):
        result["reject_reason"] = f"LOW_VOLUME (${vol:,.0f})"
        result["action"] = "FILTERED"
        return result

    # Filter 4: spread
    spread = market.get("spread")
    max_spread = cfg.get("max_spread", MAX_SPREAD)
    if spread is not None and spread > max_spread:
        result["reject_reason"] = f"WIDE_SPREAD ({spread:.3f} > {max_spread})"
        result["action"] = "FILTERED"
        return result

    # Filter 5: max open positions
    if open_count >= MAX_OPEN_POSITIONS:
        result["reject_reason"] = f"MAX_POSITIONS ({open_count}/{MAX_OPEN_POSITIONS})"
        result["action"] = "FILTERED"
        return result

    # Filter 6: no duplicate market bet
    if market["id"] in traded_market_ids:
        result["reject_reason"] = "DUPLICATE_MARKET"
        result["action"] = "FILTERED"
        return result

    # Filter 7: horizon — each strategy has its own cap based on where its
    # native edge actually lives (calibration_fade: 90d, event_arb: 180d,
    # volume_spike: no cap, etc). max_days=None means horizon-agnostic.
    max_days = caps.get("max_days")
    end_date = market.get("end_date") or ""
    if max_days is not None and end_date:
        try:
            end_dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
            days_left = (end_dt - datetime.now(timezone.utc)).total_seconds() / 86400
            if days_left > max_days:
                result["reject_reason"] = f"TOO_LONG_DATED ({days_left:.0f}d > {max_days}d) [{strategy}]"
                result["action"] = "FILTERED"
                return result
        except (ValueError, TypeError):
            pass

    # All filters passed
    result["final_signal"] = direction
    result["action"] = "BET_PLACED"
    return result
