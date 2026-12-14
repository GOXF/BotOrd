"""W09: candidate plans never become task source or a side effect."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_tasks_v2 import refused
from runnorm.console import overlay
from runnorm.preview import original
from runnorm.reminders import Reminders
from runnorm.store import open_store
from runnorm.tasks import Book
from runnorm.today import confirm, draft, evidence_link, panel, join_items

from runnorm.trial import TODAY, NOW, W09_PAGE, sample, grade


def grading():
    page = W09_PAGE
    answers = [[i, 10000, 2, i, i] for i in range(10)]
    data = dict(page=page, answers=answers)
    assert grade(data, page) == dict(passed=10, threshold=True, independent_review="required")

    def score(raw, expected=page):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "runnorm.trial", expected],
                              input=raw, capture_output=True, cwd=ROOT, timeout=15)

    body = json.dumps(data).encode()
    other = "f"*64
    unissued = score(json.dumps(dict(data, page=other)).encode(), other)
    assert unissued.returncode == 1 and not unissued.stdout and b"Traceback" not in unissued.stderr
    scored = score(body)
    assert scored.returncode == 0 and not scored.stderr and json.loads(scored.stdout) == grade(data, page)
    for invalid in (b'{"page":"other",'+body[1:], b'{"answers":[], '+body[1:],
                    b'{"answ\\u0065rs":[], '+body[1:], b"["*2000+b"]"*2000):
        result = score(invalid)
        assert result.returncode != 0 and not result.stdout and b"Traceback" not in result.stderr

    answers[0][1] += 1
    assert grade(data, page)["threshold"]
    answers[1][2] = 3
    assert not grade(data, page)["threshold"]
    answers[2][3] = 7
    answers[3] = [3, None, 0, None, None]
    assert grade(data, page)["passed"] == 6
    refused(grade, data, "a"*64)
    refused(grade, dict(data, passed=10), page)
    refused(grade, dict(data, answers=answers[1:]), page)
    for row in ([1, 1000, 1, 1, 1], [0, 0, 0, 0, 0], [0, -1, 1, 0, 0], [0, 3000, True, 0, 0],
                [0, 1000, 1, False, 0], [0, None, 1, 0, 0], [0, 1000, 1, 10, 0]):
        refused(grade, dict(data, answers=[row, *answers[1:]]), page)


def planning(tmp):
    with closing(open_store(tmp / "manual.db")) as db:
        book = Book(db)
        rem = Reminders(book)
        auto = book.ingest("p", "a", "todo:1", "自动建议", fields=dict(minutes=20, priority=1))["id"]
        fixed = book.ingest("p", "b", "todo:2", "已确认安排",
                            fields=dict(plan=TODAY, confirmed=True, minutes=45, priority=3))["id"]
        manual = book.ingest("p", "c", "todo:3", "手工延期",
                             fields=dict(plan=TODAY, deferral="本人指定", minutes=5))["id"]
        facts = {("p", task): dict(at=NOW) for task in (auto, fixed, manual)}
        facts["p", manual]["waiting"] = "先核对"

        def plan(capacity):
            return draft(book, rem, {"p"}, TODAY, capacity, facts, NOW)

        view = plan(60)
        rows = {r["id"]: r for r in view["rows"]}
        assert rows[fixed]["suggest"] == rows[manual]["suggest"] == TODAY
        assert rows[auto]["suggest"] == "2026-01-04" and view["left"] == 10
        assert plan(30)["left"] == -20 and "超出 20 分钟" in panel(plan(30))
        assert all(r["suggest"] == TODAY for r in plan(70)["rows"])
        refused(confirm, book, rows[fixed], "planner", NOW, "", 1, "empty", "reason")
        refused(confirm, book, rows[fixed], "planner", NOW, "2026-01-05", True, "bool", "reason")
        assert book.get("p", fixed)["rev"] == 1
        k = "p", fixed, "review"
        rem.schedule(*k, "2026-01-03T09:30", "Asia/Shanghai", "daily", "local")
        slot = rem.queue(*k, NOW)["slot"]
        assert rem.reserve(slot, NOW)
        rem.confirm(slot, "local-receipt-raw", NOW)
        html = panel(plan(60))
        assert "上次送达" in html and "下次触发" in html and "每天" in html and "local-receipt-raw" not in html
        rem.pause(*k, 1)
        html = panel(plan(60))
        assert "已暂停" in html and "下次触发" not in html and "上次送达" in html
        rem.resume(*k, 2, NOW)
        rem.delay(*k, 3, NOW+86460)
        assert "稍后提醒" in panel(plan(60))
        rem.cancel(*k, 4)
        html = panel(plan(60))
        assert "已取消" in html and "上次送达" in html and "下次触发" not in html


def interrupted_source(tmp):
    with closing(open_store(tmp / "sources.db")) as db:
        book = Book(db)
        rem = Reminders(book)
        task = book.ingest("p", "a", "todo:1", "核对", fields=dict(plan=TODAY, confirmed=True, due=TODAY))["id"]
        key = "p", task
        seen = dict(at=NOW-300, progress="有进展", receipt="已执行", link="https://github.com/example/tasks")
        before = db.total_changes

        def read(facts):
            view = draft(book, rem, {"p"}, TODAY, 30, facts, NOW)
            row, = view["rows"]
            assert row["id"] == task and row["original_due"] == row["suggest"] == TODAY
            return row, panel(view)

        current, good_page = read({key: seen})
        assert not current["stale"] and "已执行" in good_page and "查看作业" in good_page
        bad_clocks = [{key: dict(seen, at=v)} for v in (None, True, -1, 0, NOW+1, 10**30)]
        for raw in (None, [], {key: None}, {key: []}, *bad_clocks):
            row, html = read(raw)
            assert row["stale"] and row["risk"] and "未知" in row["block"] and row["at"] is None
            assert "无回执" in html and "已执行" not in html and "查看作业" not in html
        for updates in (dict(at=NOW-301), dict(error="private-sample"), dict(err="offline"), dict(link=[1])):
            row, html = read({key: dict(seen, **updates)})
            assert row["stale"] and row["at"] == updates.get("at", NOW-300)
            assert all(word not in html for word in ("已执行", "有进展", "查看作业", "private-sample"))
            assert ("09:24 北京" if "at" in updates else "09:25 北京") in html
        assert read({key: seen}) == (current, good_page)
        assert db.total_changes == before
    print("W09: lost/late/failed sources retain manual plan, not stale receipts; recovery is read-only")


def renamed_source(tmp):
    from runnorm.legacy import import_row
    with closing(open_store(tmp / "renamed.db")) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "p", "todo:1"
        first = dict(proj="p", text="Old", id="old", grp="manual", q=2)
        new = dict(first, text="New", id="new", full="New")
        import_row(*args, first, {"edits": {"old": "Manual label"}})
        current = import_row(*args, new, {})
        view = draft(book, rem, {"p"}, TODAY, 25, {}, NOW)
        joined, = join_items([new], view, "stamp", [])
        assert joined["id"] == "old" and joined["text"] == "Manual label"
        assert new["id"] == "new" and new["text"] == "New"
        refused(join_items, [first, new], view, "stamp", [])
        refused(join_items, [dict(new, proj="q")], view, "stamp", [])
        book.apply("p", current["id"], "finish", current["rev"], "finish", "owner", 0, NOW, evidence="ok")
        final = draft(book, rem, {"p"}, TODAY, 25, {}, NOW)
        closed, = join_items([new], final, "stamp", [])
        assert closed["fin"] == "已完成"
        checked, = join_items([dict(new, fin="正本已勾")], final, "stamp", [])
        assert checked["fin"] == "正本已勾"


def exercise(db, book, reminders, facts):
    projects = {"有序", "协作"}
    before = db.total_changes
    view = draft(book, reminders, projects, TODAY, 120, facts, NOW)
    assert len(view["rows"]) == len({r["id"] for r in view["rows"]}) == 10
    assert all(r["risk"] and r["suggest"] == "2026-01-04" for r in view["rows"])
    row = next(r for r in view["rows"] if r["carry"])
    assert row["deviation"] and row["original_due"] == TODAY and row["reminders"][0]["state"] == "future"
    assert len(draft(book, reminders, {"有序"}, TODAY, 120, facts, NOW)["rows"]) == 5
    missing = draft(book, reminders, projects, TODAY, 120, {}, NOW)
    assert all(r["stale"] and "未知" in r["block"] for r in missing["rows"])
    assert db.total_changes == before
    html = original(view)
    assert "读不到东京 AMD 的推送状态" in html and "合成复核" in html
    assert "<!--A:" not in html and "未发布测试版本" in html
    import re, json
    data = {name:json.loads(re.search('<script id="'+name+'-data" type="application/json">(.*?)</script>', html, re.S)[1])
            for name in ("tasks", "board")}
    for name in data:
        assert {i["id"] for i in data[name]["tasks"]} == {r["legacy"] for r in view["rows"]}
    assert any(s.get("ok") is None for s in data["board"]["schedule"] if s["id"].endswith(".timer"))
    assert overlay(html) == html
    page = overlay(html, today=view)
    # #199: touching a narrow link must not swap the menu layout before click.
    old = ".ddb{display:none}.dd .menu{display:contents}"
    fixed = ".ddb{display:none}.dd .menu,.dd:hover .menu,.dd.open .menu{display:contents}"
    assert old in html and page.count(fixed) == 1
    updated = html.replace(old, fixed, 1)
    assert overlay(updated, today=view) == page
    assert overlay(html, sync=[]) == overlay(updated, sync=[])
    assert overlay(updated + old, sync=[]).endswith(old)
    assert "实况未知" in page and "原期限" in page and "凭据 104" in page
    refused(overlay, page, today=view)
    refused(overlay, html.replace("function load(){if(!box)return;", "function changed(){"), today=view)
    assert page.count("if(DT!==t.id)return;w.classList.add('open')") == 2
    refused(overlay, html.replace("w.classList.add('open')", "changed()", 1), today=view)
    refused(overlay, "<html></html>", today=view)
    for bad in ("file:///tmp/x", "javascript:alert(1)", "https://github.com.evil.invalid/x", "https://u@github.com"):
        assert not evidence_link(bad)
    refused(confirm, book, row, "计划人", NOW, row["suggest"], row["rev"], "fail", "")
    saved = confirm(book, row, "计划人", NOW, row["suggest"], row["rev"], "defer", "资源不足")
    assert saved["attrs"]["plan"] == "2026-01-04" and saved["attrs"]["due"] == TODAY
    assert db.execute("SELECT count(*) FROM slots").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 10
    t = saved["id"]
    book.apply("有序", t, "done", 2, "finish", "计划人", 0, NOW+1)
    after = draft(book, reminders, projects, TODAY, 120, facts, NOW+2)
    finished = next(r for r in after["rows"] if r["id"] == t)
    assert finished["final"] and finished["reminders"][0]["state"] == "stopped"
    assert len(book.rebuild("有序")) == 5
    print("W09: #199 original anchors; 10 timed-case fixtures, carry, manual plan, stale, done, no external writer")


def console_roundtrip(tmp):
    """#199 POST uses its base values to decide whether to delete an override."""
    from datetime import timedelta
    import json
    import re
    from types import SimpleNamespace
    from unittest.mock import patch
    from replay import CONSOLE, NOW as clock, read, save, snapshot
    from runnorm.legacy import import_row
    from runnorm.today import adapt_generator

    with snapshot(CONSOLE) as archive:
        code = archive.read("console/src/gen.py").decode()
    def generator(source):
        ns = dict(__name__="example")
        exec(compile(source, "gen.py", "exec"), ns)
        ns.update(D=str(tmp), OPS=str(tmp), now=lambda: clock)
        return ns
    def run(ns):
        html = ns["tasks"]([])
        return json.loads(re.search('<script id="tasks-data" type="application/json">(.*?)</script>', html, re.S)[1])

    inputs = [dict(q=3, text="Source", due="2026-01-12"), dict(q=3, text="Second"), dict(q=3, text="Third")]
    save(tmp / "ops-tasks.json", inputs)
    save(tmp / "reminders.json", dict(items=[], elsewhere=[]))
    with (closing(open_store(tmp / "console.db")) as db, patch.object(sys, "path", sys.path[:]),
          patch.dict(sys.modules, ghmark=SimpleNamespace(mark=lambda _: None))):
        old = generator(code)
        raw = run(old)["tasks"]
        key = raw[0]["id"]
        project = raw[0]["proj"]
        manual = dict(saved="2026-01-03 09:31:00", groups=[dict(id="custom", name="手工")],
                      assign={key: "custom"}, order={"custom": [key]}, qset={key: 1},
                      edits={key: "Manual"}, due={key: "2026-01-22"})
        save(tmp / "groups-state.json", manual)
        expected = run(old)
        history = read(tmp / "tasks-history.json")
        book = Book(db)
        rem = Reminders(book)
        for n, row in enumerate(raw):
            import_row(book, rem, project, "todo:"+str(n), row, manual)
        view = draft(book, rem, {project}, TODAY, 120, {}, NOW)
        order = [r["id"] for r in reversed(raw)]
        view["rows"].sort(key=lambda r: order.index(r["legacy"]))
        new = generator(adapt_generator(code))
        new["runnorm_items"] = lambda items, stamp: join_items(items, view, stamp, new["AUTO"])
        assert run(new) == expected
        assert read(tmp / "tasks-history.json") == history
        assert new["board"]()["tasks"] == old["board"]()["tasks"]
        # Reuse the generator across a read outage. A fallback group must not survive the next good load.
        save(tmp / "groups-state.json", {"groups": None})
        fallback = run(new)
        assert [x["id"] for x in fallback["groups"]].count("custom") == 1
        assert next(t for t in fallback["tasks"] if t["id"] == key)["text"] == "Manual"
        save(tmp / "groups-state.json", manual)
        assert run(new) == expected and read(tmp / "tasks-history.json") == history
        inputs[0]["text"] = "Renamed"
        save(tmp / "ops-tasks.json", inputs)
        old["now"] = new["now"] = lambda: clock + timedelta(days=1)
        with patch.object(sys, "argv", ["gen.py", "--dry"]):
            changed, = [r for r in run(old)["tasks"] if r["text"] == "Renamed"]
        obj = import_row(book, rem, project, "todo:0", changed, manual)
        view = draft(book, rem, {project}, "2026-01-04", 120, {}, NOW+86400)
        data = run(new)
        renamed, = [r for r in data["tasks"] if r["id"] == key]
        assert len(data["tasks"]) == 3 and renamed["text"] == "Renamed" and renamed["added"] == raw[0]["added"]
        assert (renamed["qa"], renamed["auto"], renamed["due"]) == (3, raw[0]["auto"], "2026-01-12")
        assert obj["attrs"]["edit"] == "Manual" and obj["attrs"]["due"] == "2026-01-22"
        assert read(tmp / "groups-state.json") == manual and read(tmp / "ops-tasks.json") == inputs
        refused(adapt_generator, adapt_generator(code))
        refused(adapt_generator, code.replace("groups-state.json", "changed.json"))


