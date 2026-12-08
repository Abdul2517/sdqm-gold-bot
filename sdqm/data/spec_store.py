"""Keeps the broker's symbol specification next to the data, so offline backtests use the real contract numbers."""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..db.database import Database
from ..risk.sizing import SymbolSpec


def save_spec(db: Database, symbol: str, spec: SymbolSpec, server: str = "") -> None:
    db.set_meta(f"symbol_spec:{symbol}", {"spec": dataclasses.asdict(spec), "server": server})


def load_spec(db: Database, symbol: str) -> Optional[SymbolSpec]:
    raw = db.get_meta(f"symbol_spec:{symbol}")
    return SymbolSpec(**raw["spec"]) if raw else None
