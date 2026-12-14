"""W11: separate permits per effect. No built-in network transport or implicit fallback."""
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path
import sys

from . import notifications
from .store import digest, writing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin/ci"))
import guardstate

SCHEMA = """
CREATE TABLE IF NOT EXISTS effects (
 id TEXT PRIMARY KEY, project TEXT, kind TEXT, object TEXT, content TEXT,
 status TEXT, receipt TEXT, tries INTEGER, touched INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS recoveries (
 id TEXT PRIMARY KEY, checks INTEGER, due INTEGER, last_error TEXT);
CREATE TABLE IF NOT EXISTS pilot (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), project TEXT NOT NULL, kind TEXT NOT NULL,
 plan TEXT NOT NULL, phase TEXT NOT NULL, writer TEXT NOT NULL, epoch INTEGER NOT NULL, since INTEGER NOT NULL);
"""
EXECUTION_KINDS = {"dispatch", "cancel", "comment"}
KINDS = EXECUTION_KINDS | {"notify", "writeback", "create", "render", "deploy", "repair",
                           "acceptance", "cutover", "retire", "publish_rule"}


def has_proof(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Action:
    project: str
    kind: str
    object: str
    version: str
    detail: str
    route: str = "default"

    def __post_init__(self):
        if self.kind not in KINDS or not all(type(v) is str and v.strip() for v in asdict(self).values()):
            raise ValueError("incomplete action")
        if self.route != "default" and (self.kind != "notify" or self.route not in notifications.CHANNELS):
            raise ValueError("invalid notification route")

    @property
    def key(self):
        # The business key is independent of account, restart and approval renewal.
        return digest([self.project, self.kind, self.object, self.version])

    @property
    def requires_source(self):
        return self.kind == "notify" or (self.kind == "writeback" and self.object.startswith("todo-close:"))

    def expected(self, principal):
        scope = dict(action=self.kind, project=self.project, object=self.object,
                     version=self.version, content=digest(self.detail), principal=principal)
        if self.route != "default":
            scope["route"] = self.route
        return scope


class Actions:
    def __init__(self, db, reader, allowed, clock, *, writer=None):
        self.db, self.reader, self.allowed, self.clock = db, reader, allowed, clock
        self.writer = writer
        self.db.executescript(SCHEMA + notifications.SCHEMA)

    def preview(self, actor, action):
        if self.allowed(actor, action.project, "read") is not True:
            raise PermissionError("no preview authority")
        return {"id": action.key, "kind": action.kind, "object": action.object, "status": "preview"}

    def _current_writer(self, action):
        row = self.db.execute("""SELECT project,kind,writer,epoch,phase FROM pilot
                               WHERE project=? AND kind=?""", (action.project, action.kind)).fetchone()
        if row is None:
            return self.writer is None
        return row["phase"] == "active" and self.writer is not None and self.writer.binding == tuple(row)[:4]

    def _still_authorized(self, actor, action):
        return self.allowed(actor, action.project, action.kind) is True and self._current_writer(action)

    def permitted(self, actor, action, ticket):
        return (bool(actor and ticket) and self._current_writer(action)
                and self.allowed(actor, action.project, action.kind) is True
                and guardstate.permits(ticket, action.expected(actor), self.reader)
                and self._still_authorized(actor, action))

    def record(self, action):
        row = self.db.execute("SELECT * FROM effects WHERE id=?", (action.key,)).fetchone()
        if row and row["content"] != digest(action.detail):
            raise ValueError("idempotency key reused for different content")
        if row and action.kind == "notify" and notifications.bind(self, action).route != action.route:
            raise ValueError("notification already bound to another route")
        return dict(row) if row else None

    def _save(self, action, status, reason, receipt=None):
        with writing(self.db):
            old = self.record(action)
            if not old:
                raise ValueError("no intent")
            if old["status"] == "confirmed":
                if receipt and old["receipt"] != receipt:
                    raise ValueError("conflicting proof")
                return "confirmed"
            if old["status"] == "manual" and status != "confirmed":
                return "manual"
            if status == "confirmed" and not has_proof(receipt):
                raise ValueError("missing proof")
            self.db.execute("UPDATE effects SET status=?,receipt=?,touched=?,reason=? WHERE id=?",
                            (status, receipt, self.clock(), reason, action.key))
            return status

    def reconcile(self, action, port):
        if action.requires_source:
            return "denied"
        return self._reconcile(action, port)

    def _reconcile(self, action, port):
        old = self.record(action)
        if not old:
            raise LookupError("intent missing")
        if old["status"] in ("confirmed", "blocked"):
            return old["status"]
        try:
            result = port.lookup(action.key)
        except (OSError, TimeoutError):
            return "unknown"
        if not isinstance(result, dict) or result.get("key") != action.key:
            return "unknown"
        if result.get("state") == "confirmed" and has_proof(result.get("proof")):
            return self._save(action, "confirmed", "readback", result["proof"])
        return old["status"]

    def execute(self, actor, action, ticket, port, prepare=None, *, current=None):
        """Prepare once; check live eligibility after the last approval read, not before it."""
        if action.kind in EXECUTION_KINDS or action.kind in {"acceptance", "cutover", "retire"}:
            return "denied"  # Only Runs can supply a live job check; review tickets never authorize writes.
        if action.requires_source:
            current = None  # A bound adapter must supply the live source, never a generic caller.
        return self._run(actor, action, ticket, port, prepare, current)

    def _run(self, actor, action, ticket, port, prepare, current):
        with ExitStack() as held:
            if self.writer is not None:
                try:
                    held.enter_context(self.writer.lock())
                except (BlockingIOError, PermissionError):
                    return "busy"
            return self._execute(actor, action, ticket, port, prepare, current)

    def _execute(self, actor, action, ticket, port, prepare, current):
        if not self.permitted(actor, action, ticket) or (action.requires_source and current is None):
            return "denied"
        with writing(self.db):
            if not self._current_writer(action):
                return "denied"
            old = self.record(action)
            if not old:
                if action.kind == "notify" and (reason := notifications.hold(self, action)):
                    return reason
                # Count in-flight dispatches and claim the slot in the same writer transaction.
                if action.kind == "dispatch" and (not prepare or prepare() is not True):
                    return "denied"
                self.db.execute("INSERT INTO effects VALUES(?,?,?,?,?,'unknown',NULL,1,?,'intent')",
                                (action.key, action.project, action.kind, action.object, digest(action.detail), self.clock()))
                if action.kind == "notify":
                    self.db.execute("INSERT INTO notification_routes VALUES(?,?)", (action.key, action.route))
                # Commit the local reservation and intent together, before any external call.
                if action.requires_source and (not prepare or prepare() is not True):
                    return self._save(action, "blocked", "object changed")
        if old:
            return self._reconcile(action, port)
        if action.kind != "dispatch" and not action.requires_source and prepare and prepare() is not True:
            return self._save(action, "blocked", "object changed")
        return self._submit(actor, action, ticket, port, current)

    def _submit(self, actor, action, ticket, port, current):
        if not self.permitted(actor, action, ticket):
            return self._save(action, "blocked", "authorization changed")
        if current is not None:
            if current() is not True:
                reason = "reservation changed" if action.kind == "notify" else "object changed"
                return self._save(action, "blocked", reason)
            if not self._still_authorized(actor, action):
                return self._save(action, "blocked", "authorization changed")
        if action.kind == "notify" and notifications.hold(self, action):
            return self._save(action, "blocked", "authorization changed")
        try:
            result = port.apply(action.key, action)
        except (OSError, TimeoutError):
            return self._reconcile(action, port)
        if not isinstance(result, dict) or result.get("key") != action.key:
            return "unknown"
        state = result.get("state")
        if state == "confirmed" and has_proof(result.get("proof")):
            return self._save(action, "confirmed", "acknowledged", result["proof"])
        if state in ("queued", "failed"):
            return self._save(action, state, "awaiting reconciliation")
        return "unknown"

    def recover(self, actor, action, ticket, port, still_current, finalize=None):
        """One reconciler per private ledger. Only proven non-application may be retried."""
        if action.requires_source or action.kind in EXECUTION_KINDS:
            return "denied"
        return self._locked_recovery(actor, action, ticket, port, still_current, finalize)

    def _locked_recovery(self, actor, action, ticket, port, still_current, finalize=None):
        path = self.db.execute("PRAGMA database_list").fetchone()["file"]
        if not path:
            raise ValueError("recovery requires durable storage")
        if self.allowed(actor, action.project, "read") is not True:
            return "denied"
        with ExitStack() as held:
            try:
                held.enter_context(guardstate.locked(path + ".recovery"))
                if self.writer is not None:
                    held.enter_context(self.writer.lock())
            except (BlockingIOError, PermissionError):
                return "busy"
            status = self._recover(actor, action, ticket, port, still_current)
            if status == "confirmed" and finalize:
                finalize(self.record(action)["receipt"])
            return status

    def _recover(self, actor, action, ticket, port, still_current):
        old = self.record(action)
        if not old:
            raise LookupError("no prior intention")
        if old["status"] in ("confirmed", "blocked"):
            return old["status"]
        entry = self.db.execute("SELECT * FROM recoveries WHERE id=?", (action.key,)).fetchone()
        now = self.clock()
        if entry and now < entry["due"]:
            return "cooldown"
        try:
            result = port.lookup(action.key)
        except OSError:
            result = None
        if not isinstance(result, dict) or result.get("key") != action.key:
            result = {}
        if result.get("state") == "confirmed" and has_proof(result.get("proof")):
            return self._save(action, "confirmed", "recovered by readback", result["proof"])
        if old["status"] == "manual":
            return "manual"
        checks = 1 + (entry["checks"] if entry else 0)
        definite = (result.get("state") == "failed" and result.get("applied") is False
                    and result.get("retryable") is True and has_proof(result.get("proof"))
                    and type(result.get("attempt")) is int and result["attempt"] == old["tries"])
        if definite and action.kind == "notify" and (reason := notifications.hold(self, action)):
            return reason
        reason = "proven failure" if definite else "unresolved receipt"
        with writing(self.db):
            self.db.execute("INSERT OR REPLACE INTO recoveries VALUES(?,?,?,?)",
                            (action.key, checks, now+60, reason))
        if checks >= 5 or (definite and old["tries"] >= 3):
            return self._save(action, "manual", "budget exhausted: " + reason)
        if not definite:
            return "queued" if result.get("state") == "queued" else "unknown"
        if action.kind not in ("notify", "writeback", "comment"):
            return self._save(action, "manual", "owner review required")
        if now - old["touched"] < 60:
            return "cooldown"
        if not self.permitted(actor, action, ticket) or still_current() is not True:
            return self._save(action, "blocked", "authority or object changed")
        with writing(self.db):
            if self.record(action) != old or not self._current_writer(action):
                return "changed"
            self.db.execute("""UPDATE effects SET tries=tries+1,status='unknown',touched=?,
                reason='retry intent' WHERE id=?""", (now, action.key))
        return self._submit(actor, action, ticket, port, still_current)

    def recover_send(self, actor, action, ticket, port, reminders, slot, *, source_current=None):
        return self._notify(actor, action, ticket, port, reminders, slot, recovery=True, source_current=source_current)

    def send(self, actor, action, ticket, port, reminders, slot, *, source_current=None):
        return self._notify(actor, action, ticket, port, reminders, slot, recovery=False, source_current=source_current)

    def _notify(self, actor, action, ticket, port, reminders, slot, *, recovery, source_current):
        if (reminders.db is not self.db or action.kind != "notify" or not isinstance(slot, tuple)
                or len(slot) != 5 or not isinstance(slot[2], str) or (action.project, action.object) != slot[:2]
                or action.version != digest(slot) or notifications.event(action.object) != "task"):
            return "denied"
        if notifications.bind(self, action) != action:
            return "denied"
        port = notifications.port_for(port, action)
        if port is None:
            return "unavailable"

        def bound():
            if not slot[2].startswith("manual:"):
                return True
            legacy = self.db.execute("SELECT 1 FROM legacy_reads WHERE project=? AND task=?", slot[:2]).fetchone()
            return not legacy or (self.writer is not None and callable(source_current))

        if not recovery and not bound():
            return "denied"

        def current():
            return (bound() and (source_current is None or source_current() is True)
                    and reminders.reserved(slot, self.clock()))

        if recovery:
            status = self._locked_recovery(actor, action, ticket, port, current)
        else:
            status = self._run(actor, action, ticket, port, lambda: reminders.reserve(slot, self.clock()), current)
        if status == "confirmed":
            reminders.confirm(slot, self.record(action)["receipt"], self.clock())
        elif status == "blocked":
            # No submission, or a proven non-application before a blocked retry.
            with writing(self.db):
                effect = self.record(action)
                if effect["status"] == "blocked" and effect["reason"] in (
                        "authorization changed", "reservation changed", "authority or object changed"):
                    self.db.execute("""UPDATE slots SET status='cancelled' WHERE project=? AND task=? AND name=?
                                     AND revision=? AND due=? AND status='unknown' AND receipt IS NULL""", slot)
        return status