def consistent_snapshot(tmp):
    from unittest.mock import patch
    from runnorm.store import writing

    with closing(open_store(tmp / "consistent.db")) as db, closing(open_store(tmp / "unrelated.db")) as other:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        book = Book(db)
        rem = Reminders(book)
        def read():
            return draft(book, rem, {"p"}, TODAY, 90, {}, NOW)["rows"]
        with writing(db):
            for n in range(24):
                item = book.ingest("p", str(n), "todo:"+str(n), "Task "+str(n))
            book.ingest("not-authorized", "a", "todo:0", "Other project")
        refused(draft, book, Reminders(Book(other)), {"p"}, TODAY, 90, {}, NOW)
        key = "p", item["id"]
        for name, local in (("later", "12:30"), ("one", "08:00"), ("two", "10:00")):
            rem.schedule(*key, name, TODAY+"T"+local, "Asia/Shanghai", channel="demo")
        rem.pause(*key, "two", 1)
        slot = rem.queue(*key, "one", NOW)["slot"]
        assert rem.reserve(slot, NOW)
        rem.confirm(slot, "synthetic-receipt", NOW)
        with closing(open_store(tmp / "consistent.db")) as writer:
            second = Book(writer)
            def finish_after_task_read(project):
                items = Book.all(book, project)
                second.apply(*key, "end", 1, "finish", "owner", 0, NOW)
                return items
            statements = []
            before = db.total_changes
            db.set_trace_callback(statements.append)
            with patch.object(book, "all", finish_after_task_read):
                rows = read()
            db.set_trace_callback(None)
            assert db.total_changes == before and not db.in_transaction and len(rows) == 24
            row, = [r for r in rows if r["id"] == key[1]]
            assert row["phase"] == "open" and row["rev"] == 1
            assert [(r["name"], r["state"]) for r in row["reminders"]] == [
                ("one", "delivered"), ("two", "paused"), ("later", "future")]
            assert row["reminders"][0]["last"]["proof"] and "synthetic-receipt" not in str(row)
            assert sum(s.lstrip().upper().startswith("SELECT") for s in statements) == 2
            assert not any("IMMEDIATE" in s for s in statements)
        with writing(db):
            refreshed, = [r for r in read() if r["id"] == key[1]]
            assert db.in_transaction and refreshed["final"] and refreshed["rev"] == 2
            assert all(r["state"] == "stopped" for r in refreshed["reminders"])
            assert refreshed["reminders"][0]["last"] == row["reminders"][0]["last"]
        db.execute("PRAGMA query_only=ON")
        assert len(read()) == 24
        db.execute("PRAGMA query_only=OFF")
        db.execute("UPDATE tasks SET rev=rev+1 WHERE project=? AND task=?", key)
        refused(book.get, *key)
        refused(book.all, "p")
        refused(read)
        assert not db.in_transaction
        assert book.rebuild("p") == book.all("p") and len(read()) == 24


