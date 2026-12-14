"""W15: real local decision process; simulated queue, job writer and termination evidence."""
from dataclasses import asdict, replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.actions import Actions
from runnorm.agent import install
from runnorm.console import overlay
from runnorm.engine import executable, request
from runnorm.execution import Run, Runs, panel
from runnorm.preview import original
from runnorm.store import digest, open_store
from runnorm.tasks import Book
from test_actions_v2 import Stub
from test_tasks_v2 import refused


class Isolated(Stub):
    def __init__(self, folder):
        super().__init__()
        self.binary = install(folder, digest(executable().read_bytes()))
        self.state = "queued"
        self.exited = False
        self.epoch = 0

    def apply(self, key, action):
        if action.kind == "dispatch":
            assert request(self.binary, "identity")["protocol"] == 1
            self.state = "running"
        ack = super().apply(key, action)
        if action.kind == "cancel":
            raise TimeoutError()
        return ack

    def inspect(self, run):
        if self.state == "offline":
            raise OSError()
        if self.state == "missing":
            return {}
        return dict(run=asdict(run), at=101, state=self.state, proof="local-state")

    def stopped(self, run):
        return dict(run=dict(asdict(run), generation=run.generation+self.epoch),
                    exited=self.exited, proof="exit")


def demo(tmp):
    path = tmp / "execution.db"
    db = open_store(path)
    tickets = {}
    primary = [True]
    port = Isolated(tmp / "local-only")

    def controller():
        allowed = lambda a, p, op: a == "alice" and p == "a"
        return Runs(Book(db), Actions(db, tickets.get, allowed, lambda: 101), lambda: primary[0])

    ctl = controller()
    item = ctl.book.ingest("a", "new", "issue:7", "test")

    def move(item, action, event, **kw):
        return ctl.book.apply("a", item["id"], event, item["rev"], action, "alice",
                              item["state"]["generation"], 100, **kw)

    item = move(item, "claim", "c1", until=500)
    first = Run.from_claim(item, 1, "demo")
    url = "https://github.com/example/a/actions/runs/20/job/"
    refused(ctl.register, first, "https://outside.invalid/job/1", 50)
    ctl.register(first, url+"1", 50, 200)
    for kind in ("dispatch", "cancel", "comment"):
        tickets[kind] = dict(first.action(kind).expected("alice"), expires=4102444800)
    primary[0] = False
    assert ctl.execute(first, "dispatch", "dispatch", port) == "denied"
    primary[0] = True
    assert ctl.execute(first, "dispatch", "dispatch", port) == "confirmed"
    db.close()
    db = open_store(path)
    ctl = controller()
    assert ctl.execute(first, "dispatch", "dispatch", port) == "confirmed"
    assert len(port.calls) == 1
    for state in ["missing", "offline"]:
        port.state = state
        assert not ctl.observe(first, port) and not ctl.release(first, port)
    refused(ctl.execute, replace(first, generation=5), "cancel", "cancel", port)
    port.state = "running"
    assert ctl.execute(first, "cancel", "cancel", port) == "confirmed"
    assert not ctl.release(first, port)  # cancel accepted does not imply that the process exited
    assert ctl.execute(first, "cancel", "cancel", port) == "confirmed"
    port.state = "cancelled"
    assert ctl.execute(first, "comment", "comment", port) == "confirmed"
    assert ctl.execute(first, "comment", "comment", port) == "confirmed"
    assert [k for _, k in port.calls] == ["dispatch", "cancel", "comment"]
    assert not ctl.release(first, port)
    port.exited = True
    port.epoch = 1
    assert not ctl.release(first, port)
    port.epoch = 0
    assert ctl.release(first, port) and not ctl.release(first, port)
    item = move(move(item, "release", "r1"), "claim", "c2", until=500)
    second = Run.from_claim(item, 2, "demo")
    ctl.register(second, url+"2", 95)
    assert second.attempt == 2
    assert not ctl.release(first, port) and ctl.record(second)["state"] == "queued"
    assert ctl.execute(second, "cancel", "cancel", port) == "denied"
    assert not ctl.view("other")
    page = overlay(original(), runs=ctl.view("a"))
    assert 'id="cilive"' in page and "尝试 2" in page and "未核实" in page and "已释放" in page
    # Each ticket is still valid, but the action is no longer appropriate when it returns.
    for kind in ("dispatch", "cancel"):
        port.state = "queued" if kind == "dispatch" else "running"
        reads = []

        def changed(ticket):
            reads.append(ticket)
            if len(reads) == 2:
                if kind == "dispatch":
                    primary[0] = False
                else:
                    port.state = "success"
            return dict(second.action(kind).expected("alice"), expires=4102444800)

        ctl.actions.reader = changed
        assert ctl.execute(second, kind, "fresh", port) == "blocked"
        assert len(reads) == 2 and len(port.calls) == 3
        primary[0] = True
    assert ctl.record(second)["state"] == "success"
    assert "success" in overlay(original(), runs=ctl.view("a"))
    db.close()
    print("W15: one local launch, timeout + restart, one cancel/comment, old epoch fenced, #199 job evidence")


