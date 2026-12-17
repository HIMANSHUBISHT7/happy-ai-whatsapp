"""Phase 1: migrations, WAL, backup and restore. Every test uses temporary files; no real data is touched."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agent.state import State  # noqa: E402
from happyai import backup as bk, db as dbmod, migrations as mig, paths  # noqa: E402
from happyai.__main__ import main as cli_main, rehearse  # noqa: E402


def make_legacy_agent_db(path):
    """A database exactly as Happy Bot 1.x creates it, with data in it."""
    st = State(path)
    st.claim("c1@s.whatsapp.net", "m1", 1)
    st.claim("c2@s.whatsapp.net", "m2", 2)
    st.audit(1, "sent", "ok")
    st.set("kb", '{"about":"x"}')
    st.set("mode", "live")
    st.set("allow_groups", "1")
    st.set_convo("c1@s.whatsapp.net", "active", "legacy")
    st.add_reminder("c1@s.whatsapp.net", "A", "needs_owner", "hello")
    st.db.close()


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="happyai-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = os.path.join(self.dir, "agent_state.db")
        self.migs = mig.agent_state_migrations()
        self.all = [m.version for m in self.migs]
        self.latest = self.all[-1]


class MigrationTests(Tmp):
    def test_real_migrations_are_contiguous_and_checksummed(self):
        self.assertEqual([m.version for m in self.migs], list(range(1, len(self.migs) + 1)))
        self.assertGreaterEqual(len(self.migs), 3)
        self.assertTrue(all(len(m.checksum) == 64 for m in self.migs))

    def test_fresh_database_gets_full_schema(self):
        self.assertEqual(mig.migrate(self.db, self.migs), self.all)
        c = dbmod.connect(self.db)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], self.latest)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("settings", "items", "audit", "convos", "reminders", "bot_sent", "schema_migrations"):
            self.assertIn(t, tables)
        self.assertIn("actor", {r[1] for r in c.execute("PRAGMA table_info(audit)")})
        c.close()

    def test_existing_data_is_preserved_and_shadow_settings_applied(self):
        make_legacy_agent_db(self.db)
        before = dbmod.table_counts(self.db)
        mig.migrate(self.db, self.migs)
        after = dbmod.table_counts(self.db)
        for t, n in before.items():
            self.assertGreaterEqual(after[t], n, t)  # audit gains exactly one row, others unchanged
        self.assertEqual(after["items"], before["items"])
        self.assertEqual(after["convos"], before["convos"])
        st = State(self.db)
        self.assertEqual(st.get("mode"), "shadow")
        self.assertEqual(st.get("send_capability"), "none")
        self.assertEqual(st.get("allow_groups"), "0")
        self.assertEqual(st.get("service"), "off")
        self.assertEqual(st.get("pre_v3_mode"), "live")  # previous value is kept for the record
        self.assertEqual(st.get("kb"), '{"about":"x"}')  # knowledge untouched

    def test_rerun_is_a_noop(self):
        mig.migrate(self.db, self.migs)
        self.assertEqual(mig.migrate(self.db, self.migs), [])

    def test_status_and_dry_run_do_not_modify_the_database(self):
        make_legacy_agent_db(self.db)
        digest = lambda: sha(self.db)  # noqa: E731
        d0 = digest()
        self.assertEqual(mig.status(self.db, self.migs)["pending"], self.all)
        self.assertEqual(mig.migrate(self.db, self.migs, dry_run=True), self.all)
        self.assertEqual(digest(), d0)

    def test_modified_applied_migration_is_refused(self):
        mig.migrate(self.db, self.migs)
        tampered = [mig.Migration(m.version, m.name, m.up, "0" * 64 if m.version == 2 else m.checksum) for m in self.migs]
        with self.assertRaisesRegex(mig.MigrationError, "modified after it was applied"):
            mig.migrate(self.db, tampered)

    def test_database_newer_than_code_is_refused(self):
        mig.migrate(self.db, self.migs)
        with self.assertRaisesRegex(mig.MigrationError, "refusing"):
            mig.migrate(self.db, self.migs[:-1])

    def test_failed_migration_rolls_back_completely(self):
        mig.migrate(self.db, self.migs)

        def bad(conn):
            conn.execute("CREATE TABLE half_done (x)")
            raise RuntimeError("boom")
        extra = self.migs + [mig.Migration(self.latest + 1, "bad", bad, "a" * 64)]
        with self.assertRaisesRegex(mig.MigrationError, "rolled back"):
            mig.migrate(self.db, extra)
        c = dbmod.connect(self.db)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], self.latest)
        self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='half_done'").fetchone())
        c.close()
        self.assertEqual(dbmod.integrity(self.db), "ok")

    def test_process_killed_mid_migration_leaves_previous_version(self):
        mig.migrate(self.db, self.migs)
        code = f"""
