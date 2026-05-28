"""Scanner daemon — fetch → evaluate → paper trade → settle.

Pattern: trade_crypto/paper_trading/paper_trader.py (APScheduler)
"""

import asyncio
import json
import os
from datetime import datetime

from api_client import PolymarketClient
from config import (
    TZ_BKK, SCAN_MARKET_LIMIT, SCAN_INTERVAL_MIN, SETTLE_INTERVAL_MIN,
)
import state_db
import signal_core
import settler
from sizing import size_position
from research.kalshi_client import KalshiClient

# Cap orderbook fetches per scan cycle to keep within CLOB rate limits and
# bound scan-cycle duration. 50 markets × 2 sides × 0.1s throttle ≈ 10 sec.
MAX_ORDERBOOK_FETCHES_PER_CYCLE = 50

MARKET_PAIRS_PATH = os.path.join(os.path.dirname(__file__), "research", "market_pairs.json")

# Import strategies to trigger register()
import strategies.arb_scanner       # noqa: F401
import strategies.calibration_fade  # noqa: F401
import strategies.volume_spike      # noqa: F401
import strategies.near_expiry       # noqa: F401
import strategies.event_arb         # noqa: F401
import strategies.mean_reversion    # noqa: F401
from strategies import scan_all


def _ts() -> str:
    return datetime.now(TZ_BKK).strftime("%Y-%m-%d %H:%M:%S")


