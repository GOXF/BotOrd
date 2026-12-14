"""W08: one task on all six paths, bound to an existing principal at each host boundary."""
from contextlib import closing
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_tasks_v2 import refused
from runnorm.demo import sample_rules
from runnorm.handoff import Intake, KINDS, assemble, display, register_mcp, routes
from runnorm.releases import Releases
from runnorm.store import open_store
from runnorm.tasks import Book
from runnorm.work import Work


class Form(HTMLParser):
    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "input" and fields.get("name") == "packet":
            self.packet = json.loads(fields["value"])


def roundtrip(db, path, cli_root):
    releases = Releases(db)
    releases.publish(sample_rules(path.with_suffix(".rules")), 1)
    work = Work(releases)
    book = Book(db)
    identity = "demo", "reader"
    row = book.ingest("demo", "1", "source:1", "开发 <预览>")
    tid = row["id"]
    releases.register("demo-end", "demo")
    releases.assign("demo-end", tid, ["workflow"], "running")
    work.start("demo", tid, "demo-end", "reader", 1)
    intake = Intake(book, work.handoff)
    intake.grant(*identity, export=True, submit=True)
    now = int(time.time())
    records = {}

    def cli(action, body):
        args = [sys.executable, "-E", "-B", "-X", "utf8", "-m", "runnorm.handoff", str(path), *identity, action]
        result = subprocess.run(args, input=json.dumps(body).encode(), cwd=cli_root, capture_output=True, timeout=15)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def request(url, method, body, auth=True):
        return routes(intake, identity, url, method, body, now, auth)

    tools = {}
    register_mcp(SimpleNamespace(tool=lambda f: tools.setdefault(f.__name__, f)), intake, identity, lambda: now)
    brief, handback = "/__tasks/brief", "/__tasks/handback"
    assert request("/__tasks/state", "GET", {}) is None
    assert request(brief, "GET", dict(task=tid), False)[0] == 401
    assert request(handback, "POST", {}, False)[0] == 401
    for kind in KINDS:
        receipt = "artifact:" + kind
        if kind in ("chat", "file"):
            output = display(intake.issue(identity, tid, kind, now))
            if kind == "file":
                refused(assemble, output[:-1])
                refused(assemble, output + [output[-1]])
                refused(assemble, [dict(output[0], part="tampered"), *output[1:]])
                packet = assemble(output[::-1])
            else:
                packet = json.loads(output)
            result = intake.submit(identity, packet, receipt, now)
        elif kind in ("browser", "http"):
            status, output = request(brief, "GET", dict(task=tid, kind=kind))
            assert status == 200
            if kind == "browser":
                form = Form()
                form.feed(output)
                assert "&lt;预览&gt;" in output and "<script" not in output
                packet = form.packet
            else:
                packet = json.loads(output)
            status, result = request(handback, "POST", dict(packet=json.dumps(packet), evidence=receipt))
            assert status == 200
        elif kind == "cli":
            packet = cli("read", dict(task=tid))
            result = cli("return", dict(packet=packet, evidence=receipt))
        else:
            packet = tools["task_brief"](tid)
            result = tools["task_return"](packet, receipt)
        assert result["ref"] == packet["ref"] and not result["replay"]
        assert intake.submit(identity, packet, receipt, now)["replay"]
        refused(intake.submit, identity, packet, "other", now)
        refused(intake.review, identity, packet, "reader", now, lambda *a: True)
        assert intake.review(identity, packet, "auditor", now, lambda t, ref, v:
                             (t, ref, v) == (tid, receipt, work.current("demo", tid)))
        records[kind] = packet
    assert {p["task"] for p in records.values()} == {tid}
    assert db.execute("SELECT count(*) FROM handbacks WHERE reviewed=1").fetchone()[0] == 6
    assert book.all("demo") == [row]
    prev = records["http"]
    refused(intake.submit, identity, dict(prev, title="changed"), "x", now)
    refused(intake.submit, identity, prev, "x", now+86400)
    refused(intake.issue, ("other", "reader"), tid, "http", now)
    intake.grant(*identity)
    refused(intake.issue, identity, tid, "file", now)
    refused(intake.submit, identity, prev, "x", now)
    intake.grant(*identity, submit=True)
    refused(intake.submit, identity, prev, "x", now)
    # Proxy loses the reply after the commit. A manual no-upload resubmission is idempotent.
    packet = intake.issue(identity, tid, "chat", now)
    intake.submit(identity, packet, "handoff-note", now)
    return tid, identity, packet, now


def exercise(tmp, cli_root=ROOT):
    path = tmp / "handoff.db"
    with closing(open_store(path)) as db:
        tid, identity, packet, now = roundtrip(db, path, cli_root)
    with closing(open_store(path)) as db:
        work = Work(Releases(db))
        intake = Intake(Book(db), work.handoff)
        assert intake.submit(identity, packet, "handoff-note", now)["replay"]
        intake.book.apply("demo", tid, "changed", 1, "edit", "reader", 0, now, changes={"priority": 3})
        refused(intake.submit, identity, packet, "handoff-note", now)
        former = intake.issue(identity, tid, "chat", now)
        work.finish("demo", tid, "reader", (1, 1))
        refused(intake.issue, identity, tid, "chat", now)
        work.start("demo", tid, "demo-end", "reader", now)
        refused(intake.submit, identity, former, "previous attempt", now)
        previous = intake.issue(identity, tid, "chat", now)
        new = work.take("demo", tid, "reader", (2, 1), "successor", "demo-end")
        refused(intake.submit, identity, previous, "old holder", now)
        outstanding = intake.issue(identity, tid, "chat", now)
        work.rules.revoke("demo-end")
        refused(intake.submit, identity, outstanding, "late", now)
        refused(intake.issue, identity, tid, "chat", now)
        assert not db.execute("SELECT 1 FROM handbacks WHERE ref=?", (outstanding["ref"],)).fetchone()
        work.finish("demo", tid, "successor", new)
        work.rules.register("backup", "demo")
        work.rules.assign("backup", tid, ["workflow"], "running")
        work.start("demo", tid, "backup", "reader", now)
        work.rules.disable_rule("ci")
        packet = intake.issue(identity, tid, "chat", now)
        work.rules.disable_rule("workflow")
        refused(intake.submit, identity, packet, "withdrawn", now)
    print("W08: chat/file/browser/http/cli/mcp: 6 reviewed, 1 task; missing/duplicate, revocation, proxy loss checked")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp))
