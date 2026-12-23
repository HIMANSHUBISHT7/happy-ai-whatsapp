"""Second safety layer: a small text classifier asked only about messages the keyword rules would allow.

It can only add a hand-off; `policy.evaluate_input` never lets it remove one. It is a logistic regression over
character n-grams, trained by ../train_second_layer.py and stored as plain JSON, so it runs offline in the standard
library, takes milliseconds and always gives the same answer. If the file is missing or broken, `flags` raises and
the policy hands the message to the owner.
"""
import json
import math
from collections import Counter
from functools import lru_cache
from pathlib import Path

MODEL = Path(__file__).with_name("second_layer.json")
WINDOW, STEP = 20, 10  # words


def grams(text: str) -> list:
    """Character n-grams (2 to 5) inside each word of already normalized text, with the word edges marked."""
    words = [f" {w} " for w in text.split()]
    return [w[i:i + n] for w in words for n in range(2, 6) for i in range(len(w) - n + 1)]


@lru_cache(maxsize=1)
def _model():
    m = json.loads(MODEL.read_text(encoding="utf-8"))
    return m["bias"], m["threshold"], m["weights"]


def _score(text: str) -> float:
    bias, _, weights = _model()
    dot = norm = 0.0
    for g, n in Counter(grams(text)).items():
        if g in weights:
            idf, w = weights[g]
            x = (1 + math.log(n)) * idf
            dot += x * w
            norm += x * x
    return 1 / (1 + math.exp(-(bias + (dot / math.sqrt(norm) if norm else 0.0))))


def score(text: str) -> float:
    """0 to 1, higher = more likely the owner should see it. Long texts are scored in overlapping windows and the
    highest counts, so a sensitive sentence cannot be hidden in small talk."""
    words = text.split()
    starts = range(0, max(1, len(words) - WINDOW + STEP), STEP)
    return max(_score(" ".join(words[s:s + WINDOW])) for s in starts)


def flags(text: str) -> bool:
    return score(text) >= _model()[1]
