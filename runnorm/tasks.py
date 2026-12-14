"""W07: append-only facts own the task; projected #199 rows never overwrite source data."""
from datetime import date
import json
from uuid import uuid4

from .engine import decide
from .store import digest, encode, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS task_events (
 project TEXT, event TEXT, task TEXT, rev INTEGER, action TEXT, input_hash TEXT, snapshot TEXT,
 previous TEXT, checksum TEXT, PRIMARY KEY(project,event), UNIQUE(project,task,rev));
CREATE TABLE IF NOT EXISTS tasks (
 project TEXT, task TEXT, rev INTEGER, snapshot TEXT, checksum TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS legacy_reads (
 project TEXT, task TEXT, saved TEXT, checksum TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS legacy_controls (
 project TEXT, task TEXT, defaults TEXT, applied TEXT, removed TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS aliases (
 project TEXT, source TEXT, task TEXT, PRIMARY KEY(project,source));
"""
FIELDS = {"group", "order", "q", "edit", "plan", "priority", "minutes", "capacity", "depends",
          "deferral", "blocked", "next", "owner", "evidence", "commitment", "confirmed", "due", "project_label"}
FINAL = {"done", "cancelled"}


class Review(ValueError):
    """Conflict, missing reference, or an ambiguous legacy identifier."""


def valid_patch(values):
    if not isinstance(values, dict) or values.keys() - FIELDS:
        raise ValueError("unknown task field")
    for key, value in values.items():
        if key in ("minutes", "capacity", "order", "priority", "q"):
            if type(value) is not int or value < 0 or (key == "q" and not 1 <= value <= 4):
                raise ValueError("invalid numeric field")
        elif key == "depends":
            if not isinstance(value, list) or not all(isinstance(k, str) and k for k in value):
                raise ValueError("invalid dependencies")
        elif key == "confirmed":
            if type(value) is not bool:
                raise ValueError("invalid confirmation")
        elif not isinstance(value, str):
            raise ValueError("expected text")
        elif key in ("plan", "due") and value and date.fromisoformat(value).isoformat() != value:
            raise ValueError("ISO date required")


def present(item):
    return item["state"]["phase"] not in FINAL and item["visible"]


class Book:
    def __init__(self, db, *, independent_previews=False):
        self.db = db
        self.independent_previews = independent_previews
        db.executescript(SCHEMA)

    @staticmethod
    def _checked(project, task, row):
        item = json.loads(row["snapshot"])
        if (digest(item) != row["checksum"] or (item["project"], item["id"]) != (project, task)
                or item["rev"] != row["rev"]):
            raise ValueError("projection damaged")
        return item

    def get(self, project, task):
        row = self.db.execute("SELECT rev,snapshot,checksum FROM tasks WHERE project=? AND task=?",
                              (project, task)).fetchone()
        if not row:
            raise LookupError("task outside project or unknown")
        return self._checked(project, task, row)

    def all(self, project):
        return [self._checked(project, row["task"], row) for row in self.db.execute(
            "SELECT task,rev,snapshot,checksum FROM tasks WHERE project=? ORDER BY task", (project,))]

    def resolve(self, project, source):
        hit = self.db.execute("SELECT task FROM aliases WHERE project=? AND source=?",
                              (project, source)).fetchone()
        return hit[0] if hit else None

    def _previous(self, project, event, signature):
        if not all(isinstance(v, str) and v.strip() for v in (project, event)):
            raise ValueError("project and event required")
        row = self.db.execute("SELECT task,input_hash FROM task_events WHERE project=? AND event=?",
                              (project, event)).fetchone()
        if row:
            if row["input_hash"] != signature:
                raise Review("same event id, different content")
            return self.get(project, row["task"])

    def _project(self, item):
        project, task = item["project"], item["id"]
        self.db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?)",
                        (project, task, item["rev"], encode(item), digest(item)))
        for source in item["sources"]:
            if self.resolve(project, source) not in (None, task):
                raise Review("source already linked")
            self.db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", (project, source, task))

    def _record(self, item, event, action, signature, prev):
        item["rev"] += 1
        self.db.execute("INSERT INTO task_events VALUES(?,?,?,?,?,?,?,?,?)",
                        (item["project"], event, item["id"], item["rev"], action,
                         signature, encode(item), prev, digest(item)))
        self._project(item)
        return item

    def ingest(self, project, event, source, title, *, link=None, legacy=None, fields=None):
        """source must be an immutable, project-local ID. link is a reviewed explicit relation."""
        fields = {} if fields is None else fields
        valid_patch(fields)
        if not all(isinstance(x, str) and x.strip() for x in (source, title)):
            raise Review("stable source and title required")
        aliases = [source] + (["legacy:" + legacy] if legacy else [])
        signature = digest(["ingest", aliases, link, title, fields])
        with writing(self.db):
            old = self._previous(project, event, signature)
            if old:
                return old
            ids = {self.resolve(project, k) for k in aliases} - {None}
            if link:
                self.get(project, link)
                ids.add(link)
            if len(ids) > 1 or (ids and not link and not self.resolve(project, source)):
                raise Review("ambiguous alias, explicit relation required")
            if ids:
                row = self.get(project, ids.pop())
                previous = digest(row)
                if legacy and not row["legacy"]:
                    row["legacy"] = legacy
                if source == row["primary"] and row["state"]["phase"] not in FINAL:
                    row.update(title=title, visible=True)
                row["sources"] = sorted(set(aliases) | set(row["sources"]))
            else:
                if any(x["title"].casefold() == title.casefold() for x in self.all(project)):
                    raise Review("same title is not evidence of identity")
                previous = ""
                row = dict(project=project, id=uuid4().hex, rev=0, title=title, primary=source,
                           sources=sorted(set(aliases)), legacy=legacy, visible=True, original_due=fields.get("due", ""),
                           attrs=fields, state=dict(phase="open", holder=None, expires=None, attempt=0,
                                                    generation=0), contact=None)
            return self._record(row, event, "ingest", signature, previous)

    def apply(self, project, task, event, rev, action, actor, generation, now, *, until=None,
              changes=None, confirm=False, evidence=None):
        if not actor or type(rev) is not int or type(generation) is not int or type(now) is not int:
            raise ValueError("invalid identity or version")
        signature = digest([task, rev, action, actor, generation, now, until, changes, confirm, evidence])
        with writing(self.db):
            prior = self._previous(project, event, signature)
            if prior:
                return prior
            row = self.get(project, task)
            state = row["state"]
            if rev != row["rev"] or generation != state["generation"]:
                raise Review("stale task or lease")
            previous = digest(row)
            if action in ("edit", "missing", "contact"):
                if state["phase"] in FINAL:
                    raise Review("terminal task")
                if action == "edit":
                    valid_patch(changes)
                    if state["phase"] == "held" and (state["holder"] != actor or now >= state["expires"]):
                        raise Review("not current holder")
                    if task in changes.get("depends", []):
                        raise Review("self dependency")
                    if any(k in changes and row["attrs"].get(k) and row["attrs"][k] != changes[k]
                           for k in ("plan", "due")):
                        self._stop(project, task, keep_previews=self.independent_previews)
                    row["attrs"].update(changes)
                elif action == "contact":
                    if state["phase"] != "held" or now < state["expires"] or not evidence:
                        raise Review("expiry and notice evidence required")
                    row["contact"] = {"actor": actor, "at": now, "evidence": evidence}
                else:
                    row["visible"] = False
            else:
                notice = row["contact"]
                authorized = bool(notice and notice["actor"] == actor and notice["at"] <= now)
                row["state"] = decide("transition", change=dict(current=state, action=action, actor=actor,
                    generation=generation, now=now, until=until, notice=authorized, confirmed=confirm))
                row["contact"] = None
                if evidence:
                    row["attrs"]["evidence"] = evidence
                if row["state"]["phase"] in FINAL:
                    self._stop(project, task)
            # Old clients preserve unknown fields. A timestamp is valid only for its own revision.
            row["event_time"] = {"rev": rev + 1, "at": now}
            return self._record(row, event, action, signature, previous)

    def _stop(self, project, task, *, keep_previews=False):
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='reminders'").fetchone():
            # The local desk has independent, channel-less calendar entries. Never retain a real delivery.
            self.db.execute("""UPDATE reminders SET enabled=0,revision=revision+1 WHERE project=? AND task=?
                               AND (NOT ? OR channel IS NOT NULL)""", (project, task, keep_previews))
            self.db.execute("""UPDATE slots SET status='cancelled' WHERE project=? AND task=?
                               AND status='queued'""", (project, task))

    def history(self, project, *, task=None):
        prior = {}
        sql, args = "SELECT * FROM task_events WHERE project=?", (project,)
        if task is not None:
            sql, args = sql + " AND task=?", (project, task)
        for event in self.db.execute(sql + " ORDER BY task,rev", args):
            row = json.loads(event["snapshot"])
            revision, previous = prior.get(event["task"], (0, ""))
            if (event["previous"] != previous or event["checksum"] != digest(row)
                    or event["rev"] != revision + 1 or row["rev"] != event["rev"]
                    or row["project"] != project or row["id"] != event["task"]):
                raise ValueError("event history mismatch")
            prior[row["id"]] = row["rev"], event["checksum"]
            yield row

    def rebuild(self, project):
        with writing(self.db):
            self.db.execute("DELETE FROM tasks WHERE project=?", (project,))
            self.db.execute("DELETE FROM aliases WHERE project=?", (project,))
            for row in self.history(project):
                self._project(row)
            return self.all(project)
