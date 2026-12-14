"""W05. Check the assigned subset, not the release number. Never mark a chat as loaded."""
import json
from . import notifications
from .engine import decide
from .releases import projection
from .actions import Action
from .store import digest, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS work (
 project TEXT, task TEXT, attempt INTEGER, endpoint TEXT, holder TEXT, generation INTEGER,
 started INTEGER, through INTEGER, active INTEGER, channel TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS reports (
 project TEXT, task TEXT, attempt INTEGER, due INTEGER, state TEXT,
 PRIMARY KEY(project,task,attempt,due));
CREATE TABLE IF NOT EXISTS report_intents (
 project TEXT, task TEXT, attempt INTEGER, due INTEGER, detail TEXT NOT NULL,
 PRIMARY KEY(project,task,attempt,due));
CREATE TABLE IF NOT EXISTS gates (
 project TEXT, task TEXT, endpoint TEXT, version TEXT, requested_write INTEGER, reason TEXT, at INTEGER);
"""


REPORT = " WHERE project=? AND task=? AND attempt=? AND due=?"


def _matches(row, holder, token):
    return (holder == row["holder"] and type(token) is tuple and token == (row["attempt"], row["generation"])
            and all(type(n) is int for n in token))


def _notice(slot, detail):
    return Action(slot[0], "notify", "progress:"+slot[1], digest(("progress", *slot)), detail)


class _ProgressPort:
    """Keep the original port key across an ownership change. A bare acknowledgement has no proof."""
    def __init__(self, port, slot):
        self.port, self.key = port, ("progress", *slot)

    def _receipt(self, key, value):
        if (isinstance(value, dict) and value.get("key") == self.key
                and all(type(n) is int for n in value["key"][3:])):
            if value.get("state") == "confirmed" and (
                    not isinstance(value.get("proof"), str) or not value["proof"].strip()):
                return None
            return dict(value, key=key)

    def lookup(self, key):
        return self._receipt(key, self.port.lookup(self.key))

    def apply(self, key, action):
        if key != action.key or action.version != digest(self.key):
            raise ValueError("wrong progress slot")
        return self._receipt(key, self.port.send(self.key))


class Work:
    def __init__(self, releases, *, ops=None):
        if ops is not None and ops.db is not releases.db:
            raise ValueError("one progress ledger required")
        self.ops = ops
        self.rules = releases
        self.db = releases.db
        self.db.executescript(SCHEMA)

    def assignment(self, project, task, endpoint):
        row = self.db.execute("SELECT * FROM assignments WHERE project=? AND task=? AND endpoint=?",
                              (project, task, endpoint)).fetchone()
        if not row:
            raise PermissionError("no assignment")
        return row

    def start(self, project, task, endpoint, holder, now, channel=None):
        with writing(self.db):
            self.rules.endpoint(endpoint)
            self.assignment(project, task, endpoint)
            if (not isinstance(holder, str) or not holder.strip() or type(now) is not int or now < 0
                    or (channel is not None and (not isinstance(channel, str) or not channel.strip()))):
                raise ValueError("invalid holder, clock or channel")
            prev = self.db.execute("SELECT * FROM work WHERE project=? AND task=?", (project, task)).fetchone()
            if prev and prev["active"]:
                raise ValueError("active attempt")
            attempt = 1 if not prev else prev["attempt"] + 1
            self.db.execute("INSERT OR REPLACE INTO work VALUES(?,?,?,?,?,?,?,?,1,?)",
                            (project, task, attempt, endpoint, holder, 1, now, now, channel))
            return attempt, 1

    def row(self, project, task):
        row = self.db.execute("SELECT * FROM work WHERE project=? AND task=?", (project, task)).fetchone()
        if not row:
            raise LookupError("unregistered task")
        return row

    def _enabled(self, scope):
        return set(scope).isdisjoint(key for key, in self.db.execute("SELECT name FROM denied"))

    def current(self, project, task):
        r = self.row(project, task)
        return self.assignment(project, task, r["endpoint"])["required"]

    def handoff(self, project, task):
        r = self.row(project, task)
        self.rules.endpoint(r["endpoint"])
        rule = self.assignment(project, task, r["endpoint"])
        if not r["active"] or not self._enabled(json.loads(rule["scope"])):
            raise PermissionError("inactive assignment or withdrawn rule")
        return rule["required"], r["attempt"], r["generation"]

    def _check(self, project, task, holder, token, version, now, write):
        r = self.row(project, task)
        ep = self.db.execute("SELECT * FROM endpoints WHERE name=?", (r["endpoint"],)).fetchone()
        rule = self.assignment(project, task, r["endpoint"])
        scope = json.loads(rule["scope"])
        trusted = ep["verified"]
        verified = (bool(trusted) and not ep["error"] and
                    projection(self.rules.get(trusted), scope) == rule["required"])
        result = decide("gate", required=rule["required"], supplied=version,
                        owner=_matches(r, holder, token),
                        authorized=bool(ep["allowed"]) and self._enabled(scope),
                        active=bool(r["active"]), verified=verified, closed=ep["mode"] == "chat", write=write)
        self.db.execute("INSERT INTO gates VALUES(?,?,?,?,?,?,?)",
                        (project, task, r["endpoint"], rule["required"], write, result["reason"], now))
        return dict(result, loaded=ep["loaded"], required=rule["required"])

    def check(self, project, task, holder, token, version, now, write=False):
        with writing(self.db):
            return self._check(project, task, holder, token, version, now, write)

    def _owned(self, project, task, holder, token):
        r = self.row(project, task)
        if not r["active"] or not _matches(r, holder, token):
            raise PermissionError("not the current owner")
        return r

    def take(self, project, task, holder, token, successor, endpoint):
        """Authenticated current owner hands over; same attempt keeps its report keys."""
        with writing(self.db):
            r = self._owned(project, task, holder, token)
            if not isinstance(successor, str) or not successor.strip() or successor == holder:
                raise ValueError("different holder required")
            self.rules.endpoint(r["endpoint"])
            self.rules.endpoint(endpoint)
            old = self.assignment(project, task, r["endpoint"])
            new = self.assignment(project, task, endpoint)
            if old["scope"] != new["scope"]:
                raise PermissionError("assignment changed")
            self.db.execute("UPDATE work SET holder=?,endpoint=?,generation=generation+1 WHERE project=? AND task=?",
                            (successor, endpoint, project, task))
            return r["attempt"], r["generation"] + 1

    def finish(self, project, task, holder, token):
        with writing(self.db):
            r = self._owned(project, task, holder, token)
            self.db.execute("UPDATE work SET active=0 WHERE project=? AND task=?", (project, task))
            self.db.execute("""UPDATE reports SET state='cancelled'
                               WHERE project=? AND task=? AND attempt=? AND state='queued'""",
                            (project, task, r["attempt"]))

    def tick(self, project, task, holder, token, version, now):
        with writing(self.db):
            r = self.row(project, task)
            if not r["active"]:
                return {"state": "stopped", "due": []}
            gate = self._check(project, task, holder, token, version, now, True)
            if not gate["ok"]:
                return {"state": gate["reason"], "due": []}
            run = decide("progress", started=r["started"], through=r["through"], now=now,
                         active=True, channel=bool(r["channel"]))
            for due in run["due"]:
                self.db.execute("INSERT INTO reports VALUES(?,?,?,?,'queued')",
                                (project, task, r["attempt"], due))
            if run["due"]:
                self.db.execute("UPDATE work SET through=? WHERE project=? AND task=?",
                                (run["due"][-1], project, task))
            return run

    def _report(self, slot):
        row = self.db.execute("SELECT state FROM reports"+REPORT, slot).fetchone()
        if not row:
            raise LookupError("no such progress slot")
        return row[0]

    def _notice_for(self, row, due):
        p, t = row["project"], row["task"]
        detail = digest([row["channel"], row["endpoint"], row["holder"], row["generation"], self.current(p, t)])
        action = _notice((p, t, row["attempt"], due), detail)
        return notifications.bind(self.ops, action) if self.ops else action

    def progress_action(self, project, task, due):
        row = self.row(project, task)
        if (type(due) is not int or not row["active"] or not row["channel"]
                or self._report((project, task, row["attempt"], due)) != "queued"):
            raise ValueError("no queued progress report")
        return self._notice_for(row, due)

    def _project_report(self, slot, status):
        if status in ("confirmed", "blocked"):
            status = "delivered" if status == "confirmed" else "blocked"
            self.db.execute("UPDATE reports SET state=?"+REPORT+" AND state='unknown'", (status, *slot))
        return status

    def _recover_report(self, actor, slot, port):
        saved = self.db.execute("SELECT detail FROM report_intents"+REPORT, slot).fetchone()
        if not saved:
            return "review"  # No permission to replay a pre-W11 report with an uncertain outcome.
        notice = notifications.bind(self.ops, _notice(slot, saved[0]))
        port = notifications.port_for(port, notice)
        if port is None:
            return "unavailable"
        result = self.ops._locked_recovery(actor, notice, None, _ProgressPort(port, slot), lambda: False)
        return self._project_report(slot, result)

    def reconcile(self, actor, project, port):
        """A read-only operator can reconcile past attempts without the old owner's send permission."""
        if not self.ops or self.ops.allowed(actor, project, "read") is not True:
            raise PermissionError("no progress receipt authority")
        pending = self.db.execute("""SELECT project,task,attempt,due FROM reports
                WHERE project=? AND state='unknown' ORDER BY task,attempt,due""", (project,)).fetchall()
        return {("progress", *r): self._recover_report(actor, tuple(r), port) for r in pending}

    def deliver(self, project, task, holder, token, version, now, due, port):
        ops = self.ops
        if not ops or ops.allowed(holder, project, "read") is not True:
            return "denied"
        row = self.row(project, task)
        if not _matches(row, holder, token):
            return "stale-owner"
        if type(now) is not int or type(due) is not int:
            raise ValueError("integer progress clocks required")
        slot = project, task, token[0], due
        state = self._report(slot)
        if state == "unknown":
            return self._recover_report(holder, slot, port)
        if state != "queued" or min(now, ops.clock()) < due:
            return state
        gate = self.check(project, task, holder, token, version, now, True)
        if not gate["ok"]:
            return gate["reason"]
        action = self._notice_for(row, due)
        if reason := notifications.hold(ops, action):
            return reason
        port = notifications.port_for(port, action)
        if port is None:
            return "unavailable"
        if (not ops.writer or not ops.permitted(holder, action, action.key)
                or ops.allowed(holder, project, "read") is not True):
            return "denied"
        adapter = _ProgressPort(port, slot)
        try:
            if port.lookup(adapter.key) != "absent":
                # A prior acknowledgement may disappear from the port later. Never treat that as a new slot.
                self.db.execute("UPDATE reports SET state='unknown'"+REPORT+" AND state='queued'", slot)
                return "review"
        except OSError:
            return "unknown"

        def prepare():
            if self._report(slot) != "queued":
                return False
            self.db.execute("INSERT INTO report_intents VALUES(?,?,?,?,?)", (*slot, action.detail))
            self.db.execute("UPDATE reports SET state='unknown'"+REPORT, slot)
            return True

        def current():
            return (ops.allowed(holder, project, "read") is True and ops.clock() >= due
                    and self._report(slot) == "unknown"
                    and self.check(project, task, holder, token, version, ops.clock(), True)["ok"]
                    and self._notice_for(self.row(project, task), due) == action)

        result = ops._run(holder, action, action.key, adapter, prepare, current)
        return self._project_report(slot, result)
