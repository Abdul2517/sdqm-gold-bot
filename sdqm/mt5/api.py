"""The broker interface the rest of the project depends on. MT5Broker implements it for Exness MT5; FakeBroker for tests."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Protocol

import pandas as pd

from ..risk.sizing import Quote, SymbolSpec


@dataclass(frozen=True)
class AccountInfo:
    login: int
    server: str
    equity: float
    balance: float
    trade_mode: int
    currency: str = "USD"
    leverage: int = 0


@dataclass(frozen=True)
class Position:
    ticket: int
    side: str
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float
    time: Optional[datetime] = None
    magic: int = 0
    comment: str = ""


@dataclass(frozen=True)
class OrderResult:
    ok: bool
    retcode: int
    ticket: Optional[int] = None
    comment: str = ""
    price: Optional[float] = None


class BrokerAPI(Protocol):
    server_name: str

    def connect(self) -> None: ...
    def shutdown(self) -> None: ...
    def is_connected(self) -> bool: ...
    def reconnect(self) -> bool: ...
    def account(self) -> AccountInfo: ...
    def symbol_spec(self) -> SymbolSpec: ...
    def quote(self) -> Quote: ...
    def server_time(self) -> datetime: ...
    def rates(self, tf: str, count: int) -> Optional[pd.DataFrame]: ...
    def rates_range(self, tf: str, start: datetime, end: datetime) -> Optional[pd.DataFrame]: ...
    def positions(self) -> List[Position]: ...
    def send_market_order(self, side: str, volume: float, sl: float, tp: float, comment: str = "") -> OrderResult: ...
    def modify_levels(self, ticket: int, sl: float, tp: float) -> bool: ...
    def close_position(self, ticket: int) -> OrderResult: ...
    def deals_since(self, since: datetime) -> List[dict]: ...
