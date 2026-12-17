"""Conversation rules: consent wording, hand-off detection, canned messages.

All of this runs in code, outside the model, so the disclosure and the hand-off rules cannot be skipped
by the model or by anything a sender writes.
"""
import re

FOOTER = "\n\n— {bot} (AI) for {owner}"

INTRO = (
    "\U0001F916 Hi! I'm *{bot}*, an AI assistant made by {owner} to reply on his behalf while he's unavailable. "
    "Is it okay if we chat? Reply *YES* to continue, or *NO* and I'll let {owner} know so he can talk to you personally."
)
HANDOFF_MSG = "No problem! \U0001F64F I'll let {owner} know, and he'll get back to you personally. I won't message here again until he replies."
SENSITIVE_MSG = "This looks important or sensitive, so I can't help with it myself. I've informed {owner}, and he'll reply to you personally."
UNSURE_MSG = "I'm not able to answer that confidently, so I've passed it to {owner}. He'll get back to you personally."
DOWN_MSG = "{owner} is unavailable right now and I'm having trouble replying. I've noted your message and he'll get back to you."


def say(template, cfg):
    return template.format(bot=cfg.bot_name, owner=cfg.owner_name)


def wrap(text, cfg):
    """Every non-intro bot message ends with the AI disclosure line (added by code, never by the model)."""
    return text.strip() + say(FOOTER, cfg)


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


# "I want to talk to sir / a human / the real person", English + Hinglish
_OWNER = re.compile(
    r"(talk|speak|baat|bat|call|connect|contact|milna|meet)\b.{0,40}\b(sir|himanshu|him|human|person|real|directly|owner)\b"
    r"|\b(sir|himanshu|him|human|owner)\b.{0,40}\b(talk|speak|baat|bat|call|connect|se baat|se bat|ko bulao|ko bolo)\b"
    r"|\b(not|no|nahi|nahin)\b.{0,10}\b(bot|ai|robot)\b"
    r"|\b(bot|ai|robot)\b.{0,15}\b(nahi|nahin|not|mat|stop|band)\b"
    r"|\b(stop|mat karo|band karo|don'?t) (replying|reply|messaging|message|texting)\b"
    r"|\bkaun (ho|hai)\b.{0,20}\b(sir|himanshu)\b",
    re.I)

_YES = {"yes", "y", "yeah", "yep", "yup", "haan", "han", "ha", "hnji", "haanji", "ji", "ok", "okay", "k", "kk", "sure",
        "theek", "thik", "chalega", "chalo", "fine", "alright", "done", "continue", "go", "ahead", "please", "pls",
        "bilkul", "zaroor", "hai", "he", "haa", "hmm", "hm", "cool", "yess", "yea", "hello", "hi", "hey"}
_NO_START = re.compile(r"^(no|nope|nahi|nahin|nai|na|never|nah)\b", re.I)
_NO_PHRASE = re.compile(r"\b(no need|nahi chahiye|not interested|don'?t want|mat karo|do not)\b", re.I)


def wants_owner(text):
    return bool(_OWNER.search(_norm(text)))


def consent(text):
    """'yes' | 'no' | 'other' for a reply to the consent question."""
    t = _norm(text)
    if wants_owner(t):
        return "no"
    words = re.findall(r"[a-zऀ-ॿ']+", t)
    if words and all(w in _YES for w in words):
        return "yes"
    if re.match(r"^(no problem|no worries|nahi problem)", t):
        return "yes"
    if len(words) <= 8 and (_NO_START.match(t) or _NO_PHRASE.search(t)):
        return "no"
    return "other"  # they just carried on with a real message: treat as agreeing to chat


def snippet(text, n=160):
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"
