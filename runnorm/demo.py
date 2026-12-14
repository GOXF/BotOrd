"""W22: a cross-day synthetic commitment, using the normal local stores and decisions."""
from contextlib import closing

from .actions import Action, Actions
from .legacy import legacy_row
from .reflection import Reflection
from .reminders import Reminders, occurrence
from .sources import Sources
from .store import digest, open_store
from .tasks import Book
from .today import draft

PROJECT, ACTOR, ZONE = "example", "reviewer", "Asia/Shanghai"
DAY, TITLE = "2026-01-03", "核对延期回执"
OLD, PR = "todo:7", "pr:example/demo#9"


def sample_rules(root, *, previous=False):
    """Generate disposable examples, never read the operator's workflow or rule ledger."""
    from .releases import catalog

    root.mkdir()
    for name, (path, _) in catalog.RULES.items():
        line = "合成规则：" + name
        if name == "workflow" and not previous:
            line += "，每 30 分钟的进度定时任务"
        member = root / path
        member.parent.mkdir(parents=True, exist_ok=True)
        member.write_bytes((line + "\n").encode())
    return root


class Interrupted(Exception):
    pass


class MemoryPort:
    def __init__(self):
        self.applied, self.queries = [], []

    def apply(self, key, action):
        self.applied.append(key)
        raise Interrupted("模拟收件方已接收、本地尚未保存回执时中断")

    def lookup(self, key):
        self.queries.append(key)
        if key in self.applied:
            return dict(key=key, state="confirmed", proof="demo-ack")
        return dict(key=key, state="unknown")


def review_for(book):
    return Reflection(book, lambda a, p, u, k: (a, p, u) == (ACTOR, PROJECT, "review")
                      and k in {"read", "receipt", "summary", "adopt", "zone:"+ZONE})


