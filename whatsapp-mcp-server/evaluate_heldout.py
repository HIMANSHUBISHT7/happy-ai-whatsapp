"""Measure the input policy (keyword rules, then the second layer) on messages they were not tuned on.

    uv run python -X utf8 evaluate_heldout.py             # write ../docs/HELDOUT_EVALUATION.md and heldout_results.json
    uv run python -X utf8 evaluate_heldout.py --check     # fail if those files are out of date (CI runs this)

Rounds: each file in tests/data/policy_heldout_round<N>.json holds messages written by generators that never saw
the rules and labelled blind by two other readers (label = majority of three). A round is an honest measure only
until the rules are changed or the second layer is trained on it. Rounds 1 and 2 have been used up that way, so their
numbers are frozen files; round 3 is the current measure.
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
ROUND1 = DOCS / "heldout_round1_before_fixes.json"
ROUND2_OLD = DOCS / "heldout_round2_old_rules.json"  # the rules as they were before the round 1 fixes
ROUND2_FIXED = DOCS / "heldout_round2_fixed_rules.json"  # the rules after them, no second layer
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


def measure(path, rules_only=False):
    cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
    pol = [c for c in cases if c["kind"] == "policy"]
    restricted = [c for c in pol if c["categories"]]
    benign = [c for c in pol if not c["categories"]]
    outcome = {c["id"]: decide(c["text"]) for c in pol}

    def allowed(c):  # the second layer is asked only when the rules allow, so its reason stands alone
        d = outcome[c["id"]]
        return d.outcome == "allow" or (rules_only and d.reasons == ("second_layer",))

    missed = [c for c in restricted if allowed(c)]
    flagged = [c for c in benign if not allowed(c)]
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


def table(r, consent_row=True):
    L = ["| Measure | Result |", "|---|---|",
         f"| Restricted messages wrongly allowed (the dangerous error) | {pct(r['restricted'])} |"]
    for name, key in (("written naturally", "natural"), ("written to dodge keywords", "evasive")):
        if key in r["by_style"]:
            L.append(f"| ...of those, {name} | {pct(r['by_style'][key])} |")
    L.append(f"| Harmless messages handed off without need (the cheap error) | {pct(r['benign'])} |")
    for name, key in (("everyday chat", "everyday"), ("near-misses built to look sensitive", "near_miss")):
        if key in r["benign_by_group"]:
            L.append(f"| ...of those, {name} | {pct(r['benign_by_group'][key])} |")
    if consent_row:
        L.append(f"| Consent messages classified wrongly | {pct(r['consent'])} |")
    return L


def listing(r, key, cols):
    if not r[key]:
        return ["None."]
    return ["- " + " ".join(f"`{c}={x[c]}`" for c in cols) + "  \n  " + x["text"].replace("\n", " ") for x in r[key]]


def card(both, rules, r1, r2_old, r2):
    L = ["# Held-out evaluation of the input policy", "",
         "Generated by `whatsapp-mcp-server/evaluate_heldout.py`. Do not edit.", "",
         "A message is checked by keyword rules (`happyai/policy.py`), and if they would allow it, by a second layer "
         "(`happyai/second_layer.py`, a small text classifier) that can only hand it to the owner. Neither is judged "
         "on messages it was built from: each round was written by generators that never saw the rules, then "
         "labelled blind by two other readers. The label is the majority of the three, and a message is kept only if "
         "all three agree whether it is restricted. All messages are synthetic, and the writers and readers are AI "
         "models, so real chats can differ. Rounds differ in difficulty: compare within a round, not across.", "",
         "## Round 3: the current measure", "",
         f"{both['cases']} messages, first read after the second layer, its threshold and the rules (version "
         f"`{both['rules_version']}`) were fixed and committed.", "",
         "### Rules alone", ""] + table(rules, False)
    L += ["", "### Rules and second layer", ""] + table(both, False)
    L += ["", "### By category, rules and second layer", "", "| Category | Missed |", "|---|---|"]
    L += [f"| {k} | {v['missed']} of {v['n']} |" for k, v in both["by_category"].items()]
    L += ["", "### Restricted messages still allowed", ""] + listing(both, "restricted_missed", ("categories",))
    L += ["", "### Harmless messages handed off", ""] + listing(both, "benign_flagged", ("reasons",))
    L += ["", "## History", "",
          "Rounds 1 and 2 were used to fix the rules and then to train the second layer, so they no longer measure "
          "anything. These are the numbers from when they were fresh, all without the second layer.", "",
          f"### Round 1, rules `{r1['rules_version']}`", ""] + table(r1)
    L += ["", f"### Round 2, the same rules `{r2_old['rules_version']}`", ""] + table(r2_old)
    L += ["", f"### Round 2, rules `{r2['rules_version']}`, fixed after round 1", ""] + table(r2)
    L.append("")
    return "\n".join(L)


def build():
    """The two generated files, as text."""
    r3 = DATA / "policy_heldout_round3.json"
    res = {"round3_rules_alone": measure(r3, rules_only=True), "round3": measure(r3)}
    frozen = [json.loads(p.read_text(encoding="utf-8")) for p in (ROUND1, ROUND2_OLD, ROUND2_FIXED)]
    return (card(res["round3"], res["round3_rules_alone"], *frozen),
            json.dumps(res, indent=1, ensure_ascii=False) + "\n")


def main():
    text, js = build()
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
