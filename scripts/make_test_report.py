"""Runs the whole test suite and writes docs/TEST_REPORT.md from the REAL results:  python scripts/make_test_report.py"""
import collections
import importlib.util
import platform
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class Recorder(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows = []

    def _add(self, test, outcome):
        parts = test.id().split(".")
        self.rows.append((parts[1] if len(parts) > 2 else parts[0], parts[-2] if len(parts) > 2 else "", parts[-1], outcome))

    def addSuccess(self, test):
        super().addSuccess(test); self._add(test, "pass")

    def addFailure(self, test, err):
        super().addFailure(test, err); self._add(test, "FAIL")

    def addError(self, test, err):
        super().addError(test, err); self._add(test, "ERROR")

    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._add(test, "skipped")


def main() -> int:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    runner = unittest.TextTestRunner(resultclass=Recorder, verbosity=0, stream=open("/dev/null" if sys.platform != "win32" else "NUL", "w"))
    result = runner.run(suite)
    by_module = collections.OrderedDict()
    for module, _, _, outcome in sorted(result.rows):
        by_module.setdefault(module, collections.Counter())[outcome] += 1
    total = len(result.rows)
    passed = sum(1 for r in result.rows if r[3] == "pass")
    lines = ["# Test report", "",
             f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by `scripts/make_test_report.py` from an actual run.", "",
             f"- Python {platform.python_version()} on {platform.system()}",
             f"- Tests run: **{total}**, passed: **{passed}**, failed: **{len(result.failures)}**, errors: **{len(result.errors)}**, skipped: **{len(result.skipped)}**",
             f"- Streamlit available for the headless dashboard tests: {'yes' if importlib.util.find_spec('streamlit') else 'no (those tests were skipped)'}",
             "", "| Test file | Passed | Failed | Errors | Skipped |", "|---|---|---|---|---|"]
    for module, c in by_module.items():
        lines.append(f"| {module} | {c['pass']} | {c['FAIL']} | {c['ERROR']} | {c['skipped']} |")
    for title, items in (("Failures", result.failures), ("Errors", result.errors)):
        if items:
            lines += ["", f"## {title}"] + [f"- `{t.id()}`" for t, _ in items]
    lines += ["", "## What these tests cover", "",
              "Risk sizing and costs, the daily loss lock, the emergency stop, duplicate-order prevention, order validation, "
              "post-fill SL/TP verification, reconnection, demo/live protection (settings, adapter and engine), history storage and quality "
              "checks, the MT5 adapter against simulated MT5 responses, Version A and B separation and Version A blocking, the "
              "backtester (fills, spreads, gaps, ties, commission, no look-ahead, reproducibility, daily lock), in/out-of-sample and "
              "walk-forward windows, metrics, the database, the monitor, the command line, ML refusal with too little data, and every "
              "dashboard page rendered headlessly.", "",
              "## What these tests do NOT cover", "",
              "- A real MetaTrader 5 terminal. The adapter is tested against a simulated MT5 module only. The first run on your Windows PC is the real test.",
              "- The PowerShell scripts (no PowerShell was available where this was built).",
              "- Real Exness history, spreads, commission and slippage.",
              "- Any Version A strategy rule, because none is confirmed or implemented.",
              "- Profitability. Passing tests prove the software does what it says, not that any strategy makes money."]
    out = ROOT / "docs" / "TEST_REPORT.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{passed}/{total} passed. Report written to {out}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
