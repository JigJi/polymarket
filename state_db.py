"""SQLite state database — schema + CRUD helpers.

Pattern: trade_crypto/paper_trading/state_db.py
"""

import json
import sqlite3
from datetime import datetime

from config import DB_PATH, TZ_BKK

SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    slug TEXT,
    category TEXT,
    outcomes TEXT,
    clob_token_ids TEXT,
    end_date TEXT,
    active INTEGER DEFAULT 1,
    volume_total REAL DEFAULT 0,
    volume_24h REAL DEFAULT 0,
    liquidity REAL DEFAULT 0,
    spread REAL,
    last_yes_price REAL,
    last_no_price REAL,
    last_scanned_at TEXT,
    resolved INTEGER DEFAULT 0,
    resolution TEXT,
    resolved_at TEXT,
    raw_json TEXT
);

CREATE TABLE IF NOT EXISTS signal_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    market_id TEXT NOT NULL,
    question TEXT,
    strategy TEXT NOT NULL,
    yes_price REAL,
    no_price REAL,
    spread REAL,
    volume_24h REAL,
    liquidity REAL,
    model_prob REAL,
    edge REAL,
    raw_signal TEXT,
    final_signal TEXT,
    reject_reason TEXT,
    action TEXT,
    confidence REAL,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id INTEGER,
    market_id TEXT NOT NULL,
    question TEXT,
    direction TEXT NOT NULL,
    entry_price REAL NOT NULL,
    shares REAL NOT NULL,
    cost REAL NOT NULL,
    fee REAL DEFAULT 0,
    strategy TEXT NOT NULL,
    confidence REAL,
    edge_at_entry REAL,
    status TEXT DEFAULT 'open',
    exit_price REAL,
    pnl REAL DEFAULT 0,
    pnl_pct REAL DEFAULT 0,
    exit_reason TEXT,
    resolution TEXT,
    entry_ts TEXT NOT NULL,
    exit_ts TEXT,
    FOREIGN KEY (market_id) REFERENCES markets(id)
);

CREATE TABLE IF NOT EXISTS equity_curve (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    balance REAL NOT NULL,
    open_positions INTEGER DEFAULT 0,
    total_trades INTEGER DEFAULT 0,
    win_rate REAL DEFAULT 0,
    total_pnl REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    market_id TEXT NOT NULL,
    yes_price REAL,
    no_price REAL,
    volume_24h REAL,
    liquidity REAL,
    spread REAL
);

-- Kalshi cross-venue data (read-only — we don't trade Kalshi, just use it
-- as informed-money proxy on dual-listed events). Hand-curated pairs in
-- research/market_pairs.json link Polymarket market_id <-> Kalshi ticker.
CREATE TABLE IF NOT EXISTS kalshi_markets (
    ticker TEXT PRIMARY KEY,
    event_ticker TEXT,
    title TEXT,
    yes_sub_title TEXT,
    status TEXT,
    close_time TEXT,
    open_time TEXT,
    expiration_time TEXT,
    strike_type TEXT,
    market_type TEXT,
    rules_primary TEXT,
    rules_secondary TEXT,
    last_scanned_at TEXT,
    raw_json TEXT
);

CREATE TABLE IF NOT EXISTS kalshi_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    yes_bid REAL,
    yes_ask REAL,
    no_bid REAL,
    no_ask REAL,
    yes_bid_size REAL,
    yes_ask_size REAL,
    last_price REAL,
    volume_24h REAL,
    liquidity REAL,
    open_interest REAL,
    -- Orderbook depth from /orderbook endpoint (top-N stack)
    ob_bids_json TEXT,
    ob_asks_json TEXT,
    bid_depth_top5 REAL,
    ask_depth_top5 REAL
);

