"""
Command line for the whole project:   python -m sdqm <command>
Nothing here can trade unless confirmations/approvals.json explicitly approves a version. Live trading does not exist.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import subprocess
import sys
from typing import Callable, Dict, List, Optional

import pandas as pd

from .audit import AuditLog
from .backtest import BacktestConfig, Backtester, in_out_of_sample, walk_forward
from .backtest.engine import save_result
from .data import CandleStore, HistoryDownloader, validate_candles
from .data.spec_store import load_spec, save_spec
from .db import Database
from .execution import ConnectionMonitor, DuplicateGuard, EmergencyStop, ExecutionEngine, TradeStateStore
from .indicators_tf import SUPPORTED_TFS
from .risk.daily import DailyLossGuard
from .risk.sizing import SymbolSpec
from .runtime import MonitorService, run_forever
from .settings import LIVE_TRADING_ENABLED, Settings, SettingsError, load_settings
from .strategies import VersionAStrategy, VersionBStrategy
from .versions import OPEN_ITEMS, VERSION_A, executable_versions, load_json, result_label

def format_metrics(m: dict, label: str = "") -> str:
    if m.get("trades", 0) == 0:
        return f"{label}\n  trades: 0\n  {m.get('reliability', '')}"
    rows = [("trades", m["trades"]), ("wins / losses", f"{m['wins']} / {m['losses']}"), ("win rate %", m["win_rate_pct"]),
            ("profit factor", m["profit_factor"]), ("net P/L", m["net_pnl"]), ("net return %", m.get("net_return_pct")),
            ("max drawdown %", m["max_drawdown_pct"]), ("avg planned reward/risk", m["avg_reward_risk"]),
            ("expectancy (R per trade)", m["expectancy_r"]), ("expectancy (money per trade)", m["expectancy_money"]),
            ("avg trades per day", m["avg_trades_per_day"])]
    body = "\n".join(f"  {k:<30}{v}" for k, v in rows)
    return f"{label}\n{body}\n  {m['reliability']}"


def format_trades(trades, limit: int = 20) -> str:
    """One readable line per simulated trade: when, direction, size, levels, how it ended."""
    if trades is None or len(trades) == 0:
        return ""
    lines = [f"  Trades ({min(limit, len(trades))} of {len(trades)}):"]
    for t in trades.head(limit).itertuples():
        lines.append(f"    {str(t.entry_time)[:16]}  {t.side.upper():<4} {t.lots:.2f} lots  entry {t.entry:.3f}  SL {t.sl:.3f}  TP {t.tp:.3f}"
                     f"  ->  exit {t.exit:.3f} ({t.exit_reason})  P/L {t.pnl:+.2f}  ({t.r:+.2f}R)")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sdqm", description="XAUUSD research and approval-gated demo trading framework")
    p.add_argument("--env-file", default=".env", help="path to the .env file ('' to ignore it)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="verify the installation and the safety settings")
    sub.add_parser("init-db", help="create the database")
    sub.add_parser("status", help="show approvals and which Version A rules are still unresolved")
    d = sub.add_parser("download", help="download MT5 history into the local database")
    d.add_argument("--tfs", nargs="+", default=list(SUPPORTED_TFS), choices=list(SUPPORTED_TFS))
    sub.add_parser("coverage", help="show what history is stored and its quality")
    b = sub.add_parser("backtest", help="backtest a version on the stored history")
    b.add_argument("--version", choices=["A", "B", "B2"], default="B")
    b.add_argument("--entry-tf", default="M15", choices=list(SUPPORTED_TFS))
    b.add_argument("--start"), b.add_argument("--end")
    b.add_argument("--equity", type=float, default=10_000.0)
    b.add_argument("--label", default="")
    b.add_argument("--assume-gold-spec", action="store_true", help="use typical gold contract numbers if the real ones were never downloaded")
    v = sub.add_parser("validate", help="in-sample / out-of-sample or walk-forward evaluation")
    v.add_argument("--version", choices=["A", "B", "B2"], default="B")
    v.add_argument("--start", help="first day to test (YYYY-MM-DD); earlier history is only used for context")
    v.add_argument("--end", help="last day to test (YYYY-MM-DD)")
    v.add_argument("--mode", choices=["oos", "walkforward"], default="oos")
    v.add_argument("--entry-tf", default="M15", choices=list(SUPPORTED_TFS))
    v.add_argument("--oos-fraction", type=float, default=0.3)
    v.add_argument("--windows", type=int, default=4)
    v.add_argument("--train-fraction", type=float, default=0.6)
    v.add_argument("--equity", type=float, default=10_000.0)
    v.add_argument("--assume-gold-spec", action="store_true")
    x = sub.add_parser("explain-rejections", help="show exactly why the risk rules refused each setup (read-only)")
    x.add_argument("--version", choices=["A", "B", "B2"], default="B")
    x.add_argument("--entry-tf", default="M15", choices=list(SUPPORTED_TFS))
    x.add_argument("--start"), x.add_argument("--end")
    x.add_argument("--equity", type=float, default=10_000.0)
    x.add_argument("--assume-gold-spec", action="store_true")
    x.add_argument("--csv", default=None, help="where to save the full table (default: logs/rejection_details.csv)")
    sm = sub.add_parser("smoke-test", help="place ONE tiny demo trade through the full engine, then close it (needs {\"smoke_test\": true})")
    sm.add_argument("--side", choices=["buy", "sell"], default="buy")
    sm.add_argument("--stop", type=float, default=8.0, help="stop-loss distance in dollars")
    sm.add_argument("--target", type=float, default=20.0, help="take-profit distance in dollars")
    sm.add_argument("--hold", type=int, default=20, help="seconds to keep it open before closing it")
    for name, text in (("monitor", "observe-only: detect setups and record them. Cannot place orders."),
                       ("trade", "approval-gated demo execution. Refuses to start without your approval.")):
        m = sub.add_parser(name, help=text)
        m.add_argument("--once", action="store_true")
        m.add_argument("--interval", type=float, default=5.0)
    dash = sub.add_parser("dashboard", help="open the Streamlit dashboard")
    dash.add_argument("--port", type=int, default=8501)
    e = sub.add_parser("emergency-stop", help="block all new orders immediately")
    e.add_argument("--reason", default="manual")
    c = sub.add_parser("clear-stop", help="release the emergency stop")
    c.add_argument("--yes", action="store_true")
    return p


def _open(settings: Settings):
    db = Database(settings.db_path)
    return db, CandleStore(db, settings.symbol)






def main(argv: Optional[List[str]] = None, *, broker_factory: Optional[Callable[[Settings], object]] = None,
         out: Callable[[str], None] = print, environ: Optional[dict] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.env_file, environ)
    except SettingsError as exc:
        out(f"Configuration error: {exc}")
        return 1
    if broker_factory is None:
        def broker_factory(s):
            from .mt5.adapter import MT5Broker
            return MT5Broker(s)
    cmd = args.command

    if cmd == "check":
        checks = [("live trading", "DISABLED (constant, no switch)" if not LIVE_TRADING_ENABLED else "ENABLED?!"),
                  ("python", platform.python_version()), ("platform", platform.system()),
                  ("MetaTrader5 package", "installed" if importlib.util.find_spec("MetaTrader5") else "not installed (needed on Windows for MT5)"),
                  ("streamlit", "installed" if importlib.util.find_spec("streamlit") else "not installed (dashboard)"),
                  ("plotly", "installed" if importlib.util.find_spec("plotly") else "not installed (dashboard charts)"),
                  ("risk per trade / min reward-risk / daily loss", f"{settings.risk_per_trade_pct}% / {settings.min_reward_risk} / {settings.max_daily_loss_pct}%"),
                  ("symbol", settings.symbol), ("database", settings.db_path)]
        conf, appr = load_json(settings.confirmations_path), load_json(settings.approvals_path)
        checks += [("Version A rules confirmed", f"{15 - len(VERSION_A.missing_items(conf))} of 15"),
                   ("demo execution approved for", ", ".join(executable_versions(conf, appr)) or "nothing (default)")]
        for k, v in checks:
            out(f"  {k:<48}{v}")
        out("OK: configuration is valid.")
        return 0

    if cmd == "init-db":
        _open(settings)
        out(f"Database ready at {settings.db_path}")
        return 0

    if cmd == "status":
        conf, appr = load_json(settings.confirmations_path), load_json(settings.approvals_path)
        out("Demo execution approved for: " + (", ".join(executable_versions(conf, appr)) or "nothing"))
        missing = VERSION_A.missing_items(conf)
        out(f"Version A: {'RUNNABLE' if not missing else 'BLOCKED'}; {len(missing)} open items:")
        for i in missing:
            out(f"  {i}: {OPEN_ITEMS[i]}")
        return 0

    if cmd == "emergency-stop":
        EmergencyStop(settings.emergency_stop_path).trigger(args.reason)
        out("Emergency stop is ACTIVE. No new orders can be sent.")
        return 0
    if cmd == "clear-stop":
        if not args.yes:
            out("Add --yes to confirm that you want to release the emergency stop.")
            return 1
        EmergencyStop(settings.emergency_stop_path).clear()
        out("Emergency stop released.")
        return 0

    if cmd == "dashboard":
        app = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard", "app.py")
        return subprocess.call([sys.executable, "-m", "streamlit", "run", app, "--server.port", str(args.port)])

    db, store = _open(settings)
    try:
        return _run_with_db(cmd, args, settings, db, store, broker_factory, out)
    finally:
        db.close()      # Windows cannot delete a database file that is still open


def _run_with_db(cmd, args, settings, db, store, broker_factory, out) -> int:
    """The commands that need the database."""

    def connect():
        try:
            b = broker_factory(settings)
            b.connect()
            return b
        except Exception as exc:  # LiveAccountError, MT5 not installed, terminal closed, wrong symbol...
            out(f"Cannot connect to MetaTrader 5: {exc}")
            return None

    if cmd == "download":
        broker = connect()
        if broker is None:
            return 3
        save_spec(db, settings.symbol, broker.symbol_spec(), getattr(broker, "server_name", ""))
        dl = HistoryDownloader(broker, store)
        for tf in args.tfs:
            rep = dl.download(tf, progress=lambda t, n, a: out(f"  {t}: chunk {n}, {a} new rows") if n % 10 == 0 else None)
            out(f"{tf}: {rep['rows_added']} new rows. Stored range: {rep['first']} to {rep['last']}")
        broker.shutdown()
        return _coverage(store, out)

    if cmd == "coverage":
        return _coverage(store, out)

    if cmd in ("backtest", "validate"):
        from .backtest.runner import BacktestSetupError, load_inputs, make_config, make_strategy, run_from_store
        out(result_label(args.version))
        try:
            if cmd == "backtest":
                res = run_from_store(db, store, settings, args.version, args.entry_tf, args.equity, args.start, args.end,
                                     args.label or "cli backtest", args.assume_gold_spec,
                                     progress=lambda i, n: out(f"  {i}/{n} bars") if n and i % 2000 == 0 and i else None)
                if res.status == "blocked":
                    out("BLOCKED: " + " ".join(res.notes))
                    out("No results are produced for a blocked version.")
                    return 0
                out(format_metrics(res.metrics, f"Backtest {res.run_id} ({res.metrics['trading_days']} trading days, {args.entry_tf} entries)"))
                if len(res.trades):
                    out(format_trades(res.trades))
                if res.rejections:
                    out("  rejected by the risk rules: " + ", ".join(f"{k} x{v}" for k, v in res.rejections.items()))
                    for r in res.rejection_log[:15]:
                        out(f"    {r['time']}  {r['side']:<4}  {r['reason']}")
                    if len(res.rejection_log) > 15:
                        out(f"    ... and {len(res.rejection_log) - 15} more (saved with the run)")
                return 0
            strategy = make_strategy(args.version, settings)
            data, spec, note = load_inputs(db, store, settings, strategy, args.entry_tf, args.assume_gold_spec)
        except BacktestSetupError as exc:
            out(str(exc))
            return 1
        cfg = make_config(args.version, settings, args.entry_tf, args.equity, args.start, args.end)
        if args.mode == "oos":
            r = in_out_of_sample(strategy, data, spec, cfg, args.oos_fraction)
            for key in ("in_sample", "out_of_sample"):
                save_result(db, r[key], key)
                out(format_metrics(r[key].metrics, key.replace("_", "-")))
            out(r["note"])
        else:
            r = walk_forward(strategy, data, spec, cfg, args.windows, args.train_fraction)
            for w in r["windows"]:
                save_result(db, w["train"], f"WF{w['window']} train")
                save_result(db, w["test"], f"WF{w['window']} test")
                out(format_metrics(w["test"].metrics, f"window {w['window']} test {w['test_start']} to {w['test_end']}"))
            out(f"Out-of-sample trades: {r['oos_trade_count']}, net P/L {r['oos_net_pnl']}. {r['note']}")
        if note:
            out(note)
        return 0

    if cmd == "explain-rejections":
        from .backtest.explain import explain_rejections, format_discards, format_explanation
        from .backtest.runner import BacktestSetupError, load_inputs, make_config, make_strategy
        out(result_label(args.version))
        strategy = make_strategy(args.version, settings)
        try:
            data, spec, note = load_inputs(db, store, settings, strategy, args.entry_tf, args.assume_gold_spec)
        except BacktestSetupError as exc:
            out(str(exc))
            return 1
        cfg = make_config(args.version, settings, args.entry_tf, args.equity, args.start, args.end)
        res, table = explain_rejections(strategy, data, spec, cfg,
                                        progress=lambda i, n: out(f"  {i}/{n} bars") if n and i % 2000 == 0 and i else None)
        if res.status == "blocked":
            out("BLOCKED: " + " ".join(res.notes))
            return 0
        out(f"Same settings as the backtest: slippage {cfg.slippage}, commission {cfg.commission_per_lot} per lot, minimum reward/risk {cfg.min_rr}.")
        out(format_explanation(table, cfg.min_rr))
        out(f"Setups that reached the risk rules: {len(table) + res.metrics['trades'] + sum(v for k, v in res.rejections.items() if k != 'plan_reward_risk_below_min')}. "
            f"Refused for reward/risk: {len(table)}. Trades taken: {res.metrics['trades']}.")
        out(format_discards(res.discarded, getattr(strategy, "config", None).min_rr if hasattr(strategy, "config") else 1.5))
        if len(table):
            path = args.csv or os.path.join(settings.log_dir, "rejection_details.csv")
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            table.to_csv(path, index=False)
            out(f"Full table with every column saved to {path}")
        return 0

    if cmd == "smoke-test":
        from .smoke import run_smoke_test, smoke_test_approved
        if not smoke_test_approved(settings):
            out("The smoke test is NOT approved, so nothing was started and MT5 was not contacted.")
            out('To allow this one tiny demo trade, put {"smoke_test": true} in confirmations/approvals.json. (It does not approve Version A or B.)')
            return 2
        broker = connect()
        if broker is None:
            return 3
        try:
            return run_smoke_test(broker, settings, db, args.side, args.stop, args.target, args.hold, out)
        finally:
            broker.shutdown()

    if cmd in ("monitor", "trade"):
        conf, appr = load_json(settings.confirmations_path), load_json(settings.approvals_path)
        allowed = executable_versions(conf, appr)
        if cmd == "trade" and not allowed:
            out("Demo execution is NOT approved. Nothing was started and nothing was sent to MT5.")
            out("Approval is a deliberate step you take in confirmations/approvals.json after reviewing the project.")
            return 2
        broker = connect()
        if broker is None:
            return 3
        os.makedirs(settings.state_dir, exist_ok=True)
        audit, stop = AuditLog(settings.audit_path), EmergencyStop(settings.emergency_stop_path)
        guard = DailyLossGuard(settings.max_daily_loss_pct, os.path.join(settings.state_dir, "daily_guard.json"), settings.day_reset_hour)
        dup = DuplicateGuard(os.path.join(settings.state_dir, "duplicates.json"))
        conn = ConnectionMonitor(broker.is_connected, broker.reconnect, on_event=lambda n, f: audit.log(n, **f))
        engine = None
        if cmd == "trade":
            engine = ExecutionEngine(broker, settings, guard, stop, dup, audit, db, TradeStateStore(os.path.join(settings.state_dir, "trades.json")), conn)
        if cmd == "trade":      # only the approved versions are even evaluated
            strategies = [VersionAStrategy(conf)] + [VersionBStrategy(version=v) for v in ("B", "B2") if v in allowed]
        else:                   # observe-only: show everything
            strategies = [VersionAStrategy(conf), VersionBStrategy(version="B"), VersionBStrategy(version="B2")]
        svc = MonitorService(broker, settings, db, strategies, guard, stop, audit, store=store, connection=conn, engine=engine, dup=dup)
        out(f"{cmd}: {svc.mode}")
        if cmd == "trade":
            acc = broker.account()
            from .execution.engine import SESSIONS
            win = SESSIONS.get("B")
            out(f"Approved for demo execution: {', '.join(allowed)}  |  account {acc.login} (demo), equity {acc.equity:,.2f}")
            out(f"Limits: risk {settings.risk_per_trade_pct}% per trade, reward/risk at least {settings.min_reward_risk:g} after costs, "
                f"daily loss {settings.max_daily_loss_pct}%, max {settings.max_trades_per_day} trades/day, one open position, "
                f"spread at most {settings.max_spread_price}, trading window {win[0]:02d}:00 to {win[1]:02d}:00 broker time.")
            out("Every order has a stop-loss and take-profit. Stop it any time with Ctrl+C, or block new orders with: python -m sdqm emergency-stop")
        try:
            if args.once:
                out(str(svc.cycle(force=True)))
            else:
                run_forever(svc, args.interval)
        except KeyboardInterrupt:
            out("Stopped.")
        finally:
            broker.shutdown()
        return 0
    return 1


def _coverage(store: CandleStore, out) -> int:
    cov = store.coverage()
    if cov.empty:
        out("No history stored yet. Run:  python -m sdqm download")
        return 0
    out(cov.to_string(index=False))
    for tf in cov["tf"]:
        rep = validate_candles(store.load(tf), tf)
        out(f"  {tf} quality: {rep.summary()}")
    return 0


def run() -> None:  # pragma: no cover
    sys.exit(main())
