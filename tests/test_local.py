"""#199 local UI: real HTTP bytes, synthetic ledger, no listener and no notification authority."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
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
        controls = desk.read()["state"]
        controls["done"].clear()
        desk.save(controls, 6, now)
        assert not desk.read()["state"]["remind"]
        rows = desk.book.rebuild(PROJECT)
        assert len(rows) == 2 and desk.read()["state"] == controls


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
    assert request("__tasks/state", state, rev=1)[0] == 200
    assert request("__tasks/state", state, rev=1)[0] == 409
    assert request("__tasks/state", {}, rev=2)[0] == 400
    assert request("__exit", state, rev=2)[0] == 400
    assert json.loads(request("__tasks/state")[1])["state"] == state


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
        path = database()
        assert path == Path(tmp) / "RunNorm" / "local.db"
        ledger(path)
        surface(Path(tmp) / "page.db")
        other = Path(tmp) / "unrelated.db"
        with closing(open_store(other)) as db:
            db.execute("CREATE TABLE not_a_desk (value TEXT)")
        original = other.read_bytes()
        expect_error(ValueError, server, other)
        assert other.read_bytes() == original
    print("Local #199: Pulse, 17 sections; add/edit/reschedule/reopen, stale writes and partial updates refused; no sender")
