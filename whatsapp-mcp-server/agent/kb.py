"""Structured knowledge base: facts about the owner that the bot may use. Stored as JSON in settings['kb'].

Fields are deliberately separate (facts vs. rules vs. FAQs) so the prompt stays small and the bot cannot
confuse "how to behave" with "what is true".
"""
import json
import re

TEXT_FIELDS = ["about", "status", "hours", "services", "contact", "do_not_share", "handoff_topics", "capabilities", "tone_notes"]

SEED = {
    "about": ("Himanshu Singh Bisht is a software engineer working in full-stack development and AI engineering "
              "(Python, FastAPI, React/Next.js, TypeScript, LLM apps, RAG, vector databases, document intelligence). "
              "He is also building Happy Bot, a WhatsApp automation assistant, and likes automation and free tools."),
    "status": "He is unavailable right now and will reply personally when he is free.",
    "hours": "",
    "services": "",
    "contact": "",
    "do_not_share": "Phone numbers, address, salary, passwords, family or any other personal details.",
    "handoff_topics": "salary, payment, money, loan, meeting time, appointment, interview, legal, job offer",
    "capabilities": "",
    "tone_notes": "Polite, warm and simple. Do not copy the person's slang. Do not pretend to be Himanshu.",
    "faqs": [
        {"q": "who is himanshu what does he do", "a": "Himanshu is a software engineer working on full-stack and AI projects (Python, React, LLM apps)."},
        {"q": "when will he reply when will he be free", "a": "He is unavailable right now. I have noted your message and he will reply personally when he is free."},
    ],
}

_STOP = set("a an the is are am was were be to of in on at for and or you your he his him she her it this that what who when "
            "where how do does did can could will would please me my i we us they them with about tell kya hai hain ho hu "
            "ka ki ke ko se me mein aur ya toh to ye woh wo kab kaha kahan kaun kon kaise".split())


def _toks(text):
    return {w for w in re.findall(r"[a-z0-9ऀ-ॿ]+", (text or "").lower()) if w not in _STOP and len(w) > 1}


def empty():
    d = {k: "" for k in TEXT_FIELDS}
    d["faqs"] = []
    d["notes"] = ""
    return d


def load(state):
    raw = state.get("kb")
    if not raw:
        return json.loads(json.dumps(SEED))  # first run: pre-filled, editable in the dashboard
    try:
        data = json.loads(raw)
    except ValueError:
        return json.loads(json.dumps(SEED))
    out = empty()
    out.update({k: str(data.get(k, ""))[:2000] for k in TEXT_FIELDS})
    out["faqs"] = [{"q": str(f.get("q", ""))[:300], "a": str(f.get("a", ""))[:1000]}
                   for f in (data.get("faqs") or []) if f.get("q") and f.get("a")][:200]
    out["notes"] = str(data.get("notes", ""))[:30000]
    return out


def save(state, data):
    out = empty()
    out.update({k: str(data.get(k, "")).strip()[:2000] for k in TEXT_FIELDS})
    out["faqs"] = [{"q": str(f.get("q", "")).strip()[:300], "a": str(f.get("a", "")).strip()[:1000]}
                   for f in (data.get("faqs") or []) if str(f.get("q", "")).strip() and str(f.get("a", "")).strip()][:200]
    out["notes"] = str(data.get("notes", "")).strip()[:30000]
    state.set("kb", json.dumps(out, ensure_ascii=False))
    return out


def render(kb, owner):
    """The KNOWLEDGE block for the prompt: only non-empty fields, labelled."""
    lines = []
    for key, label in [("about", f"About {owner}"), ("status", "Current status"), ("hours", "Availability / hours"),
                       ("services", "Services / what he offers"), ("contact", "How to reach him"),
                       ("do_not_share", "NEVER share"), ("tone_notes", "Style notes")]:
        if kb.get(key):
            lines.append(f"- {label}: {kb[key]}")
    if kb.get("faqs"):
        lines.append("- Approved answers:")
        lines += [f"  Q: {f['q']}\n  A: {f['a']}" for f in kb["faqs"][:25]]
    return "\n".join(lines)


def handoff_hit(kb, text):
    t = (text or "").lower()
    for kw in re.split(r"[,\n]", kb.get("handoff_topics", "")):
        kw = kw.strip().lower()
        if kw and re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", t):
            return kw
    return None


def faq_scores(kb, text):
    """[(score, faq)] best first. Score = share of the FAQ question's keywords found in the message."""
    mt = _toks(text)
    out = []
    for f in kb.get("faqs", []):
        ft = _toks(f["q"])
        if not ft or not mt:
            continue
        hit = len(ft & mt)
        if hit == 0 or (hit < 2 and len(ft) > 1):
            continue  # a single shared word is not a match for a multi-word question
        score = hit / min(len(ft), len(mt))
        out.append((score, f))
    return sorted(out, key=lambda x: -x[0])


def faq_best(kb, text, threshold=0.7):
    s = faq_scores(kb, text)
    return s[0][1] if s and s[0][0] >= threshold else None


def faq_hints(kb, text, n=3, floor=0.25):
    return [f for sc, f in faq_scores(kb, text)[:n] if sc >= floor]


def add_faq(state, q, a):
    """Teach the bot one answer (used by the 'Teach' tab). Same question replaces the old answer."""
    kb = load(state)
    q, a = q.strip()[:300], a.strip()[:1000]
    if not q or not a:
        return kb
    kb["faqs"] = [f for f in kb["faqs"] if f["q"].lower() != q.lower()] + [{"q": q, "a": a}]
    return save(state, kb)


def _chunks(notes, size=450):
    """Free-text notes -> small passages (paragraphs, long ones split on sentences)."""
    out = []
    for para in re.split(r"\n\s*\n|\n(?=[-*•#])", notes or ""):
        para = " ".join(para.split())
        while len(para) > size:
            cut = max(para.rfind(". ", 0, size), para.rfind("; ", 0, size))
            cut = cut if cut > size // 3 else size
            out.append(para[:cut + 1].strip())
            para = para[cut + 1:].strip()
        if para:
            out.append(para)
    return out


def note_hits(kb, text, n=3, floor=0.34):
    """Retrieval over the free-text notes: only the passages that share keywords with the message go to the model,
    so the notes can grow large without slowing replies or confusing the model."""
    mt = _toks(text)
    if not mt:
        return []
    scored = []
    for ch in _chunks(kb.get("notes", "")):
        ct = _toks(ch)
        hit = len(ct & mt)
        if hit and hit / min(len(mt), 6) >= floor:
            scored.append((hit / (len(ct) ** 0.5), ch))
    return [{"q": "Background note", "a": ch} for _, ch in sorted(scored, key=lambda x: -x[0])[:n]]


def completeness(kb):
    """(percent, missing field labels) so the dashboard can show how well-taught the bot is."""
    want = [("about", "About him"), ("status", "Current status"), ("hours", "Availability"), ("services", "Services"),
            ("contact", "How to reach him"), ("do_not_share", "Never share"), ("handoff_topics", "Hand-off topics")]
    missing = [lab for k, lab in want if not (kb.get(k) or "").strip()]
    pts = (len(want) - len(missing)) * 10 + min(len(kb.get("faqs", [])), 10) * 2 + (10 if len(kb.get("notes", "")) > 200 else 0)
    return min(100, pts), missing