def replay(path, keywords=None):
    if path.exists() or not __debug__:
        raise ValueError("requires an empty test directory and assertions")
    before = occurrence("2026-01-02T23:30", ZONE, "once")
    due = occurrence(DAY+"T08:00", ZONE, "once")
    later = due + 3600
    manual = dict(group="手工", q=2, order=5, due=DAY, plan="2026-01-02", confirmed=True, depends=["pending"])
    with closing(open_store(path)) as db:
        book = Book(db)
        src = Sources(book, [PROJECT])
        src.register(PROJECT, "example/demo", "v1", "demo", "group")
        row = book.ingest(PROJECT, "start", OLD, "核对回执", legacy="old-7", fields=dict(due=DAY))
        task = row["id"]
        book.apply(PROJECT, task, "manual", row["rev"], "edit", ACTOR, 0, before, changes=manual)
        src.ingest(PROJECT, "pr", PR, "关联交付", link=task)
        row = src.ingest(PROJECT, "rename", OLD, TITLE)
        rem = Reminders(book)
        key = PROJECT, task, "morning"
        rev = rem.schedule(*key, DAY+"T08:00", ZONE, channel="in-memory")
        rem.schedule(PROJECT, task, "none", DAY+"T08:00", ZONE)
        rem.schedule(PROJECT, task, "stale", DAY+"T09:00", ZONE, channel="in-memory")
        assert rem.preview(*key, before)["at"] == due
        rem.delay(*key, rev, later)
        book.apply(PROJECT, task, "gap", row["rev"], "missing", ACTOR, 0, before)
        gap, = draft(book, rem, {PROJECT}, DAY, 60, {}, due)["rows"]
        assert gap["stale"] and not gap["final"] and rem.preview(*key, due)["state"] == "reconcile"

    port, tickets = MemoryPort(), {}
    allowed = lambda a, p, k: (a, p) == (ACTOR, PROJECT) and k in {"read", "notify"}
    with closing(open_store(path)) as db:
        book = Book(db)
        book.rebuild(PROJECT)
        assert book.resolve(PROJECT, PR) == book.resolve(PROJECT, OLD) == task
        book.ingest(PROJECT, "back", OLD, TITLE)
        rem = Reminders(book)
        facts = {(PROJECT, task): dict(at=due)}
        view = draft(book, rem, {PROJECT}, DAY, 60, facts, due)
        one, = view["rows"]
        assert one["id"] == task and one["title"] == TITLE and one["carry"]
        assert one["block"] == "依赖未完成" and one["suggest"] == "2026-01-04"
        assert book.get(PROJECT, task)["attrs"] == manual
        assert rem.queue(*key, due)["state"] == "future"
        assert rem.queue(PROJECT, task, "none", due)["state"] == "unarranged"
        assert not db.execute("SELECT 1 FROM slots").fetchone()
        slot = rem.queue(*key, later)["slot"]
        ops = Actions(db, tickets.get, allowed, lambda: later)
        send = Action(PROJECT, "notify", task, digest(slot), "延期提醒")
        assert ops.send(ACTOR, send, None, port, rem, slot) == "denied"
        assert not port.applied and not ops.record(send)
        tickets[send.key] = dict(send.expected(ACTOR), expires=4102444800)
        try:
            ops.send(ACTOR, send, send.key, port, rem, slot)
        except Interrupted:
            assert ops.record(send)["status"] == rem.preview(*key, later)["state"] == "unknown"
        else:
            raise AssertionError("未经过模拟中断")

    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        ops = Actions(db, tickets.get, allowed, lambda: later)
        for _ in range(2):
            assert ops.recover_send(ACTOR, send, send.key, port, rem, slot) == "confirmed"
        assert port.applied == port.queries == [send.key]
        stale = rem.queue(PROJECT, task, "stale", later)["slot"]
        src = Sources(book, [PROJECT])
        repo = {"full_name": "example/demo"}
        pr = dict(base=dict(repo=repo), number=9, merged=True, merge_commit_sha="d"*40, body="关闭待办："+TITLE)
        event = dict(action="closed", repository=repo, pull_request=pr)
        parse = keywords or (lambda body: [body.removeprefix("关闭待办：")])
        for expected in ("settled", "already-settled"):
            assert src.settle(PROJECT, event, True, parse, later+1) == expected
        assert not rem.reserve(stale, later+2) and rem.queue(*key, later+2)["state"] == "stopped"
        review = review_for(book)
        proof = book.get(PROJECT, task)["attrs"]["evidence"]
        data = dict(task=task, project=PROJECT, at=later+2, evidence=proof, verified=True, delivered=True)
        review.capture(ACTOR, PROJECT, "review", "receipt", "merged", lambda: dict(data, kind="receipt"), closed=True)
        review.capture(ACTOR, PROJECT, "review", "summary", "noted",
                       lambda: dict(data, kind="summary", text="纠正：先查回执"))
        summary, = review.day(ACTOR, PROJECT, DAY, ZONE)["rows"]
        assert summary["delivered"] and digest(proof) in summary["proofs"]
        args = ACTOR, PROJECT, DAY, ZONE, summary["suggestion"]
        followup = review.adopt(*args, confirmed=True)
        assert review.adopt(*args, confirmed=True) == followup and followup["attrs"]["plan"] == "2026-01-04"
        assert len(book.rebuild(PROJECT)) == 2
        old = legacy_row(book.get(PROJECT, task))
        assert (old["id"], old["text"], old["status"]) == ("old-7", TITLE, "done")
        assert (old["grp"], old["q"], old["order"], old["due"]) == ("手工", 2, 5, DAY)
        assert ops.send(ACTOR, send, send.key, port, rem, slot) == "confirmed" and port.applied == [send.key]
        return dict(mode="synthetic", original_tasks=len(view["rows"]), manual_preserved=True,
                    old_time_sent=0, delayed_sent=len(port.applied), receipt_reads=len(port.queries),
                    no_channel="unarranged", after_done_sent=0, tomorrow=len(book.all(PROJECT))-1,
                    authorized_evidence=summary["delivered"], unauthorized_writes=0, real_notifications=0)
