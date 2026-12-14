"""W17: a confirmed remote effect survives a crash before the local commit."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.actions import Actions, Action, guardstate
from runnorm.reminders import Reminders
from runnorm.sources import Sources
from runnorm.store import digest, open_store
from runnorm.tasks import Book
from test_actions_v2 import Stub
import overflow


class Interrupted(Stub):
    def apply(self, key, action):
        answer = super().apply(key, action)
        if self.mode == "confirmed":
            raise InterruptedBeforeCommit()
        if self.mode == "unknown":
            raise TimeoutError()
        return answer


class InterruptedBeforeCommit(Exception):
    pass


def exercise(tmp):
    path = tmp / "effects.db"
    grants = {"read", "writeback", "notify"}
    tickets = {}
    port = Interrupted()
    now = [0]

    def start():
        db = open_store(path)
        allowed = lambda actor, project, kind: actor == "a" and project == "p" and kind in grants
        actions = Actions(db, tickets.get, allowed, lambda: now[0])
        book = Book(db)
        return db, actions, book, Reminders(book), Sources(book, ["p"])

    def approve(action):
        tickets[action.key] = dict(action.expected("a"), expires=4102444800)
        return action.key

    db, ops, book, reminders, sources = start()
    task = book.ingest("p", "e", "external:7", "demo")["id"]
    reminders.schedule("p", task, "t", "2026-12-01T08:00", "Asia/Shanghai", channel="test")
    now[0] = reminders.get("p", task, "t")["next_at"]
    slot = reminders.queue("p", task, "t", now[0])["slot"]
    send = Action("p", "notify", task, digest(slot), "remind")
    write = Action("p", "writeback", "source:7", "v1", "settle")
    for action in (send, write):
        try:
            if action == send:
                ops.send("a", send, approve(send), port, reminders, slot)
            else:
                ops.execute("a", write, approve(write), port)
        except InterruptedBeforeCommit:
            assert ops.record(action)["status"] == "unknown"
        else:
            raise AssertionError("fault was not injected")
    db.close()
    db, ops, book, reminders, sources = start()
    for _ in range(2):
        assert ops.recover_send("a", send, send.key, port, reminders, slot) == "confirmed"
        assert sources.recover_external(ops, "a", write, write.key, port, lambda: True) == "confirmed"
    assert len(port.calls) == 2
    assert db.execute("SELECT status FROM slots").fetchone()[0] == "delivered"
    assert db.execute("SELECT count(*) FROM source_checks WHERE status='confirmed'").fetchone()[0] == 1
    # A failed send has an intent, not a delivery. Cancellation must survive recovery.
    reminders.schedule("p", task, "second", "2026-12-01T08:00", "Asia/Shanghai", channel="test")
    second = reminders.queue("p", task, "second", now[0])["slot"]
    notice = Action("p", "notify", task, digest(second), "another")
    trial = Interrupted()
    trial.mode = "failed"
    assert ops.send("a", notice, approve(notice), trial, reminders, second) == "failed"
    trial.results[notice.key].update(applied=False, retryable=True, attempt=1)
    reminders.cancel("p", task, "second", 1)
    now[0] += 61
    assert ops.recover("a", notice, notice.key, trial, lambda: True) == "denied"
    assert ops.recover_send("a", notice, notice.key, trial, reminders, second) == "blocked"
    assert len(trial.calls) == 1 and not db.execute("SELECT 1 FROM slots WHERE status='unknown'").fetchone()
    unclear = Action("p", "writeback", "s2", "v2", "demo")
    port.mode = "unknown"
    assert ops.execute("a", unclear, approve(unclear), port) == "unknown"

    def recover(action):
        return ops.recover("a", action, action.key, port, lambda: True)

    with guardstate.locked(str(path) + ".recovery"):
        assert recover(unclear) == "busy"
    for i in range(5):
        assert recover(unclear) == ("manual" if i == 4 else "unknown")
        assert recover(unclear) == "cooldown"
        now[0] += 60
    assert ops.record(unclear)["tries"] == 1 and len(port.calls) == 3
    assert "unresolved" in ops.record(unclear)["reason"]
    # A late positive readback can close a manual case but can never trigger another write.
    port.results[unclear.key]["state"] = "confirmed"
    assert recover(unclear) == "confirmed" and len(port.calls) == 3
    fail = Action("p", "writeback", "s3", "v2", "demo")
    port.mode = "failed"
    assert ops.execute("a", fail, approve(fail), port) == "failed"
    for attempt in (1, 2, 3):
        now[0] += 60
        port.results[fail.key].update(applied=False, retryable=True, attempt=attempt)
        assert recover(fail) == ("manual" if attempt == 3 else "failed")
        assert recover(fail) == "cooldown"
    assert ops.record(fail)["tries"] == 3
    denied = Action("p", "writeback", "s4", "v2", "demo")
    assert ops.execute("a", denied, approve(denied), port) == "failed"
    port.results[denied.key].update(applied=False, retryable=True, attempt=1)
    grants.remove("writeback")
    now[0] += 61
    assert recover(denied) == "blocked" and ops.record(denied)["tries"] == 1
    db.close()


def historical(tmp):
    path = tmp / "state.json"
    path.write_text(json.dumps(dict(state={"demo": dict(since=1, runs=[])})))
    now = [500]
    calls = []
    def api(method, route, payload=None):
        if method == "GET":
            return dict(id=42, full_name="example/demo", private=False)
        assert method == "PATCH" and payload == {"visibility": "private"}
        calls.append(now[0])
        raise TimeoutError()

    for moment in [500, 501, 559, 560, 620, 700, 900]:
        now[0] = moment
        worker = overflow.Overflow(api, "example", lambda _: None, {}, tmp, None, now=lambda: now[0])
        assert not worker.tick()
    assert calls == [500, 560, 620] and json.loads(path.read_text())["state"]["demo"]["restore_attempts"] == 3


def malformed_receipts(tmp):
    from contextlib import closing
    with closing(open_store(tmp / "invalid-proof.db")) as db:
        now = [100]
        port = Stub()
        op = Action("p", "writeback", "demo", "v2", "mark")
        permit = dict(op.expected("a"), expires=4102444800)
        ops = Actions(db, lambda _: permit, lambda *_: True, lambda: now[0])

        def unproven(key, action):
            return dict(Stub.apply(port, key, action), proof=True)

        port.apply = unproven
        assert ops.execute("a", op, "w", port) == "unknown"
        port.results[op.key]["proof"] = ["ack"]
        assert ops.reconcile(op, port) == "unknown"
        for proof in (" ", True, [1]):
            now[0] += 61
            port.results[op.key].update(state="failed", applied=False, retryable=True, attempt=1, proof=proof)
            assert ops.recover("a", op, "w", port, lambda: True) == "unknown"
            assert ops.record(op)["tries"] == len(port.calls) == 1
        now[0] += 61
        port.results[op.key].update(state="confirmed", proof="ack-1")
        assert ops.recover("a", op, "w", port, lambda: True) == "confirmed" and len(port.calls) == 1
    print("W17: malformed proofs never confirm or retry; late valid receipt closes without replay")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
        historical(Path(td))
        malformed_receipts(Path(td))
    print("W17: D08 readback only after crash; 1 writer; cooldown + ceilings; no auto-public; private only")
