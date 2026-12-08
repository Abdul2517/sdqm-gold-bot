"""Historical data validation: duplicates, ordering, impossible candles, and gaps (market closures are told apart from real holes)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

import pandas as pd

from ..indicators_tf import TF_SECONDS


@dataclass
class QualityReport:
    tf: str
    rows: int = 0
    duplicates: int = 0
    non_monotonic: int = 0
    invalid_ohlc: int = 0
    gaps: List[dict] = field(default_factory=list)

    @property
    def unexplained_gaps(self) -> List[dict]:
        return [g for g in self.gaps if g["kind"] == "unexplained"]

    @property
    def ok(self) -> bool:
        """Structural integrity only. Gaps are reported separately because brokers have holidays and outages."""
        return self.duplicates == 0 and self.non_monotonic == 0 and self.invalid_ohlc == 0

    def summary(self) -> dict:
        kinds = {}
        for g in self.gaps:
            kinds[g["kind"]] = kinds.get(g["kind"], 0) + 1
        return {"tf": self.tf, "rows": self.rows, "duplicates": self.duplicates, "non_monotonic": self.non_monotonic,
                "invalid_ohlc": self.invalid_ohlc, "gaps": kinds, "structurally_ok": self.ok}


def _classify(start: pd.Timestamp, end: pd.Timestamp) -> str:
    """start = last bar before the gap, end = first bar after it."""
    days = pd.date_range(start.normalize(), end.normalize(), freq="D")
    if any(d.weekday() in (5, 6) for d in days):
        return "weekend"
    if (end - start) <= pd.Timedelta(hours=3) and 20 <= start.hour <= 23:
        return "daily_break"
    return "unexplained"


def validate_candles(df: pd.DataFrame, tf: str) -> QualityReport:
    rep = QualityReport(tf=tf, rows=len(df))
    if len(df) == 0:
        return rep
    t = pd.to_datetime(df["time"]).reset_index(drop=True)
    rep.duplicates = int(t.duplicated().sum())
    rep.non_monotonic = int((t.diff().dropna() < pd.Timedelta(0)).sum())
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    bad = (h < l) | (o > h) | (o < l) | (c > h) | (c < l) | (l <= 0)
    rep.invalid_ohlc = int(bad.sum())
    step = pd.Timedelta(seconds=TF_SECONDS[tf])
    ts = t.drop_duplicates().sort_values().reset_index(drop=True)
    diffs = ts.diff()
    for i in diffs[diffs > step].index:
        start, end = ts[i - 1], ts[i]
        rep.gaps.append({"start": start, "end": end, "missing_bars": int((end - start) / step) - 1, "kind": _classify(start, end)})
    return rep
