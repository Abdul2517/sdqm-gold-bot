"""Simulated broker for tests and offline runs. It never touches MetaTrader and records every order it is asked to send."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pandas as pd

from ..execution.safety import DemoGuard
from ..risk.sizing import Quote, SymbolSpec
from .api import AccountInfo, OrderResult, Position

GOLD_SPEC = SymbolSpec(tick_size=0.001, tick_value_profit=0.1, tick_value_loss=0.1, contract_size=100, volume_min=0.01,
                       volume_max=200, volume_step=0.01, digits=3, point=0.001, stops_level_points=50)


class FakeBroker:
    server_name = "FakeServer-Demo"
    symbol = "XAUUSD"

    def __init__(self, spec: SymbolSpec = GOLD_SPEC, equity: float = 10_000.0, trade_mode: int = 0,
                 bid: float = 4000.0, ask: float = 4000.2, now: Optional[datetime] = None, magic: int = 770011):
        self.spec, self._equity, self.trade_mode = spec, equity, trade_mode
        self._quote, self.now, self.magic = Quote(bid, ask), now or datetime(2026, 11, 5, 10, 0), magic
        self.connected, self.connect_calls, self.reconnect_calls = True, 0, 0
        self.reconnect_ok = True
        self.frames: Dict[str, pd.DataFrame] = {}      # tf -> closed bars (rates() returns the tail)
        self.history: Dict[str, pd.DataFrame] = {}     # tf -> full history (rates_range() filters it)
        self._positions: List[Position] = []
        self.orders: List[dict] = []                   # every order request received
        self.accept_orders, self.drop_levels, self.retcode_on_reject = True, False, 10006
        self.modify_calls: List[tuple] = []
        self.modify_ok = True
        self.deals: List[dict] = []
        self.close_calls: List[int] = []
        self._ticket = 1000

    # connection
    def connect(self) -> None:
        self.connect_calls += 1
        DemoGuard.assert_demo(self.trade_mode)

    def shutdown(self) -> None:
        self.connected = False

    def is_connected(self) -> bool:
        return self.connected

    def reconnect(self) -> bool:
        self.reconnect_calls += 1
        self.connected = self.reconnect_ok
        return self.connected

    # info
    def account(self) -> AccountInfo:
        return AccountInfo(123456, self.server_name, self._equity, self._equity, self.trade_mode)

    def set_equity(self, value: float) -> None:
        self._equity = value

    def symbol_spec(self) -> SymbolSpec:
        return self.spec

    def quote(self) -> Quote:
        return self._quote

    def set_quote(self, bid: float, ask: float) -> None:
        self._quote = Quote(bid, ask)

    def server_time(self) -> datetime:
        return self.now

    # data
    def rates(self, tf: str, count: int):
        df = self.frames.get(tf)
        return None if df is None else df.tail(count).reset_index(drop=True)

    def rates_range(self, tf: str, start: datetime, end: datetime):
        df = self.history.get(tf)
        if df is None:
            return None
        m = (df["time"] >= pd.Timestamp(start)) & (df["time"] <= pd.Timestamp(end))
        out = df[m].reset_index(drop=True)
        return out if len(out) else None

    # trading
    def positions(self) -> List[Position]:
        return list(self._positions)

    def add_position(self, **kw) -> Position:
        self._ticket += 1
        p = Position(ticket=kw.get("ticket", self._ticket), side=kw.get("side", "buy"), volume=kw.get("volume", 0.1),
                     price_open=kw.get("price_open", 4000.0), sl=kw.get("sl", 3990.0), tp=kw.get("tp", 4020.0),
                     profit=kw.get("profit", 0.0), magic=self.magic)
        self._positions.append(p)
        return p

    def send_market_order(self, side: str, volume: float, sl: float, tp: float, comment: str = "") -> OrderResult:
        if sl is None or tp is None or sl <= 0 or tp <= 0:
            return OrderResult(False, -1, None, "refused: an order needs both stop-loss and take-profit")
        DemoGuard.assert_demo(self.trade_mode)
        self.orders.append({"side": side, "volume": volume, "sl": sl, "tp": tp, "comment": comment})
        if not self.accept_orders:
            return OrderResult(False, self.retcode_on_reject, None, "rejected")
        self._ticket += 1
        price = self._quote.ask if side == "buy" else self._quote.bid
        self._positions.append(Position(self._ticket, side, volume, price, 0.0 if self.drop_levels else sl,
                                        0.0 if self.drop_levels else tp, 0.0, self.now, self.magic, comment))
        return OrderResult(True, 10009, self._ticket, "done", price)

    def modify_levels(self, ticket: int, sl: float, tp: float) -> bool:
        self.modify_calls.append((ticket, sl, tp))
        if not self.modify_ok:
            return False
        for i, p in enumerate(self._positions):
            if p.ticket == ticket:
                self._positions[i] = Position(p.ticket, p.side, p.volume, p.price_open, sl, tp, p.profit, p.time, p.magic, p.comment)
                return True
        return False

    def close_position(self, ticket: int) -> OrderResult:
        self.close_calls.append(ticket)
        self._positions = [p for p in self._positions if p.ticket != ticket]
        return OrderResult(True, 10009, ticket, "closed")

    def deals_since(self, since: datetime) -> List[dict]:
        return list(self.deals)
