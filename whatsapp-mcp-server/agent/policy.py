"""Policy and safety gates. Evaluated outside the model; inbound text is untrusted data."""
import re

SENSITIVE = [
    r"\botp\b", r"\bone[- ]time (pass|code)", r"\bverification code", r"\bpassword\b", r"\bpasscode\b", r"\bpin\b",
    r"\bcvv\b", r"\bcard number", r"\bupi\b", r"\bbank\b", r"\baccount (no|number)", r"\bpayment\b", r"\bpay\b",
    r"\btransfer\b", r"\bloan\b", r"\bmoney\b", r"\bpaisa\b", r"\bpaise\b", r"\brupee", "₹", r"\brs\.?\s?\d",
    r"\bemergency\b", r"\burgent\b", r"\bhospital\b", r"\baccident\b", r"\bhelp me\b", r"\bpolice\b",
    r"\bcredential", r"\blogin\b", r"\bauthenticat",
]
_SENS = re.compile("|".join(SENSITIVE), re.I)


def is_sensitive(text: str) -> bool:
    return bool(text and _SENS.search(text))


def basic_skip(state, *, chat_jid, content, media_type, is_self):
    """Reasons to never touch a message, regardless of service state. None = go on."""
    if is_self:
        return "own_chat"
    pol = state.policy(chat_jid)
    if pol == "block":
        return "blocked_contact"
    if pol == "manual":
        return "manual_takeover"
    if not chat_jid.endswith(("@s.whatsapp.net", "@g.us", "@lid")):
        return "unsupported_chat"  # channels, broadcasts, status
    if not content or media_type:
        return "media_or_empty"
    return None
