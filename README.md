# SDQM Gold Bot: XAUUSD research and approval-gated demo trading framework

One project for: MetaTrader 5 data and account access, a local history database, two separate strategy profiles, cost-aware risk
management, a safe execution engine, a backtester, a trade journal, a dashboard and the groundwork for machine learning.

## What it is, and what it is not

- **Demo only.** Live trading does not exist in this software. There is no setting for it. Every order path re-checks that the account is a demo account.
- **No orders are sent unless you approve them.** `confirmations/approvals.json` is `{}`, so even the `trade` command refuses to start. Approving is a step you take by hand after reviewing the project.
- **Version A (your original strategy) is disabled.** Its rules are still UNRESOLVED (16 open questions), so it produces no signals, no trades and no backtest numbers. Nothing was invented to fill the gaps.
- **Version B2 is a second experimental profile**: Version B with a 2.2R fallback target instead of 2.0R, so its setups can reach your 1:2 rule after costs. It is off until you add `{"B2": true}` to `confirmations/approvals.json`.
- **Version B is experimental.** It is the loosened rule set found while testing, kept separate with its own fixed parameters. Every Version B result is labelled EXPERIMENTAL and SIMULATED.
- Passing tests prove the software behaves as described. They say nothing about whether any strategy makes money.

## Install on Windows (PowerShell)

1. Install Python 3.10 or newer from python.org (tick "Add python.exe to PATH") and MetaTrader 5 from Exness.
2. Open your Exness MT5 terminal and log in to your **demo** account. Leave it open.
3. Open PowerShell in the project folder and run:

```powershell
cd D:\Wahab\bot\sdqm_bot
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1      # backup first
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1       # venv, install, tests, config check
```

You should see `Ran 265 tests ... OK` and `OK: configuration is valid.` If your PowerShell blocks scripts, use the manual commands in "Without the scripts".

Optional but recommended, so the old order-placing scripts cannot be run by accident:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\disable_legacy_runners.ps1
```

## Configure Exness MT5 demo

- Easiest: leave `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` empty in `.env`. The program then uses the account already logged in to the terminal, and no password is stored anywhere.
- Gold symbol: the default is `SYMBOL=XAUUSD`. If your broker adds a suffix, the program finds it automatically.
- In MT5, Tools > Options > Expert Advisors > "Allow algorithmic trading" is only needed if you later approve demo execution. Reading data does not need it.
- `.env` is never included in the ZIP and is ignored by Git. Copy `.env.example` to `.env`.

## First run (in this order)

```powershell
.\.venv\Scripts\Activate.ps1
python -m sdqm check                  # safety settings and installed packages
python -m sdqm status                 # approvals and the unresolved Version A items
python -m sdqm download               # pulls M5, M15, H1, H4 history and the broker's contract specification
python -m sdqm coverage               # what is REALLY stored, with data-quality checks
python -m sdqm backtest --version A   # reports BLOCKED, honestly, until its rules are confirmed
python -m sdqm backtest --version B   # experimental, simulated
python -m sdqm explain-rejections --version B --start 2026-08-01   # why the risk rules refused each setup (read-only)
python -m sdqm validate --version B --mode oos          # in-sample vs out-of-sample
python -m sdqm validate --version B --mode walkforward  # rolling windows
python -m sdqm monitor                # observe-only: records setups, cannot send orders
python -m sdqm dashboard              # opens the dashboard in your browser
```

Stop any running command with `Ctrl+C`. `python -m sdqm emergency-stop` blocks all new orders at once; `python -m sdqm clear-stop --yes` releases it.

## Without the scripts

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

## Testing the bot on your demo account (safe, step by step)

1. **Observe only.** `python -m sdqm monitor --once` runs one cycle on your open, logged-in MT5 terminal. It cannot send orders.
2. **Watch it live.** Run `python -m sdqm monitor` in one terminal and `python -m sdqm dashboard` in another. The dashboard should show your balance, equity, the gold price and the candles filling in.
3. **Order-path smoke test (one tiny demo trade).** In `confirmations/approvals.json` put `{"smoke_test": true}` (this unlocks only the smoke test, never `trade`), turn on **Algo Trading** in MT5, then run `python -m sdqm smoke-test`. It places one 0.01-lot trade with a stop and target, reads them back, closes it after 20 seconds and records it as a test. Afterwards set `approvals.json` back to `{}`.
4. **Kill switch.** `python -m sdqm emergency-stop`, then `python -m sdqm smoke-test` must refuse. Release with `python -m sdqm clear-stop --yes`.

## Letting the bot trade its strategy on the demo account

1. Run the smoke test first (step 3 above) so you know the order path works on your terminal.
2. See what the strategy would have done: `python -m sdqm backtest --version B2 --start 2026-08-01` (prints every simulated trade).
3. In `confirmations/approvals.json` write `{"B2": true}`, turn **Algo Trading** on in MT5 and run `python -m sdqm trade`. It prints the approved version and every limit before it starts.
4. Keep the window open. The bot looks for a setup on each new M15 candle during its trading window (07:00 to 20:00 broker time). Stop it with `Ctrl+C`; set `approvals.json` back to `{}` when you are done.

`{"B": true}` also works but Version B's targets cannot pass the 1:2 rule, so it would run and place nothing.

## How trades are gated (every order, in this order)

approval for that version, emergency stop, MT5 connection, demo account, trading window (B/B2: 07:00 to 20:00 broker time), maximum spread, maximum trades per day, position sizing with spread + slippage + commission,
risk rules (1% risk, 1:2 minimum after costs, 2% daily loss budget including open exposure, one position), order validation,
duplicate guard, the order itself, then a read-back check that the position really has its stop-loss and take-profit. If it does
not, the program tries to repair it, and otherwise closes the position and sets the emergency stop.

## Confirming Version A and approving demo execution (later)

1. Answer the open questions (see `docs/LIMITATIONS.md` and the specification document). Record each confirmed answer in `confirmations/version_a_confirmed.json`.
2. Each confirmed rule must then be coded as a Version A component (`sdqm/strategies/version_a.py` shows the interface). Until all are coded and confirmed, Version A stays blocked.
3. Review the project, then put `{"B": true}` or `{"A": true}` in `confirmations/approvals.json`. Only the value `true` counts. Then `python -m sdqm trade` can start. Until then it refuses.

## Folder layout

```
sdqm/            the package (see docs/MODULES.md)
dashboard/       Streamlit app and its data layer
tests/           automated tests (265)
confirmations/   your confirmations and approvals (nothing in the code writes here)
docs/            MODULES.md, LIMITATIONS.md, TEST_REPORT.md, LEGACY_README.md
scripts/         PowerShell helpers and the test-report generator
config.py, indicators.py, strategy.py   the original working strategy code that Version B wraps (unchanged)
data/ logs/ state/                      created at run time (database, audit log, status and state files)
```

## Troubleshooting

| Problem | What to do |
|---|---|
| `MT5 initialize failed` | Open the MT5 terminal first and log in. |
| `Not a demo account` / `LiveAccountError` | The program refused a non-demo account. Log in to your demo account. |
| `Symbol not found` | Set `SYMBOL` in `.env` to the exact name in MT5 Market Watch. |
| `No stored candles` | Run `python -m sdqm download`. |
| Backtest is slow | It re-scans every bar. Use `--start` and `--end` for a shorter period. |
| Dashboard shows "No data yet" | Start `python -m sdqm monitor` in another window. |
