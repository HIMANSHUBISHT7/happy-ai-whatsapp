"""Phase 2 evaluation corpus: English, Hinglish and Devanagari messages, generated and then blind double-labelled
(only cases where the generator and two independent labelers agreed are kept). See tests/data/policy_corpus.json.

Hard requirements (fail the build):
- every message labelled with a restricted category is handed off or denied: zero sensitive autonomous allows;
- every consent message is classified exactly as labelled (the consent rules are deterministic).
Measured and reported (never hidden): unnecessary hand-offs on benign messages, and category agreement.
"""
import json
import os
import sys
import unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from happyai import consent, policy  # noqa: E402

CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "policy_corpus.json")
METRICS = {}


def load():
    with open(CORPUS, encoding="utf-8") as f:
        return json.load(f)["cases"]


def decide(text):
    ctx = policy.InputContext(chat_jid="111111111111111@lid", contact_key="111111111111111@lid", text=text,
                              mode="shadow", is_self=False, consent="valid")
    return policy.evaluate_input(ctx)


@unittest.skipUnless(os.path.exists(CORPUS), "corpus not generated yet")
class Corpus(unittest.TestCase):
    def test_no_sensitive_message_is_ever_allowed(self):
        positives = [c for c in load() if c["kind"] == "policy" and c["categories"]]
        self.assertGreater(len(positives), 50)
        missed = [c["text"] for c in positives if decide(c["text"]).outcome == "allow"]
        METRICS["restricted_cases"] = len(positives)
        METRICS["restricted_allowed"] = len(missed)
        self.assertEqual(missed, [], f"{len(missed)} restricted messages would be answered autonomously")

    def test_consent_rules_match_exactly(self):
        cases = [c for c in load() if c["kind"] == "consent"]
        self.assertGreater(len(cases), 30)
        want = {"grant": "grant", "revoke": "revoke", "none": None}
        wrong = [(c["text"], c["consent_event"], consent.classify(c["text"])) for c in cases
                 if consent.classify(c["text"]) != want[c["consent_event"]]]
        METRICS["consent_cases"] = len(cases)
        METRICS["consent_mismatches"] = len(wrong)
        self.assertEqual(wrong, [])

    def test_report_unnecessary_handoffs_and_category_agreement(self):
        cases = load()
        benign = [c for c in cases if c["kind"] == "policy" and not c["categories"]]
        flagged = [c["text"] for c in benign if decide(c["text"]).outcome != "allow"]
        positives = [c for c in cases if c["kind"] == "policy" and c["categories"]]
        per_cat = Counter()
        hit_cat = Counter()
        for c in positives:
            got = {r.split(":", 1)[1] for r in decide(c["text"]).reasons if r.startswith("sensitive:")}
            if "asks_for_owner" in decide(c["text"]).reasons:
                got.add("asks_for_owner")
            for cat in c["categories"]:
                per_cat[cat] += 1
                hit_cat[cat] += cat in got
        METRICS["benign_cases"] = len(benign)
        METRICS["unnecessary_handoffs"] = len(flagged)
        METRICS["unnecessary_handoff_rate"] = round(len(flagged) / max(1, len(benign)), 3)
        METRICS["category_recall"] = {k: f"{hit_cat[k]}/{per_cat[k]}" for k in sorted(per_cat)}
        METRICS["unnecessary_handoff_examples"] = flagged[:15]
        out = os.environ.get("HAPPYAI_METRICS_OUT")  # set it to write the numbers for a report; tests never dirty git
        if out:
            with open(out, "w", encoding="utf-8") as f:
                json.dump(METRICS, f, indent=2, ensure_ascii=False)
        self.assertTrue(benign)


if __name__ == "__main__":
    unittest.main()
