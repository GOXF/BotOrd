"""W08: six transports, one authenticated handback. No caller-supplied authority."""
from html import escape
import json
from pathlib import Path
import sys
from uuid import uuid4

from .legacy import legacy_row
from .store import digest, encode, open_store, writing
from .tasks import Book, present

KINDS = ("chat", "file", "browser", "http", "cli", "mcp")
SCHEMA = """
CREATE TABLE IF NOT EXISTS access (
 project TEXT, principal TEXT, read_ok INTEGER, export_ok INTEGER, return_ok INTEGER,
 generation INTEGER, PRIMARY KEY(project,principal));
CREATE TABLE IF NOT EXISTS tickets (
 ref TEXT PRIMARY KEY, project TEXT, principal TEXT, generation INTEGER, task TEXT,
 rev INTEGER, kind TEXT, required TEXT, expires INTEGER, issued_hash TEXT);
CREATE TABLE IF NOT EXISTS handbacks (
 ref TEXT PRIMARY KEY, result TEXT, evidence TEXT, at INTEGER, reviewer TEXT, reviewed INTEGER);
"""


def split_packet(packet, width=360):
    if not 16 <= width <= 4096:
        raise ValueError("invalid part width")
    body = encode(packet)
    if len(body.encode()) > 65536:
        raise ValueError("over packet limit")
    checksum = digest(body.encode())
    pieces = [body[i:i+width] for i in range(0, len(body), width)]
    return [dict(index=i, count=len(pieces), sha256=checksum, part=s) for i, s in enumerate(pieces)]


def assemble(parts):
    if not 0 < len(parts) <= 4096:
        raise ValueError("missing or oversized packet")
    ordered = sorted(parts, key=lambda p: p["index"])
    tag = ordered[0]["sha256"]
    for i, p in enumerate(ordered):
        if (type(p["index"]) is not int or p["index"] != i or p["count"] != len(parts)
                or p["sha256"] != tag or not isinstance(p["part"], str) or len(p["part"]) > 4096):
            raise ValueError("mixed, duplicate or missing part")
    body = "".join(p["part"] for p in ordered).encode()
    if len(body) > 65536 or digest(body) != tag:
        raise ValueError("packet mismatch")
    return json.loads(body)


def _brief(ref, item, kind, version, expires):
    view = legacy_row(item)
    return dict(ref=ref, project=item["project"], task=item["id"], rev=item["rev"], version=version,
                title=view["text"], due=view["due"], kind=kind, expires=expires)


