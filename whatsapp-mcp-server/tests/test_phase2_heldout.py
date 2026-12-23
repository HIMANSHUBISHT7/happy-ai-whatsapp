"""The held-out evaluation document must match what the current rules produce, so the published numbers cannot go
stale. Round 1 was used to fix the rules, so it must stay (nearly) clean; round 3 is only measured, so its misses
are reported in the document and not asserted away."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import evaluate_heldout as ev  # noqa: E402
from happyai import second_layer  # noqa: E402


class HeldOut(unittest.TestCase):
    def test_document_matches_rules(self):
        text, js = ev.build()
        self.assertEqual(ev.OUT_MD.read_text(encoding="utf-8"), text)
        self.assertEqual(ev.OUT_JSON.read_text(encoding="utf-8"), js)

    def test_round1_is_a_regression_test(self):
        r = ev.measure(ev.DATA / "policy_heldout_round1.json", rules_only=True)
        self.assertEqual(r["consent_wrong"], [])
        self.assertLessEqual(r["restricted"]["k"], 1, r["restricted_missed"])  # one known miss of the rules

    def test_the_newest_round_is_not_training_data(self):
        newest = max(ev.DATA.glob("policy_heldout_round*.json")).name
        self.assertNotIn(newest, json.loads(second_layer.MODEL.read_text(encoding="utf-8"))["trained_on"])

    def test_round_files_are_well_formed(self):
        for f in sorted(ev.DATA.glob("policy_heldout_round*.json")):
            cases = json.loads(f.read_text(encoding="utf-8"))["cases"]
            ids = [c["id"] for c in cases]
            self.assertEqual(len(ids), len(set(ids)), f.name)
            for c in cases:
                self.assertIn(c["kind"], ("policy", "consent"))
                self.assertIn(c["consent_event"], ("grant", "revoke", "none"))
                self.assertTrue(c["text"].strip())


if __name__ == "__main__":
    unittest.main()
