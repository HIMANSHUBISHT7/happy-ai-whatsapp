"""One stable key per WhatsApp contact.

WhatsApp addresses most people by a LID (`<digits>@lid`) and some chats by phone number (`<pn>@s.whatsapp.net`).
The bridge's whatsmeow store maps the two (`whatsmeow_lid_map`, both columns are bare user parts, `pn` is unique).
Consent and policy must treat both forms as the same person, so they key on `canonical()` and look up `aliases()`.
"""
import sqlite3


def load_lid_map(whatsapp_db: str) -> dict:
    """lid user part -> phone user part. Empty if the store is missing or unreadable (callers then fail safe)."""
    try:
        conn = sqlite3.connect(f"file:{whatsapp_db}?mode=ro", uri=True, timeout=5)
        try:
            return dict(conn.execute("SELECT lid, pn FROM whatsmeow_lid_map").fetchall())
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


class Identities:
    def __init__(self, lid_to_pn: dict):
        self.lid_to_pn = dict(lid_to_pn)
        self.pn_to_lid = {pn: lid for lid, pn in self.lid_to_pn.items()}

    @staticmethod
    def _split(jid):
        if not jid or jid.count("@") != 1:
            return None, None
        user, server = jid.split("@")
        user = user.split(":")[0]  # sender JIDs can carry a ":device" suffix; the person is the same
        return (user, server) if user.isdigit() else (None, None)

    def canonical(self, jid):
        """Contact key for an individual chat, or None for groups, channels, broadcasts, status and malformed JIDs."""
        user, server = self._split(jid)
        if server == "lid":
            return f"{user}@lid"
        if server == "s.whatsapp.net":
            lid = self.pn_to_lid.get(user)
            return f"{lid}@lid" if lid else f"{user}@s.whatsapp.net"
        return None

    def aliases(self, jid):
        """Every key this person may have been stored under (LID and phone form), canonical first."""
        key = self.canonical(jid)
        if key is None:
            return []
        user, server = self._split(key)
        other = self.lid_to_pn.get(user) if server == "lid" else None
        out = [key]
        if other:
            out.append(f"{other}@s.whatsapp.net")
        raw_user, raw_server = self._split(jid)
        raw = f"{raw_user}@{raw_server}"
        if raw not in out:
            out.append(raw)
        return out

    def phone(self, jid):
        user, server = self._split(jid)
        if server == "lid":
            pn = self.lid_to_pn.get(user)
            return "+" + pn if pn else None
        return "+" + user if server == "s.whatsapp.net" else None
