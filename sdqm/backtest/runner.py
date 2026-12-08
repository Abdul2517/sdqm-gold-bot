"""Backtests from the stored history. Used by the command line and by the dashboard, so both do exactly the same thing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from ..data.spec_store import load_spec
from ..risk.sizing import SymbolSpec
from ..settings import Settings
from ..strategies import VersionAStrategy, VersionBStrategy
from ..versions import load_json
from .engine import BacktestConfig, BacktestResult, Backtester, save_result

ASSUMED_GOLD_SPEC = SymbolSpec(tick_size=0.001, tick_value_profit=0.1, tick_value_loss=0.1, contract_size=100.0, volume_min=0.01,
                               volume_max=200.0, volume_step=0.01, digits=3, point=0.001, stops_level_points=0)


class BacktestSetupError(RuntimeError):
    """Something needed for an honest backtest is missing (data or contract specification)."""


def make_strategy(version: str, settings: Settings):
    if version == "A":
        return VersionAStrategy(load_json(settings.confirmations_path))
    return VersionBStrategy(version=version)


def make_config(version: str, settings: Settings, entry_tf: str = "M15", equity: float = 10_000.0, start=None, end=None) -> BacktestConfig:
    return BacktestConfig.for_version(version, symbol=settings.symbol, entry_tf=entry_tf, initial_equity=equity,
                                      risk_pct=settings.risk_per_trade_pct, min_rr=settings.min_reward_risk,
                                      daily_max_loss_pct=settings.max_daily_loss_pct, day_reset_hour=settings.day_reset_hour,
                                      max_trades_per_day=settings.max_trades_per_day, max_spread_price=settings.max_spread_price,
                                      slippage=settings.slippage_estimate, commission_per_lot=settings.commission_per_lot,
                                      start=start, end=end)


def load_inputs(db, store, settings: Settings, strategy, entry_tf: str, assume_spec: bool = False):
    """Returns (data, spec, spec_note). Raises BacktestSetupError with an actionable message."""
    tfs = sorted(set(strategy.required_timeframes()) | {entry_tf})
    data, missing = {}, []
    for tf in tfs:
        df = store.load(tf)
        (data.__setitem__(tf, df) if len(df) else missing.append(tf))
    if missing:
        raise BacktestSetupError(f"No stored candles for {', '.join(missing)}. Run:  python -m sdqm download --tfs {' '.join(missing)}")
    spec = load_spec(db, settings.symbol)
    if spec:
        return data, spec, ""
    if assume_spec:
        return data, ASSUMED_GOLD_SPEC, "symbol specification ASSUMED (typical gold numbers), not read from the broker"
    raise BacktestSetupError("The broker's symbol specification has not been downloaded. Run `python -m sdqm download` first, "
                             "or add --assume-gold-spec.")


def run_from_store(db, store, settings: Settings, version: str, entry_tf: str = "M15", equity: float = 10_000.0, start=None,
                   end=None, label: str = "", assume_spec: bool = False,
                   progress: Optional[Callable[[int, int], None]] = None) -> BacktestResult:
    strategy = make_strategy(version, settings)
    data, spec, note = load_inputs(db, store, settings, strategy, entry_tf, assume_spec)
    res = Backtester(strategy, data, spec, make_config(version, settings, entry_tf, equity, start, end), progress).run(label)
    if note:
        res.notes.append(note)
    save_result(db, res)
    return res
