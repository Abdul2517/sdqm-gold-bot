"""
Version B: the EXPERIMENTAL research version (the loosened rules found while testing). It wraps the original working code
(strategy.py) with a FIXED parameter set that is defined here, so editing config.py can never change Version B silently.
Version B is never transferred into Version A. Its results are always labelled experimental.
"""
from __future__ import annotations

import dataclasses
from typing import Dict, FrozenSet, Optional, Tuple

import pandas as pd

from .base import Evaluation, StrategySignal

VERSION_B_PARAMS: Dict[str, object] = dict(
    zone_tfs=["H1", "H4"], entry_tf="M15", divergence_tfs=["M15", "H1", "H4"], bars=500,
    zone_min_candles=2, solid_body_ratio=0.5, zone_max_age_bars=250, require_sr_near=True, sr_tolerance_atr=1.0,
    use_flipped_zones=True, swing_lookback=2, qm_zone_overshoot_atr=4.0, qm_touch_tolerance_atr=0.8,
    max_bars_after_break=80, min_leg_atr=0.5, require_divergence=False, divergence_indicator="rsi", divergence_period=14,
    divergence_mode="classic", fib_min=0.0, sl_buffer_atr=0.3, min_rr=1.5, fallback_rr=2.0)

VERSION_B2_PARAMS: Dict[str, object] = {**VERSION_B_PARAMS, "fallback_rr": 2.2}
VERSION_B2_DIFFERENCES = [("Fallback target (used when no opposing zone lies ahead)", "2.0R", "2.2R, so it can still reach 1:2 after spread and slippage")]

VERSION_B_MANAGEMENT = {"breakeven_at_r": 1.0}     # experimental trade management, not in your document
VERSION_B_SESSION = (7, 20)                        # experimental session window (broker server hours), not in your document

# (setting, Version A, Version B). "UNRESOLVED" means your document does not define it.
VERSION_B_DIFFERENCES = [
    ("Zone size", "4 to 5 solid candles", "2 candles"),
    ("Solid candle", "UNRESOLVED (U1)", "body at least 50% of the candle range"),
    ("Swing points", "UNRESOLVED (U5)", "2 candles on each side"),
    ("Zone reach / age / window", "UNRESOLVED (U3, U4)", "4 ATR, 250 bars, 80-bar window after the break"),
    ("Close beyond the QM level", "UNRESOLVED (U6)", "required"),
    ("Divergence", "required, indicator UNRESOLVED (U7, U8)", "off"),
    ("Fibonacci", "required, levels UNRESOLVED (U9)", "no depth required"),
    ("Domain Break", "required, UNRESOLVED (U10)", "not used"),
    ("Entry", "UNRESOLVED (U9, U11)", "market order after a rejection candle on M15"),
    ("Stop loss", "UNRESOLVED (U12)", "beyond the QM extreme plus 0.3 ATR"),
    ("Take profit", "opposing zone, edge UNRESOLVED (U13)", "nearest opposing zone, else 2R"),
    ("Trade management", "UNRESOLVED (U14)", "breakeven at +1R"),
    ("Sessions", "UNRESOLVED (U15)", "07:00 to 20:00 broker server time"),
]


def _legacy():
    try:
        import config as legacy_config
        import strategy as legacy_strategy
    except ImportError as exc:  # pragma: no cover - only if the original files were removed
        raise RuntimeError("Version B uses the original project files (strategy.py, config.py, indicators.py). "
                           "Keep them in the project folder.") from exc
    return legacy_strategy, legacy_config


class VersionBStrategy:
    version = "B"
    experimental = True

    def __init__(self, overrides: Optional[dict] = None, version: str = "B"):
        """overrides is for research and tests only. It never reads values from the old config.py.
        version "B2" is the experimental variant with a 2.2R fallback target; everything else is identical to B."""
        if version not in ("B", "B2"):
            raise ValueError("version must be B or B2")
        self._legacy_strategy, legacy_config = _legacy()
        self.version = version
        self.params = {**(VERSION_B2_PARAMS if version == "B2" else VERSION_B_PARAMS), **(overrides or {})}
        self.config = dataclasses.replace(legacy_config.Config(), **self.params)

    def required_timeframes(self) -> Tuple[str, ...]:
        return tuple(sorted(set(self.config.zone_tfs + [self.config.entry_tf] + self.config.divergence_tfs)))

    def describe(self) -> dict:
        d = {"version": self.version, "name": "Experimental (research only)", "experimental": True, "parameters": dict(self.params),
             "management": dict(VERSION_B_MANAGEMENT), "session": VERSION_B_SESSION,
             "differences_from_A": [{"setting": s, "A": a, "B": b} for s, a, b in VERSION_B_DIFFERENCES]}
        if self.version == "B2":
            d["differences_from_B"] = [{"setting": s, "B": a, "B2": b} for s, a, b in VERSION_B2_DIFFERENCES]
        return d

    def evaluate(self, data: Dict[str, pd.DataFrame], seen: FrozenSet[str] = frozenset()) -> Evaluation:
        missing = [tf for tf in self.required_timeframes() if tf not in data or len(data[tf]) == 0]
        if missing:
            return Evaluation(self.version, "blocked", [], [f"missing candle data for {', '.join(missing)}"], experimental=True)
        results = self._legacy_strategy.scan(data, self.config, set(seen))
        signals, notes = [], []
        for sig, note in results:
            if sig is None:
                notes.append(note)
                continue
            signals.append(StrategySignal(self.version, sig.side, float(sig.entry), float(sig.sl), float(sig.tp), sig.setup_id,
                                          sig.zone_tf, {**sig.info, "experimental": True, "legacy_rr": sig.rr}))
        return Evaluation(self.version, "signal" if signals else "no_setup", signals, notes, experimental=True)
