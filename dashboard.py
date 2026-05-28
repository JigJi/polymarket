"""Streamlit dashboard — 5 views for Polymarket paper trading.

Pattern: iwanna/dashboard.py (multi-view, sidebar, cached queries)
Run: streamlit run dashboard.py --server.port 5760
"""

import json
import pandas as pd
import streamlit as st

import state_db

st.set_page_config(
    page_title="Polymarket Paper Trading",
    page_icon="P",
    layout="wide",
)

state_db.init_db()


# ---------------------------------------------------------------------------
# Cached queries
# ---------------------------------------------------------------------------

@st.cache_data(ttl=20)
def load_trades():
    conn = state_db.get_db()
    rows = state_db.get_all_trades(conn)
    conn.close()
    return rows


@st.cache_data(ttl=20)
def load_equity():
    conn = state_db.get_db()
    rows = state_db.get_equity_curve(conn)
    conn.close()
    return rows


@st.cache_data(ttl=20)
def load_signal_log():
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT * FROM signal_log ORDER BY ts DESC LIMIT 500"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@st.cache_data(ttl=20)
def load_open_trades():
    conn = state_db.get_db()
    rows = state_db.get_open_trades(conn)
    conn.close()
    return rows


@st.cache_data(ttl=20)
def load_stats():
    conn = state_db.get_db()
    stats = state_db.get_trade_stats(conn)
    balance = state_db.get_balance(conn)
    open_count = state_db.count_open_trades(conn)
    conn.close()
    return {**stats, "balance": balance, "open_positions": open_count}


@st.cache_data(ttl=20)
def load_markets():
    conn = state_db.get_db()
    rows = conn.execute(
        "SELECT * FROM markets WHERE active=1 ORDER BY volume_24h DESC LIMIT 200"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

st.sidebar.title("Polymarket")
st.sidebar.caption("Paper Trading Dashboard")

view = st.sidebar.radio(
    "View",
    ["Overview", "Signal Log", "Open Positions", "Market Scanner", "Strategy Deep Dive"],
)

if st.sidebar.button("Refresh data"):
    st.cache_data.clear()


# ---------------------------------------------------------------------------
# View 1: Overview
# ---------------------------------------------------------------------------

if view == "Overview":
    st.title("Overview")

    stats = load_stats()
    from config import INITIAL_BANKROLL
    roi = ((stats["balance"] - INITIAL_BANKROLL) / INITIAL_BANKROLL * 100) if INITIAL_BANKROLL > 0 else 0

    # KPI cards
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Bankroll", f"${stats['balance']:,.2f}",
              delta=f"${stats['total_pnl']:+,.2f}")
    c2.metric("Total Trades", stats["total"])
    c3.metric("Win Rate", f"{stats['win_rate']:.1f}%")
    c4.metric("ROI", f"{roi:+.1f}%")
    c5.metric("Open Positions", stats["open_positions"])
    c6.metric("Avg Edge", f"{stats['avg_edge']:.1%}")

    # Equity curve
    equity = load_equity()
    if equity:
        df_eq = pd.DataFrame(equity)
        df_eq["ts"] = pd.to_datetime(df_eq["ts"])
        st.subheader("Equity Curve")
        st.line_chart(df_eq.set_index("ts")["balance"])

    # Strategy breakdown
    trades = load_trades()
    if trades:
        df_t = pd.DataFrame(trades)
        settled = df_t[df_t["status"].isin(["won", "lost"])]
        if not settled.empty:
            st.subheader("Strategy Performance")
            grouped = settled.groupby("strategy").agg(
                trades=("id", "count"),
                wins=("status", lambda x: (x == "won").sum()),
                total_pnl=("pnl", "sum"),
                avg_edge=("edge_at_entry", "mean"),
            ).reset_index()
            grouped["win_rate"] = (grouped["wins"] / grouped["trades"] * 100).round(1)
            grouped["roi"] = (grouped["total_pnl"] / grouped["trades"]).round(2)
            st.dataframe(grouped[["strategy", "trades", "wins", "win_rate", "total_pnl", "avg_edge", "roi"]],
                         use_container_width=True, hide_index=True)

        # Recent trades
        st.subheader("Recent Trades")
        recent = df_t.head(20)[["entry_ts", "question", "direction", "strategy",
                                "entry_price", "edge_at_entry", "cost", "status",
                                "pnl", "pnl_pct"]].copy()
        recent["entry_price"] = recent["entry_price"].apply(lambda x: f"{x:.1%}" if x else "")
        recent["edge_at_entry"] = recent["edge_at_entry"].apply(lambda x: f"{x:.1%}" if x else "")
        st.dataframe(recent, use_container_width=True, hide_index=True)
    else:
        st.info("No trades yet. Run the scanner to start paper trading.")


