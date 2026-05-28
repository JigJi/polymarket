"""Auto-settlement — resolve open trades against market outcomes.

Pattern: trade_crypto/paper_trading/position_manager.py (exit logic)
"""

import state_db


async def refresh_open_trade_markets(client, conn) -> dict:
    """Re-fetch every market that backs an open trade and upsert it.

    Necessary because `scanner.fetch_active_markets()` filters `closed=false`,
    so once Polymarket closes a market the row in our DB never gets a
    `resolved=1` flip — and the settler then skips it forever.
    """
    rows = conn.execute(
        "SELECT DISTINCT market_id FROM trades WHERE status='open'"
    ).fetchall()
    checked = 0
    refreshed = 0
    newly_resolved = 0
    missing = 0
    for r in rows:
        mid = r["market_id"]
        checked += 1
        try:
            m = await client.fetch_market_by_id(mid)
        except Exception:
            continue
        if m is None:
            missing += 1
            continue
        was_resolved = conn.execute(
            "SELECT resolved FROM markets WHERE id=?", (mid,)
        ).fetchone()
        was_resolved = was_resolved[0] if was_resolved else 0
        state_db.upsert_market(conn, m)
        refreshed += 1
        if m.get("resolved") and not was_resolved:
            newly_resolved += 1
    conn.commit()
    return {
        "checked": checked,
        "refreshed": refreshed,
        "newly_resolved": newly_resolved,
        "missing": missing,
    }


def settle_resolved(conn) -> list[dict]:
    """Check all open trades, settle those whose market has resolved."""
    open_trades = state_db.get_open_trades(conn)
    settled = []

    for trade in open_trades:
        market = state_db.get_market(conn, trade["market_id"])
        if not market or not market["resolved"]:
            continue

        resolution = market["resolution"]
        direction = trade["direction"]
        cost = trade["cost"]
        fee = trade["fee"]
        shares = trade["shares"]

        # Calculate P&L
        if direction == "BUY_YES":
            if resolution == "Yes":
                exit_price = 1.0
                payout = shares * 1.0
                pnl = payout - cost - fee
                status = "won"
            else:
                exit_price = 0.0
                pnl = -cost - fee
                status = "lost"
        else:  # BUY_NO
            if resolution == "No":
                exit_price = 1.0
                payout = shares * 1.0
                pnl = payout - cost - fee
                status = "won"
            else:
                exit_price = 0.0
                pnl = -cost - fee
                status = "lost"

        pnl_pct = (pnl / cost * 100) if cost > 0 else 0

        state_db.settle_trade(
            conn,
            trade_id=trade["id"],
            exit_price=exit_price,
            pnl=pnl,
            pnl_pct=pnl_pct,
            status=status,
            exit_reason="RESOLVED",
            resolution=resolution,
        )

        settled.append({
            "trade_id": trade["id"],
            "question": trade["question"],
            "direction": direction,
            "resolution": resolution,
            "status": status,
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 1),
        })

    return settled
