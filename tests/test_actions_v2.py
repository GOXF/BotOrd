"""W11: a preview does not grant access. All actuators below are synthetic."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_tasks_v2 import refused
from runnorm.actions import Action, Actions
from runnorm.reminders import Reminders
from runnorm.store import digest, open_store
from runnorm.tasks import Book


class Stub:
    def __init__(self):
        self.calls = []
        self.results = {}
        self.mode = "confirmed"

    def apply(self, key, action):
        self.calls.append((key, action.kind))
        record = dict(key=key, state=self.mode, proof="ack-"+key[:12])
        self.results[key] = record
        return record

    def lookup(self, key):
        return self.results.get(key, dict(key=key, state="absent"))


def finish_during_grant(tmp):
    db = open_store(tmp / "grant.db")
    book = Book(db)
    rem = Reminders(book)
    tid = book.ingest("p", "input", "issue:1", "Late finish")["id"]
    key = "p", tid, "first"
    rem.schedule(*key, "2026-01-01T09:00", "UTC", channel="stub")
    now = rem.get(*key)["next_at"]
    slot = rem.queue(*key, now)["slot"]
    send = Action("p", "notify", tid, digest(slot), "synthetic")
    ticket = dict(send.expected("agent"), expires=4102444800)
    calls = []

    def read(ref):
        calls.append(ref)
        if len(calls) == 2:
            book.apply("p", tid, "finish", 1, "finish", "agent", 0, now)
        return ticket

    ops = Actions(db, read, lambda *_: True, lambda: now)
    port = Stub()
    assert ops.send("agent", send, "n", port, rem, slot) == "blocked"
    assert not port.calls and not db.execute("SELECT 1 FROM slots WHERE status='unknown'").fetchone()
    assert ops.execute("agent", send, "n", port) == "denied"
    assert ops.execute("agent", send, "n", port, current=lambda: True) == "denied" and not port.calls
    db.close()


def exercise(tmp):
    db = open_store(tmp / "actions.db")
    book = Book(db)
    reminders = Reminders(book)
    tid = book.ingest("p", "input", "issue:5", "one task")["id"]
    reminders.schedule("p", tid, "first", "2026-02-01T09:00", "Asia/Shanghai", channel="local")
    now = reminders.get("p", tid, "first")["next_at"]
    slot = reminders.queue("p", tid, "first", now)["slot"]
    send = Action("p", "notify", tid, digest(slot), "synthetic reminder")
    update = Action("p", "writeback", tid, "S-5", "mark in tracker")
    grants = {"read", "notify", "writeback"}
    tickets = {"n": dict(send.expected("agent"), expires=4102444800),
               "w": dict(update.expected("agent"), expires=4102444800)}
    valid = lambda actor, project, kind: actor == "agent" and project == "p" and kind in grants
    ops = Actions(db, tickets.get, valid, lambda: now)
    port = Stub()
    assert ops.preview("agent", send)["status"] == "preview" and not port.calls
    refused(ops.preview, "unregistered", send)
    assert ops.execute("agent", update, "n", port) == "denied"
    assert ops.execute("agent", send, "w", port) == "denied"
    assert ops.execute("agent", Action("p", "deploy", tid, "S-5", "deploy"), "w", port) == "denied"
    grants.remove("notify")
    assert ops.send("agent", send, "n", port, reminders, slot) == "denied"
    grants.add("notify")
    for patch in [dict(approved=False), dict(expires=1), dict(revoked=True), dict(condition="if clear"),
                  dict(version="old"), dict(project="q"), dict(action="writeback"), dict(principal="other")]:
        tickets["bad"] = dict(tickets["n"], **patch)
        assert ops.send("agent", send, "bad", port, reminders, slot) == "denied"
    assert port.calls == [] and reminders.preview("p", tid, "first", now)["state"] == "queued"
    port.mode = "queued"
    assert ops.send("agent", send, "n", port, reminders, slot) == "queued"
    assert ops.send("agent", send, "n", port, reminders, slot) == "queued"
    assert len(port.calls) == 1
    port.results[send.key]["state"] = "confirmed"
    assert ops.send("agent", send, "n", port, reminders, slot) == "confirmed"
    assert ops.send("agent", send, "n", port, reminders, slot) == "confirmed"
    assert len(port.calls) == 1 and not reminders.get("p", tid, "first")["enabled"]
    def revoked():
        grants.remove("writeback")
        return True
    assert ops.execute("agent", update, "w", port, revoked) == "blocked"
    assert len(port.calls) == 1 and ops.record(update)["reason"] == "authorization changed"
    grants.add("writeback")
    next_edit = Action("p", "writeback", tid, "S-6", "new edit")
    reads = []

    def withdraw_role(ticket):
        reads.append(ticket)
        if len(reads) == 2:
            grants.remove("writeback")
        return dict(next_edit.expected("agent"), expires=4102444800)

    ops.reader = withdraw_role
    assert ops.execute("agent", next_edit, "v6", port) == "blocked"
    assert len(port.calls) == 1 and len(reads) == 2
    grants.add("writeback")
    final = Action("p", "writeback", tid, "S-7", "last edit")
    ops.reader = lambda _: dict(final.expected("agent"), expires=4102444800)
    assert ops.execute("agent", final, "v7", port, current=revoked) == "blocked"
    assert len(port.calls) == 1
    refused(ops.record, Action("p", "notify", tid, digest(slot), "other message"))
    db.close()
    print("W11: independent action grants; preview + revoke; zero unauthorized writes; queued != delivered")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
        finish_during_grant(Path(td))
        print('W11: completion during final grant read → zero sends and zero unresolved reservations')
