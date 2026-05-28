"""Position sizing — fixed fraction with binary outcome math.

Pattern: trade_crypto/paper_trading/sizing.py

Polymarket: binary outcome → max loss = cost of shares.
No SL/TP in traditional sense. Risk = cost.
"""

from config import RISK_PER_TRADE


def size_position(
    balance: float,
    entry_price: float,
    direction: str,
    risk_pct: float = RISK_PER_TRADE,
) -> tuple[float, float]:
    """
    Calculate position size for a binary outcome market.

    Returns (shares, cost).

    For BUY_YES at price p:
      cost = risk_amount
      shares = cost / p
      max_profit = shares × (1.0 - p) = cost × (1-p)/p
      max_loss = cost

    For BUY_NO at price (1-p):
      cost = risk_amount
      shares = cost / (1-p)
      max_profit = shares × p = cost × p/(1-p)
      max_loss = cost
    """
    risk_amount = balance * risk_pct

    if direction == "BUY_YES":
        if entry_price <= 0 or entry_price >= 1:
            return 0, 0
        shares = risk_amount / entry_price
    else:  # BUY_NO
        no_price = 1.0 - entry_price if entry_price < 1 else entry_price
        if no_price <= 0 or no_price >= 1:
            return 0, 0
        shares = risk_amount / no_price

    return shares, risk_amount