def receipt_edges(tmp):
    from contextlib import closing
    from types import SimpleNamespace
    with closing(open_store(tmp / "evidence.db")) as db:
        tickets, primary, now = {}, [True], [101]
        ops = Actions(db, tickets.get, lambda *_: True, lambda: now[0])
        ctl = Runs(Book(db), ops, lambda: primary[0])
        item = ctl.book.ingest("a", "new", "issue:7", "test")
        held = ctl.book.apply("a", item["id"], "c", 1, "claim", "alice", 0, 80, until=500)
        run = Run.from_claim(held, 1, "ci")
        url = "https://github.com/example/a/actions/runs/20/job/1"
        initial = ctl.register(run, url, 80)
        for field, value in (("job", True), ("attempt", 1.0), ("generation", True), ("worker", " ")):
            refused(replace, run, **{field: value})
        receipt = dict(run=asdict(run), at=101, state="success", proof="state-1")
        stopped = dict(run=asdict(run), exited=True, proof="exit-1")
        port = SimpleNamespace(inspect=lambda _: receipt, stopped=lambda _: stopped)
        for bad in (dict(state=[]), dict(at=79), dict(at=True), dict(at=102), dict(run=None),
                    dict(run=dict(asdict(run), owner="other")), dict(run=dict(asdict(run), attempt=True)),
                    dict(run=dict(asdict(run), job=1.0)), dict(run=dict(asdict(run), generation=True)),
                    dict(proof=True), dict(proof="  "), dict(proof={})):
            port.inspect = lambda _, bad=bad: dict(receipt, **bad)
            assert not ctl.release(run, port) and ctl.record(run) == initial, bad

        def demote(result):
            primary[0] = False
            return result

        port.inspect = lambda _: demote(receipt)
        assert not ctl.release(run, port) and ctl.record(run) == initial
        primary[0] = True
        port.inspect = lambda _: receipt
        for bad in (dict(exited=1), dict(proof=True), dict(proof=" "), dict(proof=["unknown"]),
                    dict(run=dict(asdict(run), generation=1.0))):
            port.stopped = lambda _, bad=bad: dict(stopped, **bad)
            assert not ctl.release(run, port) and ctl.record(run)["released"] is None
        port.stopped = lambda _: demote(stopped)
        assert not ctl.release(run, port)
        primary[0] = True

        def delayed(_):
            now[0] += 121
            return stopped

        port.stopped = delayed
        assert not ctl.release(run, port) and ctl.record(run)["released"] is None
        receipt["at"] = now[0]
        stub = Stub()
        for kind in ("dispatch", "cancel", "comment"):
            act = run.action(kind)
            tickets[kind] = dict(act.expected("alice"), expires=4102444800)
            assert ops.execute("alice", act, kind, stub, current=lambda: True) == "denied"
            assert ops.recover("alice", act, kind, stub, lambda: True) == "denied"
        assert not stub.calls
        stub.inspect = port.inspect
        stub.mode = "failed"
        assert ctl.execute(run, "comment", "comment", stub) == "failed"
        stub.results[run.action("comment").key].update(applied=False, retryable=True, attempt=1)
        port.stopped = lambda _: stopped
        assert ctl.release(run, port)
        saved = ctl.record(run)
        now[0] += 60
        receipt.update(at=now[0], proof="late")
        assert not ctl.observe(run, port) and not ctl.release(run, port) and ctl.record(run) == saved
        assert ctl.execute(run, "comment", "comment", stub, recovery=True) == "blocked"
        assert len(stub.calls) == 1
    print("W15: strict owner, attempt, generation, timestamps and exit proof; no unbound or late effects")


