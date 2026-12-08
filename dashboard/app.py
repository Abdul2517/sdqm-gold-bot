"""SDQM Gold Bot dashboard.  Start it with:  python -m sdqm dashboard   (from the project folder)."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import data_access as da
from sdqm.backtest.runner import BacktestSetupError, run_from_store
from sdqm.data import CandleStore
from sdqm.db import Database
from sdqm.execution.safety import EmergencyStop
from sdqm.runtime.status import read_status
from sdqm.settings import load_settings
from sdqm.versions import OPEN_ITEMS, VERSION_A, load_json

st.set_page_config(page_title="SDQM Gold Bot", layout="wide")
PAGES = ["Overview", "Market Monitor", "Strategy Monitor", "Trade Monitor", "Risk Management", "Backtesting", "Logs and Reports"]


@st.cache_resource
def get_db(path: str) -> Database:
    return Database(path)


def money(v, digits=2):
    return "n/a" if v is None else f"{v:,.{digits}f}"


def banner(status):
    st.warning("DEMO ONLY. Live trading is disabled and cannot be enabled in this software.", icon="🔒")
    text, level = da.connection_state(status)
    (st.success if level == "ok" else st.error if level == "bad" else st.warning if level == "warn" else st.info)(text)
    st.caption("Result labels:  " + "   |   ".join(da.origin(k) for k in ("ACTUAL", "SIMULATED", "EXPERIMENTAL")))


def page_overview(ctx):
    s, version = ctx["status"], ctx["version"]
    st.subheader("Overview")
    acc, daily = (s or {}).get("account"), (s or {}).get("daily")
    c = st.columns(4)
    c[0].metric("Balance", money(acc and acc["balance"]))
    c[1].metric("Equity", money(acc and acc["equity"]))
    c[2].metric("Daily P/L", money(da.daily_pnl(s)))
    c[3].metric("Symbol", (s or {}).get("symbol", ctx["settings"].symbol))
    c = st.columns(4)
    c[0].metric("MT5 connection", da.connection_state(s)[0].split(".")[0])
    c[1].metric("Strategy version shown", f"Version {version}" + (" (experimental)" if version in ("B", "B2") else ""))
    c[2].metric("Daily loss used", f"{daily['loss_pct']:.2f}% of {daily['limit_pct']}%" if daily else "n/a")
    c[3].metric("Daily lock", ("LOCKED" if daily["locked"] else "open") if daily else "n/a")
    if daily:
        st.progress(min(1.0, max(0.0, daily["loss_pct"] / daily["limit_pct"])), text="Daily loss limit used")
    ex = (s or {}).get("execution", {})
    st.info(f"Execution: {ex.get('message', 'demo execution is NOT approved: no orders will be sent')}")
    st.caption(f"Mode: {(s or {}).get('mode', 'monitor not running')}")
    if (s or {}).get("emergency", {}).get("active"):
        st.error(f"EMERGENCY STOP ACTIVE: {s['emergency']['reason']}")
    if s and s.get("last_error"):
        st.warning(f"Last error: {s['last_error']['component']}: {s['last_error']['message']}")


def page_market(ctx):
    s, db, settings = ctx["status"], ctx["db"], ctx["settings"]
    st.subheader("Market Monitor")
    q = (s or {}).get("quote")
    c = st.columns(4)
    c[0].metric("Bid", money(q and q["bid"], 3))
    c[1].metric("Ask", money(q and q["ask"], 3))
    c[2].metric("Spread", money(q and q["spread"], 3))
    c[3].metric("Server time", str((s or {}).get("server_time", "n/a")))
    tf = st.radio("Timeframe", ["M5", "M15", "H1", "H4"], index=1, horizontal=True)
    df = da.recent_candles(db, settings.symbol, tf, 300)
    if df.empty:
        st.info(f"No {tf} candles stored yet. Run `python -m sdqm download` or start the monitor.")
    else:
        fig = go.Figure(go.Candlestick(x=df["time"], open=df["open"], high=df["high"], low=df["low"], close=df["close"]))
        fig.update_layout(height=480, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10), title=f"{settings.symbol} {tf} (stored candles, bid prices)")
        st.plotly_chart(fig, key=f"candles_{tf}")
    st.markdown("**Market data status**")
    cov = da.coverage_frame(db, settings.symbol)
    st.dataframe(cov, hide_index=True) if not cov.empty else st.info("Nothing stored yet.")


def page_strategy(ctx):
    s, db, version = ctx["status"], ctx["db"], ctx["version"]
    st.subheader(f"Strategy Monitor: Version {version}")
    desc = ((s or {}).get("versions") or {}).get(version)
    last = ((s or {}).get("last_evaluation") or {}).get(version)
    if version == "A":
        st.error("Version A is DISABLED: its strategy rules are not confirmed yet, so it produces no signals and no trades.")
        conf = load_json(ctx["settings"].confirmations_path)
        missing = VERSION_A.missing_items(conf)
        rows = [{"component": k, "status": "disabled" if v else "ready", "waiting for": ", ".join(v)} for k, v in VERSION_A.disabled_components(conf).items()]
        st.markdown("**Components (document order: zones, QM, divergence, Fibonacci, Domain Break, ...)**")
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.markdown(f"**Unresolved conditions: {len(missing)} of 15**")
        st.dataframe(pd.DataFrame([{"item": i, "question": OPEN_ITEMS[i], "status": "UNRESOLVED"} for i in missing]), hide_index=True)
        c = st.columns(3)
        c[0].metric("Divergence", "UNRESOLVED (U7, U8)")
        c[1].metric("Fibonacci", "UNRESOLVED (U9)")
        c[2].metric("Domain Break", "UNRESOLVED (U10)")
        return
    st.markdown(da.origin("EXPERIMENTAL"))
    if version == "B2":
        st.info("Version B2 = Version B with a 2.2R fallback target instead of 2.0R, so setups can reach 1:2 after costs.")
    c = st.columns(3)
    c[0].metric("Divergence", "not required in Version B")
    c[1].metric("Fibonacci", "no depth required in Version B")
    c[2].metric("Domain Break", "not used (U10 unresolved)")
    sigs = da.signals_with_info(db, version)
    st.markdown("**Detected setups (zone, QM level, divergence flags)**")
    st.dataframe(sigs, hide_index=True) if not sigs.empty else st.info("No Version B setup has been detected yet.")
    if last:
        st.caption(f"Last evaluation: {last['status']} at {last.get('evaluated_at')}. " + " ".join(last.get("notes", [])))
    st.markdown("**Setup rejection reasons**")
    rej = da.rejection_reasons(db, version)
    st.dataframe(rej, hide_index=True) if not rej.empty else st.info("No rejections recorded.")
    if desc:
        with st.expander("How Version B differs from your original strategy"):
            st.dataframe(pd.DataFrame(desc["differences_from_A"]), hide_index=True)


def page_trades(ctx):
    s, db = ctx["status"], ctx["db"]
    st.subheader("Trade Monitor")
    st.markdown(da.origin("ACTUAL"))
    pos = da.open_positions_frame(s, db)
    st.markdown("**Open positions**")
    st.dataframe(pos, hide_index=True) if not pos.empty else st.info("No open positions.")
    orders = da.table_frame(db, "orders", 200)
    st.markdown("**Order history**")
    if orders.empty:
        st.info("No order has ever been sent. Demo execution stays disabled until you approve it.")
    else:
        st.dataframe(orders, hide_index=True)
    tr = da.actual_trades(db)
    st.markdown("**Closed trades (test trades excluded)**")
    st.dataframe(tr, hide_index=True) if not tr.empty else st.info("No closed trades.")
    tt = da.test_trades(db)
    if not tt.empty:
        st.caption(f"{len(tt)} test trade(s) are recorded separately and excluded from all statistics.")


def page_risk(ctx):
    s, settings = ctx["status"], ctx["settings"]
    st.subheader("Risk Management")
    c = st.columns(3)
    c[0].metric("Risk per trade", f"{settings.risk_per_trade_pct}% of equity")
    c[1].metric("Minimum reward/risk", f"1 : {settings.min_reward_risk:g}")
    c[2].metric("Maximum daily loss", f"{settings.max_daily_loss_pct}%")
    d = (s or {}).get("daily")
    if d:
        c = st.columns(4)
        c[0].metric("Start-of-day equity", money(d["start_equity"]))
        c[1].metric("Loss today", f"{d['loss_pct']:.2f}%")
        c[2].metric("Remaining daily risk", money(d["budget_left"]))
        c[3].metric("Lock", "LOCKED" if d["locked"] else "open")
    else:
        st.info("No risk data yet: start the monitor.")
    pos = (s or {}).get("positions") or []
    st.metric("Open positions", f"{len(pos)} of 1 allowed")
    ev = da.table_frame(ctx["db"], "risk_events", 100)
    st.markdown("**Risk events**")
    st.dataframe(ev, hide_index=True) if not ev.empty else st.info("No risk events.")
    hist = da.table_frame(ctx["db"], "daily_risk", 60)
    if not hist.empty:
        st.markdown("**Daily loss history**")
        st.dataframe(hist, hide_index=True)
    st.markdown("---")
    st.markdown("**Emergency stop**")
    stop = EmergencyStop(settings.emergency_stop_path)
    if stop.active():
        st.error(f"ACTIVE: {stop.reason()}")
        confirm = st.checkbox("I confirm that I want to release the emergency stop")
        if st.button("Release emergency stop", disabled=not confirm):
            stop.clear()
            st.rerun()
    else:
        st.success("Not active")
        if st.button("ACTIVATE EMERGENCY STOP (blocks all new orders)", type="primary"):
            stop.trigger("activated from the dashboard")
            st.rerun()


def page_backtest(ctx):
    db, store, settings = ctx["db"], ctx["store"], ctx["settings"]
    st.subheader("Backtesting")
    st.markdown(da.origin("SIMULATED"))
    with st.expander("Run a new backtest on the stored history"):
        c = st.columns(5)
        v = c[0].selectbox("Version", ["B", "B2", "A"])
        tf = c[1].selectbox("Entry timeframe", ["M15", "M5", "H1"])
        start = c[2].text_input("Start (YYYY-MM-DD, optional)")
        end = c[3].text_input("End (YYYY-MM-DD, optional)")
        eq = c[4].number_input("Initial equity", value=10_000.0, min_value=100.0)
        assume = st.checkbox("Use typical gold contract numbers if the broker's were never downloaded (marked ASSUMED)")
        if st.button("Run backtest"):
            try:
                with st.spinner("Running... this can take several minutes on a long history"):
                    res = run_from_store(db, store, settings, v, tf, eq, start or None, end or None, "dashboard", assume)
                st.success("Blocked: " + " ".join(res.notes) if res.status == "blocked" else f"Finished: run {res.run_id}")
            except BacktestSetupError as exc:
                st.error(str(exc))
    table = da.backtest_table(db)
    if table.empty:
        st.info("No backtest has been run yet. Use the form above or `python -m sdqm backtest`.")
        return
    st.dataframe(table, hide_index=True)
    run_id = st.selectbox("Show run", list(table["run_id"]), format_func=lambda r: f"{r}  ({table.set_index('run_id').loc[r, 'label']})")
    run = db.backtest_run(run_id)
    if run["version"] in ("B", "B2"):
        st.markdown(da.origin("EXPERIMENTAL"))
    if run["status"] == "blocked":
        st.error("This run was BLOCKED, so there are no results. " + (run["notes"] or ""))
        return
    m = run["summary"]
    st.caption(m.get("reliability", ""))
    c = st.columns(5)
    c[0].metric("Trades", m.get("trades"))
    c[1].metric("Win rate %", m.get("win_rate_pct"))
    c[2].metric("Profit factor", m.get("profit_factor"))
    c[3].metric("Net P/L", m.get("net_pnl"))
    c[4].metric("Max drawdown %", m.get("max_drawdown_pct"))
    c = st.columns(4)
    c[0].metric("Avg reward/risk (planned)", m.get("avg_reward_risk"))
    c[1].metric("Expectancy (R)", m.get("expectancy_r"))
    c[2].metric("Avg trades/day", m.get("avg_trades_per_day"))
    c[3].metric("Trading days", m.get("trading_days"))
    eq = da.equity_drawdown(db.backtest_equity(run_id))
    if not eq.empty:
        f1 = go.Figure(go.Scatter(x=eq["time"], y=eq["equity"], mode="lines+markers"))
        f1.update_layout(title="Equity curve (closed trades)", height=320, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(f1, key="equity")
        f2 = go.Figure(go.Scatter(x=eq["time"], y=-eq["drawdown_pct"], fill="tozeroy"))
        f2.update_layout(title="Drawdown %", height=240, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(f2, key="drawdown")
    for key, title in (("by_session", "By session (reporting buckets)"), ("by_vol_regime", "By volatility regime"), ("by_trend_regime", "By trend regime")):
        if m.get(key):
            st.markdown(f"**{title}**")
            st.dataframe(pd.DataFrame(m[key]).T, )
    if m.get("rejections"):
        st.markdown("**Setups rejected by the risk rules**")
        st.json(m["rejections"])
    trades = db.backtest_trades(run_id)
    st.markdown("**Trade history**")
    st.dataframe(trades, hide_index=True)
    c = st.columns(2)
    c[0].download_button("Download trades (CSV)", trades.to_csv(index=False), f"backtest_{run_id}_trades.csv", "text/csv")
    c[1].download_button("Download summary (JSON)", json.dumps({"config": run["config"], "summary": m, "fingerprint": run["data_fingerprint"]}, indent=1, default=str),
                         f"backtest_{run_id}_summary.json", "application/json")


def page_logs(ctx):
    db, settings, s = ctx["db"], ctx["settings"], ctx["status"]
    st.subheader("Logs and Reports")
    t = st.tabs(["Execution history", "Rejected signals", "Risk events", "Errors", "System health", "Daily report"])
    with t[0]:
        a = da.audit_tail(settings.audit_path)
        st.dataframe(a, hide_index=True) if not a.empty else st.info("The audit log is empty.")
    with t[1]:
        r = da.table_frame(db, "rejections", 300)
        st.dataframe(r, hide_index=True) if not r.empty else st.info("No rejected signals.")
    with t[2]:
        e = da.table_frame(db, "risk_events", 300)
        st.dataframe(e, hide_index=True) if not e.empty else st.info("No risk events.")
    with t[3]:
        e = da.table_frame(db, "errors", 300)
        st.dataframe(e, hide_index=True) if not e.empty else st.info("No errors recorded.")
    with t[4]:
        st.json(da.system_health(settings, s, db))
    with t[5]:
        day = st.text_input("Day (UTC, YYYY-MM-DD)", datetime.now(timezone.utc).date().isoformat())
        rep, md = da.daily_report(db, day)
        st.markdown(md)
        st.download_button("Download report (Markdown)", md, f"daily_report_{day}.md", "text/markdown")


def main():
    settings = load_settings(os.environ.get("SDQM_ENV_FILE", ".env"))
    db = get_db(settings.db_path)
    status = read_status(settings.status_path)
    st.sidebar.title("SDQM Gold Bot")
    page = st.sidebar.radio("Page", PAGES)
    version = st.sidebar.selectbox("Strategy version", ["B", "B2", "A"], format_func=lambda v: {"B": "Version B (experimental)", "B2": "Version B2 (experimental)", "A": "Version A (original)"}[v])
    st.sidebar.button("Refresh")
    banner(status)
    ctx = {"settings": settings, "db": db, "store": CandleStore(db, settings.symbol), "status": status, "version": version}
    {"Overview": page_overview, "Market Monitor": page_market, "Strategy Monitor": page_strategy, "Trade Monitor": page_trades,
     "Risk Management": page_risk, "Backtesting": page_backtest, "Logs and Reports": page_logs}[page](ctx)


main()
