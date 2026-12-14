"""W05 #178: real storage, operation clock and Rust decisions; fake delivery only."""
from unittest.mock import patch
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.demo import sample_rules
from runnorm.releases import Releases
from test_cutover_v2 import Lab, Crash
from test_tasks_v2 import refused
from runnorm.work import Work
from runnorm.console import receipts, receipt_panel


class Port:
    def __init__(self):
        self.sent = []
        self.receipts = {}
        self.drop = False
        self.reads = []

    def lookup(self, key):
        self.reads.append(key)
        if self.drop and key in self.receipts:
            raise TimeoutError
        return self.receipts.get(key, "absent")

    def send(self, key):
        self.sent.append(key)
        self.receipts[key] = dict(key=key, state="confirmed", proof="progress-receipt")
        if self.drop:
            raise TimeoutError
        return self.receipts[key]


def bind(lab):
    lab.ops.allowed = lambda actor, project, kind: (actor in ("a", "b", "owner") and project == "p"
                                                   and kind in lab.grants)
    return Work(Releases(lab.db), ops=lab.pilot.writer("old", 0))


def approve(work, lab, due, actor):
    notice = work.progress_action("p", "t", due)
    assert work.ops.preview(actor, notice)["status"] == "preview"
    lab.tickets[notice.key] = dict(notice.expected(actor), expires=4102444800)
    return notice


def exercise(tmp):
    root = sample_rules(tmp / "rules")
    lab = Lab(tmp / "run.db", "notify")
    try:
        timeline(lab, root)
    finally:
        lab.db.close()


def progress(rules):
    rows = receipts(rules, "p", [])
    panel = receipt_panel(rows)
    assert "progress-receipt" not in panel and "synthetic-destination" not in panel
    assert not receipts(rules, "another", [])
    return panel


def timeline(lab, root):
    db = lab.db
    rules = Releases(db)
    rules.publish(root, 1)
    for ep in ("agent", "backup", "closed"):
        rules.register(ep, "p", "chat" if ep == "closed" else "managed")
        rules.assign(ep, "t", ["workflow"], "running")
        if ep != "closed":
            rules.sync(ep, 0)
            rules.acknowledge(ep, 1, "loaded", 1)
            rules.acknowledge(ep, 1, "verified", 2)
    lab.pilot.register("owner", lab.plan)
    work = bind(lab)
    original = work.start("p", "t", "agent", "a", 0, "synthetic-destination")
    v = work.current("p", "t")
    old = ("p", "t", "a", original, v)
    port = Port()
    assert work.tick(*old, 29*60)["due"] == []
    assert work.tick(*old, 30*60)["due"] == [1800]
    assert work.tick(*old, 30*60)["due"] == []
    assert "进度待发 1" in progress(rules)
    assert Work(rules).deliver(*old, 1800, 1800, port) == "denied"
    assert work.deliver(*old, 1800, 1800, port) == "denied" and not port.sent
    first = approve(work, lab, 1800, "a")
    assert work.ops.execute("a", first, first.key, port) == "denied"
    refused(work.progress_action, "p", "t", 1900)
    port.drop = True
    assert work.deliver(*old, 1800, 1800, port) == "unknown"
    port.receipts[("expiry", "p", "t")] = "scheduled"
    port.receipts[("personal", "p", "t")] = "scheduled"
    assert first.key in lab.pilot.pending()
    assert "进度待核 1" in progress(rules)
    db.close()
    lab.connect()
    db = lab.db
    work = bind(lab)
    rules = work.rules
    new = work.take("p", "t", "a", original, "b", "backup")
    active = ("p", "t", "b", new, v)
    assert work.tick(*old, 3600)["state"] == "stale-owner"
    port.drop = False
    lab.grants.remove("notify")
    assert work.deliver(*active, 3600, 1800, port) == "delivered"
    assert not lab.pilot.pending() and work.ops.record(first)["tries"] == 1
    assert work.ops.record(first)["receipt"] == "progress-receipt"
    lab.grants.add("notify")
    assert work.tick(*active, 3600)["due"] == [3600]
    assert work.tick(*active, 3600)["due"] == []
    second_slot = approve(work, lab, 3600, "b")
    assert first.key != second_slot.key
    assert work.deliver(*old, 3600, 3600, port) == "stale-owner"
    assert work.deliver(*active, 3600, 3600, port) == "delivered"
    assert work.deliver(*active, 3600, 3600, port) == "delivered"
    assert "进度已送达 2" in progress(rules)
    assert port.sent == [("progress", "p", "t", 1, due) for due in (1800, 3600)]
    work.finish("p", "t", "b", new)
    assert work.tick(*active, 61*60)["state"] == "stopped"
    assert work.tick(*active, 90*60)["due"] == []
    assert all(port.receipts[(kind, "p", "t")] == "scheduled" for kind in ("expiry", "personal"))
    assert list(db.execute("SELECT due FROM reports WHERE state!='delivered'")) == []
    second = work.start("p", "t", "agent", "c", 60*100)
    no_channel = ("p", "t", "c", second, v)
    assert work.tick(*no_channel, 60*130)["state"] == "unarranged"
    assert "无通道 · 进度未安排" in progress(rules)
    (root / "docs/diagrams.md").write_bytes(b"new unrelated text")
    rules.publish(root, 2)
    assert work.check(*no_channel, 8000, True)["ok"]
    (root / "WORKFLOW.md").write_bytes(b"new mandatory rule")
    rules.publish(root, 3)
    assert work.check(*no_channel, 8100, True)["reason"] == "stale-rules"
    assert work.check(*no_channel[:-1], work.current("p", "t"), 8101, True)["reason"] == "unverified"
    rules.revoke("agent")
    assert work.check(*no_channel, 8102, True)["reason"] == "revoked"
    work.finish("p", "t", "c", second)
    chat = work.start("p", "t", "closed", "chat", 8300)
    identity = ("p", "t", "chat", chat)
    assert work.check(*identity, v, 8310)["reason"] == "stale-rules"
    now = work.current("p", "t")
    checked = work.check(*identity, now, 8320)
    assert checked["ok"] and checked["loaded"] is None
    assert work.check(*identity, now, 8321, True)["reason"] == "manual-only"
    rules.disable_rule("workflow")
    assert work.check(*identity, now, 8322)["reason"] == "revoked"
    assert db.execute("SELECT count(*) FROM gates").fetchone()[0] > 10
    print("U03/U04/U05: 29=0 30=1 60=2 61=stop 90=2; restart/takeover, unarranged, revoked, manual-only")


