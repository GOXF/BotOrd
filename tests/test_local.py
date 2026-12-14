"""#199 local UI: real HTTP bytes, synthetic ledger, no listener and no notification authority."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.desk import BJ, Desk, Stale, PROJECT
from runnorm.local import Handler, database, page, server
from runnorm.local_notes import ProjectReview
from runnorm.store import digest, encode, open_store


def expect_error(kind, fn, *args):
    try:
        fn(*args)
    except kind:
        return
    raise AssertionError("invalid change accepted")


def ledger(path):
    now = datetime(2026, 12, 14, 9, 30, tzinfo=BJ)
    task = dict(text="准备会议", q=2, due="2026-12-14", group="", remind="2026-12-14T10:00")
    with closing(open_store(path)) as db:
        desk = Desk(db)
        assert not desk.read()["tasks"]
        desk.add(task, 0, now)
        desk.add(dict(task, text="另一件事", remind=""), 1, now)
        before = desk.read()
        second, first = [c["id"] for c in before["tasks"]]
        controls = before["state"]
        controls["edits"][first] = "确认时间"
        controls["due"][first] = "2026-12-16"
        controls["remind"][first] = ["2026-12-14T10:00", "2026-12-16T09:00"]
        controls["qset"][first] = 1
        controls["groups"] = [dict(id="u1", name="协作")]
        controls["assign"][first] = "u1"
        controls["order"]["u1"] = [first]
        controls["gorder"] = ["u1", "other"]
        desk.save(controls, 2, now)
        expect_error(Stale, desk.save, controls, 2, now)
        expect_error(Stale, desk.add, task, 0, now)

    with closing(open_store(path)) as db:
        desk = Desk(db)
        loaded = desk.read()
        assert loaded["state"] == controls and loaded["revision"] == 3
        assert loaded["tasks"] == before["tasks"]
        assert db.execute("SELECT count(*) FROM reminders WHERE enabled AND channel IS NULL").fetchone()[0] == 2
        assert not db.execute("SELECT name FROM sqlite_master WHERE name IN ('effects','pilot','notification_routes')").fetchone()
        for field, bad in (("qset", True), ("due", "2026-02-31"), ("remind", ["2026-12-14T27:00"]),
                           ("remind", ["2026-12-14T10:00"]*2), ("edits", " "), ("assign", "missing")):
            invalid = deepcopy(controls)
            invalid["edits"][second] = "先改另一条，也必须一起回退"
            invalid[field][first] = bad
            expect_error(ValueError, desk.save, invalid, 3, now)
            assert desk.read() == loaded
        # An unrelated tab selection must not resurrect the removed time, lose a cleared date or rename the source.
        controls["due"][first] = ""
        controls["remind"][first] = ["2026-12-16T09:00"]
        desk.save(controls, 3, now)
        controls["showdone"] = True
        desk.save(controls, 4, now)
        assert desk.read()["state"] == controls
        controls["done"][first] = "2026-12-14 09:30"
        desk.save(controls, 5, now)
        assert first not in desk.read()["state"]["remind"]
        done = desk.history({"id": first}, 6)
        assert done["rows"][0]["changes"] == ["标完成"] and done["rows"][0]["at"] == "2026-12-14 09:30"
        controls = desk.read()["state"]
        controls["done"].clear()
        desk.save(controls, 6, now+timedelta(hours=2, minutes=7))
        assert not desk.read()["state"]["remind"]
        rows = desk.book.rebuild(PROJECT)
        assert len(rows) == 2 and desk.read()["state"] == controls
        trace = desk.history({"id": first}, 7)
        assert trace["rows"][0]["changes"] == ["取消完成"] and trace["rows"][0]["at"] == "2026-12-14 11:37"
        plans = desk.read()["plans"]
        assert plans[first]["updated"] == trace["rows"][0]["at"]
        assert plans[second]["updated"] == "2026-12-14 09:30"
        assert trace["rows"][1:] == done["rows"] and "另一件事" not in encode(trace)
        assert "准备会议 → 确认时间" in encode(trace) and "2026-12-16 → 未设" in encode(trace)
        # Losing just the tail of a valid chain must not silently present a partial history.
        db.execute("DELETE FROM task_events WHERE project=? AND task=? AND rev=?",
                   (PROJECT, desk.book.resolve(PROJECT, "local:"+first), trace["rows"][0]["rev"]))
        expect_error(ValueError, desk.history, {"id": first}, 7)
        assert "另一件事" in encode(desk.history({"id": second}, 7))


class Connection:
    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = io.BytesIO()

    def settimeout(self, value):
        pass

    def makefile(self, *args):
        return self.input

    def sendall(self, data):
        self.output.write(data)


def surface(path):
    with patch("socket.socket.connect", side_effect=AssertionError("no remote source")):
        template = page()
    styles = re.findall(r"<style>(.*?)</style>", template, re.S)
    assert digest(styles[0].encode()) == "7ec9ec634515140cf234949a37f80133d15275d98587544e37234b4236e81c36"
    assert styles[0].count("data:font/woff2;base64,") == 2
    assert template.count('<section id="') == 17 and template.count('class="q q') == 4
    materials = template.split('<section id="materials">')[1].split("</section>")[0]
    assert materials.count("data-ref=") == 28 and 'id="ref-query"' in materials and "网盘：" in materials
    assert "Tencent/teamai-cli" in materials and "原记录未填写" in materials and "server:" not in materials
    from runnorm import sources
    with patch.object(sources, "HISTORY", path.parent/"missing.json"):
        fallback = page()
        assert "历史目录未核验" in fallback and "data-ref=" not in fallback and 'id="tg"' in fallback
    assert all(mark in template for mark in ('id="tkd"', 'id="flow"', 'id="ag"', 'id="tg"', 'id="ag-up"'))
    assert not any(mark in template for mark in ("rn-demo", "rn-today", "合成日程", "离线预览不会保存"))
    groups = json.loads(re.search(r'<script id="tasks-data"[^>]*>(.*?)</script>', template).group(1))["groups"]
    assert {g["id"] for g in groups} == Desk.auto
    host = "127.0.0.1:20001"
    origin = "http://" + host
    app = SimpleNamespace(path=path, template=template, host=host, origin=origin, prefix="/desk/")

    def request(endpoint="", body=None, *, rev=0, address=host, referer=origin):
        method = "POST" if body is not None else "GET"
        payload = encode(body).encode() if body is not None else b""
        headers = [f"{method} /desk/{endpoint} HTTP/1.0", "Host: "+address, "Origin: "+referer,
                   "Content-Type: application/json", "If-Match: "+str(rev), "Content-Length: "+str(len(payload))]
        conn = Connection(("\r\n".join(headers)+"\r\n\r\n").encode()+payload)
        Handler(conn, ("127.0.0.1", 1), app)
        head, raw = conn.output.getvalue().split(b"\r\n\r\n", 1)
        assert b"Cache-Control: no-store" in head and b"connect-src 'self'" in head
        return int(head.split()[1]), raw.decode()

    task = dict(text="合成 </script> & <b> 时间", due="2026-12-17", group="", q=2)
    assert request(address="example.invalid")[0] == 404
    assert request("__tasks/add", task, referer="https://example.invalid")[0] == 403
    assert request("__tasks/add", task)[0] == 200
    assert request("__tasks/add", task)[0] == 409
    code, rendered = request()
    assert code == 200 and task["text"] not in rendered and r"\u003c/script>" in rendered
    loaded = json.loads(request("__tasks/state")[1])
    key = loaded["tasks"][0]["id"]
    assert loaded["tasks"][0]["text"] == task["text"] and loaded["revision"] == 1
    state = loaded["state"]
    state["due"][key] = "2026-12-18"
    code, body = request("__tasks/state", state, rev=1)
    result = json.loads(body)
    assert code == 200 and result["updated"] == {key: result["saved"][:16]}
    assert request("__tasks/state", state, rev=1)[0] == 409
    assert request("__tasks/state", {}, rev=2)[0] == 400
    assert request("__exit", state, rev=2)[0] == 400
    assert json.loads(request("__tasks/state")[1])["state"] == state
    exercise_page(request, key)


def exercise_page(request, key):
    def fetch(route, body=None, rev=0, status=200):
        code, raw = request(route, body, rev=rev)
        assert code == status, (route, code, raw[:90])
        return json.loads(raw)

    now = datetime.now(BJ)
    date = now.date().isoformat()
    stamp = dict(day=date)
    data = dict(id=key, action="confirm", plan=date, reason="", fields=dict(owner="小组", minutes=45))
    assert fetch("__tasks/plan", data, 2)["plan"]["confirmed"]
    assert fetch("__tasks/draft", dict(capacity=30), 3)["view"]["left"] == -15
    fetch("__tasks/plan", data, 2, 409)
    fetch("__tasks/draft", dict(project="别处"), 3, 400)
    fetch("__tasks/plan", dict(data, fields=dict(confirmed=True)), 3, 400)
    assert request("__tasks/plan", data, rev=3, referer="https://example.invalid")[0] == 403
    fetch("__tasks/capacity", dict(stamp, capacity=30), 3)
    assert fetch("__tasks/draft", {}, 4)["view"]["capacity"] == 30

    private = "个人笔记不可作为证据 </script>"
    note = dict(date=date, slot="09:00", a=private)
    fetch("__life/reflect", note, 4)
    fetch("__life/reflect", dict(note, slot="未知"), 5, 400)
    assert fetch("__life/reflect")["reflect"][date]["09:00"]["a"] == private
    direction = dict(year="本年方向", month="月目标", vision="", rules="", anti="", levers="")
    fetch("__life/direction", direction, 5)
    assert fetch("__life/direction")["direction"]["month"] == "月目标"
    assert "个人笔记" not in request()[1] and "本年方向" not in request()[1]
    record = "__tasks/history"
    assert request(record)[0] == 404
    assert request(record, {"id": key}, rev=6, referer="https://example.invalid")[0] == 403
    fetch(record, {"id": key}, 5, 409)
    for bad in ({}, {"id": []}, {"id": "missing"}, {"id": key, "project": "别处"}):
        fetch(record, bad, 6, 400)
    trace = fetch(record, {"id": key}, 6)
    assert trace["revision"] == 6 and trace["view"]["id"] == key
    assert "2026-12-17 → 2026-12-18" in encode(trace) and "已确认 "+date in encode(trace)
    assert not any(k in encode(trace) for k in (private, "本年方向", "小组", "primary", "evidence"))
    for route, body in (("__tasks/state", None), ("__tasks/review", stamp), ("__tasks/draft", {})):
        raw = encode(fetch(route, body, 6))
        assert "个人笔记" not in raw and "本年方向" not in raw
    row, = fetch("__tasks/review", stamp, 6)["view"]["rows"]
    assert row["planned"] and not row["delivered"] and not row["suggestion"] and row["unknown"]
    fetch("__tasks/review", stamp, 5, 409)
    bad = fetch("__tasks/review", dict(stamp, project="别处"), 6, 400)
    assert "复盘记录" in bad["msg"] and "view" not in bad
    mark = dict(stamp, id=key, marker="遗漏")
    fetch("__tasks/reflect", dict(mark, a=private), 6, 400)
    fetch("__tasks/reflect", mark, 6)
    row, = fetch("__tasks/review", stamp, 7)["view"]["rows"]
    assert row["facts"] == ["有明确遗漏"] and row["suggestion"] and not row["adopted"]
    adopt = dict(stamp, suggestion=row["suggestion"], confirm=True)
    fetch("__tasks/reflect", dict(adopt, confirm=False), 7, 400)
    fetch("__tasks/reflect", adopt, 7)
    fetch("__tasks/reflect", adopt, 8)
    row, = fetch("__tasks/review", stamp, 9)["view"]["rows"]
    saved = fetch("__tasks/state")
    assert len(saved["tasks"]) == 2 and saved["plans"][row["adopted"]]["plan"] == (now.date()+timedelta(days=1)).isoformat()
    linked = fetch(record, {"id": row["adopted"]}, 9)["view"]
    assert len(linked["rows"]) == 1 and "复核改进" in encode(linked) and "task:" not in encode(linked)
    assert "个人笔记" not in encode(saved) and len(row["adopted"]) == 20
    controls = saved["state"]
    controls["edits"][row["adopted"]] = "复核改进的原任务"
    fetch("__tasks/state", controls, 9)
    fetch("__life/reflect", dict(note, a=""), 10)
    assert not fetch("__life/reflect")["reflect"]
    notice = "__tasks/notifications"
    prefs = fetch(notice)["settings"]
    assert prefs["revision"] == 0 and len(prefs["routes"]) == 6
    prefs["quiet"] = ["22:00", "07:00"]
    prefs["routes"]["ci"] = "off"
    fetch(notice, prefs)
    fetch(notice, prefs, status=409)
    fetch(notice, dict(prefs, revision=1, project="无权限"), status=400)
    fetch(notice, dict(prefs, revision=1, quiet=["21:00", "21:00"]), status=400)
    snap = fetch(notice)
    assert snap["settings"] == dict(prefs, revision=1) and not snap["history"]
    assert fetch("__tasks/state")["revision"] == 11
    fetch("__tasks/reflect", dict(mark, marker="纠正"), 11)
    extra, = fetch("__tasks/review", stamp, 12)["view"]["rows"]
    assert extra["adopted"] == row["adopted"] and extra["new_reasons"]
    assert extra["suggestion"] == adopt["suggestion"] and len(extra["facts"]) == 2
    fetch("__tasks/reflect", adopt, 12)
    assert len(fetch("__tasks/state")["tasks"]) == 2


def planning(path):
    now = datetime(2026, 12, 14, 23, 59, tzinfo=BJ)
    tomorrow = now + timedelta(minutes=1)
    init = dict(q=2, group="", due="2026-12-20")
    with closing(open_store(path)) as db:
        desk = Desk(db)
        desk.add(dict(init, text="等待资料", remind="2026-12-16T09:00"), 0, now)
        desk.add(dict(init, text="整理材料"), 1, now)
        b, a = [t["id"] for t in desk.read()["tasks"]]
        desk.set_plan(dict(id=b, action="save", fields=dict(minutes=20, project_label="项目甲")), 2, now)
        task = dict(id=a, action="save", fields=dict(owner="负责人", minutes=35, depends=[b],
                    priority=1, next="看材料", commitment="月底前交付", project_label="项目甲"))
        desk.set_plan(task, 3, now)
        before = desk.read()
        db_changes = db.total_changes
        draft = desk.preview(dict(capacity=15), 4, now)
        assert db.total_changes == db_changes and desk.read() == before
        first, second = draft["rows"]
        assert first["id"] == a and first["block"] == "依赖未完成" and first["urgent"] and first["risk"]
        assert first["project"] == "项目甲" and first["owner"] == "负责人"
        assert first["pr"] == first["check"] == first["receipt"] == "未知"
        assert first["suggest"] == second["suggest"] == "2026-12-15" and second["reason"] == "容量不足"
        assert first["reminders"][0]["state"] == "unarranged"
        for bad in (dict(depends=[b]), dict(depends=[a]), dict(depends=["unknown"]), dict(minutes=True),
                    dict(owner=3), dict(priority=5), dict(project="other"), dict(due="2027-01-01")):
            expect_error(ValueError, desk.set_plan, dict(task, id=b, fields=bad), 4, now)
        expect_error(Stale, desk.set_plan, task, 3, now)
        expect_error(ValueError, desk.preview, dict(capacity=False), 4, now)
        assert desk.read() == before
        state = before["state"]
        state["done"][b] = "2026-12-14 23:59"
        desk.save(state, 4, now)
        assert not desk.preview({}, 5, now)["rows"][0]["block"]
        desk.set_plan(dict(id=a, action="confirm", plan="2026-12-14", reason=""), 5, now)
        desk.capacity(dict(day="2026-12-14", capacity=25), 6, now)
        assert desk.preview({}, 7, now)["left"] == -10
    with closing(open_store(path)) as db:
        desk = Desk(db)
        tomorrow_view = desk.preview({}, 7, tomorrow)
        row, = [r for r in tomorrow_view["rows"] if not r["final"]]
        assert row["risk"] and row["deviation"] and row["carry"] and row["confirmed"] and tomorrow_view["capacity"] == 480
        move = dict(id=a, action="confirm", plan="2026-12-17", reason="等资料")
        expect_error(Stale, desk.set_plan, dict(move, day="2026-12-14"), 7, tomorrow)
        expect_error(ValueError, desk.set_plan, dict(move, reason=""), 7, tomorrow)
        expect_error(ValueError, desk.set_plan, dict(move, action="save"), 7, tomorrow)
        desk.set_plan(move, 7, tomorrow)
        state = desk.read()
        assert state["plans"][a]["deferral"] == "等资料" and state["plans"][a]["confirmed"]
        review = ProjectReview(desk)

        def prior_plan(rev, clock):
            rows = review.read(dict(day="2026-12-14"), rev, clock)["rows"]
            by_id = {r["legacy"]: r for r in rows}
            assert len(rows) == 2 and by_id[b]["completed"] == "2026-12-14 23:59"
            return by_id[a]

        prior = prior_plan(8, tomorrow)
        assert prior["legacy"] == a and prior["moved"] == "已改至 2026-12-17"
        assert prior["deferred"] == "等资料" and not prior["planned"]
        expect_error(ValueError, review.read, dict(day="2026-12-18"), 8, tomorrow)
        assert state["state"]["remind"] == {a: ["2026-12-16T09:00"]}
        assert row["original_due"] == row["due"] == "2026-12-20"
        assert not db.execute("SELECT * FROM slots").fetchall()
        desk.set_plan(dict(id=a, action="clear"), 8, tomorrow)
        assert not desk.read()["plans"][a]["confirmed"] and not desk.read()["plans"][a]["plan"]
        old = prior_plan(9, tomorrow)
        assert old["moved"] == "已取消计划" and not old["planned"]
        assert "2026-12-17" in old["deferred"] and "等资料" in old["deferred"]
        state = desk.read()["state"]
        state["remind"] = {}
        desk.save(state, 9, tomorrow)
        desk.set_plan(move, 10, tomorrow)
        desk.set_plan(dict(move, plan="2026-12-18", reason="等复核"), 11, tomorrow)
        desk.book.rebuild(PROJECT)
        later = tomorrow + timedelta(days=3)
        old = prior_plan(12, later)
        recent, = review.read(dict(day="2026-12-17"), 12, later)["rows"]
        assert old["moved"] == "已改至 2026-12-18"
        assert old["deferred"] == "当时改至 2026-12-17：等资料" and recent["deferred"] == "等复核"
        history = desk.history({"id": a}, 12)["rows"]
        assert history[0]["at"] == tomorrow.strftime("%Y-%m-%d %H:%M")
        assert "等资料 → 等复核" in encode(history[0]) and "已确认 2026-12-17 → 未设" in encode(history)
        assert not desk.read()["state"]["remind"] and desk.read()["plans"][a]["depends"] == [b]
        assert all(t["project"] == PROJECT for t in desk.book.all(PROJECT))
        # A legacy writer can carry forward the previous revision's clock.
        desk.book.ingest(PROJECT, "legacy", "local:"+a, "旧版改名", legacy=a)
        assert not desk.read()["plans"][a]["updated"]
        assert not desk.history({"id": a}, 12)["rows"][0]["at"]


def daily_review(path):
    evening = datetime(2026, 12, 14, 23, 59, tzinfo=BJ)
    midnight = evening + timedelta(minutes=1)
    with closing(open_store(path)) as db:
        d = Desk(db)
        for i, name in enumerate(("原计划", "临时完成", "其他任务")):
            d.add(dict(text=name, q=1, group="", due=""), i, evening)
        other, extra, planned = [t["id"] for t in d.read()["tasks"]]
        d.set_plan(dict(id=planned, action="confirm", plan="2026-12-14"), 3, evening)
        for rev, (key, done, at) in enumerate(((extra, True, evening), (extra, False, midnight),
                                             (planned, True, midnight), (extra, True, midnight)), 4):
            state = d.read()["state"]
            if done:
                state["done"][key] = at.strftime("%Y-%m-%d %H:%M")
            else:
                state["done"].pop(key)
            d.save(state, rev, at)
        d.book.rebuild(PROJECT)

    with closing(open_store(path)) as db:
        d = Desk(db)
        review = ProjectReview(d)

        def rows(day):
            view = review.read({"day": day}, 8, midnight)
            assert len(view["rows"]) == 2 and all(not r["delivered"] and r["unknown"] for r in view["rows"])
            return {r["legacy"]: r for r in view["rows"]}

        yesterday = rows("2026-12-14")
        assert yesterday[planned]["planned"] and not yesterday[planned]["completed"]
        assert yesterday[extra]["completed"] == "2026-12-14 23:59" and not yesterday[extra].get("moved")
        today = rows("2026-12-15")
        assert set(today) == {planned, extra} and other not in yesterday
        assert not today[planned]["planned"] and not today[planned].get("moved")
        assert today[planned]["completed"] == "2026-12-15 00:00"
        assert [m["done"] for m in today[extra]["activity"]] == [False, True]
        assert not db.execute("SELECT 1 FROM reflection_index").fetchall()
        legacy = dict(rev=2, state=dict(phase="done"), attrs=dict(evidence="2026-12-14 23:54"))
        assert d.mark_time(legacy) == "2026-12-14 23:54"
        assert not d.mark_time(dict(legacy, state=dict(phase="open")))
        for value in ("2026-02-29 12:00", "2026-12-14 24:01", "task:internal", None):
            assert not d.mark_time(dict(legacy, attrs=dict(evidence=value)))
        # A verified prefix alone cannot establish that no work happened today.
        db.execute("DELETE FROM task_events WHERE project=? AND task=? AND rev=4",
                   (PROJECT, d.book.resolve(PROJECT, "local:"+extra)))
        expect_error(ValueError, review.read, {"day": "2026-12-15"}, 8, midnight)


def schedules(path):
    now = datetime(2026, 10, 31, 13, 0, tzinfo=BJ)
    with closing(open_store(path)) as db:
        d = Desk(db)
        d.add(dict(text="一条任务", q=1, group="", due="2026-11-02", remind="2026-10-31T14:00"), 0, now)
        k = d.read(now)["tasks"][0]["id"]
        repeat = dict(id=k, action="repeat", local="2026-10-31T01:30", period="daily", zone="America/New_York")
        d.adjust(repeat, 1, now)
        for bad in (repeat, dict(repeat, zone="bad"), dict(repeat, period="hourly"),
                    dict(repeat, channel="live"), dict(repeat, project=PROJECT)):
            expect_error(ValueError, d.adjust, bad, 2, now)
        daily, once = d.read(now)["schedules"][k]
        assert daily["at"] == "2026-10-31T13:30" and once["at"] == "2026-10-31T14:00"
        pause = dict(id=k, action="pause", name=daily["name"], revision=1)
        d.adjust(pause, 2, now)
        expect_error(Stale, d.adjust, pause, 3, now)
        d.adjust(dict(pause, name=once["name"]), 3, now)
        expected = d.read(now)
        assert all(r["paused"] for r in expected["schedules"][k]) and not expected["state"]["remind"]
        d.set_plan(dict(id=k, action="confirm", plan="2026-10-31", reason=""), 4, now)
        d.set_plan(dict(id=k, action="confirm", plan="2026-11-02", reason="资料未到"), 5, now)
        state = d.read(now)["state"]
        state["due"][k] = "2026-11-03"
        state["edits"][k] = "换名字也不要唤醒提醒"
        d.save(state, 6, now)
        assert d.read(now)["schedules"] == expected["schedules"]
    after = now + timedelta(days=1, hours=1)
    with closing(open_store(path)) as db:
        d = Desk(db)
        d.adjust(dict(pause, action="resume", revision=2), 7, after)
        expired = dict(pause, action="resume", name=once["name"], revision=2)
        expect_error(ValueError, d.adjust, expired, 8, after)
        d.adjust(dict(expired, action="resume_later"), 8, after)
        item, cycle = d.read(after)["schedules"][k]
        assert item["at"] == "2026-11-01T14:10" and cycle["at"] == "2026-11-02T14:30"
        assert d.read(after)["state"]["remind"][k] == [item["at"]]
        d.adjust(dict(pause, action="later", revision=3), 9, after)
        cycle = d.read(after)["schedules"][k][-1]
        assert cycle["at"] == "2026-11-02T14:40" and cycle["deferred"]
        later = after + timedelta(days=6)
        changed = db.total_changes
        projected = d.read(later)["schedules"][k][-1]
        assert projected["at"] == "2026-11-07T14:30" and not projected["deferred"] and changed == db.total_changes
        d.adjust(dict(pause, action="cancel", revision=4), 10, later)
        expect_error(Stale, d.adjust, dict(pause, action="resume", revision=5), 11, later)
        d.adjust(dict(repeat, period="weekly", zone="Asia/Shanghai"), 11, later)
        weekly = d.read(later)["schedules"][k][0]
        assert weekly["period"] == "weekly" and weekly["upcoming"] == "2026-11-14T01:30"
        state = d.read(later)["state"]
        state["done"][k] = "2026-11-07 14:00"
        d.save(state, 12, later)
        assert not d.read(later)["schedules"]
        state = d.read(later)["state"]
        state["done"].clear()
        d.save(state, 13, later)
        assert not d.read(later)["schedules"] and not d.read(later)["state"]["remind"]
        assert not db.execute("SELECT 1 FROM slots").fetchone()
        assert not db.execute("SELECT 1 FROM reminders WHERE channel IS NOT NULL OR enabled").fetchone()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
        path = database()
        assert path == Path(tmp) / "RunNorm" / "local.db"
        ledger(path)
        surface(Path(tmp) / "page.db")
        planning(Path(tmp) / "planning.db")
        daily_review(Path(tmp) / "review.db")
        schedules(Path(tmp) / "schedules.db")
        with closing(open_store(Path(tmp) / "page.db")) as db:
            assert not db.execute("SELECT name FROM sqlite_master WHERE name IN ('effects','pilot','notification_routes')").fetchone()
            assert not db.execute("SELECT 1 FROM slots").fetchone()
        other = Path(tmp) / "unrelated.db"
        with closing(open_store(other)) as db:
            db.execute("CREATE TABLE not_a_desk (value TEXT)")
        original = other.read_bytes()
        expect_error(ValueError, server, other)
        assert other.read_bytes() == original
    print("Local #199: Pulse, 17 sections; task edits, draft/confirm/carry, private notes, review adoption, offline preferences, zero sends")
