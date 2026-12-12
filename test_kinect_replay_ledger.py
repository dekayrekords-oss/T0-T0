import os
import sqlite3
import tempfile
import threading
import unittest
import multiprocessing
import time
from pathlib import Path

from kinect_replay_ledger import MAX_SEQUENCE, MAX_STAMP_NS, SqliteReplayLedger

PINS = {"serial": "K1", "boot": "00000000-0000-0000-0000-000000000001",
        "session": "00000000-0000-0000-0000-000000000002", "driver_sha256": "a" * 64}

def _cas_worker(path, q):
    l = SqliteReplayLedger(path, expected=PINS)
    q.put(l.consume(previous_sequence=0, sequence=1, stamp_ns=1)); l.close()


class ReplayLedgerTests(unittest.TestCase):
    def make(self, d):
        return os.path.join(d, "ledger?x#y.db")

    def test_create_persist_and_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ledger.db")
            with SqliteReplayLedger(path, expected=PINS, create=True) as ledger:
                self.assertEqual(ledger.read(), {"sequence": 0, "stamp_ns": 0})
                self.assertTrue(ledger.consume(previous_sequence=0, sequence=1, stamp_ns=2))
            with SqliteReplayLedger(path, expected=PINS) as ledger:
                self.assertEqual(ledger.read()["sequence"], 1)
            with self.assertRaises(FileExistsError): SqliteReplayLedger(path, expected=PINS, create=True)

    def test_conflicting_pins_and_unknown_schema_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ledger.db")
            SqliteReplayLedger(path, expected=PINS, create=True).close()
            bad = dict(PINS, serial="OTHER")
            with self.assertRaises(ValueError): SqliteReplayLedger(path, expected=bad)
            with open(os.path.join(d, "x"), "wb") as f: f.write(b"not sqlite")
            with self.assertRaises(Exception): SqliteReplayLedger(os.path.join(d, "x"), expected=PINS)

    def test_cas_competition_and_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ledger.db")
            l1 = SqliteReplayLedger(path, expected=PINS, create=True)
            l2 = SqliteReplayLedger(path, expected=PINS)
            results = []
            def take(l): results.append(l.consume(previous_sequence=0, sequence=1, stamp_ns=1))
            ts = [threading.Thread(target=take, args=(l,)) for l in (l1, l2)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(sum(results), 1)
            self.assertFalse(l1.consume(previous_sequence=0, sequence=2, stamp_ns=2))
            self.assertFalse(l1.consume(previous_sequence=1, sequence=1, stamp_ns=3))
            self.assertTrue(l1.consume(previous_sequence=1, sequence=2, stamp_ns=2))
            self.assertFalse(l1.consume(previous_sequence=2, sequence=MAX_SEQUENCE + 1, stamp_ns=3))
            self.assertFalse(l1.consume(previous_sequence=2, sequence=3, stamp_ns=MAX_STAMP_NS + 1))
            l1.close(); l2.close()

    def test_pins_source_pins_detached_and_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.make(d)
            with SqliteReplayLedger(p, expected=PINS, create=True) as l:
                pins = l.source_pins; pins["serial"] = "X"
                self.assertEqual(l.source_pins["serial"], "K1")
                self.assertFalse(l.consume(previous_sequence=0, sequence=0, stamp_ns=1))
                self.assertEqual(l.read(), {"sequence": 0, "stamp_ns": 0})
            for key, value in (("serial", 4), ("driver_sha256", "A" * 64)):
                bad = dict(PINS, **{key: value})
                with self.assertRaises(ValueError): SqliteReplayLedger(os.path.join(d, key), expected=bad)

    def test_mode_existing_symlink_and_arbitrary_bytes_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            raw = os.path.join(d, "raw"); data = b"arbitrary bytes"
            Path(raw).write_bytes(data); os.chmod(raw, 0o600)
            with self.assertRaises(Exception): SqliteReplayLedger(raw, expected=PINS)
            self.assertEqual(Path(raw).read_bytes(), data)
            link = os.path.join(d, "link"); os.symlink(raw, link)
            with self.assertRaises(FileExistsError): SqliteReplayLedger(link, expected=PINS, create=True)
            with self.assertRaises(ValueError): SqliteReplayLedger(link, expected=PINS)
            path = os.path.join(d, "new")
            with SqliteReplayLedger(path, expected=PINS, create=True): pass
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_schema_objects_and_altered_schema_rejected(self):
        for alteration in ("CREATE TRIGGER t AFTER INSERT ON state BEGIN SELECT 1; END",
                           "CREATE VIEW v AS SELECT 1", "CREATE TABLE x(a)"):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "x"); SqliteReplayLedger(p, expected=PINS, create=True).close()
                c = sqlite3.connect(p); c.execute(alteration); c.commit(); c.close()
                with self.assertRaises(ValueError): SqliteReplayLedger(p, expected=PINS)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); SqliteReplayLedger(p, expected=PINS, create=True).close()
            c = sqlite3.connect(p); c.execute("ALTER TABLE state ADD COLUMN extra TEXT"); c.commit(); c.close()
            with self.assertRaises(ValueError): SqliteReplayLedger(p, expected=PINS)

    def test_corrupt_state_open_and_live(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); SqliteReplayLedger(p, expected=PINS, create=True).close()
            c = sqlite3.connect(p); c.execute("UPDATE state SET sequence=-1"); c.commit(); c.close()
            with self.assertRaises(ValueError): SqliteReplayLedger(p, expected=PINS)

    def test_live_corrupt_state_rejected_without_change(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); l = SqliteReplayLedger(p, expected=PINS, create=True)
            c = sqlite3.connect(p); c.execute("UPDATE state SET stamp_ns=-1"); c.commit(); c.close()
            with self.assertRaises(ValueError): l.consume(previous_sequence=0, sequence=1, stamp_ns=2)
            l.close()

    def test_oversized_and_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); l = SqliteReplayLedger(p, expected=PINS, create=True); l.close()
            with self.assertRaises(Exception): l.read()
            with open(p, "ab") as f: f.truncate(17 * 1024 * 1024)
            with self.assertRaises(ValueError): SqliteReplayLedger(p, expected=PINS)

    def test_locked_timeout_and_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); l = SqliteReplayLedger(p, expected=PINS, create=True)
            c = sqlite3.connect(p); c.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            with self.assertRaises(sqlite3.OperationalError): l.consume(previous_sequence=0, sequence=1, stamp_ns=1)
            self.assertLess(time.monotonic()-started, 1.3)
            c.rollback(); c.close()
            self.assertEqual(l.read(), {"sequence": 0, "stamp_ns": 0})
            self.assertTrue(l.consume(previous_sequence=0, sequence=1, stamp_ns=1)); l.close()

    def test_persisted_replay_after_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x")
            with SqliteReplayLedger(p, expected=PINS, create=True) as l: self.assertTrue(l.consume(previous_sequence=0, sequence=4, stamp_ns=8))
            with SqliteReplayLedger(p, expected=PINS) as l:
                self.assertFalse(l.consume(previous_sequence=0, sequence=5, stamp_ns=9)); self.assertEqual(l.read()["sequence"], 4)

    def test_two_processes_one_cas(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x"); SqliteReplayLedger(p, expected=PINS, create=True).close()
            q = multiprocessing.Queue(); ps = [multiprocessing.Process(target=_cas_worker, args=(p, q)) for _ in range(2)]
            try:
                for child in ps:child.start()
                for child in ps:
                    child.join(5); self.assertFalse(child.is_alive()); self.assertEqual(child.exitcode,0)
                self.assertEqual([q.get(timeout=2) for _ in ps].count(True), 1)
            finally:
                for child in ps:
                    if child.is_alive():child.terminate(); child.join(2)
                q.close(); q.join_thread()

    def test_initial_state_zero_consistency_and_sql_constraints(self):
        for query in ('UPDATE state SET sequence=1', 'UPDATE state SET stamp_ns=1'):
            with tempfile.TemporaryDirectory() as d:
                p=self.make(d)
                with SqliteReplayLedger(p,expected=PINS,create=True) as ledger:
                    db=sqlite3.connect(p); db.execute(query); db.commit(); db.close()
                    with self.assertRaises(ValueError):ledger.read()
                    with self.assertRaises(ValueError):ledger.consume(previous_sequence=0,sequence=2,stamp_ns=2)
                with self.assertRaises(ValueError):SqliteReplayLedger(p,expected=PINS)
        with tempfile.TemporaryDirectory() as d:
            p=self.make(d); SqliteReplayLedger(p,expected=PINS,create=True).close()
            db=sqlite3.connect(p)
            db.execute('DROP TABLE state')
            db.execute('CREATE TABLE state (id INTEGER PRIMARY KEY, sequence INTEGER NOT NULL, stamp_ns INTEGER NOT NULL)')
            db.execute('INSERT INTO state VALUES(1,0,0)'); db.commit();db.close()
            with self.assertRaises(ValueError):SqliteReplayLedger(p,expected=PINS)

    def test_replaced_file_and_live_schema_or_pins_changed(self):
        for change in ('CREATE TABLE other(x)', "UPDATE metadata SET value='OTHER' WHERE key='serial'"):
            with tempfile.TemporaryDirectory() as d:
                p=self.make(d)
                with SqliteReplayLedger(p,expected=PINS,create=True) as ledger:
                    db=sqlite3.connect(p);db.execute(change);db.commit();db.close()
                    with self.assertRaises(ValueError):ledger.read()
                    with self.assertRaises(ValueError):ledger.consume(previous_sequence=0,sequence=1,stamp_ns=1)
        with tempfile.TemporaryDirectory() as d:
            p=self.make(d)
            with SqliteReplayLedger(p,expected=PINS,create=True) as ledger:
                os.rename(p,p+'.old')
                SqliteReplayLedger(p,expected=PINS,create=True).close()
                with self.assertRaises(ValueError):ledger.read()
                with self.assertRaises(ValueError):ledger.consume(previous_sequence=0,sequence=1,stamp_ns=1)

    def test_unknown_private_sqlite_database_is_not_mutated(self):
        with tempfile.TemporaryDirectory() as d:
            p=self.make(d);db=sqlite3.connect(p)
            db.execute('CREATE TABLE user_data(value)');db.commit();db.close();os.chmod(p,0o600)
            before=Path(p).read_bytes()
            with self.assertRaises(ValueError):SqliteReplayLedger(p,expected=PINS)
            self.assertEqual(Path(p).read_bytes(),before)

    def test_invalid_values_leave_state_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            with SqliteReplayLedger(self.make(d),expected=PINS,create=True) as ledger:
                for value in (True,None,float('nan'),float('inf'),1.0,-1,2**65):
                    for key in ('previous_sequence','sequence','stamp_ns'):
                        args=dict(previous_sequence=0,sequence=1,stamp_ns=1);args[key]=value
                        self.assertFalse(ledger.consume(**args))
                        self.assertEqual(ledger.read(),dict(sequence=0,stamp_ns=0))

    def test_sidecars_rejected_before_open_and_not_mutated(self):
        for suffix in ('-wal','-shm','-journal'):
            with tempfile.TemporaryDirectory() as d:
                path=self.make(d);SqliteReplayLedger(path,expected=PINS,create=True).close()
                side=path+suffix;Path(side).write_bytes(b'unknown-sidecar')
                before=Path(path).read_bytes()
                with self.assertRaises(ValueError):SqliteReplayLedger(path,expected=PINS)
                self.assertEqual(Path(path).read_bytes(),before)
                self.assertEqual(Path(side).read_bytes(),b'unknown-sidecar')

    def test_wal_header_rejected_without_creating_sidecars(self):
        with tempfile.TemporaryDirectory() as d:
            path=self.make(d);SqliteReplayLedger(path,expected=PINS,create=True).close()
            db=sqlite3.connect(path);self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0],'wal');db.close()
            self.assertFalse(os.path.exists(path+'-wal'))
            before=Path(path).read_bytes()
            with self.assertRaises(ValueError):SqliteReplayLedger(path,expected=PINS)
            self.assertFalse(os.path.exists(path+'-wal'));self.assertFalse(os.path.exists(path+'-shm'))
            self.assertEqual(Path(path).read_bytes(),before)

    def test_shared_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d,0o777)
            try:
                with self.assertRaises(ValueError):SqliteReplayLedger(self.make(d),expected=PINS,create=True)
                self.assertFalse(os.path.exists(self.make(d)))
            finally:os.chmod(d,0o700)


if __name__ == "__main__": unittest.main()
