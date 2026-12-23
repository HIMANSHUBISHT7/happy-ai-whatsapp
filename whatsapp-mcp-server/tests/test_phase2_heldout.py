"""The held-out evaluation document must match what the current rules produce, so the published numbers cannot go
stale. Round 1 was used to fix the rules, so it must stay (nearly) clean; round 2 is only measured, so its misses
are reported in the document and not asserted away."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import evaluate_heldout as ev  # noqa: E402


class HeldOut(unittest.TestCase):
    def test_document_matches_rules(self):
        before = json.loads(ev.BASELINE.read_text(encoding="utf-8"))
        old2 = json.loads(ev.BASELINE2.read_text(encoding="utf-8"))
        keys = ("cases", "rules_version", "restricted", "benign", "consent")
        res = {"round1_before": {k: before[k] for k in keys}, "round2_old_rules": {k: old2[k] for k in keys},
               "round1_now": ev.measure(ev.DATA / "policy_heldout_round1.json"),
               "round2": ev.measure(ev.DATA / "policy_heldout_round2.json")}
        self.assertEqual(ev.OUT_MD.read_text(encoding="utf-8"),
                         ev.card(res["round2"], old2, res["round1_now"], before))
        self.assertEqual(ev.OUT_JSON.read_text(encoding="utf-8"), json.dumps(res, indent=1, ensure_ascii=False) + "\n")

    def test_round1_is_a_regression_test(self):
        r = ev.measure(ev.DATA / "policy_heldout_round1.json")
        self.assertEqual(r["consent_wrong"], [])
        self.assertLessEqual(r["restricted"]["k"], 1, r["restricted_missed"])  # one known miss, see the document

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