-- Orderbook microstructure snapshots — features no other open data source
-- preserves for Polymarket. Captured for markets that scanner emits raw
-- signals on, plus all open-trade markets, every scan cycle.
CREATE TABLE IF NOT EXISTS orderbook_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    market_id TEXT NOT NULL,
    token_id TEXT NOT NULL,
    side TEXT NOT NULL,                -- 'yes' or 'no'
    bids_json TEXT,                    -- top-N bids: [{price, size}, ...]
    asks_json TEXT,                    -- top-N asks
    best_bid REAL,
    best_ask REAL,
    mid REAL,
    spread REAL,
    bid_depth_top5 REAL,               -- sum size of top-5 bids
    ask_depth_top5 REAL,
    total_bid_depth REAL,              -- entire bid stack
    total_ask_depth REAL,
    depth_imbalance REAL,              -- (bid_top5 - ask_top5) / (bid_top5 + ask_top5)
    last_trade_price REAL,
    poly_ts INTEGER,                   -- Polymarket's own timestamp (ms)
    book_hash TEXT
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_markets_active ON markets(active, volume_24h DESC);
CREATE INDEX IF NOT EXISTS idx_markets_resolved ON markets(resolved);
CREATE INDEX IF NOT EXISTS idx_sl_ts ON signal_log(ts DESC);
CREATE INDEX IF NOT EXISTS idx_sl_strategy ON signal_log(strategy, ts DESC);
CREATE INDEX IF NOT EXISTS idx_sl_market ON signal_log(market_id);
CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
CREATE INDEX IF NOT EXISTS idx_trades_strategy ON trades(strategy);
CREATE INDEX IF NOT EXISTS idx_snap_market ON snapshots(market_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_obs_market_ts ON orderbook_snapshots(market_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_obs_token_ts ON orderbook_snapshots(token_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_ks_ticker_ts ON kalshi_snapshots(ticker, ts DESC);
"""


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    conn.executescript(INDEXES)
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(TZ_BKK).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Markets
# ---------------------------------------------------------------------------

def upsert_market(conn: sqlite3.Connection, m: dict):
    resolved_flag = int(bool(m.get("resolved")))
    resolved_at = _now() if resolved_flag else None
    conn.execute(
        """INSERT INTO markets (id, question, slug, category, outcomes,
           clob_token_ids, end_date, active, volume_total, volume_24h,
           liquidity, spread, last_yes_price, last_no_price,
           last_scanned_at, raw_json, resolved, resolution, resolved_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             question=excluded.question, category=excluded.category,
             active=excluded.active,
             volume_total=excluded.volume_total, volume_24h=excluded.volume_24h,
             liquidity=excluded.liquidity, spread=excluded.spread,
             last_yes_price=excluded.last_yes_price,
             last_no_price=excluded.last_no_price,
             last_scanned_at=excluded.last_scanned_at,
             raw_json=excluded.raw_json,
             resolved=CASE WHEN excluded.resolved=1 THEN 1 ELSE markets.resolved END,
             resolution=COALESCE(excluded.resolution, markets.resolution),
             resolved_at=CASE
               WHEN excluded.resolved=1 AND markets.resolved=0 THEN excluded.resolved_at
               ELSE markets.resolved_at END""",
        (
            m["id"], m["question"], m.get("slug"), m.get("category"),
            m.get("outcomes"), m.get("clob_token_ids"),
            m.get("end_date"), int(m.get("active", True)),
            m.get("volume_total", 0), m.get("volume_24h", 0),
            m.get("liquidity", 0), m.get("spread"),
            m.get("yes_price"), m.get("no_price"),
            _now(), json.dumps(m.get("raw", {})),
            resolved_flag, m.get("resolution"), resolved_at,
        ),
    )


def mark_resolved(conn: sqlite3.Connection, market_id: str, resolution: str):
    conn.execute(
        "UPDATE markets SET resolved=1, resolution=?, resolved_at=? WHERE id=?",
        (resolution, _now(), market_id),
    )


def get_market(conn: sqlite3.Connection, market_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM markets WHERE id=?", (market_id,)).fetchone()
    return dict(row) if row else None


def get_resolved_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT id FROM markets WHERE resolved=1").fetchall()
    return {r["id"] for r in rows}


# ---------------------------------------------------------------------------
# Signal log
# ---------------------------------------------------------------------------

def insert_signal_log(conn: sqlite3.Connection, **kw) -> int:
    kw.setdefault("ts", _now())
    cols = ", ".join(kw.keys())
    placeholders = ", ".join(["?"] * len(kw))
    cur = conn.execute(
        f"INSERT INTO signal_log ({cols}) VALUES ({placeholders})",
        list(kw.values()),
    )
    return cur.lastrowid


# ---------------------------------------------------------------------------
# Trades
# ---------------------------------------------------------------------------

def insert_trade(conn: sqlite3.Connection, **kw) -> int:
    kw.setdefault("entry_ts", _now())
    cols = ", ".join(kw.keys())
    placeholders = ", ".join(["?"] * len(kw))
    cur = conn.execute(
        f"INSERT INTO trades ({cols}) VALUES ({placeholders})",
        list(kw.values()),
    )
    return cur.lastrowid


def get_open_trades(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM trades WHERE status='open'").fetchall()
    return [dict(r) for r in rows]


def count_open_trades(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM trades WHERE status='open'").fetchone()[0]


def get_traded_market_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT market_id FROM trades WHERE status='open'"
    ).fetchall()
    return {r["market_id"] for r in rows}


def settle_trade(conn: sqlite3.Connection, trade_id: int, exit_price: float,
                 pnl: float, pnl_pct: float, status: str, exit_reason: str,
                 resolution: str | None = None):
    conn.execute(
        """UPDATE trades SET status=?, exit_price=?, pnl=?, pnl_pct=?,
           exit_reason=?, resolution=?, exit_ts=? WHERE id=?""",
        (status, exit_price, pnl, pnl_pct, exit_reason, resolution, _now(), trade_id),
    )


def get_all_trades(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM trades ORDER BY entry_ts DESC").fetchall()
    return [dict(r) for r in rows]


def get_trade_stats(conn: sqlite3.Connection) -> dict:
    # 'pruned' (horizon-cap retroactive close) is excluded — it's an admin
    # action, not a trading outcome, and shouldn't pollute WR/PnL/edge stats.
    all_t = conn.execute(
        "SELECT * FROM trades WHERE status IN ('won','lost')"
    ).fetchall()
    if not all_t:
        return {"total": 0, "wins": 0, "losses": 0, "win_rate": 0,
                "total_pnl": 0, "avg_edge": 0}
    wins = sum(1 for t in all_t if t["status"] == "won")
    losses = sum(1 for t in all_t if t["status"] == "lost")
    total = wins + losses
    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "win_rate": (wins / total * 100) if total else 0,
        "total_pnl": sum(t["pnl"] for t in all_t),
        "avg_edge": sum(t["edge_at_entry"] or 0 for t in all_t) / len(all_t) if all_t else 0,
    }


# ---------------------------------------------------------------------------
# Equity curve
# ---------------------------------------------------------------------------

def insert_equity(conn: sqlite3.Connection, balance: float,
                  open_positions: int, total_trades: int,
                  win_rate: float, total_pnl: float):
    conn.execute(
        """INSERT INTO equity_curve (ts, balance, open_positions,
           total_trades, win_rate, total_pnl)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (_now(), balance, open_positions, total_trades, win_rate, total_pnl),
    )


def get_equity_curve(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM equity_curve ORDER BY ts").fetchall()
    return [dict(r) for r in rows]


def get_balance(conn: sqlite3.Connection) -> float:
    row = conn.execute(
        "SELECT balance FROM equity_curve ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    if row:
        return row["balance"]
    from config import INITIAL_BANKROLL
    return INITIAL_BANKROLL


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def insert_snapshot(conn: sqlite3.Connection, market_id: str,
                    yes_price: float, no_price: float,
                    volume_24h: float, liquidity: float, spread: float | None):
    conn.execute(
        """INSERT INTO snapshots (ts, market_id, yes_price, no_price,
           volume_24h, liquidity, spread)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (_now(), market_id, yes_price, no_price, volume_24h, liquidity, spread),
    )


def upsert_kalshi_market(conn: sqlite3.Connection, m: dict, raw_json: str = ""):
    """m is the normalized dict from KalshiClient.normalize_market."""
    conn.execute(
        """INSERT INTO kalshi_markets (ticker, event_ticker, title, yes_sub_title,
            status, close_time, open_time, expiration_time, strike_type, market_type,
            rules_primary, rules_secondary, last_scanned_at, raw_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(ticker) DO UPDATE SET
             title=excluded.title, yes_sub_title=excluded.yes_sub_title,
             status=excluded.status, close_time=excluded.close_time,
             expiration_time=excluded.expiration_time,
             rules_primary=excluded.rules_primary,
             rules_secondary=excluded.rules_secondary,
             last_scanned_at=excluded.last_scanned_at,
             raw_json=excluded.raw_json""",
        (m["ticker"], m["event_ticker"], m["title"], m.get("yes_sub_title"),
         m["status"], m["close_time"], m["open_time"], m["expiration_time"],
         m.get("strike_type"), m.get("market_type"),
         m.get("rules_primary"), m.get("rules_secondary"),
         _now(), raw_json),
    )


def insert_kalshi_snapshot(conn: sqlite3.Connection, ticker: str, m: dict,
                           ob_bids: list | None = None, ob_asks: list | None = None,
                           bid_depth_top5: float | None = None,
                           ask_depth_top5: float | None = None):
    conn.execute(
        """INSERT INTO kalshi_snapshots (ts, ticker, yes_bid, yes_ask, no_bid, no_ask,
            yes_bid_size, yes_ask_size, last_price, volume_24h, liquidity,
            open_interest, ob_bids_json, ob_asks_json, bid_depth_top5, ask_depth_top5)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (_now(), ticker, m.get("yes_bid"), m.get("yes_ask"),
         m.get("no_bid"), m.get("no_ask"),
         m.get("yes_bid_size"), m.get("yes_ask_size"),
         m.get("last_price"), m.get("volume_24h"), m.get("liquidity"),
         m.get("open_interest"),
         json.dumps(ob_bids[:10]) if ob_bids else None,
         json.dumps(ob_asks[:10]) if ob_asks else None,
         bid_depth_top5, ask_depth_top5),
    )


def insert_orderbook_snapshot(conn: sqlite3.Connection, ob: dict):
    """ob is the normalized orderbook dict from api_client.normalize_orderbook."""
    conn.execute(
        """INSERT INTO orderbook_snapshots (
            ts, market_id, token_id, side, bids_json, asks_json,
            best_bid, best_ask, mid, spread,
            bid_depth_top5, ask_depth_top5,
            total_bid_depth, total_ask_depth, depth_imbalance,
            last_trade_price, poly_ts, book_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (_now(), ob["market_id"], ob["token_id"], ob["side"],
         ob["bids_json"], ob["asks_json"],
         ob["best_bid"], ob["best_ask"], ob["mid"], ob["spread"],
         ob["bid_depth_top5"], ob["ask_depth_top5"],
         ob["total_bid_depth"], ob["total_ask_depth"], ob["depth_imbalance"],
         ob["last_trade_price"], ob["poly_ts"], ob["book_hash"]),
    )


def get_price_stats_per_market(conn: sqlite3.Connection,
                               hours: int = 24) -> dict[str, dict]:
    """Aggregate snapshot price stats per market over last `hours`.

    Returns: {market_id: {"min": .., "max": .., "first": .., "last": .., "n": ..}}
    Used by mean_reversion strategy to detect markets that swung sharply.

    Computes cutoff in Python (Bangkok TZ, matching the ts column format)
    so the comparison stays lexically valid against ISO timestamps with offset.
    """
    from datetime import timedelta
    cutoff = (datetime.now(TZ_BKK) - timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = conn.execute(
        """SELECT market_id,
                  MIN(yes_price) AS min_p,
                  MAX(yes_price) AS max_p,
                  COUNT(*) AS n,
                  (SELECT yes_price FROM snapshots s2
                   WHERE s2.market_id=s.market_id
                     AND s2.ts >= ?
                     AND s2.yes_price IS NOT NULL
                   ORDER BY s2.ts ASC LIMIT 1) AS first_p,
                  (SELECT yes_price FROM snapshots s3
                   WHERE s3.market_id=s.market_id
                     AND s3.yes_price IS NOT NULL
                   ORDER BY s3.ts DESC LIMIT 1) AS last_p
           FROM snapshots s
           WHERE ts >= ?
             AND yes_price IS NOT NULL
           GROUP BY market_id""",
        (cutoff, cutoff),
    ).fetchall()
    return {
        r["market_id"]: {
            "min": r["min_p"],
            "max": r["max_p"],
            "first": r["first_p"],
            "last": r["last_p"],
            "n": r["n"],
        }
        for r in rows
    }