def progress_guards(tmp):
    for case in ("finish", "revoke", "take", "wrong-proof", "crash", "legacy", "atomic", "frozen", "grant",
                 "old-ack", "malformed", "lost-read", "old-permit", "prior-attempt"):
        lab = Lab(tmp / (case+".db"), "notify")
        try:
            rules = Releases(lab.db)
            rules.publish(tmp / "rules", 1)
            for name in ("agent", "backup"):
                rules.register(name, "p")
                rules.assign(name, "t", ["workflow"], "running")
                rules.sync(name, 0)
                rules.acknowledge(name, 1, "loaded", 1)
                rules.acknowledge(name, 1, "verified", 2)
            lab.pilot.register("owner", lab.plan)
            work = bind(lab)
            token = work.start("p", "t", "agent", "a", 0, "test")
            args = ("p", "t", "a", token, work.current("p", "t"))
            port = Port()
            slot = ("progress", "p", "t", 1, 1800)
            assert work.tick(*args, 1800)["due"] == [1800]
            action = approve(work, lab, 1800, "a")
            def deliver():
                return work.deliver(*args, 1800, 1800, port)
            assert work.deliver("p", "t", "a", (True, True), args[-1], 1800, 1800, port) == "stale-owner"
            refused(work.finish, "p", "t", "a", (1, True))
            assert not port.reads
            if case == "grant":
                saved = lab.tickets[action.key]
                for change in (dict(principal="b"), dict(expires=1), dict(action="writeback"), dict(content="other")):
                    lab.tickets[action.key] = dict(saved, **change)
                    assert deliver() == "denied"
                lab.tickets[action.key] = saved
                lab.grants.remove("read")
                assert deliver() == "denied"
                refused(work.reconcile, "a", "p", port)
                assert not port.sent and not lab.pilot.pending()
            elif case in ("finish", "revoke", "take"):
                def last(key):
                    if work.ops.record(action):
                        if case == "finish":
                            work.finish("p", "t", "a", token)
                        elif case == "revoke":
                            rules.revoke("agent")
                        else:
                            work.take("p", "t", "a", token, "b", "backup")
                    return lab.tickets.get(key)
                work.ops.reader = last
                assert deliver() == "blocked" and not port.sent and not lab.pilot.pending()
                assert "进度拦截 1" in progress(rules)
            elif case == "frozen":
                lab.pilot.freeze("owner", 0)
                assert deliver() == "denied" and not port.sent
            elif case == "legacy":
                lab.db.execute("UPDATE reports SET state='unknown'")
                assert deliver() == "review" and not port.sent and lab.pilot.pending() == ["projection"]
            elif case == "lost-read":
                def remove_read(key):
                    lab.grants.remove("read")
                    return lab.tickets[key]
                work.ops.reader = remove_read
                assert deliver() == "denied" and not port.reads and not port.sent
            elif case == "old-ack":
                port.receipts[slot] = "delivered"
                assert deliver() == "review" and lab.pilot.pending() == ["projection"]
                port.receipts.clear()
                assert deliver() == "review" and not port.sent
            elif case == "malformed":
                with patch.object(port, "send", return_value=dict(key=slot, state="confirmed", proof=True)):
                    assert deliver() == "unknown"
                assert work.ops.record(action)["status"] == "unknown" and action.key in lab.pilot.pending()
            elif case == "old-permit":
                successor = work.take("p", "t", "a", token, "b", "backup")
                msg = work.progress_action("p", "t", 1800)
                assert msg.key == action.key and msg.detail != action.detail
                updated = ("p", "t", "b", successor, args[-1], 1800, 1800, port)
                lab.tickets[action.key]["principal"] = "b"
                assert work.deliver(*updated) == "denied" and not port.sent
                approve(work, lab, 1800, "b")
                assert work.deliver(*updated) == "delivered" and port.sent == [slot]
            elif case == "prior-attempt":
                port.drop = True
                assert deliver() == "unknown"
                work.finish("p", "t", "a", token)
                attempt = work.start("p", "t", "agent", "a", 1800, "new-channel")
                assert attempt == (2, 1)
                assert work.tick("p", "t", "a", attempt, args[-1], 3600)["due"] == [3600]
                page = progress(rules)
                assert "进度待核 1" in page and "进度待发 1" in page
                port.drop = False
                assert work.reconcile("a", "p", port) == {slot: "delivered"} and port.sent == [slot]
                assert lab.db.execute("SELECT state FROM reports WHERE attempt=2").fetchone()[0] == "queued"
            elif case == "atomic":
                lab.db.execute("""CREATE TRIGGER crash BEFORE INSERT ON report_intents
                                  BEGIN SELECT RAISE(ABORT,'simulated interruption'); END""")
                import sqlite3
                try:
                    deliver()
                except sqlite3.IntegrityError:
                    pass
                else:
                    raise AssertionError("missing interruption during reservation")
                assert not work.ops.record(action) and not port.sent and not lab.pilot.pending()
                assert lab.db.execute("SELECT state FROM reports").fetchone()[0] == "queued"
            else:
                if case == "crash":
                    with patch.object(work, "_project_report", side_effect=Crash):
                        try:
                            deliver()
                        except Crash:
                            pass
                        else:
                            raise AssertionError("missing interruption after port receipt")
                    assert lab.pilot.pending() == ["projection"]
                else:
                    port.drop = True
                    assert deliver() == "unknown"
                    port.drop = False
                    port.receipts[slot]["key"] = ("personal", "p", "t", 1, 1800)
                    assert work.reconcile("a", "p", port) == {slot: "unknown"}
                    assert work.reconcile("a", "p", port) == {slot: "cooldown"}
                    port.receipts[slot]["key"] = slot
                    lab.now += 61
                work.finish("p", "t", "a", token)
                lab.db.close()
                lab.connect()
                lab.grants.remove("notify")
                ro = Work(Releases(lab.db), ops=lab.ops)
                assert ro.reconcile("owner", "p", port) == {slot: "delivered"}
                assert ro.reconcile("owner", "p", port) == {} and not lab.pilot.pending()
                assert port.sent == [slot]
        finally:
            lab.db.close()
    print("W05/W11/W17/W23: scoped progress approval, cutover fence, atomic intent, read-only recovery, zero replay")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
        progress_guards(Path(td))
