"""Candle storage on SQLite. Times are the broker's SERVER time, stored as text and never converted."""
from __future__ import annotations

import hashlib
from typing import Optional

import numpy as np
import pandas as pd

from ..db.database import Database, now_iso

COLUMNS = ["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"]
FMT = "%Y-%m-%d %H:%M:%S"


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Return a clean frame with the standard columns, UTC-naive timestamps, sorted, one row per time."""
    out = df.copy()
    for col, default in (("tick_volume", 0), ("spread", 0), ("real_volume", 0)):
        if col not in out.columns:
            out[col] = default
    out["time"] = pd.to_datetime(out["time"])
    if getattr(out["time"].dt, "tz", None) is not None:
        out["time"] = out["time"].dt.tz_localize(None)
    out = out[COLUMNS].drop_duplicates(subset="time", keep="last").sort_values("time").reset_index(drop=True)
    return out


class CandleStore:
    def __init__(self, db: Database, symbol: str = "XAUUSD"):
        self.db, self.symbol = db, symbol

    def upsert(self, tf: str, df: pd.DataFrame, broker: str = "", server: str = "") -> int:
        """Insert or replace candles. Returns the number of NEW rows (duplicates just overwrite)."""
        if df is None or len(df) == 0:
            return 0
        d = normalize(df)
        before = self.db.count("candles", "symbol=? AND tf=?", (self.symbol, tf))
        rows = [(self.symbol, tf, t.strftime(FMT), float(o), float(h), float(l), float(c), int(tv), int(rv), int(sp))
                for t, o, h, l, c, tv, sp, rv in d[COLUMNS].itertuples(index=False, name=None)]
        self.db.executemany("INSERT OR REPLACE INTO candles(symbol, tf, time, open, high, low, close, tick_volume, real_volume, spread) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
        after = self.db.count("candles", "symbol=? AND tf=?", (self.symbol, tf))
        now = now_iso()
        self.db.execute("INSERT INTO data_sources(symbol, tf, broker, server, time_note, first_download, last_update) "
                        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(symbol, tf) DO UPDATE SET broker=excluded.broker, server=excluded.server, "
                        "last_update=excluded.last_update",
                        (self.symbol, tf, broker, server, "broker server time, not converted", now, now))
        return after - before

    def load(self, tf: str, start=None, end=None) -> pd.DataFrame:
        sql, params = "SELECT time, open, high, low, close, tick_volume, spread, real_volume FROM candles WHERE symbol=? AND tf=?", [self.symbol, tf]
        if start is not None:
            sql += " AND time>=?"
            params.append(pd.Timestamp(start).strftime(FMT))
        if end is not None:
            sql += " AND time<=?"
            params.append(pd.Timestamp(end).strftime(FMT))
        df = self.db.frame(sql + " ORDER BY time", params)
        df["time"] = pd.to_datetime(df["time"])
        return df

    def last_time(self, tf: str) -> Optional[pd.Timestamp]:
        r = self.db.query("SELECT MAX(time) AS t FROM candles WHERE symbol=? AND tf=?", (self.symbol, tf))[0]["t"]
        return pd.Timestamp(r) if r else None

    def first_time(self, tf: str) -> Optional[pd.Timestamp]:
        r = self.db.query("SELECT MIN(time) AS t FROM candles WHERE symbol=? AND tf=?", (self.symbol, tf))[0]["t"]
        return pd.Timestamp(r) if r else None

    def coverage(self) -> pd.DataFrame:
        """What is actually stored, per timeframe. Nothing is claimed that is not in the database."""
        df = self.db.frame("SELECT tf, COUNT(*) AS rows, MIN(time) AS first, MAX(time) AS last FROM candles WHERE symbol=? GROUP BY tf", (self.symbol,))
        if len(df):
            df["days"] = (pd.to_datetime(df["last"]) - pd.to_datetime(df["first"])).dt.days
            order = {"M1": 0, "M5": 1, "M15": 2, "M30": 3, "H1": 4, "H4": 5, "D1": 6}
            df = df.sort_values("tf", key=lambda s: s.map(order)).reset_index(drop=True)
        return df

    def fingerprint(self, tf: str, start=None, end=None) -> str:
        """Hash of the stored data, so a backtest can prove exactly which data it used."""
        df = self.load(tf, start, end)
        h = hashlib.sha256()
        h.update(f"{self.symbol}|{tf}|{len(df)}".encode())
        if len(df):
            h.update(np.ascontiguousarray(df[["open", "high", "low", "close"]].to_numpy(dtype="float64")).tobytes())
            h.update(str(df["time"].iloc[0]).encode() + str(df["time"].iloc[-1]).encode())
        return h.hexdigest()[:16]
