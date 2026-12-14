"""G04: two process-local connections, one durable gate; no real writer or service."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.actions import Action, Actions
from runnorm.cutover import DAY, Pilot, Plan
from runnorm.legacy import import_row, legacy_row
from runnorm.reminders import Reminders
from runnorm.sources import Sources
from runnorm.store import digest, open_store
from runnorm.tasks import Book
from test_tasks_v2 import refused


class Crash(Exception):
    pass


class Lab:
    def __init__(self, path, kind):
        self.path, self.now = path, 1767403800
        self.plan = Plan("p", "example/demo", kind, "current ledger", "old", "new", "owner", "drain and compare")
        self.tickets, self.grants = {}, {"read", "cutover", kind}
        self.overrides, self.writers = {}, ["old"]
        self.calls, self.receipts, self.reads = [], {}, []
        self.connect()
        manual = dict(assign={"old7": "chosen"}, qset={"old7": 3}, order={"chosen": ["x", "old7"]},
                      remind={"old7": ["2026-01-03T09:30"]})
        self.tid = import_row(self.book, self.rem, "p", "todo:7", dict(id="old7", text="test", due="2026-01-05"),
                              manual, channel="simulation")["id"]
        self.book.ingest("p", "link", "pr:example/demo#8", "related", link=self.tid)

    def connect(self):
        self.db = open_store(self.path)
        self.book = Book(self.db)
        self.rem = Reminders(self.book)
        self.pilot = self.controller(self.db)
        self.ops = self.pilot.ops

    def controller(self, db):
        ops = Actions(db, self.tickets.get, lambda a, p, k: a == "owner" and p == "p" and k in self.grants,
                      lambda: self.now)
        return Pilot(ops, self.observe)

    def observe(self, plan, epoch):
        # Independently compare latest events with the old read projection, not a saved rollback copy.
        events = [json.loads(r[0]) for r in self.db.execute("""SELECT snapshot FROM task_events e
            WHERE project='p' AND rev=(SELECT max(rev) FROM task_events WHERE project=e.project AND task=e.task)
            ORDER BY task""")]
        old = [legacy_row(t) for t in self.book.all("p")]
        sample = dict(scope=digest(asdict(plan)), epoch=epoch, at=self.now, sensitive=False, writers=self.writers,
                      original=digest(old), candidate=digest([legacy_row(t) for t in events]), inflight=0,
                      rendered="rev", loaded="rev", running="rev")
        return dict(sample, **self.overrides)

    def approve(self, action):
        self.tickets[action.key] = dict(action.expected("owner"), expires=4102444800)
        return action.key

    def flip(self, to):
        request = self.pilot.request(to)
        result = self.pilot.transfer("owner", to, self.approve(request))
        self.writers = [to]
        return self.pilot.writer(to, result["epoch"])

    def start(self):
        for patch in [dict(sensitive=True), dict(writers=["old", "new"]), dict(inflight=1), dict(loaded=None),
                      dict(running="other"), dict(at=self.now-61), dict(candidate="unknown")]:
            self.overrides = patch
            refused(self.pilot.register, "owner", self.plan)
        self.overrides = {}
        self.pilot.register("owner", self.plan)
        refused(self.pilot.register, "owner", replace(self.plan, kind="render"))
        refused(self.pilot.register, "owner", replace(self.plan, repository="example/two"))
        self.old = self.pilot.writer("old", 0)
        refused(self.pilot.writer, "new", 0)
        refused(self.pilot.drain, "owner")
        assert self.pilot.freeze("owner", 0)
        refused(self.pilot.drain, "owner")
        self.writers = []
        self.overrides = {"inflight": 1}
        refused(self.pilot.drain, "owner")
        self.overrides = {}
        assert self.pilot.drain("owner") == []
        refused(self.pilot.transfer, "owner", "new", "missing")
        self.forward = self.pilot.request("new")
        refused(self.pilot.transfer, "owner", "old", self.approve(self.forward))
        self.new = self.flip("new")
        assert not self.pilot.freeze("owner", 0)
        assert self.pilot.state()["epoch"] == 3

    def apply(self, key, action):
        self.calls.append(key)
        if action.kind == "create":
            self.book.ingest("p", "create:"+key, "todo:8", "follow-up")
        self.receipts[key] = dict(key=key, proof="ack", state="confirmed")
        with closing(open_store(self.path)) as other:
            controller = self.controller(other)
            assert controller.freeze("owner", 3)
            self.writers = []
            try:
                controller.drain("owner")
            except (BlockingIOError, PermissionError):
                pass
            else:
                raise AssertionError("in-flight writer not drained")
        raise Crash()

    def lookup(self, key):
        self.reads.append(key)
        return self.receipts[key]

    def rollback(self):
        kind = self.plan.kind
        slot = self.rem.queue("p", self.tid, "manual:0", self.now)["slot"] if kind == "notify" else None
        action = Action("p", kind, self.tid, digest(slot) if slot else "v2", "demo")
        ticket = self.approve(action)

        def invoke(ops):
            if slot:
                return ops.send("owner", action, ticket, self, self.rem, slot)
            return ops.execute("owner", action, ticket, self)

        assert invoke(self.ops) == invoke(self.old) == "denied"
        with self.pilot.lock():
            assert invoke(self.new) == "busy" and not self.ops.record(action)
        self.grants.remove(kind)
        assert invoke(self.new) == "denied" and not self.calls
        self.grants.add(kind)
        try:
            invoke(self.new)
        except Crash:
            assert self.ops.record(action)["status"] == "unknown"
        else:
            raise AssertionError("expected crash")
        assert invoke(self.new) == "denied"
        self.db.close()
        self.connect()
        assert self.pilot.state()["phase"] == "frozen"
        assert action.key in self.pilot.drain("owner")
        refused(self.pilot.request, "old")
        for _ in range(2):
            args = self.ops, "owner", action, ticket, self
            if slot:
                status = self.ops.recover_send(*args[1:], self.rem, slot)
            elif kind == "writeback":
                status = Sources(self.book, ["p"]).recover_external(*args, lambda: False)
            else:
                status = self.ops.recover(*args[1:], lambda: False)
            assert status == "confirmed"
        assert not self.pilot.pending() and self.reads == [action.key]
        outdated = self.approve(self.pilot.request("old"))
        row = self.book.get("p", self.tid)
        self.book.apply("p", self.tid, "new edit", row["rev"], "edit", "owner", 0, self.now,
                        changes={"edit": "keep", "due": "2026-01-06"})
        refused(self.pilot.transfer, "owner", "old", outdated)
        self.overrides = {"loaded": None}
        refused(self.pilot.request, "old")
        self.overrides = {}
        self.flip("old")
        self.db.close()
        self.connect()
        restored = self.pilot.writer("old", 6)
        refused(self.pilot.writer, "new", 3)
        refused(self.pilot.writer, "old", 0)
        assert invoke(restored) == "confirmed" and self.calls == [action.key]
        self.book.rebuild("p")
        old = legacy_row(self.book.get("p", self.tid))
        assert (old["id"], old["text"], old["grp"], old["q"], old["order"], old["due"]) == (
            "old7", "keep", "chosen", 3, 1, "2026-01-06")
        assert self.book.resolve("p", "pr:example/demo#8") == self.tid
        assert self.rem.get("p", self.tid, "manual:0")["local"] == "2026-01-03T09:30"
        assert len(self.book.all("p")) == (2 if kind == "create" else 1)
        if kind == "writeback":
            assert self.db.execute("SELECT count(*) FROM source_checks WHERE status='confirmed'").fetchone()[0] == 1
        assert self.db.execute("SELECT count(*) FROM writer_events").fetchone()[0] == 7
        self.db.close()


def revoke_during_approval(tmp):
    lab = Lab(tmp / "revoke.db", "notify")
    lab.start()
    slot = lab.rem.queue("p", lab.tid, "manual:0", lab.now)["slot"]
    action = Action("p", "notify", lab.tid, digest(slot), "demo")
    ticket = lab.approve(action)
    reads = []

    def reader(value):
        reads.append(value)
        if len(reads) == 2:
            assert lab.pilot.freeze("owner", 3)
        return lab.tickets.get(value)

    lab.new.reader = reader
    with closing(open_store(tmp / "another.db")) as db:
        other = Reminders(Book(db))
        assert lab.new.send("owner", action, ticket, lab, other, slot) == "denied"
    assert lab.new.send("owner", action, ticket, lab, lab.rem, slot) == "blocked"
    assert not lab.calls and not lab.pilot.pending()
    assert lab.rem.preview(*slot[:3], lab.now)["state"] == "blocked"
    assert not lab.rem.get(*slot[:3])["enabled"] and not lab.rem.reserve(slot, lab.now)
    lab.db.close()


def checks(tmp):
    revoke_during_approval(tmp)
    for i, (offset, proof) in enumerate(((0, "conflict"), (1, "overlap"), (DAY, "same"),
                                         (DAY, " same "), (DAY, "overflow"))):
        replay = Lab(tmp / f"overlap-{i}.db", "render")
        with closing(replay.db):
            replay.start()
            start = replay.now
            replay.now += DAY*2
            interval = dict(start=start, stop=start+DAY, proof="same", single=True, authorized=True, executions=1, receipts=1)
            replay.overrides["interval"] = interval
            replay.pilot.observe_day()
            replay.pilot.observe_day()
            assert replay.pilot.week()["days"] == 1
            interval.update(start=start+offset, stop=start+offset+DAY, proof=proof)
            if proof == "overflow":
                interval.update(executions=2**63, receipts=2**63)
            refused(replay.pilot.observe_day)
            assert replay.pilot.state()["phase"] == "frozen" and not replay.calls
            assert replay.db.execute("SELECT count(*) FROM writer_checks").fetchone()[0] == 1
        replay.connect()
        with closing(replay.db):
            assert replay.pilot.state()["phase"] == "frozen" and not replay.pilot.week()["ready"]
    for kind in ("notify", "writeback", "create", "render"):
        lab = Lab(tmp / (kind+".db"), kind)
        lab.start()
        lab.rollback()
    lab = Lab(tmp / "week.db", "notify")
    lab.start()
    for i in range(7):
        lab.now += DAY
        lab.overrides["interval"] = dict(start=lab.now-DAY, stop=lab.now, proof=str(i), executions=2, receipts=2,
                                         single=True, authorized=True)
        lab.pilot.observe_day()
    week = lab.pilot.week()
    assert week["days"] == 7 and week["executions"] == 14 and not week["ready"]
    refused(lab.pilot.signoff)
    refused(Pilot(lab.ops, lab.observe, synthetic=False).state)
    lab.writers = ["old", "new"]
    act = Action("p", "notify", "id", "1", "demo")
    assert lab.new.execute("owner", act, lab.approve(act), lab) == "denied"
    assert not lab.calls and lab.pilot.state()["phase"] == "frozen"
    lab.db.close()
    print("W23/G04: 4 isolated pilots, 1 effect each, crash / freeze / drain / read / restore / restart; "
          "7 synthetic days not accepted as real")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        checks(Path(folder))
