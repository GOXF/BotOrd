"""W04: only the local publisher can set the tip. Notifications cannot supply content."""
import json
from pathlib import Path
import sys
from subprocess import SubprocessError

from .store import digest, encode, writing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import rulecatalog as catalog
import rulefp

RELOAD_PENDING = "reload pending"
SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
 seq INTEGER PRIMARY KEY, checksum TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS endpoints (
 name TEXT PRIMARY KEY, project TEXT NOT NULL, mode TEXT NOT NULL, allowed INTEGER NOT NULL,
 received INTEGER, loaded INTEGER, verified INTEGER, last_seen INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS assignments (
 project TEXT, task TEXT, endpoint TEXT, scope TEXT NOT NULL, phase TEXT NOT NULL,
 required TEXT, PRIMARY KEY(project,task,endpoint));
CREATE TABLE IF NOT EXISTS changes (
 endpoint TEXT, seq INTEGER, changed TEXT, at INTEGER, PRIMARY KEY(endpoint,seq));
CREATE TABLE IF NOT EXISTS denied (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS reloads (endpoint TEXT PRIMARY KEY, generation INTEGER NOT NULL);
"""


def package(root, seq):
    if type(seq) is not int or seq <= 0:
        raise ValueError("positive serial required")
    version = rulefp.applicable(root)
    text = {}
    for key, (name, _) in catalog.RULES.items():
        text[key] = rulefp.source(root, name).read_bytes().decode()
    # #169→#170 改了 WORKFLOW，未改 GLOBAL。旧入口也须能看出所依赖的正文已变。
    text["global-rules"] += "\n<!-- WORKFLOW.md sha256: " + digest(text["workflow"].encode()) + " -->\n"
    if "每 30 分钟的进度定时任务" in text["workflow"]:
        text["global-rules"] += "长任务等待子代理：每 30 分钟报进度，完成后取消。详见 WORKFLOW.md ③5。\n"
    if version != rulefp.applicable(root):
        raise ValueError("sources changed during publication")
    entries = {k: dict(path=catalog.RULES[k][0], sha256=digest(v.encode()), visibility="public", text=v)
               for k, v in text.items()}
    return dict(seq=seq, applicable=version, entries=entries)


def checked(body, checksum):
    if not body or digest(body) != checksum:
        raise ValueError("release checksum mismatch")
    if (set(body) != {"seq", "applicable", "entries"} or type(body["seq"]) is not int
            or set(body["entries"]) != set(catalog.RULES)):
        raise ValueError("unexpected release members")
    for key, v in body["entries"].items():
        if (set(v) != {"path", "sha256", "visibility", "text"} or v["visibility"] != "public"
                or v["path"] != catalog.RULES[key][0] or digest(v["text"].encode()) != v["sha256"]):
            raise ValueError("restricted or damaged entry")
    return body


def projection(body, scope):
    entries = body["entries"]
    if not scope or not set(scope) <= entries.keys():
        raise ValueError("missing or unknown applicable rules")
    return digest({k: entries[k]["sha256"] for k in sorted(set(scope))})


class Releases:
    def __init__(self, db):
        self.db = db
        db.executescript(SCHEMA)

    def get(self, seq=None):
        row = self.db.execute("SELECT * FROM releases WHERE ? IS NULL OR seq=? ORDER BY seq DESC LIMIT 1",
                              (seq, seq)).fetchone()
        if row is None:
            raise LookupError("no trusted release")
        data = checked(json.loads(row["body"]), row["checksum"])
        if data["seq"] != row["seq"]:
            raise ValueError("wrong serial")
        return data

    def publish(self, root, seq):
        # This call is for the trusted offline publisher, never the client or the watch hook.
        return self._append(package(root, seq))

    def restore(self, good, seq):
        body = self.get(good)
        if type(seq) is not int or seq <= good:
            raise ValueError("rollback requires a newer serial")
        return self._append(dict(body, seq=seq))

    def _append(self, body):
        checksum = digest(body)
        checked(body, checksum)
        with writing(self.db):
            current = self.db.execute("SELECT max(seq) FROM releases").fetchone()[0] or 0
            if body["seq"] != current + 1:
                raise ValueError("serial gap or replay")
            self.db.execute("INSERT INTO releases VALUES(?,?,?)", (body["seq"], checksum, encode(body)))
            self._rescan(body)
        return checksum

    def register(self, name, project, mode="managed"):
        if mode not in ("managed", "offline", "chat") or not name or not project:
            raise ValueError("invalid endpoint")
        self.db.execute("INSERT INTO endpoints(name,project,mode,allowed) VALUES(?,?,?,1)",
                        (name, project, mode))

    def revoke(self, name):
        self.db.execute("UPDATE endpoints SET allowed=0,error='revoked' WHERE name=?", (name,))

    def disable_rule(self, key):
        if key not in catalog.RULES:
            raise ValueError("unknown rule")
        self.db.execute("INSERT OR IGNORE INTO denied VALUES(?)", (key,))

    def endpoint(self, name):
        row = self.db.execute("SELECT * FROM endpoints WHERE name=?", (name,)).fetchone()
        if not row or not row["allowed"]:
            raise PermissionError("unregistered or revoked endpoint")
        return row

    def assign(self, name, task, scope, phase):
        with writing(self.db):
            ep = self.endpoint(name)
            if not task or phase not in ("queued", "offline", "running"):
                raise ValueError("bad assignment")
            version = projection(self.get(), scope)
            self.db.execute("INSERT INTO assignments VALUES(?,?,?,?,?,?)",
                            (ep["project"], task, name, encode(sorted(set(scope))), phase, version))

    def _rescan(self, body):
        for row in self.db.execute("SELECT rowid,scope FROM assignments WHERE phase IN ('queued','offline','running')"):
            self.db.execute("UPDATE assignments SET required=? WHERE rowid=?",
                            (projection(body, json.loads(row["scope"])), row["rowid"]))

    def sync(self, name, now, signal="poll", transport=None):
        if signal not in ("push", "poll", "resume"):
            raise ValueError("unknown notification")
        ep = self.endpoint(name)
        if ep["mode"] == "chat":
            raise PermissionError("closed client has no package channel")
        # Network reads stay outside the write transaction. Compare again just before commit.
        head = self.get()
        data = transport(head["seq"]) if transport else head
        checked(data, digest(head))
        with writing(self.db):
            ep = self.endpoint(name)
            seq = data["seq"]
            if self.get()["seq"] != seq:
                raise ValueError("newer trusted release available")
            if ep["received"] == seq:
                return []
            old = self.get(ep["received"])["entries"] if ep["received"] else {}
            changed = {k for k, v in data["entries"].items() if old.get(k) != v}
            # Include intermediate changes even when content reverted before reconnecting.
            for skipped in range((ep["received"] or 0) + 1, seq):
                mid = self.get(skipped)["entries"]
                changed.update(k for k in mid if mid[k] != data["entries"][k])
            self.db.execute("INSERT INTO changes VALUES(?,?,?,?)", (name, seq, encode(sorted(changed)), now))
            # A newer delivery is not proof that an earlier reload has finished.
            self.db.execute("""UPDATE endpoints SET received=?,last_seen=?,
                               error=CASE WHEN error=? THEN error END WHERE name=?""",
                            (seq, now, RELOAD_PENDING, name))
            return sorted(changed)

    def read(self, name, key):
        ep = self.endpoint(name)
        key = catalog.BY_PATH.get(key, key)
        if (not ep["received"] or key not in catalog.RULES
                or self.db.execute("SELECT 1 FROM denied WHERE name=?", (key,)).fetchone()):
            raise PermissionError("not available")
        row = self.get(ep["received"])["entries"][key]
        return dict(name=key, file=row["path"], text=row["text"], fingerprint=row["sha256"][:12])

    def acknowledge(self, name, seq, stage, now, error=None):
        with writing(self.db):
            ep = self.endpoint(name)
            if (stage not in ("loaded", "verified") or ep["received"] != seq
                    or type(seq) is not int or (ep["last_seen"] or 0) > now
                    or (stage == "verified" and ep["loaded"] != seq)):
                raise ValueError("out-of-order acknowledgement")
            if error:
                # Even a reload of the same revision needs fresh proof after a failure.
                self.db.execute("""UPDATE endpoints SET verified=NULL,loaded=?,error=?,last_seen=?
                                   WHERE name=?""",
                                (None if stage == "loaded" else ep["loaded"],
                                 "reload failed" if stage == "loaded" else "verification failed", now, name))
            elif stage == "loaded":
                self.db.execute("UPDATE endpoints SET loaded=?,verified=NULL,last_seen=?,error=NULL WHERE name=?",
                                (seq, now, name))
            else:
                self.db.execute("UPDATE endpoints SET verified=?,last_seen=?,error=NULL WHERE name=?",
                                (seq, now, name))

    def sweep(self, now, signal="poll", *, loaders=None):
        result = {}
        for ep in self.db.execute("SELECT name FROM endpoints WHERE allowed=1 AND mode='managed'").fetchall():
            name = ep["name"]
            result[name] = self.sync(name, now, signal)
            if loaders and name in loaders:
                load_and_verify(self, name, now, loaders[name], automatic=True)
        return result


def load_and_verify(rules, name, now, loader, *, automatic=False):
    """One authorized snapshot per reload. The loader must report what it actually read."""
    db = rules.db
    if db.in_transaction:
        raise ValueError("reload intent must commit before calling the consumer")
    with writing(db):
        ep = rules.endpoint(name)
        seq = ep["received"]
        if not seq or ep["mode"] == "chat":
            raise PermissionError("no managed delivery")
        # Decide and claim in the same transaction. Explicit recovery can read back a lost ACK.
        if type(now) is not int:
            raise ValueError("integer reload timestamp required")
        if automatic and (ep["error"] or ep["verified"] == seq or now < ep["last_seen"]
                          or seq != db.execute("SELECT max(seq) FROM releases").fetchone()[0]):
            return False
        if now < ep["last_seen"]:
            raise ValueError("stale reload")
        entries = rules.get(seq)["entries"]
        denied = {row[0] for row in db.execute("SELECT name FROM denied")}
        files = {key: row["text"] for key, row in entries.items() if key not in denied}
        if not files:
            raise PermissionError("no readable rules")
        db.execute("""INSERT INTO reloads VALUES(?,1) ON CONFLICT(endpoint)
                      DO UPDATE SET generation=generation+1""", (name,))
        query = "SELECT generation FROM reloads WHERE endpoint=?"
        generation = db.execute(query, (name,)).fetchone()[0]
        db.execute("UPDATE endpoints SET loaded=NULL,verified=NULL,last_seen=?,error=? WHERE name=?",
                   (now, RELOAD_PENDING, name))
    expected = {k: entries[k]["sha256"] for k in files}
    try:
        loaded = loader(files)
    except (OSError, ValueError, SubprocessError):
        loaded = None
    with writing(db):
        try:
            current = rules.endpoint(name)
        except PermissionError:
            return False
        if db.execute(query, (name,)).fetchone()[0] != generation or current["error"] != RELOAD_PENDING:
            return False
        if current["received"] != seq:
            # Leave the new revision unverified. A subsequent sweep can load it after a clean return.
            if loaded == expected:
                db.execute("UPDATE endpoints SET error=NULL WHERE name=?", (name,))
            return False
        if current["last_seen"] > now:
            return False
        if not isinstance(loaded, dict) or denied != {r[0] for r in db.execute("SELECT name FROM denied")}:
            rules.acknowledge(name, seq, "loaded", now, error=True)
            return False
        if loaded != expected:
            # A readback of a different revision cannot establish "loaded" for this one.
            db.execute("UPDATE endpoints SET error='verification failed' WHERE name=?", (name,))
            return False
        rules.acknowledge(name, seq, "loaded", now)
        rules.acknowledge(name, seq, "verified", now)
        return True
