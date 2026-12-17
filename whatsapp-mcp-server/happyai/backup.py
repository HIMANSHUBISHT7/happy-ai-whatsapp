"""Consistent, verified backups and safe restore of the three SQLite databases.

Backups use SQLite's online backup API (consistent even while the bridge is writing), are checksummed in a manifest,
and are opened and integrity-checked before they are called good. Restore refuses to run while the bridge or agent
are running, always takes a safety backup of the current files first, and rolls back automatically if anything fails.

NOTE: whatsapp.db holds the WhatsApp session. Restoring an OLD copy can desynchronise the linked device, so restore it
only if the session itself is damaged, and expect to re-scan the QR code. Backups contain private messages: keep them
in a user-only folder and never sync them to the cloud.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import time
from typing import Callable, Iterable, List, Optional

from . import __version__, db as dbmod
from .paths import DB_NAMES, backup_root

MANIFEST = "manifest.json"
SERVICE_PORTS = (8080, 18765, 18766)  # bridge REST, dashboard, agent singleton lock


class BackupError(RuntimeError):
    pass


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime())


def create_backup(store: str, dest_root: Optional[str] = None, label: str = "manual",
                  names: Iterable[str] = DB_NAMES) -> str:
    """Back up every database present in `store`. Returns the backup directory. Raises BackupError on any problem."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", label):  # the label becomes part of a folder name
        raise BackupError("label may only contain letters, digits, - and _ (at most 40)")
    dest_root = dest_root or backup_root()
    out = os.path.join(dest_root, f"{_stamp()}-{label}")
    n = 1
    while os.path.exists(out):  # two backups in the same second must not collide
        n += 1
        out = os.path.join(dest_root, f"{_stamp()}-{label}-{n}")
    os.makedirs(out)
    files = {}
    try:
        for name in names:
            src = os.path.join(store, name)
            if not os.path.exists(src):
                continue
            dst = os.path.join(out, name)
            s = dbmod.connect(src, readonly=True)
            d = sqlite3.connect(dst)
            try:
                s.backup(d)
            finally:
                d.close()
                s.close()
            files[name] = {
                "bytes": os.path.getsize(dst), "sha256": _sha256(dst), "integrity": dbmod.integrity(dst),
                "tables": dbmod.table_counts(dst)}
            if files[name]["integrity"] != "ok":
                raise BackupError(f"{name}: backup failed integrity check: {files[name]['integrity']}")
        if not files:
            raise BackupError(f"no databases found in {store}")
        with open(os.path.join(out, MANIFEST), "w", encoding="utf-8") as f:
            json.dump({"created_utc": _stamp(), "label": label, "program": __version__, "source": store, "files": files},
                      f, indent=2, sort_keys=True)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)  # never leave a half-written backup that looks real
        raise
    problems = verify_backup(out)["problems"]
    if problems:
        raise BackupError("; ".join(problems))
    return out


def verify_backup(backup_dir: str) -> dict:
    """Re-read the backup from disk: manifest present, checksums match, every database opens and passes integrity."""
    problems: List[str] = []
    try:
        with open(os.path.join(backup_dir, MANIFEST), encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        return {"ok": False, "problems": [f"manifest unreadable: {e}"], "manifest": None}
    for name, meta in manifest.get("files", {}).items():
        path = os.path.join(backup_dir, name)
        if not os.path.exists(path):
            problems.append(f"{name}: missing")
            continue
        if _sha256(path) != meta["sha256"]:
            problems.append(f"{name}: checksum mismatch (file changed or corrupted)")
            continue
        try:
            res = dbmod.integrity(path)
        except sqlite3.DatabaseError as e:
            res = f"unreadable: {e}"
        if res != "ok":
            problems.append(f"{name}: integrity check failed: {res}")
    return {"ok": not problems, "problems": problems, "manifest": manifest}


def listening_services(ports=SERVICE_PORTS) -> List[int]:
    busy = []
    for p in ports:
        s = socket.socket()
        s.settimeout(0.5)
        try:
            if s.connect_ex(("127.0.0.1", p)) == 0:
                busy.append(p)
        finally:
            s.close()
    return busy


def restore_backup(backup_dir: str, store: str, *, only: Optional[Iterable[str]] = None,
                   services_check: Callable[[], List[int]] = listening_services,
                   safety_root: Optional[str] = None) -> dict:
    """Replace databases in `store` with the ones in a verified backup. All-or-nothing with automatic rollback."""
    v = verify_backup(backup_dir)
    if not v["ok"]:
        raise BackupError("refusing to restore, backup is not valid: " + "; ".join(v["problems"]))
    busy = services_check()
    if busy:
        raise BackupError(f"stop the bridge and agent first (ports still listening: {busy})")
    wanted = set(only) if only else set(v["manifest"]["files"])
    unknown = wanted - set(v["manifest"]["files"])
    if unknown:
        raise BackupError(f"not in this backup: {sorted(unknown)}")
    safety = create_backup(store, safety_root, label="pre-restore") if any(
        os.path.exists(os.path.join(store, n)) for n in wanted) else None
    replaced = []
    try:
        for name in sorted(wanted):
            tmp = os.path.join(store, name + ".restore.tmp")
            shutil.copyfile(os.path.join(backup_dir, name), tmp)
            with open(tmp, "r+b") as f:  # fsync needs a writable handle on Windows
                os.fsync(f.fileno())
            for suffix in ("-wal", "-shm"):  # stale journals belong to the old file and would corrupt the new one
                try:
                    os.remove(os.path.join(store, name + suffix))
                except FileNotFoundError:
                    pass
            os.replace(tmp, os.path.join(store, name))
            replaced.append(name)
        for name in replaced:
            res = dbmod.integrity(os.path.join(store, name))
            if res != "ok":
                raise BackupError(f"{name}: restored file failed integrity check: {res}")
    except BaseException:
        if safety:  # put everything back exactly as it was
            for name in replaced:
                shutil.copyfile(os.path.join(safety, name), os.path.join(store, name))
        for name in wanted:
            try:
                os.remove(os.path.join(store, name + ".restore.tmp"))
            except FileNotFoundError:
                pass
        raise
    return {"restored": replaced, "safety_backup": safety}
