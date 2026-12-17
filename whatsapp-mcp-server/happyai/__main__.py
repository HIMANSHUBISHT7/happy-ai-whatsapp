"""Command line: python -m happyai <backup|verify|restore|migrate|status> (run from whatsapp-mcp-server)."""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile

from . import backup as bk, db as dbmod, migrations as mig
from .paths import store_dir


def _agent_db(store):
    return os.path.join(store, "agent_state.db")


def rehearse(path, migrations) -> dict:
    """Apply the migrations to a throwaway COPY and prove nothing was lost. Real data is never touched."""
    tmp = tempfile.mkdtemp(prefix="happyai-rehearsal-")
    try:
        copy = os.path.join(tmp, "agent_state.db")
        s = dbmod.connect(path, readonly=True)
        d = sqlite3.connect(copy)
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        before = dbmod.table_counts(copy)
        applied = mig.migrate(copy, migrations)
        after = dbmod.table_counts(copy)
        lost = {t: (n, after.get(t)) for t, n in before.items() if t != "schema_migrations" and after.get(t, -1) < n}
        if lost:
            raise mig.MigrationError(f"rehearsal lost rows: {lost}")
        integ = dbmod.integrity(copy)
        if integ != "ok":
            raise mig.MigrationError(f"rehearsal integrity check failed: {integ}")
        return {"applied": applied, "rows_before": before, "rows_after": after}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_migrate(args):
    store = args.store
    path = _agent_db(store)
    migrations = mig.agent_state_migrations()
    st = mig.status(path, migrations)
    print("before:", json.dumps(st))
    if st["pending"] and os.path.exists(path):
        r = rehearse(path, migrations)
        print("rehearsal on a copy: OK, would apply", r["applied"], "- no rows lost")
    elif not st["pending"]:
        print("nothing to migrate")
    if args.dry_run:
        return 0  # dry run changes nothing, not even the journal mode
    busy = bk.listening_services((18765, 18766))
    if busy:
        print(f"stop the agent first (ports listening: {busy})", file=sys.stderr)
        return 2
    if st["pending"]:
        applied = mig.migrate(path, migrations, backup=lambda p: print("backup:", bk.create_backup(store, label="pre-migration")))
        print("applied:", applied)
    print("agent_state.db journal_mode:", dbmod.enable_wal(path))
    print("after:", json.dumps(mig.status(path, migrations)))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="happyai")
    p.add_argument("--store", default=store_dir())
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--label", default="manual")
    v = sub.add_parser("verify")
    v.add_argument("dir")
    r = sub.add_parser("restore")
    r.add_argument("dir")
    r.add_argument("--only", help="comma separated, e.g. agent_state.db,messages.db")
    r.add_argument("--yes", action="store_true", help="required: confirms you want to overwrite the current files")
    m = sub.add_parser("migrate")
    m.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    args = p.parse_args(argv)

    try:
        if args.cmd == "backup":
            print(bk.create_backup(args.store, label=args.label))
        elif args.cmd == "verify":
            res = bk.verify_backup(args.dir)
            print("OK" if res["ok"] else "PROBLEMS: " + "; ".join(res["problems"]))
            return 0 if res["ok"] else 1
        elif args.cmd == "restore":
            if not args.yes:
                print("add --yes to confirm overwriting the current databases", file=sys.stderr)
                return 2
            print(json.dumps(bk.restore_backup(args.dir, args.store, only=args.only.split(",") if args.only else None)))
        elif args.cmd == "migrate":
            return cmd_migrate(args)
        elif args.cmd == "status":
            path = _agent_db(args.store)
            print(json.dumps({"agent_state": mig.status(path, mig.agent_state_migrations()),
                              "journal_mode": {n: dbmod.journal_mode(os.path.join(args.store, n))
                                               for n in ("messages.db", "agent_state.db")
                                               if os.path.exists(os.path.join(args.store, n))}}, indent=2))
    except (bk.BackupError, mig.MigrationError, sqlite3.Error, OSError) as e:
        print("ERROR:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
