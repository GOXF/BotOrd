"""W07: one logical slot per local schedule revision. No worker is started here."""
from .engine import decide
from .store import digest, writing
from .tasks import present

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
 project TEXT, task TEXT, name TEXT, revision INTEGER, local TEXT, zone TEXT, period TEXT,
 channel TEXT, idx INTEGER, next_at INTEGER, enabled INTEGER, PRIMARY KEY(project,task,name));
CREATE TABLE IF NOT EXISTS reminder_changes (
 project TEXT, task TEXT, name TEXT, revision INTEGER, due INTEGER, kind TEXT,
 PRIMARY KEY(project,task,name));
CREATE TABLE IF NOT EXISTS slots (
 project TEXT, task TEXT, name TEXT, revision INTEGER, due INTEGER, status TEXT, receipt TEXT,
 PRIMARY KEY(project,task,name,revision,due));
"""
WHERE = " WHERE project=? AND task=? AND name=?"
SLOT = WHERE + " AND revision=? AND due=?"


def occurrence(local, zone, period, index=0):
    return decide("occurrence", local=local, zone=zone, period=period, index=index)["at"]


class Reminders:
    def __init__(self, book):
        self.book, self.db = book, book.db
        self.db.executescript(SCHEMA)

    def get(self, project, task, name):
        row = self.db.execute("SELECT * FROM reminders" + WHERE, (project, task, name)).fetchone()
        if not row:
            raise LookupError("unknown reminder")
        change = self.db.execute("SELECT kind FROM reminder_changes" + SLOT,
                                 (project, task, name, row["revision"], row["next_at"])).fetchone()
        return dict(row, change=change[0] if change else None)

    def _check_delivery(self, key, due):
        pending = self.db.execute("SELECT 1 FROM slots" + WHERE +
                                  " AND (status='unknown' OR (status IN ('delivered','recorded') AND due>=?))", (*key, due))
        if pending.fetchone():
            raise ValueError("reconcile prior delivery before rescheduling")

    def schedule(self, project, task, name, local, zone, period="once", channel=None, *, expected=0):
        if (not isinstance(name, str) or not name.strip() or type(expected) is not int or
                (channel is not None and (not isinstance(channel, str) or not channel.strip()))):
            raise ValueError("name and revision required")
        due = occurrence(local, zone, period)
        key = project, task, name
        with writing(self.db):
            if not present(self.book.get(project, task)):
                raise ValueError("cannot schedule unknown or finished task")
            old = self.db.execute("SELECT * FROM reminders" + WHERE, key).fetchone()
            if old and old["enabled"] and tuple(old[k] for k in ("local", "zone", "period", "channel")) == (
                    local, zone, period, channel):
                return old["revision"]
            if (old["revision"] if old else 0) != expected:
                raise ValueError("stale reminder")
            self._check_delivery(key, due)
            self.db.execute("UPDATE slots SET status='cancelled'" + WHERE + " AND status='queued'", key)
            self.db.execute("INSERT OR REPLACE INTO reminders VALUES(?,?,?,?,?,?,?,?,0,?,1)",
                            (*key, expected + 1, local, zone, period, channel, due))
        return expected + 1

    def legacy_sent(self, project, task, name):
        """#199 counted an outbox handoff as sent. Suppress replay, never invent an ACK."""
        with writing(self.db):
            r = self.get(project, task, name)
            key = project, task, name, r["revision"], r["next_at"]
            # An old outbox can surface after removal. A later re-add must still reconcile it.
            if not r["enabled"] and r["change"] not in ("paused", "cancelled"):
                return
            self.db.execute("DELETE FROM reminder_changes" + SLOT, key)
            self.db.execute("""INSERT INTO slots VALUES(?,?,?,?,?,'recorded',NULL)
                ON CONFLICT(project,task,name,revision,due) DO UPDATE SET status='recorded'
                WHERE slots.status='queued'""", key)
            self.db.execute("UPDATE reminders SET enabled=0" + WHERE, key[:3])

    def _change(self, key, expected, kind, to=None, now=None):
        with writing(self.db):
            r = self.get(*key)
            paused = r["change"] == "paused"
            if (type(expected) is not int or r["revision"] != expected
                    or (kind == "resumed" and not paused)
                    or (not r["enabled"] and not (paused and kind in {"resumed", "cancelled"}))
                    or (kind != "cancelled" and not present(self.book.get(*key[:2])))):
                raise ValueError("stale or inactive reminder")
            due = r["next_at"]
            if kind == "deferred" or to is not None:
                if type(to) is not int or to <= due:
                    raise ValueError("later time required")
                due = to
            if kind == "resumed" and (type(now) is not int or
                    (due <= now and (to is not None or r["period"] == "once"))):
                raise ValueError("choose a future time for an elapsed reminder")
            if kind != "cancelled":
                self._check_delivery(key, due)
            enabled = kind in {"resumed", "deferred"}
            self.db.execute("UPDATE slots SET status='cancelled'" + WHERE + " AND status='queued'", key)
            self.db.execute("UPDATE reminders SET next_at=?,enabled=?,revision=revision+1" + WHERE,
                            (due, enabled, *key))
            slot = *key, expected+1, due
            self.db.execute("INSERT OR REPLACE INTO reminder_changes VALUES(?,?,?,?,?,?)", (*slot, kind))
            if kind == "resumed" and due <= now:
                self._advance(slot, now)
            return expected+1

    def delay(self, project, task, name, expected, to):
        return self._change((project, task, name), expected, "deferred", to)

    def pause(self, project, task, name, expected):
        return self._change((project, task, name), expected, "paused")

    def resume(self, project, task, name, expected, now, *, to=None):
        return self._change((project, task, name), expected, "resumed", to, now)

    def cancel(self, project, task, name, expected):
        return self._change((project, task, name), expected, "cancelled")

    def preview(self, project, task, name, now):
        r = self.get(project, task, name)
        row = self.book.get(project, task)
        key = project, task, name, r["revision"], r["next_at"]
        status = self.db.execute("SELECT status FROM slots" + SLOT, key).fetchone()
        last = self.db.execute("SELECT due,receipt FROM slots" + WHERE +
                               " AND status='delivered' ORDER BY revision DESC,due DESC LIMIT 1", key[:3]).fetchone()
        return self._preview(row, r, now, status[0] if status else None, last)

    def project_views(self, project, items, now):
        """Display only. Writers always reread a single current slot via preview()."""
        by_id = {item["id"]: item for item in items if item["project"] == project}
        rows = self.db.execute("""SELECT r.*, c.kind AS change, s.status, prev.due AS last_due, prev.receipt
            FROM (SELECT *, next_at AS due FROM reminders WHERE project=?) r
            LEFT JOIN reminder_changes c USING(project,task,name,revision,due)
            LEFT JOIN slots s USING(project,task,name,revision,due)
            LEFT JOIN slots prev ON prev.rowid=(SELECT rowid FROM slots
                WHERE project=r.project AND task=r.task AND name=r.name AND status='delivered'
                ORDER BY revision DESC,due DESC LIMIT 1)
            ORDER BY r.task,r.next_at,r.name""", (project,))
        for r in rows:
            if r["task"] not in by_id:
                continue
            last = (r["last_due"], r["receipt"]) if r["last_due"] is not None else None
            meta = dict(task=r["task"], name=r["name"], zone=r["zone"], period=r["period"])
            yield meta, self._preview(by_id[r["task"]], r, now, r["status"], last)

    @staticmethod
    def _preview(row, r, now, status, last):
        key = r["project"], r["task"], r["name"], r["revision"], r["next_at"]
        if row["state"]["phase"] in ("done", "cancelled"):
            reason = "stopped"
        elif not r["enabled"]:
            reason = r["change"] if r["change"] in ("paused", "cancelled") else (
                status if status in ("delivered", "missed", "recorded", "unknown", "blocked") else "stopped")
        elif not row["visible"]:
            reason = "reconcile"
        elif not r["channel"]:
            reason = "unarranged"
        elif status:
            reason = "missed" if status == "queued" and now-r["next_at"] >= 48*3600 else status
        elif now < r["next_at"]:
            reason = "future"
        else:
            reason = "due" if now-r["next_at"] < 48*3600 else "missed"
        return dict(state=reason, slot=key, channel=r["channel"], at=r["next_at"],
                    deferred=r["enabled"] == 1 and r["change"] == "deferred",
                    last=dict(at=last[0], proof=digest(last[1])[:12]) if last else None)

    def queue(self, project, task, name, now):
        with writing(self.db):
            result = self.preview(project, task, name, now)
            if result["state"] in ("due", "missed"):
                status = "queued" if result["state"] == "due" else "missed"
                self.db.execute("""INSERT INTO slots VALUES(?,?,?,?,?,?,NULL)
                    ON CONFLICT(project,task,name,revision,due) DO UPDATE SET status=excluded.status
                    WHERE slots.status='queued'""", (*result["slot"], status))
                result["state"] = status
                if status == "missed":
                    self._advance(result["slot"], now)
            return result

    def _advance(self, key, now):
        r = self.get(*key[:3])
        if (r["revision"], r["next_at"]) != key[3:] or not r["enabled"]:
            return
        if r["period"] == "once":
            self.db.execute("UPDATE reminders SET enabled=0" + WHERE, key[:3])
            return
        idx, at = self.following(r, now)
        self.db.execute("UPDATE reminders SET idx=?, next_at=?" + WHERE, (idx, at, *key[:3]))

    @staticmethod
    def following(r, now):
        # Fast-forward by local occurrences, not fixed UTC seconds through DST.
        step = 86400 * (7 if r["period"] == "weekly" else 1)
        first = occurrence(r["local"], r["zone"], r["period"])
        idx = max(r["idx"] + 1, (now - first)//step - 1)
        while True:
            at = occurrence(r["local"], r["zone"], r["period"], idx)
            if at > now:
                return idx, at
            idx += 1

    def reserve(self, key, now):
        """Commit an intent immediately before an authorized adapter sends; never call twice."""
        with writing(self.db):
            result = self.preview(*key[:3], now)
            if (result["slot"] != key or result["state"] != "queued" or not 0 <= now-key[-1] < 48*3600):
                return False
            self.db.execute("UPDATE slots SET status='unknown'" + SLOT, key)
            return True

    def reserved(self, key, now):
        observed = self.preview(*key[:3], now)
        return (observed["slot"] == key and observed["state"] == "unknown"
                and self.get(*key[:3])["enabled"] == 1 and 0 <= now-key[-1] < 48*3600)

    def _block(self, key, now):
        # The caller verified non-delivery in this transaction. Only this occurrence is spent.
        changed = self.db.execute("UPDATE slots SET status='blocked'" + SLOT +
                                  " AND status='unknown' AND receipt IS NULL", key)
        if changed.rowcount:
            self._advance(key, max(now, key[-1]))

    def confirm(self, key, receipt, now):
        with writing(self.db):
            row = self.db.execute("SELECT status,receipt FROM slots" + SLOT, key).fetchone()
            if not row or not isinstance(receipt, str) or not receipt.strip() or (
                    row[0] == "delivered" and row[1] != receipt):
                raise ValueError("unknown or conflicting receipt")
            if row[0] == "delivered":
                return False
            if row[0] != "unknown" or now < key[-1]:
                raise ValueError("no matching intent")
            self.db.execute("UPDATE slots SET status='delivered',receipt=?" + SLOT, (receipt, *key))
            self._advance(key, now)
            return True
