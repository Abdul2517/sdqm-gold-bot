import unittest
from datetime import datetime

import pandas as pd

from sdqm.data import CandleStore, HistoryDownloader, validate_candles
from sdqm.db import Database
from sdqm.mt5.fake import FakeBroker
from tests.helpers import make_candles


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.store = CandleStore(self.db)

    def test_upsert_prevents_duplicates(self):
        df = make_candles(200)
        self.assertEqual(self.store.upsert("M15", df), 200)
        self.assertEqual(self.store.upsert("M15", df), 0)                    # same data again adds nothing
        self.assertEqual(self.db.count("candles"), 200)
        more = make_candles(260)                                              # overlaps the first 200 rows
        self.assertEqual(self.store.upsert("M15", more), 60)
        self.assertEqual(self.db.count("candles"), 260)

    def test_duplicate_rows_inside_one_batch_are_collapsed(self):
        df = make_candles(50)
        self.store.upsert("M15", pd.concat([df, df.iloc[:10]]))
        self.assertEqual(self.db.count("candles"), 50)

    def test_load_returns_sorted_data_and_respects_range(self):
        self.store.upsert("M15", make_candles(200).sample(frac=1, random_state=3))   # shuffled input
        full = self.store.load("M15")
        self.assertTrue(full["time"].is_monotonic_increasing)
        part = self.store.load("M15", start="2026-01-05 12:00", end="2026-01-05 18:00")
        self.assertEqual(part["time"].iloc[0], pd.Timestamp("2026-01-05 12:00"))
        self.assertEqual(part["time"].iloc[-1], pd.Timestamp("2026-01-05 18:00"))

    def test_timestamps_are_kept_as_given_and_timezone_is_dropped_not_converted(self):
        df = make_candles(5)
        df["time"] = df["time"].dt.tz_localize("UTC")
        self.store.upsert("M15", df)
        self.assertEqual(self.store.load("M15")["time"].iloc[0], pd.Timestamp("2026-01-05 00:00"))

    def test_coverage_reports_only_what_is_stored(self):
        self.assertEqual(len(self.store.coverage()), 0)
        self.store.upsert("H1", make_candles(100, "H1"))
        cov = self.store.coverage()
        self.assertEqual(list(cov["tf"]), ["H1"])
        self.assertEqual(int(cov["rows"].iloc[0]), 100)

    def test_fingerprint_is_stable_and_detects_changes(self):
        df = make_candles(100)
        self.store.upsert("M15", df)
        fp1 = self.store.fingerprint("M15")
        self.assertEqual(fp1, self.store.fingerprint("M15"))
        changed = df.copy()
        changed.loc[10, "close"] += 1
        self.store.upsert("M15", changed)
        self.assertNotEqual(fp1, self.store.fingerprint("M15"))


class QualityTests(unittest.TestCase):
    def test_clean_data_is_ok(self):
        rep = validate_candles(make_candles(100, "H1"), "H1")
        self.assertTrue(rep.ok)
        self.assertEqual(rep.gaps, [])

    def test_duplicates_ordering_and_impossible_candles_are_found(self):
        df = make_candles(50)
        bad = pd.concat([df, df.iloc[[5]]])
        self.assertEqual(validate_candles(bad, "M15").duplicates, 1)
        shuffled = df.iloc[[0, 2, 1, 3]]
        self.assertGreaterEqual(validate_candles(shuffled, "M15").non_monotonic, 1)
        broken = df.copy()
        broken.loc[3, "high"] = broken.loc[3, "low"] - 1
        rep = validate_candles(broken, "M15")
        self.assertEqual(rep.invalid_ohlc, 1)
        self.assertFalse(rep.ok)

    def test_gaps_are_classified(self):
        times = (list(pd.date_range("2026-11-05 15:00", "2026-11-06 20:00", freq="1h"))     # Thu to Fri 20:00
                 + list(pd.date_range("2026-11-08 22:00", "2026-11-09 08:00", freq="1h"))   # Sunday open (weekend gap)
                 + list(pd.date_range("2026-11-09 12:00", "2026-11-09 18:00", freq="1h")))  # 3 hour hole at midday
        df = make_candles(len(times), "H1")
        df["time"] = times
        kinds = [g["kind"] for g in validate_candles(df, "H1").gaps]
        self.assertEqual(kinds, ["weekend", "unexplained"])
        times2 = list(pd.date_range("2026-11-05 15:00", "2026-11-05 20:00", freq="1h")) + list(pd.date_range("2026-11-05 22:00", "2026-11-05 23:00", freq="1h"))
        df2 = make_candles(len(times2), "H1")
        df2["time"] = times2
        self.assertEqual([g["kind"] for g in validate_candles(df2, "H1").gaps], ["daily_break"])
        self.assertEqual(validate_candles(df, "H1").unexplained_gaps[0]["missing_bars"], 3)


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.store = CandleStore(self.db)
        self.broker = FakeBroker(now=datetime(2026, 3, 10))   # later than the end of the test data

    def test_downloads_all_available_history_in_chunks(self):
        h = make_candles(96 * 60, "M15", start="2026-01-01 00:00")      # 60 days
        self.broker.history["M15"] = h
        rep = HistoryDownloader(self.broker, self.store, chunk_days=10).download("M15")
        self.assertEqual(rep["rows_added"], len(h))
        self.assertEqual(self.db.count("candles"), len(h))
        self.assertEqual(rep["first"], h["time"].iloc[0])
        self.assertGreater(rep["chunks"], 5)

    def test_reports_the_real_coverage_when_the_broker_has_little(self):
        h = make_candles(96 * 20, "M15", start="2026-02-10 00:00")      # only 20 days exist
        self.broker.history["M15"] = h
        HistoryDownloader(self.broker, self.store, chunk_days=10).download("M15")
        cov = self.store.coverage()
        self.assertLessEqual(int(cov["days"].iloc[0]), 20)
        self.assertEqual(int(cov["rows"].iloc[0]), len(h))

    def test_second_run_is_incremental(self):
        h = make_candles(96 * 30, "M15", start="2026-01-20 00:00")
        self.broker.history["M15"] = h.iloc[:96 * 20]
        d = HistoryDownloader(self.broker, self.store, chunk_days=10)
        first = d.download("M15")
        self.assertFalse(first["incremental"])
        self.broker.history["M15"] = h
        second = d.download("M15")
        self.assertTrue(second["incremental"])
        self.assertEqual(second["rows_added"], len(h) - 96 * 20)
        self.assertEqual(self.db.count("candles"), len(h))

    def test_no_data_at_all_stores_nothing(self):
        rep = HistoryDownloader(self.broker, self.store).download("M5")
        self.assertEqual(rep["rows_added"], 0)
        self.assertEqual(self.db.count("candles"), 0)


if __name__ == "__main__":
    unittest.main()
