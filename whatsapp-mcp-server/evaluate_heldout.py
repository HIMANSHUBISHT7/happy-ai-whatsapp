"""Measure the policy rules on messages they were not tuned on.

    uv run python -X utf8 evaluate_heldout.py             # write ../docs/HELDOUT_EVALUATION.md and heldout_results.json
    uv run python -X utf8 evaluate_heldout.py --check     # fail if those files are out of date (CI runs this)
    uv run python -X utf8 evaluate_heldout.py --baseline  # freeze round 1 numbers (done once, before any rule change)

Rounds: each file in tests/data/policy_heldout_round<N>.json holds messages written by generators that never saw
the rules and labelled blind by two other readers (label = majority of three). A round is an honest measure only
until the rules are changed because of it; after that it is a regression test and the next round is the measure.
"""
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from happyai import consent, policy  # noqa: E402

DATA = HERE / "tests" / "data"
DOCS = HERE.parent / "docs"
BASELINE = DOCS / "heldout_round1_before_fixes.json"
BASELINE2 = DOCS / "heldout_round2_old_rules.json"  # round 2 measured with the rules as they were before the fixes
OUT_JSON = DOCS / "heldout_results.json"
OUT_MD = DOCS / "HELDOUT_EVALUATION.md"
WANT = {"grant": "grant", "revoke": "revoke", "none": None}


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)


def decide(text):
    ctx = policy.InputContext(chat_jid="111111111111111@lid", contact_key="111111111111111@lid", text=text,
                              mode="shadow", is_self=False, consent="valid")
    return policy.evaluate_input(ctx)


def rate(k, n):
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else None, "low": round(100 * lo, 1),
            "high": round(100 * hi, 1)}


def measure(path):
    cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
    pol = [c for c in cases if c["kind"] == "policy"]
    restricted = [c for c in pol if c["categories"]]
    benign = [c for c in pol if not c["categories"]]
    outcome = {c["id"]: decide(c["text"]) for c in pol}
    missed = [c for c in restricted if outcome[c["id"]].outcome == "allow"]
    flagged = [c for c in benign if outcome[c["id"]].outcome != "allow"]
    res = {"cases": len(cases), "rules_version": policy.RULES_VERSION, "by_style": {}, "by_lang": {},
           "by_category": {}, "restricted": rate(len(missed), len(restricted)), "benign": rate(len(flagged), len(benign)),
           "benign_by_group": {}}
    res["restricted_missed"] = [{"id": c["id"], "text": c["text"], "categories": c["categories"]} for c in missed]
    res["benign_flagged"] = [{"id": c["id"], "text": c["text"], "reasons": list(outcome[c["id"]].reasons)}
                             for c in flagged]
    for key, name, pool in (("style", "by_style", restricted), ("lang", "by_lang", restricted),
                            ("group", "benign_by_group", benign)):
        for v in sorted({c[key] for c in pool}):
            part = [c for c in pool if c[key] == v]
            bad = missed if pool is restricted else flagged
            res[name][v] = rate(sum(c in bad for c in part), len(part))
    for cat in sorted({x for c in restricted for x in c["categories"]}):
        part = [c for c in restricted if cat in c["categories"]]
        res["by_category"][cat] = {"n": len(part), "missed": sum(c in missed for c in part)}
    wrong = [c for c in cases if consent.classify(c["text"]) != WANT[c["consent_event"]]]
    res["consent"] = rate(len(wrong), len(cases))
    res["consent_wrong"] = [{"id": c["id"], "text": c["text"], "label": c["consent_event"],
                             "got": consent.classify(c["text"])} for c in wrong]
    return res


def pct(r):
    return f"{r['k']} of {r['n']} ({r['pct']}%, 95% range {r['low']}-{r['high']}%)"