def _load_market_pairs() -> list[dict]:
    try:
        with open(MARKET_PAIRS_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("pairs", [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []


async def _poll_kalshi_pairs(conn) -> dict:
    """For each curated Polymarket↔Kalshi pair, fetch Kalshi market state
    + orderbook depth and persist a snapshot. Read-only: no signal yet."""
    pairs = _load_market_pairs()
    if not pairs:
        return {"polled": 0, "failed": 0, "pairs": 0}

    kclient = KalshiClient()
    polled, failed = 0, 0
    try:
        for pair in pairs:
            ticker = pair.get("kalshi_ticker")
            if not ticker:
                continue
            try:
                m = await kclient.fetch_market(ticker)
                if not m:
                    failed += 1
                    continue
                norm = KalshiClient.normalize_market(m)
                state_db.upsert_kalshi_market(conn, norm, raw_json=json.dumps(m)[:5000])

                # Orderbook for depth
                ob = await kclient.fetch_orderbook(ticker, depth=10)
                ob_bids, ob_asks = None, None
                bid_top5, ask_top5 = None, None
                if ob:
                    # Kalshi orderbook format: {"yes": [[price, size], ...], "no": [...]}
                    yes_book = ob.get("yes") or []
                    no_book = ob.get("no") or []
                    # On the YES book: highest price = best bid for YES
                    # On the NO book: same logic for NO
                    ob_bids = yes_book[:10] if yes_book else None
                    ob_asks = no_book[:10] if no_book else None
                    def _sum_size(levels, n=5):
                        try:
                            return sum(float(l[1]) for l in (levels or [])[:n])
                        except (IndexError, TypeError, ValueError):
                            return None
                    bid_top5 = _sum_size(yes_book)
                    ask_top5 = _sum_size(no_book)

                state_db.insert_kalshi_snapshot(
                    conn, ticker, norm,
                    ob_bids=ob_bids, ob_asks=ob_asks,
                    bid_depth_top5=bid_top5, ask_depth_top5=ask_top5,
                )
                polled += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.1)   # ~10 req/sec (we hit /market + /orderbook = 2 req per pair)
        conn.commit()
    finally:
        await kclient.close()
    return {"polled": polled, "failed": failed, "pairs": len(pairs)}


async def _capture_orderbooks(client: PolymarketClient, conn,
                              markets: list[dict],
                              market_ids: set[str]) -> dict:
    """Fetch + persist orderbook snapshots for the given market_ids.

    Captures both YES and NO tokens for each market. Throttled at 10 req/sec.
    Caps total fetches per cycle so a long signal list doesn't blow scan time."""
    captured, failed, skipped = 0, 0, 0
    fetches = 0
    for m in markets:
        if m["id"] not in market_ids:
            continue
        if fetches >= MAX_ORDERBOOK_FETCHES_PER_CYCLE:
            skipped += 1
            continue
        tokens_str = m.get("clob_token_ids", "[]")
        try:
            tokens = json.loads(tokens_str) if isinstance(tokens_str, str) else tokens_str
        except (json.JSONDecodeError, TypeError):
            continue
        if not tokens or len(tokens) < 2:
            continue
        for token, side in [(tokens[0], "yes"), (tokens[1], "no")]:
            try:
                book = await client.fetch_orderbook(token)
                ob = PolymarketClient.normalize_orderbook(book, m["id"], side)
                if ob:
                    state_db.insert_orderbook_snapshot(conn, ob)
                    captured += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            fetches += 1
            await asyncio.sleep(0.1)   # ~10 req/sec
    conn.commit()
    return {"captured": captured, "failed": failed, "skipped_markets": skipped}


async def scan_cycle(client: PolymarketClient, conn, verbose: bool = True):
    """One full scan cycle."""
    if verbose:
        print(f"\n[{_ts()}] === Scan cycle start ===")

    # 1. Fetch active markets
    markets = await client.fetch_active_markets(limit=SCAN_MARKET_LIMIT)
    if verbose:
        print(f"  Fetched {len(markets)} markets")

    # 2. Upsert markets + snapshots
    for m in markets:
        state_db.upsert_market(conn, m)
        if m.get("yes_price") is not None:
            state_db.insert_snapshot(
                conn, m["id"],
                m["yes_price"], m.get("no_price"),
                m.get("volume_24h", 0), m.get("liquidity", 0),
                m.get("spread"),
            )
    conn.commit()

    # 3a. Refresh markets that back open trades (top-500 scan above misses
    #     anything Polymarket has already closed, so resolved=1 never lands).
    refresh = await settler.refresh_open_trade_markets(client, conn)
    if verbose and refresh["checked"]:
        print(f"  Refreshed {refresh['refreshed']}/{refresh['checked']} open-trade markets "
              f"(+{refresh['newly_resolved']} newly resolved, {refresh['missing']} missing)")

    # 3b. Settle resolved markets
    resolved = settler.settle_resolved(conn)
    if resolved and verbose:
        for r in resolved:
            print(f"  SETTLED: {r['question'][:60]} → {r['status'].upper()} "
                  f"(${r['pnl']:+.2f}, {r['pnl_pct']:+.1f}%)")

    # 4. Enrich markets with 24h price stats from snapshots (for mean_reversion)
    price_stats = state_db.get_price_stats_per_market(conn, hours=24)
    for m in markets:
        m["price_stats_24h"] = price_stats.get(m["id"])

    # 5. Run strategies on all markets
    raw_signals = scan_all(markets)
    if verbose:
        print(f"  Strategies found {len(raw_signals)} raw signals")

    # 5b. Capture orderbook snapshots for markets of interest — Level 2 data.
    # Set = unique markets where a strategy emitted a raw signal + markets
    # currently backing an open trade. Read-only dataset; no strategy uses it
    # yet (it's training fuel for future microstructure strategies).
    interest_ids = {sig.market_id for sig in raw_signals}
    interest_ids |= state_db.get_traded_market_ids(conn)
    if interest_ids:
        ob_stats = await _capture_orderbooks(client, conn, markets, interest_ids)
        if verbose:
            print(f"  Orderbook snapshots: captured={ob_stats['captured']}  "
                  f"failed={ob_stats['failed']}  skipped_markets={ob_stats['skipped_markets']}")

    # 5c. Poll Kalshi twins (cross-venue signal data — read-only).
    k_stats = await _poll_kalshi_pairs(conn)
    if verbose and k_stats["pairs"]:
        print(f"  Kalshi pairs: polled={k_stats['polled']}/{k_stats['pairs']}  "
              f"failed={k_stats['failed']}")

    # 5. Evaluate through filter pipeline + place paper bets
    open_count = state_db.count_open_trades(conn)
    traded_ids = state_db.get_traded_market_ids(conn)
    balance = state_db.get_balance(conn)
    bets_placed = 0
    filtered = 0

    for sig in raw_signals:
        market = {
            "id": sig.market_id,
            "category": sig.category,
            "liquidity": _find_market_field(markets, sig.market_id, "liquidity"),
            "volume_24h": _find_market_field(markets, sig.market_id, "volume_24h"),
            "spread": _find_market_field(markets, sig.market_id, "spread"),
            "end_date": _find_market_field(markets, sig.market_id, "end_date"),
        }

        eval_result = signal_core.evaluate_signal(
            market=market,
            strategy_result={
                "direction": sig.direction,
                "edge": sig.edge,
                "model_prob": sig.model_prob,
                "confidence": sig.confidence,
                "metadata": sig.metadata,
                "strategy": sig.strategy,
            },
            open_count=open_count,
            traded_market_ids=traded_ids,
        )

        # Find market snapshot for signal log
        m_data = _find_market(markets, sig.market_id)

        # Log EVERY evaluation (pattern: trade_forex signal_logs)
        signal_id = state_db.insert_signal_log(
            conn,
            market_id=sig.market_id,
            question=sig.question[:200],
            strategy=sig.strategy,
            yes_price=m_data.get("yes_price") if m_data else None,
            no_price=m_data.get("no_price") if m_data else None,
            spread=m_data.get("spread") if m_data else None,
            volume_24h=m_data.get("volume_24h") if m_data else None,
            liquidity=m_data.get("liquidity") if m_data else None,
            model_prob=eval_result["model_prob"],
            edge=eval_result["edge"],
            raw_signal=eval_result["raw_signal"],
            final_signal=eval_result["final_signal"],
            reject_reason=eval_result["reject_reason"],
            action=eval_result["action"],
            confidence=eval_result["confidence"],
            metadata=eval_result["metadata"],
        )

        if eval_result["action"] == "BET_PLACED":
            # Place paper bet
            shares, cost = size_position(balance, sig.entry_price, sig.direction)
            if shares <= 0:
                continue

            fee_rate = signal_core.get_fee_rate(sig.category)
            fee = cost * fee_rate

            trade_id = state_db.insert_trade(
                conn,
                signal_id=signal_id,
                market_id=sig.market_id,
                question=sig.question[:200],
                direction=sig.direction,
                entry_price=sig.entry_price,
                shares=round(shares, 4),
                cost=round(cost, 4),
                fee=round(fee, 4),
                strategy=sig.strategy,
                confidence=sig.confidence,
                edge_at_entry=sig.edge,
            )

            balance -= (cost + fee)
            open_count += 1
            traded_ids.add(sig.market_id)
            bets_placed += 1

            if verbose:
                print(f"  BET #{trade_id}: {sig.direction} {sig.question[:50]}... "
                      f"@ {sig.entry_price:.1%} edge={sig.edge:.1%} "
                      f"[{sig.strategy}] cost=${cost:.2f}")
        else:
            filtered += 1

    conn.commit()

    # 6. Insert equity snapshot (store CASH balance — API computes equity)
    stats = state_db.get_trade_stats(conn)
    state_db.insert_equity(
        conn,
        balance=balance,
        open_positions=open_count,
        total_trades=stats["total"],
        win_rate=stats["win_rate"],
        total_pnl=stats["total_pnl"],
    )
    conn.commit()

    if verbose:
        print(f"  Bets placed: {bets_placed} | Filtered: {filtered} | "
              f"Balance: ${balance:.2f} | Open: {open_count}")
        print(f"[{_ts()}] === Scan cycle end ===\n")

    return {
        "markets": len(markets),
        "signals": len(raw_signals),
        "bets_placed": bets_placed,
        "filtered": filtered,
        "settled": len(resolved),
        "balance": balance,
    }


async def run_once(verbose: bool = True):
    """Run a single scan cycle."""
    state_db.init_db()
    client = PolymarketClient()
    conn = state_db.get_db()
    try:
        return await scan_cycle(client, conn, verbose=verbose)
    finally:
        conn.close()
        await client.close()


async def run_daemon(verbose: bool = True):
    """Run scanner as a daemon with APScheduler."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    state_db.init_db()
    client = PolymarketClient()

    scheduler = AsyncIOScheduler(timezone="Asia/Bangkok")

    async def _scan_job():
        conn = state_db.get_db()
        try:
            await scan_cycle(client, conn, verbose=verbose)
        finally:
            conn.close()

    scheduler.add_job(_scan_job, "interval", minutes=SCAN_INTERVAL_MIN,
                      id="scan", max_instances=1)
    scheduler.start()

    print(f"[{_ts()}] Scanner daemon started (every {SCAN_INTERVAL_MIN}min)")
    print(f"  Press Ctrl+C to stop\n")

    # Run first cycle immediately
    conn = state_db.get_db()
    try:
        await scan_cycle(client, conn, verbose=verbose)
    finally:
        conn.close()

    # Keep running
    try:
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        await client.close()
        print(f"\n[{_ts()}] Scanner stopped.")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_market(markets: list[dict], market_id: str) -> dict | None:
    for m in markets:
        if m["id"] == market_id:
            return m
    return None


def _find_market_field(markets: list[dict], market_id: str, field: str):
    m = _find_market(markets, market_id)
    return m.get(field) if m else None
