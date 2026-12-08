import os
import tempfile
import unittest

from sdqm.audit import AuditLog


class AuditTests(unittest.TestCase):
    def test_events_are_appended_and_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            a = AuditLog(os.path.join(d, "sub", "audit.jsonl"))
            a.log("order_attempt", version="B", side="buy", volume=0.23)
            a.log("order_rejected", version="B", reason="spread")
            rows = a.read()
            self.assertEqual([r["event"] for r in rows], ["order_attempt", "order_rejected"])
            self.assertEqual(rows[0]["version"], "B")
            self.assertIn("ts", rows[0])

    def test_passwords_are_never_written(self):
        with tempfile.TemporaryDirectory() as d:
            a = AuditLog(os.path.join(d, "audit.jsonl"))
            a.log("login", password="hunter2", nested={"MT5_PASSWORD": "hunter2", "ok": 1})
            with open(a.path, encoding="utf-8") as fh:
                raw = fh.read()
            self.assertNotIn("hunter2", raw)
            self.assertEqual(a.read()[0]["nested"]["ok"], 1)

    def test_empty_log_reads_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(AuditLog(os.path.join(d, "none.jsonl")).read(), [])


if __name__ == "__main__":
    unittest.main()
