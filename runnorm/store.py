"""Single local writer per transaction. Store outside source and generated views."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    body = value if isinstance(value, bytes) else encode(value).encode()
    return hashlib.sha256(body).hexdigest()


def open_store(path):
    p = Path(path)
    if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1)):
        raise ValueError("state must be a regular private file")
    db = sqlite3.connect(p, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    return db


@contextmanager
def writing(db):
    nested = db.in_transaction
    db.execute("SAVEPOINT rn_write" if nested else "BEGIN IMMEDIATE")
    try:
        yield
        db.execute("RELEASE rn_write" if nested else "COMMIT")
    except BaseException:
        if nested:
            db.execute("ROLLBACK TO rn_write")
            db.execute("RELEASE rn_write")
        else:
            db.rollback()
        raise


@contextmanager
def reading(db):
    own = not db.in_transaction
    if own:
        db.execute("BEGIN")
    try:
        yield
    finally:
        if own:
            db.rollback()  # End only this read snapshot, never close the caller's transaction.
