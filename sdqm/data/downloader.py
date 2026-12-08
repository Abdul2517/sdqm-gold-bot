"""Pulls as much history as the broker provides, in chunks, and supports incremental updates."""
from __future__ import annotations

from datetime import timedelta
from typing import Dict, Iterable, Optional

import pandas as pd

from .store import CandleStore
from ..indicators_tf import TF_SECONDS


class HistoryDownloader:
    def __init__(self, broker, store: CandleStore, chunk_days: int = 30, max_empty_chunks: int = 3, max_days: int = 3650):
        self.broker, self.store = broker, store
        self.chunk_days, self.max_empty, self.max_days = chunk_days, max_empty_chunks, max_days

    def download(self, tf: str, start: Optional[pd.Timestamp] = None, end: Optional[pd.Timestamp] = None,
                 progress=None) -> Dict:
        """Walks backwards from `end` until the broker has nothing more (or `start` is reached).
        If data already exists and no start is given, only the new part is fetched (with a small overlap)."""
        end = pd.Timestamp(end) if end is not None else pd.Timestamp(self.broker.server_time())
        incremental = start is None and self.store.last_time(tf) is not None
        if incremental:
            start = self.store.last_time(tf) - pd.Timedelta(seconds=TF_SECONDS[tf] * 3)
        added, chunks, empty, cursor_end = 0, 0, 0, end
        spent = timedelta(0)
        server = getattr(self.broker, "server_name", "") or ""
        while True:
            cursor_start = cursor_end - timedelta(days=self.chunk_days)
            if start is not None and cursor_start < pd.Timestamp(start):
                cursor_start = pd.Timestamp(start)
            df = self.broker.rates_range(tf, cursor_start.to_pydatetime(), cursor_end.to_pydatetime())
            chunks += 1
            if df is None or len(df) == 0:
                empty += 1
            else:
                empty = 0
                added += self.store.upsert(tf, df, broker="MT5", server=server)
            if progress:
                progress(tf, chunks, added)
            spent += cursor_end - cursor_start
            if (start is not None and cursor_start <= pd.Timestamp(start)) or empty >= self.max_empty or spent.days >= self.max_days:
                break
            cursor_end = cursor_start
        first, last = self.store.first_time(tf), self.store.last_time(tf)
        return {"tf": tf, "rows_added": added, "chunks": chunks, "first": first, "last": last, "incremental": incremental}

    def download_all(self, tfs: Iterable[str], progress=None) -> Dict[str, Dict]:
        return {tf: self.download(tf, progress=progress) for tf in tfs}