# ---------------------------------------------------------------------------
# View 2: Signal Log
# ---------------------------------------------------------------------------

elif view == "Signal Log":
    st.title("Signal Log")
    st.caption("Every strategy evaluation is logged — including filtered signals (irreplaceable data)")

    signals = load_signal_log()
    if not signals:
        st.info("No signals logged yet. Run the scanner first.")
    else:
        df_sig = pd.DataFrame(signals)

        # Filters
        col1, col2, col3 = st.columns(3)
        strategies = ["All"] + sorted(df_sig["strategy"].unique().tolist())
        sel_strat = col1.selectbox("Strategy", strategies)
        actions = ["All"] + sorted(df_sig["action"].dropna().unique().tolist())
        sel_action = col2.selectbox("Action", actions)
        sel_signal = col3.selectbox("Signal", ["All", "BUY_YES", "BUY_NO", "NONE"])

        if sel_strat != "All":
            df_sig = df_sig[df_sig["strategy"] == sel_strat]
        if sel_action != "All":
            df_sig = df_sig[df_sig["action"] == sel_action]
        if sel_signal != "All":
            df_sig = df_sig[df_sig["raw_signal"] == sel_signal]

        # Rejection breakdown
        st.subheader("Filter Pipeline Breakdown")
        action_counts = df_sig["action"].value_counts()
        st.bar_chart(action_counts)

        reject_reasons = df_sig[df_sig["reject_reason"].notna()]["reject_reason"]
        if not reject_reasons.empty:
            # Extract reason prefix (before parenthesis)
            reason_names = reject_reasons.apply(lambda x: x.split(" (")[0] if x else "")
            st.bar_chart(reason_names.value_counts())

        # Signal table
        st.subheader(f"Signals ({len(df_sig)} records)")
        display_cols = ["ts", "question", "strategy", "raw_signal", "final_signal",
                        "edge", "reject_reason", "action", "yes_price", "volume_24h"]
        available = [c for c in display_cols if c in df_sig.columns]
        st.dataframe(df_sig[available].head(100), use_container_width=True, hide_index=True)


# ---------------------------------------------------------------------------
# View 3: Open Positions
# ---------------------------------------------------------------------------

elif view == "Open Positions":
    st.title("Open Positions")

    open_trades = load_open_trades()
    if not open_trades:
        st.info("No open positions.")
    else:
        for t in open_trades:
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([3, 1, 1, 1])
                c1.markdown(f"**{t['question'][:80]}**")
                c2.metric("Direction", t["direction"])
                c3.metric("Entry", f"{t['entry_price']:.1%}")
                c4.metric("Cost", f"${t['cost']:.2f}")

                c5, c6, c7, c8 = st.columns(4)
                c5.caption(f"Strategy: {t['strategy']}")
                c6.caption(f"Edge: {t['edge_at_entry']:.1%}" if t['edge_at_entry'] else "")
                c7.caption(f"Shares: {t['shares']:.2f}")
                c8.caption(f"Since: {t['entry_ts'][:16]}")

        st.metric("Total Open Cost", f"${sum(t['cost'] for t in open_trades):,.2f}")


# ---------------------------------------------------------------------------
# View 4: Market Scanner
# ---------------------------------------------------------------------------

