"""Happy AI 2.0 is Shadow Mode only. Record that in the database, keep what the old values were, and force the
legacy service switch off. Groups are disabled for good (the old allow_groups setting is set to 0)."""
import time

VERSION = 3
NAME = "shadow_mode_settings"


def up(conn):
    now = time.time()
    for key in ("mode", "service", "allow_groups"):
        row = conn.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        if row is not None:
            conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (f"pre_v3_{key}", row[0]))
    for key, value in (("mode", "shadow"), ("send_capability", "none"), ("service", "off"), ("allow_groups", "0")):
        conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
    conn.execute("INSERT INTO audit (ts,item_id,event,detail,actor) VALUES (?,?,?,?,?)",
                 (now, 0, "migration:shadow_mode", "mode=shadow send_capability=none service=off allow_groups=0", "system"))
