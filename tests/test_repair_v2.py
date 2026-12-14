"""D07: reproduce #199 selector accepting unknown memory, validate in fresh processes."""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.actions import Actions
from runnorm.preview import CONSOLE, snapshot
from runnorm.repair import Repairs
from runnorm.store import digest, open_store
from test_actions_v2 import Stub
from test_tasks_v2 import refused

PATH = "bin/pick.py"
FAULT = "unknown memory accepted"
OLD = 'if "MEM" in s and s["MEM"] < need.get("mem", 0):'
NEW = 'if s.get("MEM", 0) < need.get("mem", 0):'
CASE = """import runpy,sys
judge = runpy.run_path('pick.py')['judge']
m = dict(os='linux')
s = dict(ONLINE=1)
if judge(m, s, dict(mem=2))[0]: sys.exit(12)
if len(sys.argv)>1:
    assert judge(m, dict(s, MEM=3), dict(mem=2))[0]
    assert not judge(m, dict(s, MEM=1), dict(mem=2))[0]
"""


def replay(code, independent=False):
    # Only the pinned, public selector and the exact candidate below are used as executable input.
    with TemporaryDirectory() as folder:
        (Path(folder) / "pick.py").write_bytes(code.encode())
        args = [sys.executable, "-I", "-B", "-c", CASE] + (["controls"] if independent else [])
        proc = subprocess.run(args, cwd=folder, capture_output=True, timeout=90)
        if proc.returncode == 12:
            return digest([PATH, FAULT])
        if proc.returncode == 0:
            return "pass"
        return "failed"


def exercise(tmp):
    db = open_store(tmp / "repair.db")
    with snapshot(CONSOLE) as z:
        source = z.read(PATH).decode()
    assert source.count(OLD) == 1
    allowed = lambda a, p, k: (a, k) in {("author", "repair"), ("reviewer", "review")}
    tickets = {}
    ops = Actions(db, tickets.get, allowed, lambda: 1500)
    fixes = Repairs(ops)
    port = Stub()
    port.baseline = lambda project, path: digest(source)
    def record(p, event):
        return fixes.failure(p, event, PATH, FAULT, "fixture:"+event, "author")

    sig = record("p", "one")
    assert record("p", "one") == sig and fixes.record("p", sig)["state"] == "seen"
    refused(fixes.draft, "p", sig, source, OLD, NEW, replay)
    record("p", "two")
    assert fixes.record("p", sig)["state"] == "halted"
    refused(fixes.draft, "p", sig, source, OLD, NEW, lambda s: "different")
    draft = fixes.draft("p", sig, source, OLD, NEW, replay)
    assert draft.after != source and draft.patch.count("@@") == 2
    refused(fixes.review, "p", sig, draft, "author", replay)
    refused(fixes.review, "p", sig, replace(draft, after="changed"), "reviewer", replay)
    assert fixes.authorize("p", sig, draft, None, port) == "stopped"
    assert fixes.review("p", sig, draft, "reviewer", lambda code: replay(code, True))
    assert fixes.authorize("p", sig, draft, None, port) == "denied"
    assert not port.calls
    tickets["test-only"] = dict(draft.action("p").expected("author"), expires=4102444800)
    assert fixes.authorize("p", sig, draft, "test-only", port) == "confirmed"
    record("p", "again")
    assert fixes.record("p", sig)["state"] == "recurrence"
    assert fixes.authorize("p", sig, draft, "test-only", port) == "stopped"
    for event in ("one", "two"):
        record("q", event)
    other = fixes.draft("q", sig, source, OLD, NEW, lambda s: sig if s == source else "pass")
    assert not fixes.review("q", sig, other, "reviewer", lambda s: sig)
    assert fixes.authorize("q", sig, other, "test-only", port) == "stopped"
    assert fixes.record("q", sig)["outcome"].endswith("retain baseline")
    for project in ("baseline-change", "reviewer-revoked"):
        for event in ("one", "two"):
            record(project, event)
        verify = lambda s: sig if s == source else "pass"
        proposal = fixes.draft(project, sig, source, OLD, NEW, verify)
        assert fixes.review(project, sig, proposal, "reviewer", verify)
        reads = []

        def changed(ticket):
            reads.append(ticket)
            if len(reads) == 2:
                if project == "baseline-change":
                    port.baseline = lambda *_: digest("changed")
                else:
                    ops.allowed = lambda actor, p, kind: actor == "author"
            return dict(proposal.action(project).expected("author"), expires=4102444800)

        ops.reader = changed
        assert fixes.authorize(project, sig, proposal, "fresh", port) == "blocked"
        assert fixes.record(project, sig)["state"] == "stopped" and len(reads) == 2
        port.baseline = lambda *_: digest(source)
        ops.allowed = allowed
    assert len(port.calls) == 1
    with snapshot(CONSOLE) as z:
        assert digest(z.read(PATH)) == digest(source.encode())
    db.close()
    print("D07: repeated fault -> stop -> pinned failure -> one-site draft -> independent process; baseline intact")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        exercise(Path(d))
