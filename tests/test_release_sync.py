"""#177 | U01/U02/U09: no network, two synthetic rule versions and fake clients."""
from copy import deepcopy
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.demo import sample_rules
from runnorm.releases import Releases, checked, digest, package
from runnorm.pull import after_pull
from runnorm.store import open_store


def rejected(call, *args):
    try:
        call(*args)
    except (ValueError, PermissionError, ConnectionError, LookupError):
        return
    raise AssertionError("unsafe success")


def exercise(tmp):
    origin, current = tmp / "before", tmp / "after"
    sample_rules(origin, previous=True)
    sample_rules(current)
    ledger = tmp / "state.db"
    db = open_store(ledger)
    app = Releases(db)
    for name, mode in (("online", "managed"), ("travel", "offline"), ("closed", "chat")):
        app.register(name, "demo", mode)
    app.publish(origin, 1)
    app.sync("online", 1)
    app.sync("travel", 1)
    initial = app.read("online", "global-rules")
    for phase in ("queued", "offline", "running"):
        app.assign("online", phase, ["workflow"], phase)
    app.assign("closed", "unrelated", ["ci"], "running")

    def versions():
        return dict(db.execute("SELECT task,required FROM assignments"))
    before = versions()
    app.publish(current, 2)
    assert all(before[k] != v if k != "unrelated" else before[k] == v for k, v in versions().items())
    with patch.dict(os.environ, AIW_RULE_LEDGER=str(ledger)):
        after_pull()
    assert app.sync("online", 2, "push") == []
    assert app.endpoint("online")["loaded"] is None and app.endpoint("online")["verified"] is None
    assert app.read("online", "WORKFLOW.md") == app.read("online", "workflow")
    assert "每 30 分钟" in app.read("online", "GLOBAL-RULES.md")["text"]
    assert initial["fingerprint"] != app.read("online", "global-rules")["fingerprint"]
    import runpy
    mcp = runpy.run_path(str(ROOT / "bin/mcp-rules.py"))
    with patch.dict(os.environ, AIW_RULE_LEDGER=str(ledger), AIW_RULE_ENDPOINT="online"):
        assert mcp["read_rule"]("global-rules") == app.read("online", "global-rules")
        assert mcp["read_rule"]("WORKFLOW.md") == app.read("online", "workflow")
    with patch.dict(os.environ, AIW_RULE_LEDGER=str(ledger), AIW_RULE_ENDPOINT="unknown"):
        rejected(mcp["read_rule"], "workflow")
    rejected(app.sync, "closed", 3)
    rejected(app.read, "closed", "workflow")
    rejected(app.acknowledge, "online", 1, "loaded", 3)
    rejected(app.acknowledge, "online", 2, "verified", 3)
    calls = []

    def consume(files):
        calls.append(len(files))
        return {k: digest(text.encode()) for k, text in files.items()}

    with patch.dict(os.environ, AIW_RULE_LEDGER=str(ledger)):
        after_pull(loaders={"online": consume})
        after_pull(loaders={"online": consume})
    assert calls == [27] and app.endpoint("online")["verified"] == 2
    # Two more versions, one with a transient doc change.
    doc = current / "docs" / "diagrams.md"
    old = doc.read_bytes()
    doc.write_bytes(old + b"\ntransient\n")
    app.publish(current, 3)
    doc.write_bytes(old)
    app.publish(current, 4)
    for bad in (app.get(1), dict(app.get(), entries={}), None):
        rejected(app.sync, "travel", 5, "resume", lambda seq: bad)
    rejected(app.sync, "travel", 5, "resume", lambda seq: (_ for _ in ()).throw(ConnectionError()))
    assert app.endpoint("travel")["received"] == 1
    assert app.read("travel", "global-rules") == initial
    assert set(app.sync("travel", 6, "resume")) == {"global-rules", "workflow", "diagrams"}
    assert app.sync("travel", 7, "poll") == []
    assert db.execute("SELECT COUNT(*) FROM changes WHERE endpoint='travel'").fetchone()[0] == 2
    assert app.read("travel", "workflow")["text"] == (current / "WORKFLOW.md").read_bytes().decode()
    for mutation in ("extra", "path", "visibility", "body"):
        body = deepcopy(app.get())
        row = body["entries"]["workflow"]
        if mutation == "extra":
            body["entries"]["private"] = row
        elif mutation == "body":
            row["text"] = "damaged"
        else:
            row[mutation] = "restricted"
        rejected(checked, body, digest(body))
    (current / "local.md").write_text("private-fixture", encoding="utf-8")
    assert "private-fixture" not in str(package(current, 5))
    rejected(app.read, "travel", "local.md")
    app.disable_rule("lessons")
    app.revoke("travel")
    rejected(app.read, "travel", "workflow")
    rejected(app.restore, 2, 4)
    app.restore(2, 5)
    assert app.get()["applicable"] == app.get(2)["applicable"]
    app.sweep(8)
    rejected(app.read, "online", "lessons")
    rejected(app.sync, "travel", 9)
    for name, key in (("travel", "workflow"), ("online", "lessons")):
        with patch.dict(os.environ, AIW_RULE_LEDGER=str(ledger), AIW_RULE_ENDPOINT=name):
            rejected(mcp["read_rule"], key)
    db.close()
    print("U01/U02/U09: synthetic versions, catch-up 1→4, duplicate=0, corrupt rejected, rollback=5, revoked denied")


