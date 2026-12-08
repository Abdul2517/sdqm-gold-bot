import unittest

from sdqm.versions import (OPEN_ITEMS, PROFILES, VERSION_A, VERSION_B, UnresolvedRuleError, executable_versions,
                           result_label)


def confirm(*ids):
    return {i: {"answer": "test answer", "confirmed_by": "tester"} for i in ids}


class VersionTests(unittest.TestCase):
    def test_sixteen_open_items_and_components_use_known_items(self):
        self.assertEqual(len(OPEN_ITEMS), 16)
        for _, (_, items) in VERSION_A.components.items():
            for i in items:
                self.assertIn(i, OPEN_ITEMS)

    def test_version_a_is_blocked_with_no_confirmations(self):
        self.assertFalse(VERSION_A.is_runnable({}))
        with self.assertRaises(UnresolvedRuleError) as ctx:
            VERSION_A.require_runnable({})
        self.assertIn("U10", str(ctx.exception))

    def test_confirming_one_item_enables_only_its_component(self):
        disabled = VERSION_A.disabled_components(confirm("U10"))
        self.assertNotIn("domain_break", disabled)
        self.assertIn("fibonacci_entry", disabled)
        self.assertFalse(VERSION_A.is_runnable(confirm("U10")))

    def test_all_strategy_items_confirmed_makes_version_a_runnable(self):
        ids = [f"U{n}" for n in range(1, 16)]
        self.assertTrue(VERSION_A.is_runnable(confirm(*ids)))

    def test_incomplete_confirmation_does_not_count(self):
        partial = {"U10": {"answer": "x"}, "U7": {"answer": "", "confirmed_by": "me"}}
        self.assertEqual(set(VERSION_A.missing_items(partial)), set(VERSION_A.missing_items({})))

    def test_demo_execution_needs_explicit_approval(self):
        self.assertEqual(executable_versions({}, {}), ())
        self.assertEqual(executable_versions({}, {"B": True}), ("B",))        # B has no unresolved components
        self.assertEqual(executable_versions({}, {"A": True}), ())            # approved but still unresolved
        self.assertEqual(executable_versions({}, {"B": "yes"}), ())           # only an explicit true counts
        ids = [f"U{n}" for n in range(1, 16)]
        self.assertEqual(executable_versions(confirm(*ids), {"A": True}), ("A",))

    def test_version_b_is_labelled_experimental(self):
        self.assertTrue(VERSION_B.experimental)
        self.assertFalse(VERSION_A.experimental)
        self.assertIn("EXPERIMENTAL", result_label("B"))
        self.assertNotIn("EXPERIMENTAL", result_label("A"))
        self.assertEqual(set(PROFILES), {"A", "B", "B2"})
        self.assertTrue(PROFILES["B2"].experimental)
        self.assertIn("EXPERIMENTAL", result_label("B2"))
        self.assertEqual(executable_versions({}, {"B2": True}), ("B2",))


if __name__ == "__main__":
    unittest.main()
