# Known limitations and unresolved strategy rules

## Unresolved Version A rules (not guessed, therefore disabled)

| Item | Question |
|---|---|
| U1 | What makes a candle solid |
| U2 | How support or resistance near a zone is judged |
| U3 | Zone edges, expiry and maximum age |
| U4 | What it means for the QM to break the zone |
| U5 | How swing highs and lows are chosen |
| U6 | Whether price must close beyond the QM level before the retrace |
| U7 | Which volume indicator is used for divergence |
| U8 | How divergence is measured and which timeframes count |
| U9 | Fibonacci swing anchors, levels and entry method |
| U10 | What Domain Break is |
| U11 | Entry timeframe and confirmation candle |
| U12 | Stop-loss placement |
| U13 | Which edge of the opposing zone is the target |
| U14 | Trade management after entry |
| U15 | Trading sessions and conditions to avoid |
| U16 | When the trading day resets (defaults to broker server midnight until you decide) |

Until U1 to U15 are confirmed AND coded, Version A returns "blocked" everywhere: the backtester, the monitor, the dashboard and the execution engine.

## Software limitations

1. **Nothing was run against a real MetaTrader 5 terminal.** The adapter is tested against simulated MT5 responses. Your first `download` and `monitor` run on Windows is the real test; expect to fix small differences.
2. **PowerShell scripts were not run** (none was available where they were written). The manual commands in the README do the same.
3. **History depth is whatever Exness provides.** `python -m sdqm coverage` shows the real range. Version A needs a long history; Version B's earlier numbers came from about 97 days.
4. **Costs are estimates.** Slippage is an assumption (0.05). Commission is set to 0 because it was not verified for your account. Check both, and update `.env`.
5. **Backtest simplifications:** bars are bid prices; entries fill at the next bar's open plus that bar's spread and slippage; if stop and target are inside one bar the stop is assumed first; equity and drawdown use closed trades; one position at a time. Intrabar order is unknown, so results are approximate.
6. **Daily start equity after a mid-day restart** is unknown until the history is read. If the program starts after a loss earlier in the day, the lock uses the equity at start-up as the baseline (it can understate the day's loss). A future step should read the real start-of-day equity from the deal history.
7. **Version B and the 1:2 rule.** Version B2 (2.2R fallback) exists so setups can pass; 2.2R is a round number chosen to clear costs, not a tuned value, and B2's results are experimental too. Version B's old fallback target of 2R is below 1:2 once spread, slippage and commission are counted, so those setups are now rejected. Version B therefore trades less than it did in the earlier experiments, and those earlier numbers (8 trades) are not reproduced by this software.
8. **Statistics need enough trades.** Every report prints a reliability note. Fewer than 30 trades is not statistically reliable.
9. **Walk-forward and out-of-sample** measure stability only, because neither version has fitted parameters.
10. **Machine learning is inert.** It cannot train below 500 labelled setups and cannot create or change a signal.
11. **Time zone:** candle times are broker server time and are never converted. From your screenshots the Exness server appears to be 5 hours behind your PC (UTC+0 for a UTC+5 PC). Confirm this.
12. **The dashboard reads a status snapshot** written by `monitor`/`trade`; it does not connect to MT5 itself. It shows stale-data warnings if the monitor stops.

## Live operating gates

Implemented for Version B and B2 in the execution engine (and in the backtester): trading window 07:00 to 20:00 broker time (not applied to smoke tests), maximum spread (default 0.40), maximum 4 trades per day. **Still not implemented: any news or economic-calendar filter.**

## Targets versus reality

3 to 4 trades a day, 70%+ win rate and 1:2 are targets. Earlier experiments on H1/H4 gold produced fewer than one trade a week. This software reports whatever the data shows and never tunes a rule to hit a target.