def reload_overlap(tmp):
    """A second connection can deliver a newer version while the first consumer is still loading."""
    import json
    from contextlib import closing
    from runnorm.console import receipt_panel, receipts
    from runnorm.store import writing
    from runnorm.releases import load_and_verify

    ledger = tmp / "overlap.db"
    active = tmp / "consumer.json"
    calls = []

    def readback(_):
        return {k: digest(v.encode()) for k, v in json.loads(active.read_bytes()).items()}

    def apply(files):
        calls.append(files["workflow"])
        active.write_bytes(json.dumps(files).encode())
        return readback(files)

    with closing(open_store(ledger)) as primary, closing(open_store(ledger)) as secondary:
        push, poll = Releases(primary), Releases(secondary)
        push.publish(tmp / "before", 1)
        push.register("a", "project")
        push.register("b", "project")
        other = []

        def compete(files):
            def consume(body):
                other.append(body["workflow"])
                return {k: digest(v.encode()) for k, v in body.items()}
            poll.sweep(2, "poll", loaders={"a": apply, "b": consume})
            assert not calls and len(other) == 1
            poll.publish(tmp / "after", 2)
            poll.sweep(3, "push", loaders={"a": apply})
            view = next(row for row in receipts(poll, "project", []) if row["endpoint"] == "a")
            assert view["reason"] == "加载待核" and view["received"] == 2
            assert "中断后先回读实际版本" in receipt_panel([view])
            assert view["loaded"] is view["verified"] is None and not calls
            return apply(files)

        push.sweep(1, "push", loaders={"a": compete})
        assert len(calls) == 1 and push.endpoint("a")["verified"] is None
        for signal in ("poll", "push"):
            poll.sweep(4, signal, loaders={"a": apply})
        assert len(calls) == 2 and calls[0] != calls[1]
        assert json.loads(active.read_bytes())["workflow"] == poll.read("a", "workflow")["text"]
        assert poll.endpoint("a")["verified"] == 2

        def stop(files):
            apply(files)
            raise SystemExit(73)  # Applied by the consumer, but its ACK never reached the publisher.

        push.restore(1, 3)
        try:
            push.sweep(5, "poll", loaders={"a": stop})
        except SystemExit as exc:
            assert exc.code == 73
        else:
            raise AssertionError("consumer was not interrupted")
    with closing(open_store(ledger)) as reopened:
        poll = Releases(reopened)
        poll.sweep(6, "poll", loaders={"a": apply})
        assert len(calls) == 3 and poll.endpoint("a")["verified"] is None
        assert load_and_verify(poll, "a", 7, readback)
        poll.sweep(8, "push", loaders={"a": apply})
        assert len(calls) == 3 and poll.endpoint("a")["verified"] == 3

        # A digest from the old process is not evidence that the current delivery was loaded.
        poll.restore(2, 4)
        poll.sync("a", 9)
        assert not load_and_verify(poll, "a", 10, readback)
        endpoint = poll.endpoint("a")
        assert endpoint["error"] == "verification failed" and endpoint["loaded"] is endpoint["verified"] is None
        rejected(poll.acknowledge, "a", 4, "verified", 11)
        poll.sweep(12, "push", loaders={"a": apply})
        assert len(calls) == 3 and load_and_verify(poll, "a", 13, apply)
        assert len(calls) == 4 and poll.endpoint("a")["verified"] == 4

        poll.restore(1, 5)
        poll.sync("a", 15)
        poll.sweep(14, "poll", loaders={"a": apply})  # An older poll resumed after the push.
        assert len(calls) == 4
        with writing(reopened):
            rejected(lambda: poll.sweep(16, "push", loaders={"a": apply}))
        assert len(calls) == 4
        poll.sweep(17, "push", loaders={"a": apply})
        assert len(calls) == 5 and poll.endpoint("a")["verified"] == 5
    print("W04/W06: overlapping push and poll, newer delivery, interrupted reload, read-only recovery")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        exercise(Path(folder))
        reload_overlap(Path(folder))
