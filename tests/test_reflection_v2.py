"""M03: no implicit sharing, no raw copy, explicit evidence and one follow-up."""
from contextlib import closing
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.reflection import Reflection, window
from runnorm.console import overlay
from runnorm.preview import original
from runnorm.reminders import Reminders
from runnorm.tasks import Book
from runnorm.store import open_store
from runnorm.today import draft
from test_tasks_v2 import refused

ZONE, DAY = "Asia/Shanghai", "2026-01-03"


def evidence(book, project, task, at):
    grants = {"read", "receipt", "artifact", "summary", "zone:"+ZONE, "adopt"}
    allowed = lambda a, p, purpose, k: a == "reviewer" and p == project and purpose == "review" and k in grants
    service = Reflection(book, allowed)
    capture = lambda k, e, load, **kw: service.capture("reviewer", project, "review", k, e, load, **kw)
    base = dict(project=project, task=task, at=at, kind="receipt", delivered=True, evidence="verified", verified=True)
    assert capture("receipt", "delivery", lambda: base, closed=True) == "delivered"
    for i in (1, 2):
        capture("summary", str(i), lambda: dict(base, kind="summary", text="纠正：回执步骤", evidence=str(i)))
    return service, grants, base, capture


def exercise(tmp):
    path = tmp / "project.db"
    with closing(open_store(path)) as db:
        review(path, db)


def review(path, db):
    book = Book(db)
    rem = Reminders(book)
    begin, end = window(DAY, ZONE)
    assert end-begin == 86400
    spring = window("2026-03-08", "America/New_York")
    assert spring[1]-spring[0] == 23*3600
    for p, title in (("p", "one"), ("p", "unknown"), ("q", "private")):
        book.ingest(p, title, "task:"+title, title, fields=dict(plan=DAY, confirmed=True, deferral="等待核对"))
    tid = book.resolve("p", "task:one")
    service, grants, base, capture = evidence(book, "p", tid, begin)
    called = []
    def forbidden():
        called.append(True)
        raise AssertionError("unauthorized read")
    refused(capture, "excerpt", "1", forbidden)
    refused(capture, "summary", "2", forbidden, closed=True)
    refused(capture, "summary", "3", forbidden, personal=True)
    refused(service.capture, "reviewer", "q", "review", "receipt", "4", forbidden)
    refused(service.capture, "reviewer", "p", "handoff", "receipt", "5", forbidden)
    assert not called
    refused(service.recall, "other", "p", "review")
    refused(service.recall, "reviewer", "q", "review")
    refused(service.day, "reviewer", "p", DAY, "UTC")
    secret = secrets.token_hex(30)
    for n, (prefix, fact) in enumerate([("承诺", "commitment"), ("遗漏", "omission"), ("延期", "deferred")]):
        data = dict(base, kind="summary", evidence="x"+str(n), text=prefix+"："+secret)
        assert capture("summary", "s"+str(n), lambda: data) == fact
    capture("artifact", "next", lambda: dict(base, at=end, kind="artifact", task=book.resolve("p", "task:unknown")))
    view = service.day("reviewer", "p", DAY, ZONE)
    rows = {r["title"]:r for r in view["rows"]}
    assert set(rows) == {"one", "unknown"} and rows["one"]["recurring"]
    assert rows["one"]["delivered"] and rows["unknown"]["unknown"] and not rows["unknown"]["suggestion"]
    assert rows["one"]["deferred"] == "等待核对"
    today = draft(book, rem, {"p"}, DAY, 60, {}, begin)
    html = overlay(original(today), today=today, reflection=view)
    assert all(k in html for k in ["个人自问 · 独立", "项目复盘", 'id="rq"', "未核实交付，不判违规"])
    assert secret not in html and secret.encode() not in path.read_bytes()
    proposal = rows["one"]["suggestion"]
    before = len(book.all("p"))
    args = ("reviewer", "p", DAY, ZONE, proposal)
    refused(service.adopt, *args)
    assert len(book.all("p")) == before
    created = service.adopt(*args, confirmed=True)
    assert created["attrs"]["plan"] == "2026-01-04" and created["attrs"]["evidence"] == "task:"+tid
    assert created == service.adopt(*args, confirmed=True) and len(book.all("p")) == before+1
    refreshed = service.day("reviewer", "p", DAY, ZONE)
    accepted = next(r for r in refreshed["rows"] if r["task"] == tid)
    assert accepted["adopted"] == created["id"]
    updated = draft(book, rem, {"p"}, DAY, 60, {}, begin)
    page = overlay(original(updated), today=updated, reflection=refreshed)
    assert "已采纳 · 查看待办" in page and "建议明日复核，待确认" not in page
    assert 'data-rn-open="'+created["id"][:20]+'"' in page
    book.ingest("p", "rename", "task:one", "renamed")
    assert service.adopt(*args, confirmed=True) == created
    indexed = service.recall("reviewer", "p", "review")
    for kind in ("artifact", "receipt", "summary"):
        for i, invalid in enumerate((" \t\u3000", True, 1, ["trace"], {"status": "confirmed"})):
            payload = dict(base, kind=kind, evidence=invalid, text="遗漏：占位")
            refused(capture, kind, f"no-proof:{i}", lambda: payload, closed=kind != "summary")
    assert service.recall("reviewer", "p", "review") == indexed
    print("W19: 15 unusable evidence values refused without indexing")
    grants.remove("summary")
    assert all(e["kind"] != "summary" for e in service.recall("reviewer", "p", "review"))
    assert db.execute("SELECT count(*) FROM reflection_index WHERE kind='summary'").fetchone()[0] == 0
    refused(service.adopt, *args, confirmed=True)
    refused(capture, "summary", "x", forbidden)
    grants.remove("read")
    refused(service.recall, "reviewer", "p", "review")
    assert db.execute("SELECT count(*) FROM reflection_index").fetchone()[0] == 0
    assert not called
    print("W19: M03 private loaders called 0; closed receipt; revoke -> 0 rows; 23h day; one confirmed follow-up")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
