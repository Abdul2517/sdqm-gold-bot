"""
MetaTrader 5 adapter (Windows only, needs the terminal installed and logged in).
Every order path re-checks that the account is a DEMO account. Live trading is not possible through this class.
The MetaTrader5 module is imported lazily and can be replaced (mt5_module) so the logic is unit-tested with simulated responses.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional

import pandas as pd

from ..execution.safety import DemoGuard
from ..risk.sizing import Quote, SymbolSpec
from ..settings import LIVE_TRADING_ENABLED, Settings
from .api import AccountInfo, OrderResult, Position

_TF_NAMES = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
             "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1"}


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class MT5Broker:
    def __init__(self, settings: Settings, mt5_module=None, deviation: int = 30):
        if LIVE_TRADING_ENABLED:  # constant False; belt and braces
            raise RuntimeError("Live trading is not supported")
        self.settings, self._mt5, self.deviation = settings, mt5_module, deviation
        self.symbol: Optional[str] = None
        self.server_name = ""

    @property
    def mt5(self):
        if self._mt5 is None:
            try:
                import MetaTrader5 as mt5  # only exists on Windows with the package installed
            except ImportError as exc:
                raise RuntimeError("The MetaTrader5 Python package is not installed. It only exists for Windows: "
                                   "pip install MetaTrader5 (the MT5 terminal must also be installed and logged in).") from exc
            self._mt5 = mt5
        return self._mt5

    # ---------- connection ----------
    def connect(self) -> None:
        s, mt5 = self.settings, self.mt5
        kw = {}
        if s.mt5_path:
            kw["path"] = s.mt5_path
        if s.mt5_login:
            kw.update(login=s.mt5_login, password=s.mt5_password, server=s.mt5_server)
        if not mt5.initialize(**kw):
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        acc = mt5.account_info()
        if acc is None:
            raise RuntimeError("MT5 returned no account information. Is the terminal logged in?")
        DemoGuard.assert_demo(acc.trade_mode)
        self.server_name = getattr(acc, "server", "") or ""
        self.symbol = self._resolve_symbol(s.symbol)
        if not mt5.symbol_select(self.symbol, True):
            raise RuntimeError(f"Cannot select symbol {self.symbol}")

    def _resolve_symbol(self, name: str) -> str:
        mt5 = self.mt5
        if mt5.symbol_info(name) is not None:
            return name
        found = mt5.symbols_get(f"*{name}*") or []
        if not found:
            raise RuntimeError(f"Symbol {name} not found. Set SYMBOL in .env to your broker's exact name.")
        return found[0].name

    def shutdown(self) -> None:
        try:
            self.mt5.shutdown()
        except Exception:
            pass

    def is_connected(self) -> bool:
        try:
            ti = self.mt5.terminal_info()
            return bool(ti is not None and getattr(ti, "connected", False))
        except Exception:
            return False

    def reconnect(self) -> bool:
        self.shutdown()
        try:
            self.connect()
            return True
        except Exception:
            return False

    # ---------- account and symbol ----------
    def account(self) -> AccountInfo:
        a = self.mt5.account_info()
        if a is None:
            raise RuntimeError("no account information")
        return AccountInfo(int(a.login), getattr(a, "server", ""), float(a.equity), float(a.balance), int(a.trade_mode),
                           getattr(a, "currency", "USD"), int(getattr(a, "leverage", 0) or 0))

    def symbol_spec(self) -> SymbolSpec:
        i = self.mt5.symbol_info(self.symbol)
        if i is None:
            raise RuntimeError(f"no symbol information for {self.symbol}")
        tv = float(getattr(i, "trade_tick_value", 0) or 0)
        profit = float(getattr(i, "trade_tick_value_profit", 0) or tv)
        loss = float(getattr(i, "trade_tick_value_loss", 0) or tv)
        return SymbolSpec(tick_size=float(i.trade_tick_size), tick_value_profit=profit, tick_value_loss=loss,
                          contract_size=float(i.trade_contract_size), volume_min=float(i.volume_min),
                          volume_max=float(i.volume_max), volume_step=float(i.volume_step), digits=int(i.digits),
                          point=float(i.point), stops_level_points=int(getattr(i, "trade_stops_level", 0) or 0))

    def quote(self) -> Quote:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            raise RuntimeError("no tick available")
        return Quote(bid=float(t.bid), ask=float(t.ask))

    def server_time(self) -> datetime:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            raise RuntimeError("no tick available")
        return pd.Timestamp(int(t.time), unit="s").to_pydatetime()

    # ---------- market data ----------
    def _tf(self, tf: str) -> int:
        return getattr(self.mt5, _TF_NAMES[tf])

    @staticmethod
    def _frame(arr) -> Optional[pd.DataFrame]:
        if arr is None or len(arr) == 0:
            return None
        df = pd.DataFrame(arr)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        for col in ("spread", "real_volume", "tick_volume"):
            if col not in df.columns:
                df[col] = 0
        return df[["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"]]

    def rates(self, tf: str, count: int) -> Optional[pd.DataFrame]:
        """Latest CLOSED bars (the forming bar is excluded)."""
        return self._frame(self.mt5.copy_rates_from_pos(self.symbol, self._tf(tf), 1, count))

    def rates_range(self, tf: str, start: datetime, end: datetime) -> Optional[pd.DataFrame]:
        return self._frame(self.mt5.copy_rates_range(self.symbol, self._tf(tf), _utc(start), _utc(end)))

    # ---------- positions and orders ----------
    def positions(self) -> List[Position]:
        mt5 = self.mt5
        out = []
        for p in mt5.positions_get(symbol=self.symbol) or []:
            if p.magic != self.settings.magic:
                continue
            out.append(Position(int(p.ticket), "buy" if p.type == mt5.POSITION_TYPE_BUY else "sell", float(p.volume),
                                float(p.price_open), float(p.sl), float(p.tp), float(p.profit),
                                pd.Timestamp(int(p.time), unit="s").to_pydatetime() if getattr(p, "time", None) else None,
                                int(p.magic), getattr(p, "comment", "")))
        return out

    def _filling(self, info) -> int:
        mt5 = self.mt5
        if info.filling_mode & 2:
            return mt5.ORDER_FILLING_IOC
        if info.filling_mode & 1:
            return mt5.ORDER_FILLING_FOK
        return mt5.ORDER_FILLING_RETURN

    def _assert_demo_now(self) -> None:
        a = self.mt5.account_info()
        DemoGuard.assert_demo(None if a is None else a.trade_mode)

    def send_market_order(self, side: str, volume: float, sl: float, tp: float, comment: str = "") -> OrderResult:
        if sl is None or tp is None or sl <= 0 or tp <= 0:
            return OrderResult(False, -1, None, "refused: an order needs both stop-loss and take-profit")
        self._assert_demo_now()
        mt5 = self.mt5
        info = mt5.symbol_info(self.symbol)
        t = mt5.symbol_info_tick(self.symbol)
        if info is None or t is None:
            return OrderResult(False, -2, None, "no market data")
        buy = side == "buy"
        req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol, "volume": float(volume),
               "type": mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL, "price": t.ask if buy else t.bid,
               "sl": round(sl, info.digits), "tp": round(tp, info.digits), "deviation": self.deviation,
               "magic": self.settings.magic, "comment": comment[:30], "type_time": mt5.ORDER_TIME_GTC,
               "type_filling": self._filling(info)}
        res = mt5.order_send(req)
        if res is None:
            return OrderResult(False, -3, None, f"order_send returned nothing: {mt5.last_error()}")
        ok = res.retcode == mt5.TRADE_RETCODE_DONE
        return OrderResult(ok, int(res.retcode), int(res.order) if ok else None, getattr(res, "comment", ""),
                           getattr(res, "price", None))

    def modify_levels(self, ticket: int, sl: float, tp: float) -> bool:
        self._assert_demo_now()
        mt5 = self.mt5
        info = mt5.symbol_info(self.symbol)
        res = mt5.order_send({"action": mt5.TRADE_ACTION_SLTP, "symbol": self.symbol, "position": ticket,
                              "sl": round(sl, info.digits), "tp": round(tp, info.digits), "magic": self.settings.magic})
        return res is not None and res.retcode == mt5.TRADE_RETCODE_DONE

    def close_position(self, ticket: int) -> OrderResult:
        self._assert_demo_now()
        mt5 = self.mt5
        pos = mt5.positions_get(ticket=ticket) or []
        if not pos:
            return OrderResult(False, -4, None, "position not found")
        p, info, t = pos[0], mt5.symbol_info(self.symbol), mt5.symbol_info_tick(self.symbol)
        buy = p.type == mt5.POSITION_TYPE_BUY
        res = mt5.order_send({"action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol, "volume": p.volume,
                              "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY, "position": ticket,
                              "price": t.bid if buy else t.ask, "deviation": self.deviation, "magic": self.settings.magic,
                              "comment": "protective close", "type_time": mt5.ORDER_TIME_GTC,
                              "type_filling": self._filling(info)})
        ok = res is not None and res.retcode == mt5.TRADE_RETCODE_DONE
        return OrderResult(ok, int(res.retcode) if res else -3, ticket if ok else None, getattr(res, "comment", ""))

    def deals_since(self, since: datetime) -> List[dict]:
        mt5 = self.mt5
        until = self.server_time() + timedelta(days=1)
        out = []
        for d in mt5.history_deals_get(_utc(since), _utc(until)) or []:
            if d.magic == self.settings.magic and d.symbol == self.symbol and d.entry == mt5.DEAL_ENTRY_OUT:
                out.append({"ticket": int(d.ticket), "position_id": int(d.position_id),
                            "time": pd.Timestamp(int(d.time), unit="s").to_pydatetime(),
                            "profit": float(d.profit + d.commission + d.swap), "price": float(d.price),
                            "comment": getattr(d, "comment", "")})
        return out
