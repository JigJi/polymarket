"""Polymarket Paper Trading System — CLI entry point.

Usage:
    python main.py --scan --once     # single scan cycle
    python main.py --scan            # daemon mode (every 15min)
    python main.py --settle          # settle resolved markets only
    python main.py --dashboard       # launch Streamlit dashboard
    python main.py --stats           # print current stats

Pattern: trade_forex/main.py (multi-mode CLI)
"""

import argparse
import asyncio
import subprocess
import sys
from datetime import datetime

from config import TZ_BKK


def _ts():
    return datetime.now(TZ_BKK).strftime("%Y-%m-%d %H:%M:%S")


def cmd_scan_once():
    import scanner
    result = asyncio.run(scanner.run_once(verbose=True))
    print(f"\nSummary: {result['markets']} markets scanned, "
          f"{result['signals']} signals, {result['bets_placed']} bets placed, "
          f"${result['balance']:.2f} balance")


def cmd_scan_daemon():
    import scanner
    asyncio.run(scanner.run_daemon(verbose=True))


def cmd_settle():
    import state_db
    import settler
    state_db.init_db()
    conn = state_db.get_db()
    settled = settler.settle_resolved(conn)
    conn.commit()
    conn.close()
    if settled:
        for s in settled:
            print(f"  {s['status'].upper()}: {s['question'][:60]} "
                  f"${s['pnl']:+.2f} ({s['pnl_pct']:+.1f}%)")
    else:
        print("No trades to settle.")


def cmd_resettle():
    """Refresh open-trade markets against Gamma, then settle resolved ones.

    Use when settler has been silently skipping closed markets because the
    scanner's active=true/closed=false filter never re-fetches them.
    """
    import state_db
    import settler
    from api_client import PolymarketClient

    async def _run():
        state_db.init_db()
        client = PolymarketClient()
        conn = state_db.get_db()
        try:
            r = await settler.refresh_open_trade_markets(client, conn)
            print(f"  Refreshed {r['refreshed']}/{r['checked']} markets "
                  f"(+{r['newly_resolved']} newly resolved, {r['missing']} missing on Gamma)")
            settled = settler.settle_resolved(conn)
            conn.commit()
            if settled:
                for s in settled:
                    print(f"  {s['status'].upper()}: {s['question'][:60]} "
                          f"${s['pnl']:+.2f} ({s['pnl_pct']:+.1f}%)")
            else:
                print("  No trades settled.")
        finally:
            conn.close()
            await client.close()

    asyncio.run(_run())


def cmd_stats():
    import state_db
    state_db.init_db()
    conn = state_db.get_db()

    stats = state_db.get_trade_stats(conn)
    balance = state_db.get_balance(conn)
    open_count = state_db.count_open_trades(conn)
    sig_count = conn.execute("SELECT COUNT(*) FROM signal_log").fetchone()[0]
    market_count = conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
    snap_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    conn.close()

    from config import INITIAL_BANKROLL
    roi = ((balance - INITIAL_BANKROLL) / INITIAL_BANKROLL * 100) if INITIAL_BANKROLL > 0 else 0

    print(f"\n  Polymarket Paper Trading — Stats ({_ts()})")
    print(f"  {'='*50}")
    print(f"  Bankroll:        ${balance:,.2f} (ROI: {roi:+.1f}%)")
    print(f"  Total Trades:    {stats['total']} (W:{stats['wins']} L:{stats['losses']})")
    print(f"  Win Rate:        {stats['win_rate']:.1f}%")
    print(f"  Total P&L:       ${stats['total_pnl']:+,.2f}")
    print(f"  Avg Edge:        {stats['avg_edge']:.1%}")
    print(f"  Open Positions:  {open_count}")
    print(f"  Signals Logged:  {sig_count}")
    print(f"  Markets Cached:  {market_count}")
    print(f"  Snapshots:       {snap_count}")
    print()


def cmd_dashboard():
    print(f"[{_ts()}] Launching dashboard on http://localhost:5760 ...")
    import state_db
    state_db.init_db()
    from dashboard.app import app
    app.run(host="0.0.0.0", port=5760, debug=False)


def main():
    parser = argparse.ArgumentParser(
        description="Polymarket Paper Trading System"
    )
    parser.add_argument("--scan", action="store_true", help="Run market scanner")
    parser.add_argument("--once", action="store_true", help="Single scan (with --scan)")
    parser.add_argument("--settle", action="store_true", help="Settle resolved trades")
    parser.add_argument("--resettle", action="store_true",
                        help="Refresh open-trade markets from Gamma + settle (rescues closed markets)")
    parser.add_argument("--dashboard", action="store_true", help="Launch Flask dashboard")
    parser.add_argument("--stats", action="store_true", help="Print current stats")

    args = parser.parse_args()

    if args.stats:
        cmd_stats()
    elif args.resettle:
        cmd_resettle()
    elif args.settle:
        cmd_settle()
    elif args.dashboard:
        cmd_dashboard()
    elif args.scan:
        if args.once:
            cmd_scan_once()
        else:
            cmd_scan_daemon()
    else:
        parser.print_help()
        print("\nQuick start:")
        print("  python main.py --scan --once   # scan markets once")
        print("  python main.py --dashboard     # open dashboard")


if __name__ == "__main__":
    main()
