# SDQM Gold Bot (XAUUSD, MetaTrader 5, demo)

Supply/Demand zones + Quasimodo (QM) + divergence + Fibonacci retrace, built from "Forex By Abdullah Explained".

## Setup (Windows)
1. Install MetaTrader 5 and log in to a **demo** account. In MT5: Tools > Options > Expert Advisors > tick "Allow algorithmic trading".
2. Install Python 3.10+ and run: `pip install -r requirements.txt`
3. Open `config.py`. Check `symbol` matches your broker's name (e.g. `XAUUSDm`). Leave `demo_only = True`.
4. Run `python selftest.py` (logic check, no MT5 needed), then `python main.py`.
5. Keep MT5 open and the PC awake. Stop with Ctrl+C.

## What it does
- Zones on H1/H4: 4+ solid same-colour candles. Supply needs resistance nearby, demand needs support nearby. Broken zones can flip.
- QM (sell): higher low, then a higher high into the supply zone, then a close below that higher low. Buy is the mirror.
- Waits for the retrace back to the QM level and into the fib zone, then a rejection candle on M15. Enters at market.
- Divergence (RSI by default) must show on any one of M15/H1/H4.
- SL beyond the QM extreme. TP at the nearest opposing zone (min RR 1.5), else RR 2. Breakeven at +1R.
- One trade at a time, max 4 per day, each setup traded once.

## Risk rules
- 1% risk per trade, **daily loss limit 4.5%** (equity vs start of day). When hit: closes positions and stops until the next server day.
- A new trade is skipped if its risk would exceed what is left of the daily budget.
- If the smallest lot (0.01) risks more than the per-trade limit, the trade is **skipped and logged**, not forced.

## Account size warning
XAUUSD 0.01 lot = 1 oz, so a $1 move = $1. A normal QM stop on gold is $8-$25, which is 8-25% of a $100 account.
With the default 1% risk the bot will skip almost everything on $100. Use a demo balance of about $1,000-$5,000 (or a cent account),
or set `allow_min_lot_over_risk = True` (then each loss can exceed 1%, and one or two stops can reach the daily limit).

## Your doc's gaps (my assumptions, all in config.py)
- "Solid candle" = body >= 70% of range. Swing = 3 bars each side. Fib: price must retrace at least 50% of the post-break leg.
- "Domain Break" is not defined in your doc. The bot uses a close beyond the QM level (a break of structure) as the break. Change this once your mentor confirms the meaning.
- Divergence: "classic" compares the new high against the previous high. "leg" is the literal reading of the doc (indicator slope from QM low to QM high) and fires rarely.
- News: no feed. Add windows to `blackouts` by hand.

## Review each day
`python report.py` summarises results. Logs in `logs/`: `signals.csv` (every setup taken or skipped, with the reason), `trades.csv`, `results.csv` (P/L and R per trade).
Change rules by hand after a week or two of data, not after single trades.

## Backtest
`python backtest.py --days 90 --balance 1000` replays the same code on MT5 history. Slow (about 1 min per 40 days of M15). Simplified fills, so treat results as rough.

## Not tested against a live MT5 terminal
The strategy logic is covered by `selftest.py`. The MT5 order code could not be run in the environment it was written in, so run it on demo first and watch the first few orders.
