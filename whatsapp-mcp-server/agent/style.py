"""Style profile from user-selected sent-message examples only. Stores attributes, not biography."""
import json
import re

EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
HINDI_HINTS = {"hai", "haan", "nahi", "nahin", "kya", "kab", "kal", "aaj", "bhai", "yaar", "accha", "theek", "thik",
               "ho", "hoga", "karna", "karo", "mein", "main", "tum", "aap", "bata", "bol", "chal"}


def build_profile(examples):
    ex = [e.strip() for e in examples if e and e.strip()]
    if not ex:
        return {}
    words = [w.lower() for e in ex for w in re.findall(r"[A-Za-z']+", e)]
    hinglish = sum(1 for w in words if w in HINDI_HINTS) / max(len(words), 1)
    lens = sorted(len(e) for e in ex)
    return {
        "n_examples": len(ex),
        "median_chars": lens[len(lens) // 2],
        "max_chars": lens[-1],
        "emoji_rate": round(sum(len(EMOJI.findall(e)) for e in ex) / len(ex), 2),
        "hinglish_ratio": round(hinglish, 2),
        "lowercase_start_ratio": round(sum(1 for e in ex if e[0].islower()) / len(ex), 2),
        "ends_with_punct_ratio": round(sum(1 for e in ex if e[-1] in ".!?") / len(ex), 2),
    }


def save_style(state, category, examples):
    prof = build_profile(examples)
    state.db.execute("INSERT OR REPLACE INTO styles VALUES (?,?,?)", (category, json.dumps(examples), json.dumps(prof)))
    return prof


def load_style(state, category):
    r = state.db.execute("SELECT examples, profile FROM styles WHERE category=?", (category or "friends",)).fetchone()
    if not r:
        return [], {}
    return json.loads(r["examples"]), json.loads(r["profile"])
