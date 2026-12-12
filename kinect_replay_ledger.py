"""Bounded, durable replay state for one pinned Kinect stream.

This is a consistency ledger only; it is not sensor authentication or a
physical-safety mechanism.
Paths must be in a trusted, private directory. File identity checks mitigate
accidental replacement, not a malicious owner changing files between syscalls.
SQLite FULL sync plus directory fsync is not a hardware power-loss certification.
"""
import os
import re
import sqlite3
import stat
import threading
import uuid
from pathlib import Path

MAX_SEQUENCE = 2**53 - 1
MAX_STAMP_NS = (2**31 - 1) * 1_000_000_000 + 999_999_999
APPLICATION_ID = 0x544B524C  # TKRL
SCHEMA_VERSION = 1
MAX_DB_BYTES = 16 * 1024 * 1024
METADATA_SQL = 'CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)'
STATE_SQL = 'CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), sequence INTEGER NOT NULL, stamp_ns INTEGER NOT NULL)'
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")
_SERIAL = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _state(row):
    if (row is None or len(row) != 3 or type(row[0]) is not int or row[0] != 1 or
            type(row[1]) is not int or type(row[2]) is not int or
            not 0 <= row[1] <= MAX_SEQUENCE or not 0 <= row[2] <= MAX_STAMP_NS or
            ((row[1] == 0) != (row[2] == 0))):
        raise ValueError('Invalid persisted replay state')
    return {'sequence': row[1], 'stamp_ns': row[2]}


def _identity(path):
    value = os.lstat(path)
    if (not stat.S_ISREG(value.st_mode) or value.st_nlink != 1 or
            value.st_uid != os.getuid() or stat.S_IMODE(value.st_mode) != 0o600 or
            value.st_size > MAX_DB_BYTES):
        raise ValueError('Ledger must be a bounded private regular file')
    return value.st_dev, value.st_ino


def _sidecars(path):
    for suffix in ('-wal', '-shm'):
        if os.path.lexists(path+suffix):
            raise ValueError('WAL/SHM sidecars are not supported')
    if os.path.lexists(path+'-journal'):
        _identity(path+'-journal')  # Bound and reject links before SQLite opens.


def _header(path, identity):
    # Reject WAL database headers BEFORE SQLite can create WAL/SHM sidecars.
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != identity:
            raise ValueError('Ledger replaced before bounded header read')
        header = os.read(descriptor, 100)
        if len(header) != 100 or header[:16] != b'SQLite format 3\x00' or header[18:20] != b'\x01\x01':
            raise ValueError('Unknown or non-DELETE SQLite header')
    finally:
        os.close(descriptor)


def _pins(value):
    if type(value) is not dict or set(value) != {"serial", "boot", "session", "driver_sha256"}:
        raise ValueError("exact source pins required")
    out = dict(value)
    if type(out["serial"]) is not str or not _SERIAL.fullmatch(out["serial"]):
        raise ValueError("invalid serial")
    for key in ("boot", "session"):
        if type(out[key]) is not str or str(uuid.UUID(out[key])) != out[key]:
            raise ValueError("invalid UUID pin")
    if (type(out["driver_sha256"]) is not str or out["driver_sha256"] != out["driver_sha256"].lower()
            or not _SHA.fullmatch(out["driver_sha256"])):
        raise ValueError("invalid driver hash")
    return out