def reminder_views(tmp):
    from runnorm.store import writing

    with closing(open_store(tmp / "views.db")) as db:
        book = Book(db)
        rem = Reminders(book)
        def task(p, name):
            return p, book.ingest(p, name, "todo:"+name, name)["id"]
        with writing(db):
            key, sibling, other = task("p", "A"), task("p", "B"), task("q", "A")
            for name in ("plain", "due", "queued", "unknown", "recorded", "cancelled", "defer", "repeat"):
                rem.schedule(*key, name, TODAY+"T08:00", "Asia/Shanghai",
                             "daily" if name == "repeat" else "once", None if name == "plain" else "demo")
            for k in (sibling, other):
                rem.schedule(*k, "repeat", TODAY+"T08:00", "Asia/Shanghai", channel="other")
            rem.pause(*other, "repeat", 1)
            rem.legacy_sent(*key, "recorded")
            rem.cancel(*key, "cancelled", 1)
            rem.delay(*key, "defer", 1, NOW+60)
            rem.queue(*key, "queued", NOW)
            for name in ("repeat", "unknown"):
                slot = rem.queue(*key, name, NOW)["slot"]
                assert rem.reserve(slot, NOW)
                if name == "repeat":
                    rem.confirm(slot, "synthetic-proof", NOW)
        before = db.total_changes
        for now in (NOW, NOW+48*3600):
            rows = draft(book, rem, ["q", "p", "p"], TODAY, 90, {}, now)["rows"]
            views = {(row["project"], row["id"], v["name"]): v for row in rows for v in row["reminders"]}
            assert len(rows) == 3 and len(views) == 10
            for k, v in views.items():
                live = rem.preview(*k, now)
                assert all(v[f] == live[f] for f in ("state", "at", "last", "deferred"))
                assert v["channel"] == (live["channel"] or "无通道")
            assert views[(*key, "defer")]["deferred"] and views[(*key, "repeat")]["last"]["proof"]
            assert not views[(*sibling, "repeat")]["last"] and views[(*other, "repeat")]["state"] == "paused"
            assert views[(*key, "queued")]["state"] == ("queued" if now == NOW else "missed")
            assert "synthetic-proof" not in str(rows)
        assert db.total_changes == before and not db.in_transaction


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        db, book, reminders, facts = sample(Path(td))
        with closing(db):
            exercise(db, book, reminders, facts)
        grading()
        planning(Path(td))
        interrupted_source(Path(td))
        consistent_snapshot(Path(td))
        reminder_views(Path(td))
        print("W09: one read snapshot, two SELECTs per project, concurrent completion only on next refresh")
        renamed_source(Path(td))
        console_roundtrip(Path(td) / "console")
        print("W09: #199 re-save retains original defaults, custom group once, first seen and stable order")
        print("W09: confirmed + manual capacity first, adaptive draft, independent next / prior receipts")