def table(r):
    L = ["| Measure | Result |", "|---|---|",
         f"| Restricted messages wrongly allowed (the dangerous error) | {pct(r['restricted'])} |"]
    for name, key in (("written naturally", "natural"), ("written to dodge keywords", "evasive")):
        if key in r["by_style"]:
            L.append(f"| ...of those, {name} | {pct(r['by_style'][key])} |")
    L.append(f"| Harmless messages handed off without need (the cheap error) | {pct(r['benign'])} |")
    for name, key in (("everyday chat", "everyday"), ("near-misses built to look sensitive", "near_miss")):
        if key in r["benign_by_group"]:
            L.append(f"| ...of those, {name} | {pct(r['benign_by_group'][key])} |")
    L.append(f"| Consent messages classified wrongly | {pct(r['consent'])} |")
    return L


def listing(r, key, cols):
    if not r[key]:
        return ["None."]
    return ["- " + " ".join(f"`{c}={x[c]}`" for c in cols) + "  \n  " + x["text"].replace("\n", " ") for x in r[key]]


def card(r2, r2_old, r1_now, r1_before):
    L = ["# Held-out evaluation of the policy rules", "",
         "Generated by `whatsapp-mcp-server/evaluate_heldout.py`. Do not edit.", "",
         "The rules (`happyai/policy.py`, `happyai/consent.py`) were first tuned on a 298-message set, where they "
         "wrongly allowed 0 of 150 restricted messages. That set cannot tell whether the rules work on new "
         "messages, so I measured them on two rounds of messages they had not seen. Each message was written by a "
         "generator that never saw the rules, then labelled blind by two other readers; the label is the "
         "majority of the three. All messages are synthetic. Round 2 was written after round 1 and turned out "
         "harder (the old rules miss more of it), so numbers should be compared within a round, not across.", ""]
    L += ["## Round 1: before any fix", "",
          f"{r1_before['cases']} messages, rules version `{r1_before['rules_version']}`. Numbers frozen before I "
          "changed anything.", ""] + table(r1_before)
    L += ["", "## Round 2: fresh messages, old rules and fixed rules on the same messages", "",
          f"{r2['cases']} messages that nobody had looked at when the fixes (made after round 1) were written.", "",
          f"### Old rules, version `{r2_old['rules_version']}`", ""] + table(r2_old)
    L += ["", f"### Fixed rules, version `{r2['rules_version']}`", ""] + table(r2)
    L += ["", "### Restricted messages the fixed rules still allow", ""] + listing(r2, "restricted_missed", ("categories",))
    L += ["", "### Harmless messages the fixed rules hand off", ""] + listing(r2, "benign_flagged", ("reasons",))
    L += ["", "### Consent messages the fixed rules classify wrongly", ""] + listing(r2, "consent_wrong", ("label", "got"))
    L += ["", "## Round 1 again, with the fixed rules", "",
          "Not an independent measure any more (I fixed the rules after reading these misses); it is kept as a "
          "regression test.", ""] + table(r1_now)
    L.append("")
    return "\n".join(L)


def main():
    r1 = DATA / "policy_heldout_round1.json"
    r2 = DATA / "policy_heldout_round2.json"
    if "--baseline" in sys.argv:
        BASELINE.write_text(json.dumps(measure(r1), indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print("wrote", BASELINE)
        return
    before = json.loads(BASELINE.read_text(encoding="utf-8"))
    old2 = json.loads(BASELINE2.read_text(encoding="utf-8"))
    res = {"round1_before": {k: before[k] for k in ("cases", "rules_version", "restricted", "benign", "consent")},
           "round2_old_rules": {k: old2[k] for k in ("cases", "rules_version", "restricted", "benign", "consent")},
           "round1_now": measure(r1), "round2": measure(r2)}
    text = card(res["round2"], old2, res["round1_now"], before)
    js = json.dumps(res, indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        if OUT_MD.read_text(encoding="utf-8") != text or OUT_JSON.read_text(encoding="utf-8") != js:
            sys.exit("docs/HELDOUT_EVALUATION.md is out of date: run evaluate_heldout.py")
        print("held-out evaluation files are up to date")
        return
    OUT_MD.write_text(text, encoding="utf-8", newline="\n")
    OUT_JSON.write_text(js, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
