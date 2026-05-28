"""Central configuration — thresholds, fees, category configs."""

import os
from datetime import timezone, timedelta

TZ_BKK = timezone(timedelta(hours=7))

# ---------------------------------------------------------------------------
# API endpoints (free, no auth)
# ---------------------------------------------------------------------------
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"

# ---------------------------------------------------------------------------
# Fee schedule — Polymarket taker fees by category (May 2026)
# Maker fee is always $0 + 20-25% rebate
# ---------------------------------------------------------------------------
TAKER_FEES = {
    "geopolitical": 0.0,
    "politics": 0.0,
    "world-events": 0.0,
    "tech": 0.01,
    "finance": 0.01,
    "crypto": 0.018,
    "sports": 0.0125,
    "culture": 0.0125,
    "weather": 0.0125,
    "entertainment": 0.005,
    "default": 0.01,
}

# ---------------------------------------------------------------------------
# Paper trading — explore mode (no real money = full throttle)
# ---------------------------------------------------------------------------
INITIAL_BANKROLL = 1000.0
RISK_PER_TRADE = 0.002         # 0.2% per trade ($2) — small size, many bets, max coverage
MAX_OPEN_POSITIONS = 500       # was 50 — paper has no real risk, let everything in

# ---------------------------------------------------------------------------
# Signal filters — paper mode: relaxed wide-open
# Goal: capture every edge regardless of size/liquidity, then learn from results.
# Real-money gate uses stricter thresholds (mission rules: edge ≥ 5%).
# ---------------------------------------------------------------------------
MIN_EDGE = 0.001               # 0.1% — capture tiny edges (data > selectivity in paper)
MIN_LIQUIDITY = 100            # $100 — thin markets often have biggest edges
MIN_VOLUME_24H = 50            # $50 — quiet ≠ wrong
MAX_SPREAD = 0.30              # 30¢ — wide spread = maker rebate sweet spot

# Per-strategy horizon + liquidity caps. Grounded in Le 2026 (292M trades:
# calibration slope peaks at 1mo+, sharp-money median 9-36d) and Galanopoulos
# 2025 ($40M event-arb profit concentrated in long-dated multi-candidate
# politics brackets). A blanket 30d cap excludes the regime where the bias
# is largest — instead gate each strategy by its native edge window AND
# require orderbook depth to filter long-tail noise.
STRATEGY_CAPS = {
    "calibration_fade": {"max_days": 90,   "min_liquidity": 5_000},
    "event_arb":        {"max_days": 180,  "min_liquidity": 50_000},  # tight floor to kill long-tail noise
    "volume_spike":     {"max_days": None, "min_liquidity": 5_000},   # event-driven, horizon-agnostic
    "near_expiry":      {"max_days": 7,    "min_liquidity": 1_000},
    "mean_reversion":   {"max_days": 60,   "min_liquidity": 5_000},
}

# ---------------------------------------------------------------------------
# Per-category overrides (pattern: trade_crypto COIN_CONFIGS)
# ---------------------------------------------------------------------------
# Paper trading: aggressive thresholds per category (explore everything)
CATEGORY_CONFIGS = {}

# ---------------------------------------------------------------------------
# Scanner schedule
# ---------------------------------------------------------------------------
SCAN_INTERVAL_MIN = 15
SETTLE_INTERVAL_MIN = 60
SCAN_MARKET_LIMIT = 2000       # was 500 — Polymarket has ~1500-2000 active markets

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DB_PATH = os.environ.get(
    "POLYMARKET_DB",
    os.path.join(os.path.dirname(__file__), "data", "polymarket.db"),
)
