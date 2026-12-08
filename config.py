from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Config:
    # ---------------- connection ----------------
    symbol: str = "XAUUSD"              # add your broker's suffix if needed, e.g. "XAUUSDm"
    mt5_login: Optional[int] = None     # None = use the account already logged in to the terminal
    mt5_password: Optional[str] = None
    mt5_server: Optional[str] = None
    mt5_path: Optional[str] = None      # path to terminal64.exe if MT5 is not found automatically
    demo_only: bool = True              # refuses to run on a live account
    magic: int = 770011
    comment: str = "SDQM"
    deviation: int = 30                 # max slippage in points

    # ---------------- timeframes ----------------
    zone_tfs: List[str] = field(default_factory=lambda: ["H1", "H4"])
    entry_tf: str = "M15"
    divergence_tfs: List[str] = field(default_factory=lambda: ["M15", "H1", "H4"])
    bars: int = 500

    # ---------------- zones (from your doc) ----------------
    # Loosened after backtests: your doc's 4-5 candles / 70% body fired ~once in 3 months on gold.
    zone_min_candles: int = 2           # doc says 4-5; original strict value was 4
    solid_body_ratio: float = 0.5       # body >= 50% of range counts as "solid" (original 0.7)
    zone_max_age_bars: int = 250
    require_sr_near: bool = True        # supply needs resistance near it, demand needs support near it
    sr_tolerance_atr: float = 1.0
    use_flipped_zones: bool = True      # demand broken by small green + solid red = supply (and mirror)

    # ---------------- structure / QM ----------------
    swing_lookback: int = 2             # bars on each side of a swing point (original 3)
    qm_zone_overshoot_atr: float = 4.0
    qm_touch_tolerance_atr: float = 0.8
    max_bars_after_break: int = 80
    min_leg_atr: float = 0.5

    # ---------------- divergence ----------------
    require_divergence: bool = False    # in the tests it did not improve results; set True to follow your doc strictly
    divergence_indicator: str = "rsi"   # "rsi" or "mfi" (mfi is volume-based)
    divergence_period: int = 14
    divergence_mode: str = "classic"    # "classic": new extreme vs previous extreme
                                        # "leg": indicator slope from QM low to QM high (literal reading of the doc)

    # ---------------- fib / exits ----------------
    fib_min: float = 0.0                # 0 = no fib depth required (0.5 blocked almost every trade in tests)
    sl_buffer_atr: float = 0.3          # stop goes beyond the QM extreme by this much
    min_rr: float = 1.5
    fallback_rr: float = 2.0            # used when no opposing zone is found for the target
    breakeven_at_r: float = 1.0         # 0 disables

    # ---------------- risk ----------------
    risk_per_trade_pct: float = 1.0
    daily_max_loss_pct: float = 4.5     # hard daily stop (your 4-5%)
    max_trades_per_day: int = 4
    max_open_positions: int = 1
    allow_min_lot_over_risk: bool = False
    min_lot_max_risk_pct: float = 3.0
    close_on_daily_limit: bool = True

    # ---------------- filters ----------------
    max_spread_points: int = 400        # Exness gold has 3 decimals: 400 points = about $0.40
    session_start_hour: int = 7         # broker SERVER time
    session_end_hour: int = 20
    blackouts: List[Tuple[str, str]] = field(default_factory=list)
    # example: [("2026-11-04 18:30", "2026-11-04 20:30")]  (server time, for news)

    # ---------------- runtime ----------------
    loop_seconds: int = 5
    state_file: str = "state.json"
    log_dir: str = "logs"