class SqliteReplayLedger:
    def __init__(self, path, *, expected, create=False):
        if type(path) is not str or not os.path.isabs(path) or not path:
            raise ValueError("absolute filesystem path required")
        if type(create) is not bool:
            raise TypeError("create must be bool")
        self._path = path
        self._pins = _pins(expected)
        self._lock = threading.RLock()
        self._db = None
        directory = os.path.dirname(path)
        parent = os.stat(directory)
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o022:
            raise ValueError('Trusted non-shared parent directory required')
        _sidecars(path)
        made = False
        if create:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.fchmod(fd, 0o600)
                    created_identity = (os.fstat(fd).st_dev, os.fstat(fd).st_ino)
                finally:
                    os.close(fd)
                made = True
            except FileExistsError:
                raise FileExistsError("ledger already exists")
            except OSError:
                raise
        try:
            identity = _identity(path)
            if made and identity != created_identity:
                raise ValueError('Ledger replaced during creation')
            if not made:
                _header(path, identity)
                self._db = sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True,
                                          timeout=1.0, isolation_level=None)
                self._validate_existing()
                self._db.close(); self._db = None
                if _identity(path) != identity:
                    raise ValueError('Ledger replaced during read-only validation')
            self._db = sqlite3.connect(Path(path).as_uri() + '?mode=rw', timeout=1.0,
                isolation_level=None, check_same_thread=False, uri=True)
            if _identity(path) != identity:
                raise ValueError('Ledger replaced during reopen')
            if not made:
                self._validate_existing()  # Recheck same schema after RW reopen.
            self._db.execute("PRAGMA busy_timeout=1000")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=ON")
            if made:
                self._db.execute('BEGIN IMMEDIATE')
                self._db.execute("PRAGMA application_id = %d" % APPLICATION_ID)
                self._db.execute('PRAGMA user_version = %d' % SCHEMA_VERSION)
                self._db.execute(METADATA_SQL)
                self._db.execute(STATE_SQL)
                self._db.executemany("INSERT INTO metadata(key,value) VALUES(?,?)", [
                    ("schema", str(SCHEMA_VERSION)), ("serial", self._pins["serial"]),
                    ("boot", self._pins["boot"]), ("session", self._pins["session"]),
                    ("driver_sha256", self._pins["driver_sha256"])])
                self._db.execute("INSERT INTO state VALUES(1,0,0)")
                self._db.execute('COMMIT')
                directory_fd = os.open(directory, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
                try: os.fsync(directory_fd)
                finally: os.close(directory_fd)
            self._identity = identity
        except Exception:
            try: self._db.close()
            except Exception: pass
            raise

    def _validate_existing(self):
        if self._db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("unknown database application id")
        if self._db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
            raise ValueError('Unknown database schema version')
        if self._db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
            raise ValueError('Only bounded DELETE journaling is supported')
        objects = self._db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 4').fetchall()
        if set(objects) != {('table','metadata','metadata',METADATA_SQL),
                            ('table','state','state',STATE_SQL),
                            ('index','sqlite_autoindex_metadata_1','metadata',None)}:
            raise ValueError("unexpected database schema")
        rows = self._db.execute("SELECT key,value FROM metadata LIMIT 6").fetchall()
        meta = dict(rows)
        if len(rows) != 5 or meta.get("schema") != str(SCHEMA_VERSION) or any(meta.get(k) != v for k,v in self._pins.items()):
            raise ValueError("schema or source pins mismatch")
        rows = self._db.execute('SELECT id,sequence,stamp_ns FROM state LIMIT 2').fetchall()
        if len(rows) != 1:
            raise ValueError("invalid ledger state")
        return _state(rows[0])

    def _check_file(self):
        _sidecars(self._path)
        if _identity(self._path) != self._identity:
            raise ValueError('Ledger file identity changed')

    def read(self):
        with self._lock:
            self._check_file()
            return self._validate_existing()

    @property
    def source_pins(self):
        return dict(self._pins)

    def consume(self, *, previous_sequence, sequence, stamp_ns):
        vals = (previous_sequence, sequence, stamp_ns)
        if any(type(v) is not int for v in vals) or not (0 <= previous_sequence <= MAX_SEQUENCE and 1 <= sequence <= MAX_SEQUENCE and 1 <= stamp_ns <= MAX_STAMP_NS):
            return False
        with self._lock:
            try:
                self._check_file()
                self._db.execute("BEGIN IMMEDIATE")
                prior = self._validate_existing()
                ok = (prior['sequence'] == previous_sequence and sequence > prior['sequence']
                      and stamp_ns > prior['stamp_ns'])
                if ok:
                    self._db.execute("UPDATE state SET sequence=?,stamp_ns=? WHERE id=1", (sequence, stamp_ns))
                    self._db.execute("COMMIT")
                    self._check_file()
                    return True
                self._db.execute("ROLLBACK")
                return False
            except Exception:
                try: self._db.execute("ROLLBACK")
                except Exception: pass
                raise

    def close(self):
        with self._lock:
            if getattr(self, "_db", None) is not None:
                self._db.close(); self._db = None

    def __enter__(self): return self
    def __exit__(self, *_): self.close()
