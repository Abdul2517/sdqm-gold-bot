"""Everything the dashboard shows is prepared here as plain functions (no Streamlit), so it can be unit-tested."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

import pandas as pd

ORIGINS = {
    "ACTUAL": ":green[**ACTUAL**] executed on the demo account",
    "SIMULATED": ":blue[**SIMULATED**] historical backtest, not real trading",
    "EXPERIMENTAL": ":red[**EXPERIMENTAL**] Version B, not the original strategy",
}
_ID_TABLES = {"setups", "signals", "orders", "trades", "rejections", "risk_events", "errors"}
HEALTH_TABLES = ("candles", "setups", "signals", "orders", "trades", "rejections", "risk_events", "errors", "backtest_runs")


def origin(kind: str) -> str:
    return ORIGINS[kind]


def status_age_seconds(status: Optional[dict], now: Optional[datetime] = None) -> Optional[float]:
    if not status or not status.get("updated_at"):
        return None
    t = datetime.fromisoformat(status["updated_at"])
    return ((now or datetime.now(timezone.utc)) - t).total_seconds()


def connection_state(status: Optional[dict], max_age: float = 180, now: Optional[datetime] = None) -> Tuple[str, str]:
    """Returns (text, level) where level is ok | warn | bad | none."""
    if not status:
        return "No data yet. Start `python -m sdqm monitor`.", "none"
    age = status_age_seconds(status, now)
    if not status.get("connected"):
        return "MT5 disconnected", "bad"
    if age is not None and age > max_age:
        return f"Last update {int(age)} s ago: the monitor may have stopped", "warn"
    return "MT5 connected", "ok"


def daily_pnl(status: Optional[dict]) -> Optional[float]:
    d = (status or {}).get("daily")
    acc = (status or {}).get("account")
    if not d or not acc or not d.get("start_equity"):
        return None
    return round(acc["equity"] - d["start_equity"], 2)


def recent_candles(db, symbol: str, tf: str, n: int = 300) -> pd.DataFrame:
    df = db.frame("SELECT time, open, high, low, close, tick_volume, spread FROM candles WHERE symbol=? AND tf=? ORDER BY time DESC LIMIT ?",
                  (symbol, tf, n))
    df["time"] = pd.to_datetime(df["time"])
    return df.sort_values("time").reset_index(drop=True)


def coverage_frame(db, symbol: str) -> pd.DataFrame:
    df = db.frame("SELECT tf, COUNT(*) AS rows, MIN(time) AS first, MAX(time) AS last FROM candles WHERE symbol=? GROUP BY tf", (symbol,))
    return df


def table_frame(db, table: str, limit: int = 500, where: str = "1=1", params=()) -> pd.DataFrame:
    order = "id DESC" if table in _ID_TABLES else ("day DESC" if table == "daily_risk" else "created_at DESC" if table == "backtest_runs" else "1")
    return db.frame(f"SELECT * FROM {table} WHERE {where} ORDER BY {order} LIMIT {int(limit)}", params)


def actual_trades(db) -> pd.DataFrame:
    """Real (demo-account) trades only. Test trades are excluded from every statistic."""
    return table_frame(db, "trades", 1000, "is_test=0")


def test_trades(db) -> pd.DataFrame:
    return table_frame(db, "trades", 1000, "is_test=1")


def open_positions_frame(status: Optional[dict], db) -> pd.DataFrame:
    pos = (status or {}).get("positions") or []
    if not pos:
        return pd.DataFrame(columns=["ticket", "version", "side", "lots", "entry", "sl", "tp", "profit"])
    df = pd.DataFrame(pos)
    versions = {r["ticket"]: r["version"] for r in db.query("SELECT ticket, version FROM orders WHERE ticket IS NOT NULL")}
    df["version"] = df["ticket"].map(versions).fillna("unknown")
    return df[["ticket", "version", "side", "lots", "entry", "sl", "tp", "profit"]]


def signals_with_info(db, version: Optional[str] = None, limit: int = 200) -> pd.DataFrame:
    where, params = ("version=?", (version,)) if version else ("1=1", ())
    df = table_frame(db, "signals", limit, where, params)
    if df.empty:
        return df
    rows = []
    for _, r in df.iterrows():
        info = json.loads(r["info"]) if isinstance(r["info"], str) and r["info"] else {}
        zone = info.get("zone")
        rows.append({"time": r["ts"], "version": r["version"], "side": r["side"], "status": r["status"], "entry_hint": r["entry_hint"],
                     "sl": r["sl"], "tp": r["tp"], "zone": f"{zone[0]} to {zone[1]}" if zone else "",
                     "qm_level": info.get("qm_level"), "divergence": json.dumps(info.get("divergence")) if "divergence" in info else "",
                     "target_source": info.get("tp_source", ""), "setup_id": r["setup_id"]})
    return pd.DataFrame(rows)


def rejection_reasons(db, version: Optional[str] = None) -> pd.DataFrame:
    where, params = ("version=?", (version,)) if version else ("1=1", ())
    return db.frame(f"SELECT code, COUNT(*) AS count, MAX(message) AS example FROM rejections WHERE {where} GROUP BY code ORDER BY count DESC", params)


def equity_drawdown(equity: pd.DataFrame) -> pd.DataFrame:
    if equity is None or equity.empty:
        return pd.DataFrame(columns=["time", "equity", "drawdown_pct"])
    e = equity.copy()
    e["time"] = pd.to_datetime(e["time"])
    e["drawdown_pct"] = (e["equity"].cummax() - e["equity"]) / e["equity"].cummax() * 100
    return e


def backtest_table(db) -> pd.DataFrame:
    runs = db.backtest_runs()
    if runs.empty:
        return runs
    rows = []
    for _, r in runs.iterrows():
        s = json.loads(r["summary"]) if r["summary"] else {}
        rows.append({"run_id": r["run_id"], "created": r["created_at"], "label": r["label"], "version": r["version"],
                     "origin": "SIMULATED + EXPERIMENTAL" if r["version"] in ("B", "B2") else "SIMULATED", "status": r["status"],
                     "trades": s.get("trades"), "win_rate_pct": s.get("win_rate_pct"), "profit_factor": s.get("profit_factor"),
                     "net_pnl": s.get("net_pnl"), "max_dd_pct": s.get("max_drawdown_pct")})
    return pd.DataFrame(rows)


def audit_tail(path: str, n: int = 200) -> pd.DataFrame:
    if not os.path.exists(path):
        return pd.DataFrame()
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f.readlines()[-n:] if line.strip()]
    return pd.DataFrame(rows[::-1])


def system_health(settings, status: Optional[dict], db) -> Dict[str, object]:
    h: Dict[str, object] = {"database": settings.db_path, "status_snapshot": "present" if status else "missing"}
    age = status_age_seconds(status)
    h["snapshot_age_seconds"] = None if age is None else int(age)
    for t in HEALTH_TABLES:
        h[f"rows_{t}"] = db.count(t)
    h["errors_last_24h"] = db.count("errors", "ts >= ?", ((datetime.now(timezone.utc) - pd.Timedelta(hours=24)).isoformat(),))
    h["emergency_stop"] = "ACTIVE" if (status or {}).get("emergency", {}).get("active") else "off"
    return h


def daily_report(db, day: str) -> Tuple[dict, str]:
    like = f"{day}%"
    rep = {"day": day,
           "signals_detected": db.count("signals", "ts LIKE ?", (like,)),
           "orders": {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) AS n FROM orders WHERE ts LIKE ? GROUP BY status", (like,))},
           "rejections": {r["code"]: r["n"] for r in db.query("SELECT code, COUNT(*) AS n FROM rejections WHERE ts LIKE ? GROUP BY code", (like,))},
           "risk_events": db.count("risk_events", "ts LIKE ?", (like,)),
           "errors": db.count("errors", "ts LIKE ?", (like,)),
           "actual_trades_closed": db.count("trades", "is_test=0 AND close_time LIKE ?", (like,)),
           "test_trades_excluded": db.count("trades", "is_test=1 AND close_time LIKE ?", (like,))}
    md = [f"# Daily report {day}", "",
          f"- Setups/signals detected: {rep['signals_detected']}",
          f"- Orders: {rep['orders'] or 'none (demo execution is disabled unless approved)'}",
          f"- Rejections: {rep['rejections'] or 'none'}",
          f"- Risk events: {rep['risk_events']}",
          f"- Errors: {rep['errors']}",
          f"- Actual trades closed (test trades excluded): {rep['actual_trades_closed']}",
          "", "Backtest and Version B figures are never mixed into this report."]
    return rep, "\n".join(md)
