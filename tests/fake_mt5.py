"""A stand-in for the MetaTrader5 module with simulated responses, used to test the adapter without MetaTrader."""
from types import SimpleNamespace

import numpy as np

RATE_DTYPE = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"),
              ("spread", "i4"), ("real_volume", "i8")]


class FakeMT5:
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30, TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = 1, 5, 15, 30, 16385, 16388, 16408
    ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_TRADE_MODE_CONTEST, ACCOUNT_TRADE_MODE_REAL = 0, 1, 2
    TRADE_ACTION_DEAL, TRADE_ACTION_SLTP = 1, 6
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    TRADE_RETCODE_DONE = 10009
    POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1
    DEAL_ENTRY_OUT = 1

    def __init__(self, trade_mode=0, symbol="XAUUSD", filling_mode=2, init_ok=True, retcode=10009):
        self.trade_mode, self.symbol, self.filling_mode, self.init_ok, self.retcode = trade_mode, symbol, filling_mode, init_ok, retcode
        self.connected, self.requests, self.init_kwargs, self.positions = True, [], None, []
        self.bars = np.array([(1_700_000_000 + i * 900, 4000 + i, 4001 + i, 3999 + i, 4000.5 + i, 100, 20, 0)
                              for i in range(300)], dtype=RATE_DTYPE)

    def initialize(self, **kw):
        self.init_kwargs = kw
        return self.init_ok

    def shutdown(self):
        self.connected = False

    def last_error(self):
        return (1, "simulated error")

    def terminal_info(self):
        return SimpleNamespace(connected=self.connected)

    def account_info(self):
        return SimpleNamespace(login=123, server="Exness-Trial", equity=10_000.0, balance=10_000.0, trade_mode=self.trade_mode,
                               currency="USD", leverage=2000)

    def symbol_info(self, name):
        if name != self.symbol:
            return None
        return SimpleNamespace(name=name, trade_tick_size=0.001, trade_tick_value=0.1, trade_tick_value_profit=0.1,
                               trade_tick_value_loss=0.1, trade_contract_size=100.0, volume_min=0.01, volume_max=200.0,
                               volume_step=0.01, digits=3, point=0.001, trade_stops_level=50, filling_mode=self.filling_mode)

    def symbols_get(self, pattern):
        return [SimpleNamespace(name=self.symbol)] if "XAU" in pattern else []

    def symbol_select(self, name, flag):
        return name == self.symbol

    def symbol_info_tick(self, name):
        return SimpleNamespace(bid=4000.0, ask=4000.2, time=1_700_090_000)

    def copy_rates_from_pos(self, sym, tf, pos, count):
        return self.bars[-(count + pos):len(self.bars) - pos] if pos else self.bars[-count:]

    def copy_rates_range(self, sym, tf, start, end):
        s, e = int(start.timestamp()), int(end.timestamp())
        out = self.bars[(self.bars["time"] >= s) & (self.bars["time"] <= e)]
        return out if len(out) else None

    def positions_get(self, symbol=None, ticket=None):
        ps = [p for p in self.positions if ticket is None or p.ticket == ticket]
        return ps or None

    def order_send(self, req):
        self.requests.append(req)
        if req["action"] == self.TRADE_ACTION_DEAL and "position" not in req and self.retcode == 10009:
            self.positions.append(SimpleNamespace(ticket=777, type=req["type"], volume=req["volume"], price_open=req["price"],
                                                  sl=req["sl"], tp=req["tp"], profit=0.0, time=1_700_090_000, magic=req["magic"],
                                                  comment=req["comment"]))
        return SimpleNamespace(retcode=self.retcode, order=777, comment="simulated", price=req.get("price"))

    def history_deals_get(self, a, b):
        return [SimpleNamespace(ticket=1, position_id=777, time=1_700_090_500, profit=-10.0, commission=-0.5, swap=0.0,
                                price=3990.0, comment="sl", magic=770011, symbol="XAUUSD", entry=1)]
