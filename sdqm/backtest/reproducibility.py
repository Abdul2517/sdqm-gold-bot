"""A run is identified by its configuration plus a fingerprint of the exact data it used."""
from __future__ import annotations

import hashlib
import json
from typing import Dict

import numpy as np
import pandas as pd


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()[:16]


def data_fingerprint(data: Dict[str, pd.DataFrame]) -> str:
    h = hashlib.sha256()
    for tf in sorted(data):
        df = data[tf]
        h.update(f"{tf}|{len(df)}".encode())
        if len(df):
            h.update(np.ascontiguousarray(df[["open", "high", "low", "close"]].to_numpy(dtype="float64")).tobytes())
            h.update(str(df["time"].iloc[0]).encode() + str(df["time"].iloc[-1]).encode())
            if "spread" in df.columns:
                h.update(np.ascontiguousarray(df["spread"].to_numpy(dtype="float64")).tobytes())
    return h.hexdigest()[:16]
