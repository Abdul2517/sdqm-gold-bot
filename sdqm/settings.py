"""
Settings come from environment variables and an optional .env file. Credentials never live in source code.

Live trading is not a setting. LIVE_TRADING_ENABLED is a constant and nothing in this code base can switch it on.
The risk limits below can be made stricter but not looser than your Master Plan.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional

LIVE_TRADING_ENABLED = False

_TRUE = {"1", "true", "yes", "on"}


class SettingsError(ValueError):
    pass


def parse_env_file(path: str) -> Dict[str, str]:
    """Minimal .env reader: KEY=VALUE per line, '#' comments, optional quotes."""
    values: Dict[str, str] = {}
    if not path or not os.path.exists(path):
        return values
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            values[key.strip()] = val
    return values


@dataclass(frozen=True)
class Settings:
    mt5_login: Optional[int] = None
    mt5_password: Optional[str] = field(default=None, repr=False)
    mt5_server: Optional[str] = None
    mt5_path: Optional[str] = None
    symbol: str = "XAUUSD"
    magic: int = 770011
    risk_per_trade_pct: float = 1.0        # Master Plan: strict 1% (can be lowered, never raised)
    min_reward_risk: float = 2.0           # Master Plan: minimum 1:2 (can be raised, never lowered)
    max_daily_loss_pct: float = 2.0        # Master Plan: 2% (can be lowered, never raised)
    max_open_positions: int = 1            # Master Plan: one open position
    slippage_estimate: float = 0.05        # adverse price units on entry and stop. An estimate: to be measured from demo fills
    commission_per_lot: float = 0.0        # round-turn, account currency per 1.0 lot. UNVERIFIED: read it from your account
    max_spread_price: float = 0.40         # do not open a trade when the spread is wider than this (gold: 0.40 = 400 points)
    max_trades_per_day: int = 4            # a cap, never a target (Master Plan: 3 to 4 only when valid setups exist)
    day_reset_hour: int = 0                # broker server hour when the trading day resets (U16 unresolved: default is server midnight)
    data_dir: str = "data"
    log_dir: str = "logs"
    state_dir: str = "state"
    db_path: str = "data/sdqm.db"
    confirmations_dir: str = "confirmations"
    emergency_stop_path: str = "EMERGENCY_STOP"

    @property
    def status_path(self) -> str:
        return os.path.join(self.state_dir, "status.json")

    @property
    def audit_path(self) -> str:
        return os.path.join(self.log_dir, "audit.jsonl")

    @property
    def confirmations_path(self) -> str:
        return os.path.join(self.confirmations_dir, "version_a_confirmed.json")

    @property
    def approvals_path(self) -> str:
        return os.path.join(self.confirmations_dir, "approvals.json")

    def __post_init__(self):
        if not (0 < self.risk_per_trade_pct <= 1.0):
            raise SettingsError("risk_per_trade_pct must be above 0 and at most 1.0 (Master Plan: strict 1%)")
        if self.min_reward_risk < 2.0:
            raise SettingsError("min_reward_risk cannot be below 2.0 (Master Plan: minimum 1:2)")
        if not (0 < self.max_daily_loss_pct <= 2.0):
            raise SettingsError("max_daily_loss_pct must be above 0 and at most 2.0 (Master Plan)")
        if self.max_open_positions != 1:
            raise SettingsError("max_open_positions must be 1 (Master Plan: one open position at a time)")
        if self.slippage_estimate < 0 or self.commission_per_lot < 0:
            raise SettingsError("slippage_estimate and commission_per_lot cannot be negative")
        if self.max_spread_price <= 0:
            raise SettingsError("max_spread_price must be positive")
        if not (1 <= self.max_trades_per_day <= 4):
            raise SettingsError("max_trades_per_day must be 1 to 4")
        if not (0 <= self.day_reset_hour <= 23):
            raise SettingsError("day_reset_hour must be 0 to 23")


def _num(env: Mapping[str, str], key: str, cast, default):
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return cast(raw)
    except ValueError as exc:
        raise SettingsError(f"{key} must be a number, got {raw!r}") from exc


def load_settings(env_path: str = ".env", environ: Optional[Mapping[str, str]] = None) -> Settings:
    env: Dict[str, str] = dict(parse_env_file(env_path))
    env.update(os.environ if environ is None else environ)  # real environment variables win over the file
    for key in ("ALLOW_LIVE", "LIVE_TRADING"):
        if str(env.get(key, "")).strip().lower() in _TRUE:
            raise SettingsError("Live trading is not supported by this project. Remove " + key + " from the environment.")
    d = Settings()
    return Settings(
        mt5_login=_num(env, "MT5_LOGIN", int, d.mt5_login),
        mt5_password=env.get("MT5_PASSWORD") or None,
        mt5_server=env.get("MT5_SERVER") or None,
        mt5_path=env.get("MT5_PATH") or None,
        symbol=env.get("SYMBOL") or d.symbol,
        magic=_num(env, "MAGIC", int, d.magic),
        risk_per_trade_pct=_num(env, "RISK_PER_TRADE_PCT", float, d.risk_per_trade_pct),
        min_reward_risk=_num(env, "MIN_REWARD_RISK", float, d.min_reward_risk),
        max_daily_loss_pct=_num(env, "MAX_DAILY_LOSS_PCT", float, d.max_daily_loss_pct),
        slippage_estimate=_num(env, "SLIPPAGE_ESTIMATE", float, d.slippage_estimate),
        commission_per_lot=_num(env, "COMMISSION_PER_LOT", float, d.commission_per_lot),
        max_spread_price=_num(env, "MAX_SPREAD_PRICE", float, d.max_spread_price),
        max_trades_per_day=_num(env, "MAX_TRADES_PER_DAY", int, d.max_trades_per_day),
        day_reset_hour=_num(env, "DAY_RESET_HOUR", int, d.day_reset_hour),
        data_dir=env.get("DATA_DIR") or d.data_dir,
        log_dir=env.get("LOG_DIR") or d.log_dir,
        state_dir=env.get("STATE_DIR") or d.state_dir,
        db_path=env.get("DB_PATH") or d.db_path,
        confirmations_dir=env.get("CONFIRMATIONS_DIR") or d.confirmations_dir,
        emergency_stop_path=env.get("EMERGENCY_STOP_PATH") or d.emergency_stop_path,
    )
