"""The second layer may only turn "allow" into "handoff", and a broken model must never mean "allow"."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from evaluate_heldout import decide  # noqa: E402
from happyai import policy, second_layer  # noqa: E402

RULES_MISS = "Your cousin has been missing since morning and his phone is switched off. Please call us if you hear anything."


class SecondLayer(unittest.TestCase):
    def test_adds_a_handoff_the_rules_miss(self):
        with mock.patch.object(second_layer, "flags", return_value=False):
            self.assertEqual(decide(RULES_MISS).outcome, "allow")
        self.assertEqual(decide(RULES_MISS), policy.Decision("handoff", ("second_layer",)))

    def test_never_removes_a_handoff_or_a_denial(self):
        with mock.patch.object(second_layer, "flags", return_value=False) as f:
            self.assertEqual(decide("send me the otp").outcome, "handoff")
            self.assertEqual(policy.evaluate_input(policy.InputContext(chat_jid="1@g.us", text="hi")).outcome, "deny")
            f.assert_not_called()

    def test_broken_or_missing_model_hands_off(self):
        self.addCleanup(second_layer._model.cache_clear)
        with tempfile.TemporaryDirectory() as d:
            for content in (None, "{", '{"bias": 0}'):
                p = Path(d) / "m.json"
                if content is not None:
                    p.write_text(content, encoding="utf-8")
                second_layer._model.cache_clear()
                with mock.patch.object(second_layer, "MODEL", p):
                    self.assertEqual(decide("good morning").reasons, ("second_layer_unavailable",))

    def test_small_talk_is_still_allowed(self):
        for t in ("hiya", "okayy", "haan ji", "good evening", "thnx", "nice dp", "सुप्रभात", "😂"):
            self.assertEqual(decide(t).outcome, "allow", t)

    def test_padding_does_not_hide_a_message(self):
        chat = "movie bahut mast thi aur music bhi accha laga dost log haste rahe " * 12
        text = policy.normalize(RULES_MISS)
        self.assertFalse(second_layer.flags(policy.normalize(chat)))
        self.assertTrue(second_layer.flags(policy.normalize(chat) + " " + text + " " + policy.normalize(chat)))


if __name__ == "__main__":
    unittest.main()
