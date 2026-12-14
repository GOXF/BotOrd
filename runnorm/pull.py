"""Opt-in consumer of #199 watch.py → ops-pull.py and the existing periodic pull."""
import os
from pathlib import Path
import time

from .releases import Releases
from .store import open_store


def after_pull(*, loaders=None):
    path = os.environ.get("AIW_RULE_LEDGER")
    if not path:
        return
    root = Path(path)
    if not root.is_absolute() or not root.is_file():
        raise ValueError("explicit existing release ledger required")
    db = open_store(root)
    try:
        Releases(db).sweep(int(time.time()), loaders=loaders)
    finally:
        db.close()


def published():
    """One read-only SQLite snapshot per request; do not fall back to current files on failure."""
    import json
    import sqlite3
    from .releases import checked
    name = os.environ.get("AIW_RULE_ENDPOINT")
    if not name:
        return None
    path = Path(os.environ.get("AIW_RULE_LEDGER", ""))
    if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise PermissionError("release ledger unavailable")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("BEGIN")
        row = db.execute("""SELECT r.body,r.checksum,r.seq FROM releases r JOIN endpoints e
                           ON e.received=r.seq WHERE e.name=? AND e.allowed=1""", (name,)).fetchone()
        if not row:
            raise PermissionError("no readable release")
        body = checked(json.loads(row[0]), row[1])
        if row[2] != body["seq"]:
            raise ValueError("wrong serial")
        for key, in db.execute("SELECT name FROM denied"):
            body["entries"].pop(key, None)
        return body
    finally:
        db.close()