import sys, time
sys.path.insert(0, {ROOT!r})
from happyai import migrations as mig
def slow(conn):
    conn.execute("CREATE TABLE half_done (x)")
    conn.execute("INSERT INTO half_done VALUES (1)")
    open({os.path.join(self.dir, 'started')!r}, 'w').write('1')
    time.sleep(60)
m = mig.agent_state_migrations()
m = m + [mig.Migration(len(m) + 1, 'slow', slow, 'b' * 64)]
mig.migrate({self.db!r}, m)
"""
        p = subprocess.Popen([sys.executable, "-c", code])
        try:
            for _ in range(100):
                if os.path.exists(os.path.join(self.dir, "started")):
                    break
                time.sleep(0.1)
            self.assertTrue(os.path.exists(os.path.join(self.dir, "started")), "child never reached the slow step")
        finally:
            p.kill()
            p.wait()
        c = dbmod.connect(self.db)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], self.latest)
        self.assertIsNone(c.execute("SELECT 1 FROM sqlite_master WHERE name='half_done'").fetchone())
        self.assertEqual(c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0], self.latest)
        c.close()
        self.assertEqual(dbmod.integrity(self.db), "ok")
        self.assertEqual(mig.migrate(self.db, self.migs), [])  # and it is still healthy and re-runnable

    def test_no_backup_means_no_migration(self):
        make_legacy_agent_db(self.db)

        def failing_backup(_):
            raise bk.BackupError("disk full")
        with self.assertRaises(bk.BackupError):
            mig.migrate(self.db, self.migs, backup=failing_backup)
        self.assertEqual(mig.status(self.db, self.migs)["applied"], [])

    def test_crlf_and_lf_checksums_match(self):
        self.assertEqual(mig._normalized_digest(b"a\r\nb\r\n"), mig._normalized_digest(b"a\nb\n"))

    def test_startup_check_fresh_pending_ready_and_tampered(self):
        self.assertIsNone(mig.startup_check(self.db))  # fresh install: created at the latest version
        self.assertEqual(mig.status(self.db, self.migs)["pending"], [])
        c = dbmod.connect(self.db)
        c.execute("UPDATE schema_migrations SET checksum='x' WHERE version=2")
        c.close()
        with self.assertRaises(mig.MigrationError):
            mig.startup_check(self.db)  # an edited migration must stop the agent
        legacy = os.path.join(self.dir, "legacy.db")
        make_legacy_agent_db(legacy)
        before = sha(legacy)
        self.assertIn("happyai migrate", mig.startup_check(legacy))  # existing data: refuse, explain, change nothing
        self.assertEqual(sha(legacy), before)
        mig.migrate(legacy, self.migs)
        self.assertIsNone(mig.startup_check(legacy))

    def test_status_of_a_missing_database_creates_nothing(self):
        self.assertEqual(mig.status(self.db, self.migs)["pending"], self.all)
        self.assertEqual(mig.migrate(self.db, self.migs, dry_run=True), self.all)
        self.assertFalse(os.path.exists(self.db))

    def test_rehearsal_runs_on_a_copy_and_reports_no_loss(self):
        make_legacy_agent_db(self.db)
        digest = sha(self.db)
        r = rehearse(self.db, self.migs)
        self.assertEqual(r["applied"], self.all)
        self.assertEqual(sha(self.db), digest)  # original untouched


class WalTests(Tmp):
    def test_enable_wal_persists(self):
        mig.migrate(self.db, self.migs)
        self.assertEqual(dbmod.enable_wal(self.db), "wal")
        self.assertEqual(dbmod.journal_mode(self.db), "wal")

    def test_closed_wal_database_opens_read_only(self):
        """The agent and status read messages.db with mode=ro, also when the bridge is stopped and no -shm exists."""
        mig.migrate(self.db, self.migs)
        dbmod.enable_wal(self.db)
        c = dbmod.connect(self.db)
        c.execute("INSERT INTO sends VALUES ('x', 1)")
        c.close()  # last connection closed: SQLite checkpoints and removes the -wal file
        self.assertFalse(os.path.exists(self.db + "-wal"))
        r = dbmod.connect(self.db, readonly=True)
        self.assertEqual(r.execute("SELECT COUNT(*) FROM sends").fetchone()[0], 1)
        r.close()
        w = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=10)  # Worker._ro() pattern
        self.assertEqual(w.execute("SELECT COUNT(*) FROM sends").fetchone()[0], 1)
        w.close()
        self.assertEqual(mig.status(self.db, self.migs)["pending"], [])

    def test_reader_and_writer_do_not_block_each_other(self):
        mig.migrate(self.db, self.migs)
        dbmod.enable_wal(self.db)
        errors, stop = [], threading.Event()

        def writer():
            c = dbmod.connect(self.db)
            try:
                for i in range(300):
                    c.execute("INSERT INTO sends VALUES (?,?)", (f"chat{i}", time.time()))
            except Exception as e:  # noqa: BLE001
                errors.append(("writer", repr(e)))
            finally:
                c.close()
                stop.set()

        def reader():
            c = dbmod.connect(self.db, readonly=True)
            try:
                while not stop.is_set():
                    c.execute("SELECT COUNT(*) FROM sends").fetchone()
            except Exception as e:  # noqa: BLE001
                errors.append(("reader", repr(e)))
            finally:
                c.close()

        ts = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(3)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(errors, [])
        self.assertEqual(dbmod.table_counts(self.db)["sends"], 300)


class BackupTests(Tmp):
    def setUp(self):
        super().setUp()
        self.store = os.path.join(self.dir, "store")
        self.bk_root = os.path.join(self.dir, "backups")
        os.makedirs(self.store)
        for name in ("messages.db", "agent_state.db"):
            c = sqlite3.connect(os.path.join(self.store, name))
            c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
            c.executemany("INSERT INTO t (v) VALUES (?)", [(f"{name}-{i}",) for i in range(50)])
            c.commit()
            c.close()

    def rows(self, name):
        c = sqlite3.connect(os.path.join(self.store, name))
        try:
            return c.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        finally:
            c.close()

    def test_backup_is_verified_and_has_a_manifest(self):
        out = bk.create_backup(self.store, self.bk_root)
        res = bk.verify_backup(out)
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["manifest"]["files"]["messages.db"]["tables"]["t"], 50)
        self.assertEqual(res["manifest"]["files"]["agent_state.db"]["integrity"], "ok")

    def test_backup_while_wal_writer_is_active_is_consistent(self):
        path = os.path.join(self.store, "messages.db")
        dbmod.enable_wal(path)
        w = dbmod.connect(path)
        w.execute("INSERT INTO t (v) VALUES ('live')")
        out = bk.create_backup(self.store, self.bk_root)
        w.close()
        self.assertTrue(bk.verify_backup(out)["ok"])
        self.assertEqual(bk.verify_backup(out)["manifest"]["files"]["messages.db"]["tables"]["t"], 51)

    def test_corrupted_backup_is_detected(self):
        out = bk.create_backup(self.store, self.bk_root)
        p = os.path.join(out, "messages.db")
        with open(p, "rb") as f:
            data = bytearray(f.read())
        data[len(data) // 2] ^= 0xFF
        with open(p, "wb") as f:
            f.write(bytes(data))
        res = bk.verify_backup(out)
        self.assertFalse(res["ok"])
        self.assertTrue(any("messages.db" in x for x in res["problems"]))

    def test_missing_file_and_missing_manifest_are_detected(self):
        out = bk.create_backup(self.store, self.bk_root)
        os.remove(os.path.join(out, "agent_state.db"))
        self.assertFalse(bk.verify_backup(out)["ok"])
        os.remove(os.path.join(out, bk.MANIFEST))
        self.assertFalse(bk.verify_backup(out)["ok"])

    def test_label_cannot_escape_the_backup_folder(self):
        for bad in ("../x", "a\\b", "", "x" * 41, "C:"):
            with self.assertRaises(bk.BackupError, msg=bad):
                bk.create_backup(self.store, self.bk_root, label=bad)
        self.assertFalse(os.path.exists(self.bk_root))

    def test_two_backups_in_one_second_do_not_collide(self):
        a = bk.create_backup(self.store, self.bk_root)
        b = bk.create_backup(self.store, self.bk_root)
        self.assertNotEqual(a, b)

    def test_failed_backup_leaves_no_half_written_directory(self):
        with mock.patch("happyai.backup._sha256", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                bk.create_backup(self.store, self.bk_root)
        self.assertEqual(os.listdir(self.bk_root) if os.path.isdir(self.bk_root) else [], [])

    def test_restore_round_trip_and_safety_backup(self):
        out = bk.create_backup(self.store, self.bk_root, "good")
        c = sqlite3.connect(os.path.join(self.store, "messages.db"))
        c.execute("DELETE FROM t")
        c.commit()
        c.close()
        self.assertEqual(self.rows("messages.db"), 0)
        res = bk.restore_backup(out, self.store, services_check=lambda: [], safety_root=self.bk_root)
        self.assertEqual(self.rows("messages.db"), 50)
        self.assertTrue(bk.verify_backup(res["safety_backup"])["ok"])
        # the safety backup holds the state from just before the restore (the deleted table)
        self.assertEqual(bk.verify_backup(res["safety_backup"])["manifest"]["files"]["messages.db"]["tables"]["t"], 0)

    def test_restore_only_selected_database(self):
        out = bk.create_backup(self.store, self.bk_root)
        for n in ("messages.db", "agent_state.db"):
            c = sqlite3.connect(os.path.join(self.store, n))
            c.execute("DELETE FROM t")
            c.commit()
            c.close()
        bk.restore_backup(out, self.store, only=["agent_state.db"], services_check=lambda: [], safety_root=self.bk_root)
        self.assertEqual(self.rows("agent_state.db"), 50)
        self.assertEqual(self.rows("messages.db"), 0)

    def test_restore_refuses_while_services_run(self):
        out = bk.create_backup(self.store, self.bk_root)
        with self.assertRaisesRegex(bk.BackupError, "stop the bridge and agent"):
            bk.restore_backup(out, self.store, services_check=lambda: [8080], safety_root=self.bk_root)

    def test_restore_refuses_invalid_backup_and_leaves_live_data_alone(self):
        out = bk.create_backup(self.store, self.bk_root)
        with open(os.path.join(out, "messages.db"), "ab") as f:
            f.write(b"junk")
        with self.assertRaisesRegex(bk.BackupError, "not valid"):
            bk.restore_backup(out, self.store, services_check=lambda: [], safety_root=self.bk_root)
        self.assertEqual(self.rows("messages.db"), 50)

    def test_failure_midway_rolls_everything_back(self):
        out = bk.create_backup(self.store, self.bk_root)
        for n in ("messages.db", "agent_state.db"):  # make live differ from the backup
            c = sqlite3.connect(os.path.join(self.store, n))
            c.execute("DELETE FROM t WHERE id > 10")
            c.commit()
            c.close()
        real = shutil.copyfile

        def flaky(src, dst, *a, **k):
            if str(dst).endswith("messages.db.restore.tmp"):
                raise OSError("simulated disk failure")
            return real(src, dst, *a, **k)
        with mock.patch("happyai.backup.shutil.copyfile", side_effect=flaky):
            with self.assertRaises(OSError):
                bk.restore_backup(out, self.store, services_check=lambda: [], safety_root=self.bk_root)
        self.assertEqual(self.rows("agent_state.db"), 10)  # first file was replaced, then rolled back
        self.assertEqual(self.rows("messages.db"), 10)
        self.assertEqual(dbmod.integrity(os.path.join(self.store, "agent_state.db")), "ok")
        self.assertEqual([f for f in os.listdir(self.store) if f.endswith(".tmp")], [])

    def test_backup_location_is_outside_the_repository(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(self.dir, "local")}):
            os.environ.pop("HAPPYAI_BACKUPS", None)
            root = paths.backup_root()
        self.assertFalse(os.path.abspath(root).startswith(os.path.abspath(paths.REPO_ROOT)))


class CliTests(Tmp):
    def test_cli_migrate_status_backup_verify(self):
        store = os.path.join(self.dir, "store")
        os.makedirs(store)
        make_legacy_agent_db(os.path.join(store, "agent_state.db"))
        with mock.patch.dict(os.environ, {"HAPPYAI_BACKUPS": os.path.join(self.dir, "bk")}):
            self.assertEqual(cli_main(["--store", store, "migrate", "--dry-run"]), 0)
            self.assertEqual(mig.status(os.path.join(store, "agent_state.db"), self.migs)["applied"], [])  # still untouched
            self.assertEqual(dbmod.journal_mode(os.path.join(store, "agent_state.db")), "delete")  # not even WAL
            with mock.patch("happyai.backup.listening_services", return_value=[18765]):
                self.assertEqual(cli_main(["--store", store, "migrate"]), 2)  # agent running: refused
            self.assertEqual(mig.status(os.path.join(store, "agent_state.db"), self.migs)["applied"], [])
            with mock.patch("happyai.backup.listening_services", return_value=[]):
                self.assertEqual(cli_main(["--store", store, "migrate"]), 0)
            self.assertEqual(mig.status(os.path.join(store, "agent_state.db"), self.migs)["pending"], [])
            self.assertEqual(dbmod.journal_mode(os.path.join(store, "agent_state.db")), "wal")
            self.assertEqual(cli_main(["--store", store, "backup", "--label", "t"]), 0)
            latest = sorted(os.listdir(os.path.join(self.dir, "bk")))
            self.assertTrue(any(n.endswith("pre-migration") for n in latest))  # automatic backup before migrating
            self.assertEqual(cli_main(["--store", store, "verify", os.path.join(self.dir, "bk", latest[-1])]), 0)
            self.assertEqual(cli_main(["--store", store, "restore", os.path.join(self.dir, "bk", latest[-1])]), 2)  # needs --yes


if __name__ == "__main__":
    unittest.main()