def reviewed_tasks(db, project, endpoint):
    """Only an independent W08 review counts, not a successful rules check or a stale handback."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"work", "tasks", "access", "tickets", "handbacks"} <= tables:
        return set()
    rows = db.execute("""SELECT t.*, w.attempt, w.generation AS epoch, s.snapshot, s.checksum
        FROM tickets t JOIN handbacks h ON h.ref=t.ref AND h.reviewed=1 AND h.reviewer<>t.principal
        JOIN tasks s ON s.project=t.project AND s.task=t.task AND s.rev=t.rev
        JOIN access x ON x.project=t.project AND x.principal=t.principal AND x.generation=t.generation
        JOIN work w ON w.project=t.project AND w.task=t.task AND w.holder=t.principal
        JOIN assignments a ON a.project=t.project AND a.task=t.task AND a.endpoint=w.endpoint
        WHERE t.project=? AND w.endpoint=? AND a.required=t.required AND x.read_ok AND x.return_ok
        AND (t.kind<>'file' OR x.export_ok)""", (project, endpoint))
    result = set()
    for row in rows:
        item = json.loads(row["snapshot"])
        if digest(item) != row["checksum"]:
            raise ValueError("damaged reviewed task")
        packet = _brief(row["ref"], item, row["kind"], row["required"], row["expires"])
        if digest([packet, row["attempt"], row["epoch"]]) == row["issued_hash"]:
            result.add(row["task"])
    return result


class Intake:
    def __init__(self, book, applicable):
        self.book, self.db, self.applicable = book, book.db, applicable
        self.db.executescript(SCHEMA)

    def grant(self, project, principal, *, read=True, export=False, submit=False):
        if not project or not principal or not all(type(x) is bool for x in (read, export, submit)):
            raise ValueError("authenticated principal required")
        self.db.execute("""INSERT INTO access VALUES(?,?,?,?,?,1) ON CONFLICT(project,principal)
                           DO UPDATE SET read_ok=excluded.read_ok,export_ok=excluded.export_ok,
                           return_ok=excluded.return_ok,generation=generation+1""",
                        (project, principal, read, export, submit))

    def _access(self, identity, kind, submit=False):
        row = self.db.execute("SELECT * FROM access WHERE project=? AND principal=?", identity).fetchone()
        if (kind not in KINDS or not row or not row["read_ok"] or
                (kind == "file" and not row["export_ok"]) or (submit and not row["return_ok"])):
            raise PermissionError("not authorized for this project or transport")
        return row

    def issue(self, identity, task, kind, now):
        with writing(self.db):
            access = self._access(identity, kind)
            item = self.book.get(identity[0], task)
            if not present(item):
                raise ValueError("inactive task")
            version, attempt, generation = self.applicable(identity[0], task)
            if not version:
                raise PermissionError("missing applicable version")
            packet = _brief(uuid4().hex, item, kind, version, now+86400)
            self.db.execute("INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (packet["ref"], *identity, access["generation"], task, item["rev"], kind, version,
                             packet["expires"], digest([packet, attempt, generation])))
            return packet

    def _validate(self, identity, packet, now):
        if not isinstance(packet, dict):
            raise ValueError("bad packet")
        kind = packet.get("kind")
        access = self._access(identity, kind, True)
        ticket = self.db.execute("SELECT * FROM tickets WHERE ref=?", (packet.get("ref"),)).fetchone()
        if (not ticket or (ticket["project"], ticket["principal"], ticket["generation"]) != (*identity, access["generation"])
                or ticket["expires"] <= now):
            raise PermissionError("packet binding expired or changed")
        version, attempt, generation = self.applicable(identity[0], ticket["task"])
        if ticket["issued_hash"] != digest([packet, attempt, generation]):
            raise PermissionError("packet changed or previous attempt")
        row = self.book.get(identity[0], ticket["task"])
        if not present(row) or row["rev"] != ticket["rev"] or version != ticket["required"]:
            raise ValueError("outdated task or rules")
        return ticket

    def submit(self, identity, packet, evidence, now):
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence.encode()) > 4096:
            raise ValueError("bounded evidence reference required")
        with writing(self.db):
            ref = self._validate(identity, packet, now)["ref"]
            result = digest([ref, evidence])
            old = self.db.execute("SELECT result FROM handbacks WHERE ref=?", (ref,)).fetchone()
            if old and old[0] != result:
                raise ValueError("conflicting replay")
            self.db.execute("INSERT OR IGNORE INTO handbacks VALUES(?,?,?,?,NULL,NULL)", (ref, result, evidence, now))
            return {"ref": ref, "result": result, "replay": bool(old)}

    def review(self, identity, packet, reviewer, now, verify):
        with writing(self.db):
            ticket = self._validate(identity, packet, now)
            if not isinstance(reviewer, str) or not reviewer.strip() or reviewer.strip() == identity[1]:
                raise PermissionError("independent review required")
            ref = ticket["ref"]
            row = self.db.execute("SELECT * FROM handbacks WHERE ref=?", (ref,)).fetchone()
            if not row:
                raise ValueError("no returned evidence")
            if row["reviewed"] is not None:
                return bool(row["reviewed"])
            passed = verify(ticket["task"], row["evidence"], ticket["required"]) is True
            self._validate(identity, packet, now)
            self.db.execute("UPDATE handbacks SET reviewer=?,reviewed=? WHERE ref=?", (reviewer, passed, ref))
            return passed


def display(packet):
    """No scripts needed. The original browser auth guard still runs before this handler."""
    if packet["kind"] == "browser":
        return ('<form method="post" action="/__tasks/handback"><label>交付凭证 · '
                + escape(packet["title"]) + '<input name="evidence" required></label>'
                + '<input type="hidden" name="packet" value="' + escape(encode(packet), quote=True)
                + '"><button>交回复核</button></form>')
    if packet["kind"] == "file":
        return split_packet(packet)
    return encode(packet)


def routes(intake, identity, path, method, body, now, authenticated):
    """Mounted after #199 login. None leaves existing state, task-add and other handlers intact."""
    if path not in ("/__tasks/brief", "/__tasks/handback"):
        return None
    if authenticated is not True:
        return 401, {"error": "login required"}
    try:
        if path == "/__tasks/brief" and method == "GET":
            kind = body.get("kind", "http")
            if kind not in ("http", "browser"):
                return 400, {"error": "unsupported transport"}
            return 200, display(intake.issue(identity, body["task"], kind, now))
        if path == "/__tasks/handback" and method == "POST":
            packet = body["packet"]
            packet = json.loads(packet) if isinstance(packet, str) else packet
            if packet["kind"] not in ("http", "browser"):
                return 400, {"error": "wrong transport"}
            return 200, intake.submit(identity, packet, body["evidence"], now)
    except PermissionError:
        return 403, {"error": "not authorized"}
    except (KeyError, TypeError, ValueError, LookupError):
        return 409, {"error": "invalid or stale"}
    return 405, {"error": "method not allowed"}


def register_mcp(mcp, intake, identity, clock):
    @mcp.tool
    def task_brief(task: str) -> dict:
        """Read the assigned task and version."""
        return intake.issue(identity, task, "mcp", clock())

    @mcp.tool
    def task_return(packet: dict, evidence: str) -> dict:
        """Submit one result to review, never mark the task complete."""
        if packet.get("kind") != "mcp":
            raise ValueError("wrong transport")
        return intake.submit(identity, packet, evidence, clock())


def cli():
    # Explicit local harness: the host provides the database and bound identity, not a chat message.
    import argparse
    import time
    p = argparse.ArgumentParser()
    p.add_argument("state", type=Path)
    p.add_argument("project")
    p.add_argument("principal")
    p.add_argument("action", choices=("read", "return"))
    args = p.parse_args()
    if not args.state.is_file():
        p.error("existing local ledger required")
    db = open_store(args.state)
    try:
        from .work import Work
        from .releases import Releases
        work = Work(Releases(db))
        intake = Intake(Book(db), work.handoff)
        identity = args.project, args.principal
        body = json.load(sys.stdin)
        now = int(time.time())
        if args.action == "read":
            print(display(intake.issue(identity, body["task"], "cli", now)))
        elif body["packet"]["kind"] == "cli":
            print(encode(intake.submit(identity, body["packet"], body["evidence"], now)))
        else:
            raise ValueError("wrong transport")
    finally:
        db.close()


if __name__ == "__main__":
    cli()