elif view == "Market Scanner":
    st.title("Market Scanner")

    markets = load_markets()
    if not markets:
        st.info("No market data yet. Run the scanner first.")
    else:
        df_m = pd.DataFrame(markets)

        # Filters
        col1, col2 = st.columns(2)
        min_vol = col1.number_input("Min 24h Volume ($)", value=5000, step=1000)
        min_liq = col2.number_input("Min Liquidity ($)", value=5000, step=1000)

        df_filtered = df_m[
            (df_m["volume_24h"] >= min_vol) &
            (df_m["liquidity"] >= min_liq) &
            (df_m["resolved"] == 0)
        ].copy()

        # Add arb column
        df_filtered["yes+no"] = df_filtered["last_yes_price"].fillna(0) + df_filtered["last_no_price"].fillna(0)
        df_filtered["arb_deviation"] = (1.0 - df_filtered["yes+no"]).abs()

        st.subheader(f"Active Markets ({len(df_filtered)})")

        display = df_filtered[[
            "question", "category", "last_yes_price", "last_no_price",
            "yes+no", "arb_deviation", "volume_24h", "liquidity", "spread", "end_date",
        ]].copy()
        display["last_yes_price"] = display["last_yes_price"].apply(
            lambda x: f"{x:.1%}" if x else "")
        display["last_no_price"] = display["last_no_price"].apply(
            lambda x: f"{x:.1%}" if x else "")
        display.columns = ["Question", "Category", "YES", "NO", "Sum",
                           "Arb Dev", "Vol 24h", "Liquidity", "Spread", "End Date"]

        st.dataframe(
            display.sort_values("Vol 24h", ascending=False),
            use_container_width=True, hide_index=True,
        )

        # Arb opportunities
        arbs = df_filtered[df_filtered["arb_deviation"] > 0.02]
        if not arbs.empty:
            st.subheader(f"Arb Opportunities ({len(arbs)})")
            st.dataframe(
                arbs[["question", "last_yes_price", "last_no_price", "yes+no", "arb_deviation"]]
                .sort_values("arb_deviation", ascending=False),
                use_container_width=True, hide_index=True,
            )


# ---------------------------------------------------------------------------
# View 5: Strategy Deep Dive
# ---------------------------------------------------------------------------

elif view == "Strategy Deep Dive":
    st.title("Strategy Deep Dive")

    trades = load_trades()
    signals = load_signal_log()

    if not signals:
        st.info("No data yet. Run the scanner to collect signals.")
    else:
        df_sig = pd.DataFrame(signals)

        # Per-strategy signal stats
        st.subheader("Signal Generation")
        sig_stats = df_sig.groupby("strategy").agg(
            total_signals=("id", "count"),
            traded=("action", lambda x: (x == "BET_PLACED").sum()),
            filtered=("action", lambda x: (x == "FILTERED").sum()),
            avg_edge=("edge", "mean"),
        ).reset_index()
        sig_stats["trade_rate"] = (sig_stats["traded"] / sig_stats["total_signals"] * 100).round(1)
        st.dataframe(sig_stats, use_container_width=True, hide_index=True)

        if trades:
            df_t = pd.DataFrame(trades)
            settled = df_t[df_t["status"].isin(["won", "lost"])]

            if not settled.empty:
                # Per-strategy trade performance
                st.subheader("Trade Performance")
                for strat in settled["strategy"].unique():
                    strat_trades = settled[settled["strategy"] == strat]
                    wins = (strat_trades["status"] == "won").sum()
                    total = len(strat_trades)
                    total_pnl = strat_trades["pnl"].sum()
                    avg_edge = strat_trades["edge_at_entry"].mean()

                    st.markdown(f"### {strat}")
                    c1, c2, c3, c4 = st.columns(4)
                    c1.metric("Trades", total)
                    c2.metric("Win Rate", f"{wins/total*100:.1f}%")
                    c3.metric("Total P&L", f"${total_pnl:+,.2f}")
                    c4.metric("Avg Edge", f"{avg_edge:.1%}")

                    # P&L by trade
                    st.bar_chart(strat_trades.set_index("entry_ts")["pnl"])

        # Calibration plot (if enough data)
        st.subheader("Calibration Analysis")
        st.caption("Requires 30+ days of snapshot data to build empirical calibration curve")
        conn = state_db.get_db()
        snap_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        market_count = conn.execute("SELECT COUNT(DISTINCT market_id) FROM snapshots").fetchone()[0]
        resolved_count = conn.execute("SELECT COUNT(*) FROM markets WHERE resolved=1").fetchone()[0]
        conn.close()

        c1, c2, c3 = st.columns(3)
        c1.metric("Snapshots", f"{snap_count:,}")
        c2.metric("Markets Tracked", market_count)
        c3.metric("Resolved Markets", resolved_count)

        if resolved_count < 10:
            st.info(f"Need more resolved markets for calibration analysis ({resolved_count}/10 minimum)")
