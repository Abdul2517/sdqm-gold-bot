# Test report

Generated 2026-11-28 19:45 UTC by `scripts/make_test_report.py` from an actual run.

- Python 3.12.3 on Linux
- Tests run: **265**, passed: **265**, failed: **0**, errors: **0**, skipped: **0**
- Streamlit available for the headless dashboard tests: yes

| Test file | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|
| test_audit | 3 | 0 | 0 | 0 |
| test_b2_and_gates | 18 | 0 | 0 | 0 |
| test_backtest | 31 | 0 | 0 | 0 |
| test_cli | 15 | 0 | 0 | 0 |
| test_daily_guard | 11 | 0 | 0 | 0 |
| test_dashboard | 15 | 0 | 0 | 0 |
| test_data | 13 | 0 | 0 | 0 |
| test_database | 4 | 0 | 0 | 0 |
| test_end_to_end_risk_path | 3 | 0 | 0 | 0 |
| test_engine | 25 | 0 | 0 | 0 |
| test_explain | 8 | 0 | 0 | 0 |
| test_integration | 5 | 0 | 0 | 0 |
| test_ml | 8 | 0 | 0 | 0 |
| test_mt5_adapter | 14 | 0 | 0 | 0 |
| test_rules | 6 | 0 | 0 | 0 |
| test_runtime | 14 | 0 | 0 | 0 |
| test_safety | 15 | 0 | 0 | 0 |
| test_settings | 10 | 0 | 0 | 0 |
| test_sizing | 11 | 0 | 0 | 0 |
| test_smoke | 13 | 0 | 0 | 0 |
| test_strategies | 16 | 0 | 0 | 0 |
| test_versions | 7 | 0 | 0 | 0 |

## What these tests cover

Risk sizing and costs, the daily loss lock, the emergency stop, duplicate-order prevention, order validation, post-fill SL/TP verification, reconnection, demo/live protection (settings, adapter and engine), history storage and quality checks, the MT5 adapter against simulated MT5 responses, Version A and B separation and Version A blocking, the backtester (fills, spreads, gaps, ties, commission, no look-ahead, reproducibility, daily lock), in/out-of-sample and walk-forward windows, metrics, the database, the monitor, the command line, ML refusal with too little data, and every dashboard page rendered headlessly.

## What these tests do NOT cover

- A real MetaTrader 5 terminal. The adapter is tested against a simulated MT5 module only. The first run on your Windows PC is the real test.
- The PowerShell scripts (no PowerShell was available where this was built).
- Real Exness history, spreads, commission and slippage.
- Any Version A strategy rule, because none is confirmed or implemented.
- Profitability. Passing tests prove the software does what it says, not that any strategy makes money.
