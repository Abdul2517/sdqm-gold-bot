# Modules

| Module | What it does |
|---|---|
| `sdqm/settings.py` | Reads `.env` and environment variables. Refuses limits looser than your Master Plan (1% risk, 1:2, 2% daily loss, one position). `LIVE_TRADING_ENABLED` is a constant `False`; there is no switch. |
| `sdqm/versions.py` | The two profiles. Lists the 16 open items, which Version A component needs which item, and decides who may place demo orders (confirmed rules AND your recorded approval). |
| `sdqm/audit.py` | Append-only JSON-lines audit log. Passwords are never written. |
| `sdqm/db/database.py` | One SQLite database: candles, setups, signals, orders, trades, rejections, risk events, errors, daily risk, backtests. Test trades are flagged and kept out of statistics. |
| `sdqm/data/store.py` | Candle storage with duplicate prevention, range loading, coverage and a data fingerprint. Times stay in broker server time. |
| `sdqm/data/quality.py` | Duplicates, ordering, impossible candles, and gaps (weekend, daily break, unexplained). |
| `sdqm/data/downloader.py` | Pulls as much history as the broker has, in chunks, with incremental updates. Reports real coverage only. |
| `sdqm/data/spec_store.py` | Saves the broker's symbol specification next to the data for offline backtests. |
| `sdqm/mt5/adapter.py` | The MetaTrader 5 adapter (Windows). Demo-only on every order path. Fills in market data, symbol specification, positions, orders, history. |
| `sdqm/mt5/fake.py` | Simulated broker for tests. Never touches MetaTrader. |
| `sdqm/risk/sizing.py` | Position size from the real contract specification; spread, slippage and commission inside the risk; rejects (never forces) when the minimum lot is too big or reward/risk is below 1:2 after costs. |
| `sdqm/risk/daily.py` | Daily loss lock on equity (open exposure counts), saved to disk, event record and notification hook. |
| `sdqm/risk/rules.py` | Pre-trade checks; no stop widening or removal; no size increase after a loss. |
| `sdqm/execution/safety.py` | Emergency stop, demo guard, duplicate guard, order validation, post-fill SL/TP verification, reconnection with backoff. |
| `sdqm/execution/engine.py` | The only code that sends orders. Runs every gate, repairs or closes a position without SL/TP, tracks open trades, moves finished trades into the database. |
| `sdqm/strategies/version_a.py` | Version A scaffold: components and a pipeline in your document's order. No rule is written. Blocked until each rule is confirmed and coded. |
| `sdqm/strategies/version_b.py` | Version B and its variant B2 (identical except the fallback target: 2.2R instead of 2.0R): fixed experimental parameters wrapped around the original `strategy.py`, with a documented list of differences from Version A. |
| `sdqm/backtest/engine.py` | The backtester: same strategy objects, sizing and daily guard as live; fills at the next bar's open; real per-bar spread; gaps; stop wins ties; no look-ahead. |
| `sdqm/backtest/metrics.py` | Trades, win rate, profit factor, net, drawdown, reward/risk, expectancy, trades per day, by session and by market condition, and a reliability note. |
| `sdqm/backtest/validation.py` | In-sample / out-of-sample and walk-forward windows (stability checks; no parameter fitting is done). |
| `sdqm/backtest/reproducibility.py` | Configuration hash and data fingerprint, so a run can be reproduced exactly. |
| `sdqm/backtest/explain.py` | Read-only explanation of refused setups: where the target came from, which opposing zones existed, and the unrounded reward/risk with the exact spread, slippage and commission deductions. Changes nothing. |
| `sdqm/backtest/runner.py` | Backtests from stored history, shared by the command line and the dashboard. |
| `sdqm/ml/` | Feature builder and an advisory-only gate. Training refuses below 500 labelled setups. It can veto a signal that already passed every rule and can never create or change one. |
| `sdqm/runtime/monitor.py` | Runs strategies on live data, records what they find, writes the dashboard's status snapshot. Observe-only without an engine. |
| `sdqm/smoke.py` | Opt-in order-path smoke test for your demo account: one tiny trade through the full engine (risk capped at 0.1%), closed again, flagged as a test. Needs `{"smoke_test": true}`, which never unlocks `trade`. |
| `sdqm/cli.py` | `python -m sdqm ...` commands. |
| `dashboard/` | Streamlit pages: Overview, Market Monitor, Strategy Monitor, Trade Monitor, Risk Management, Backtesting, Logs and Reports. |
| `config.py`, `indicators.py`, `strategy.py` | The original strategy code (unchanged), used by Version B. |
