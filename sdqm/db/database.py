"""
One SQLite database for everything: market data, setups, signals, orders, trades, rejections, risk events, errors and
backtests. Tables are created automatically. Test trades are flagged (is_test) and kept out of performance statistics.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS candles(
  symbol TEXT NOT NULL, tf TEXT NOT NULL, time TEXT NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
  tick_volume INTEGER NOT NULL DEFAULT 0, real_volume INTEGER NOT NULL DEFAULT 0, spread INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(symbol, tf, time));
CREATE TABLE IF NOT EXISTS data_sources(
  symbol TEXT NOT NULL, tf TEXT NOT NULL, broker TEXT, server TEXT, time_note TEXT, first_download TEXT, last_update TEXT,
  PRIMARY KEY(symbol, tf));
CREATE TABLE IF NOT EXISTS setups(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, version TEXT NOT NULL, symbol TEXT, timeframe TEXT, side TEXT,
  setup_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, info TEXT, UNIQUE(version, setup_id, status));
CREATE TABLE IF NOT EXISTS signals(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, version TEXT NOT NULL, side TEXT, entry_hint REAL, sl REAL, tp REAL,
  setup_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, info TEXT, UNIQUE(version, setup_id));
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, version TEXT, setup_id TEXT, side TEXT, lots REAL, price REAL,
  sl REAL, tp REAL, status TEXT NOT NULL, retcode INTEGER, ticket INTEGER, is_test INTEGER NOT NULL DEFAULT 0, info TEXT);
CREATE TABLE IF NOT EXISTS trades(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticket INTEGER, version TEXT, open_time TEXT, close_time TEXT, side TEXT, lots REAL,
  entry REAL, exit REAL, sl REAL, tp REAL, profit REAL, risk_money REAL, r_multiple REAL, is_test INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'actual');
CREATE TABLE IF NOT EXISTS rejections(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, version TEXT, setup_id TEXT, code TEXT NOT NULL, message TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS risk_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, type TEXT NOT NULL, day TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS errors(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, component TEXT NOT NULL, message TEXT NOT NULL, details TEXT);
CREATE TABLE IF NOT EXISTS daily_risk(
  day TEXT PRIMARY KEY, start_equity REAL, loss_pct REAL, locked INTEGER, updated_at TEXT);
CREATE TABLE IF NOT EXISTS backtest_runs(
  run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, version TEXT NOT NULL, label TEXT, config TEXT NOT NULL,
  data_fingerprint TEXT, status TEXT NOT NULL, summary TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS backtest_trades(
  run_id TEXT NOT NULL, n INTEGER NOT NULL, entry_time TEXT, exit_time TEXT, side TEXT, lots REAL, entry REAL, exit REAL,
  sl REAL, tp REAL, pnl REAL, r REAL, exit_reason TEXT, session TEXT, vol_regime TEXT, trend_regime TEXT, setup_id TEXT,
  PRIMARY KEY(run_id, n));
CREATE TABLE IF NOT EXISTS backtest_equity(run_id TEXT NOT NULL, time TEXT NOT NULL, equity REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_bt_equity ON backtest_equity(run_id, time);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _js(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, default=str, sort_keys=True)


class Database:
    def __init__(self, path: str = "data/sdqm.db"):
        self.path = path
        if path != ":memory:":
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- generic ----
    def execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows: Iterable[Iterable]) -> None:
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def query(self, sql: str, params: Iterable = ()) -> List[Dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def frame(self, sql: str, params: Iterable = ()) -> pd.DataFrame:
        with self.lock:
            return pd.read_sql_query(sql, self.conn, params=tuple(params))

    def count(self, table: str, where: str = "1=1", params: Iterable = ()) -> int:
        return int(self.query(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}", params)[0]["n"])

    # ---- journal helpers ----
    def record_setup(self, version, symbol, timeframe, side, setup_id, status, reason="", info=None) -> None:
        self.execute("INSERT OR IGNORE INTO setups(ts, version, symbol, timeframe, side, setup_id, status, reason, info) "
                     "VALUES(?,?,?,?,?,?,?,?,?)", (now_iso(), version, symbol, timeframe, side, setup_id, status, reason, _js(info)))

    def record_signal(self, version, side, entry_hint, sl, tp, setup_id, status, reason="", info=None) -> None:
        self.execute("INSERT OR IGNORE INTO signals(ts, version, side, entry_hint, sl, tp, setup_id, status, reason, info) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)", (now_iso(), version, side, entry_hint, sl, tp, setup_id, status, reason, _js(info)))

    def record_order(self, version, setup_id, side, lots, price, sl, tp, status, retcode=None, ticket=None,
                     is_test=False, info=None) -> None:
        self.execute("INSERT INTO orders(ts, version, setup_id, side, lots, price, sl, tp, status, retcode, ticket, is_test, info) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (now_iso(), version, setup_id, side, lots, price, sl, tp, status, retcode, ticket, int(is_test), _js(info)))

    def record_rejection(self, version, setup_id, code, message="", details=None) -> None:
        self.execute("INSERT INTO rejections(ts, version, setup_id, code, message, details) VALUES(?,?,?,?,?,?)",
                     (now_iso(), version, setup_id, code, message, _js(details)))

    def record_risk_event(self, type_, day, details=None) -> None:
        self.execute("INSERT INTO risk_events(ts, type, day, details) VALUES(?,?,?,?)", (now_iso(), type_, day, _js(details)))

    def record_error(self, component, message, details=None) -> None:
        self.execute("INSERT INTO errors(ts, component, message, details) VALUES(?,?,?,?)", (now_iso(), component, message, _js(details)))

    def upsert_daily_risk(self, day, start_equity, loss_pct, locked) -> None:
        self.execute("INSERT INTO daily_risk(day, start_equity, loss_pct, locked, updated_at) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(day) DO UPDATE SET start_equity=excluded.start_equity, loss_pct=excluded.loss_pct, "
                     "locked=excluded.locked, updated_at=excluded.updated_at", (day, start_equity, loss_pct, int(locked), now_iso()))

    def update_signal_status(self, version, setup_id, status, reason="") -> None:
        self.execute("UPDATE signals SET status=?, reason=? WHERE version=? AND setup_id=?", (status, reason, version, setup_id))

    def set_meta(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, _js(value)))

    def get_meta(self, key: str, default=None):
        rows = self.query("SELECT value FROM meta WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows and rows[0]["value"] is not None else default

    def record_trade(self, **f) -> None:
        cols = ["ticket", "version", "open_time", "close_time", "side", "lots", "entry", "exit", "sl", "tp", "profit",
                "risk_money", "r_multiple", "is_test", "source"]
        row = {c: f.get(c) for c in cols}
        row["is_test"] = int(bool(row["is_test"]))
        row["source"] = row["source"] or "actual"
        self.execute(f"INSERT INTO trades({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [row[c] for c in cols])

    # ---- backtests ----
    def save_backtest(self, run_id, version, label, config, fingerprint, status, summary, notes, trades: pd.DataFrame,
                      equity: pd.DataFrame) -> None:
        with self.lock:
            c = self.conn
            for table in ("backtest_trades", "backtest_equity"):
                c.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
            c.execute("INSERT OR REPLACE INTO backtest_runs(run_id, created_at, version, label, config, data_fingerprint, status, "
                      "summary, notes) VALUES(?,?,?,?,?,?,?,?,?)",
                      (run_id, now_iso(), version, label, _js(config), fingerprint, status, _js(summary), notes))
            if trades is not None and len(trades):
                cols = ["run_id", "n", "entry_time", "exit_time", "side", "lots", "entry", "exit", "sl", "tp", "pnl", "r",
                        "exit_reason", "session", "vol_regime", "trend_regime", "setup_id"]
                t = trades.copy()
                t["run_id"] = run_id
                t["n"] = range(1, len(t) + 1)
                for col in ("entry_time", "exit_time"):
                    t[col] = t[col].astype(str)
                c.executemany(f"INSERT INTO backtest_trades({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                              [tuple(None if pd.isna(r[col]) else r[col] for col in cols) for _, r in t.iterrows()])
            if equity is not None and len(equity):
                c.executemany("INSERT INTO backtest_equity(run_id, time, equity) VALUES(?,?,?)",
                              [(run_id, str(r.time), float(r.equity)) for r in equity.itertuples()])
            c.commit()

    def backtest_runs(self) -> pd.DataFrame:
        return self.frame("SELECT run_id, created_at, version, label, status, data_fingerprint, summary, notes FROM backtest_runs "
                          "ORDER BY created_at DESC")

    def backtest_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        rows = self.query("SELECT * FROM backtest_runs WHERE run_id=?", (run_id,))
        if not rows:
            return None
        r = rows[0]
        for k in ("config", "summary"):
            r[k] = json.loads(r[k]) if r.get(k) else None
        return r

    def backtest_trades(self, run_id: str) -> pd.DataFrame:
        return self.frame("SELECT * FROM backtest_trades WHERE run_id=? ORDER BY n", (run_id,))

    def backtest_equity(self, run_id: str) -> pd.DataFrame:
        return self.frame("SELECT time, equity FROM backtest_equity WHERE run_id=? ORDER BY time", (run_id,))