def local_process(tmp):
    import json
    from contextlib import ExitStack
    from subprocess import PIPE, Popen
    path = tmp / "process.db"
    run_url = "https://github.com/example/a/actions/runs/8/job/7"
    with ExitStack() as stack:
        port = Stub()
        target = install(tmp / "process-only", digest(executable().read_bytes()))
        processes = []

        def launch(key, action):
            child = stack.enter_context(Popen([target], cwd=tmp, stdin=PIPE, stdout=PIPE, stderr=PIPE))
            processes.append(child)
            return Stub.apply(port, key, action)

        def inspect(r):
            if not processes:
                state = "queued"
            else:
                status = processes[0].poll()
                state = "running" if status is None else "success" if status == 0 else "failure"
            return dict(run=asdict(r), at=103, state=state, proof=digest([state, r.job]))

        def connect():
            db = open_store(path)
            stack.callback(db.close)
            return Runs(Book(db), Actions(db, permits.get, lambda *_: True, lambda: 103), lambda: True)

        permits = {}
        ctl = connect()
        item = ctl.book.ingest("a", "new", "issue:7", "local")
        held = ctl.book.apply("a", item["id"], "c", 1, "claim", "alice", 0, 100, until=300)
        run = Run.from_claim(held, 7, "ci")
        ctl.register(run, run_url, 100, 120)
        permits["d"] = dict(run.action("dispatch").expected("alice"), expires=4102444800)
        port.apply, port.inspect = launch, inspect
        assert ctl.execute(run, "dispatch", "d", port) == "confirmed"
        assert ctl.observe(run, port)["state"] == "running"
        ctl.db.close()
        ctl = connect()
        assert ctl.execute(run, "dispatch", "d", port) == "confirmed" and len(processes) == 1
        child = processes[0]
        assert not ctl.release(run, port) and child.poll() is None
        stdout, stderr = child.communicate(b'{"op":"identity"}\n', timeout=10)
        assert child.returncode == 0 and not stderr and json.loads(stdout)["protocol"] == 1
        port.stopped = lambda r: dict(run=asdict(r), exited=child.poll() == 0, proof=digest(stdout))
        assert ctl.release(run, port) and not ctl.release(run, port)
        ctl.db.close()
        ctl = connect()
        final = ctl.record(run)
        assert final["state"] == "success" and final["exit_proof"] == digest(digest(stdout))
        assert ctl.view("a") == [final] and not ctl.release(run, port)
        assert "退出凭据未知" not in panel([final]) and "退出凭据未知" in panel([dict(final, exit_proof=None)])
        ctl.db.close()
    print("W15: live process across controller restart; one launch, real exit and one release")


def dispatch_gate(tmp):
    from contextlib import closing
    from runnorm.health import Monitor
    path = tmp / "dispatch-gate.db"
    with closing(open_store(path)) as db, closing(open_store(path)) as other:
        monitor, tickets, clock, port = Monitor(other), {}, [1000], Stub()
        ctl = Runs(Book(db), Actions(db, tickets.get, lambda *_: True, lambda: clock[0]), lambda: True)
        port.inspect = lambda r: dict(run=asdict(r), at=clock[0], state="queued", proof="live")

        def report(t, **overrides):
            clock[0] = t
            signals = dict(heartbeat=t, executor=t, progress=t, pressure=False, computing=False)
            return monitor.check("a", "ci", dict(at=t, sched=dict(at=t)), dict(signals, **overrides), t, 2)

        def register(n):
            item = ctl.book.ingest("a", str(n), f"issue:{n}", f"job {n}")
            held = ctl.book.apply("a", item["id"], f"c{n}", 1, "claim", "alice", 0, 900, until=3000)
            run = Run.from_claim(held, n, "ci")
            ctl.register(run, f"https://github.com/example/a/actions/runs/20/job/{n}", 900)
            tickets[str(n)] = dict(run.action("dispatch").expected("alice"), expires=4102444800)
            return run

        def send(run):
            return ctl.execute(run, "dispatch", str(run.job), port)

        first, second, last = map(register, (1, 2, 3))
        assert report(1000, loop_step=819)["alert"]
        assert send(first) == "denied" and not ctl.actions.record(first.action("dispatch"))
        assert report(1060)["limit"] == 1 and send(first) == "confirmed"
        assert send(second) == "denied" and not ctl.actions.record(second.action("dispatch"))
        assert report(1180)["limit"] == 2 and send(second) == "confirmed"
        assert report(1181, executor=990)["isolated"]
        assert send(first) == "confirmed" and send(last) == "denied" and len(port.calls) == 2
        port.inspect = lambda r: dict(run=asdict(r), at=clock[0], state="success", proof="done")
        port.stopped = lambda r: dict(run=asdict(r), exited=True, proof="exited")
        assert ctl.release(first, port) and ctl.release(second, port)
        assert report(1241, fenced=True)["reason"] == "quarantine" and send(last) == "denied"
        assert report(1301, fenced=True, reconciled=True)["limit"] == 1
        clock[0] += 120
        assert send(last) == "denied" and not ctl.actions.record(last.action("dispatch"))
        report(1422)
        reads = []

        def grant(ref):
            reads.append(ref)
            if len(reads) == 2:
                report(1423, pressure=True)
            return tickets[ref]

        ctl.actions.reader = grant
        port.inspect = lambda r: dict(run=asdict(r), at=clock[0], state="queued", proof="live")
        assert send(last) == "blocked" and len(reads) == 2 and len(port.calls) == 2
    print("W15: durable dispatch gate, gradual quota, late alarm and in-flight readback")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        demo(Path(td))
        receipt_edges(Path(td))
        local_process(Path(td))
        dispatch_gate(Path(td))
