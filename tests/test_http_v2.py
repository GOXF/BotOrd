"""Real HTTP bytes through the pinned #199 handler; no listener, user credentials or server paths."""
import io
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "baseline")]
from inventory import snapshot, CONSOLE
from runnorm.handoff import Intake
from runnorm.http import adapt_refresh, mount
from runnorm.legacy import import_row, legacy_row
from runnorm.reminders import Reminders
from runnorm.store import open_store
from runnorm.tasks import Book
from test_handoff_v2 import Form


def exercise(tmp):
    with snapshot(CONSOLE) as archive:
        source = archive.read("console/src/refresh.py").decode()
    original = tmp / "refresh.py"
    assert source.count("D='/root/infra-page'") == 1
    original.write_text(adapt_refresh(source).replace("D='/root/infra-page'", "D="+repr(str(tmp))), encoding="utf-8")
    (tmp/"login.html").write_text("synthetic", encoding="utf-8")
    (tmp/"auth.json").write_text(json.dumps(dict(user="synthetic", key="test-only", hash="unused")))
    with patch.dict(sys.modules, bcrypt=SimpleNamespace()), patch("http.server.ThreadingHTTPServer"):
        server = runpy.run_path(str(original))
    db = open_store(tmp/"handoff.db")
    book = Book(db)
    tid = book.ingest("project", "1", "todo:1", "Task")["id"]
    auth = "project", "synthetic"
    intake = Intake(book, lambda *_: ("v1", 1, 1))
    intake.grant(*auth, submit=True)
    hooked = mount(server["H"], lambda handler: (intake, auth), lambda: 10)
    cookie = server["mk"]("synthetic")

    class Connection:
        def __init__(self, data):
            self.data = data
            self.result = io.BytesIO()

        def makefile(self, mode, *args):
            assert mode == "rb"
            return io.BytesIO(self.data)

        def sendall(self, message):
            self.result.write(message)

    def request(path, body=None, login=True, content="application/json", *, extra=()):
        headers = [("GET" if body is None else "POST") + " " + path + " HTTP/1.0", "Host: test.invalid", *extra]
        if login:
            headers.append("Cookie: ops_s="+cookie)
        if body is not None:
            headers.extend(["Content-Type: "+content, "Content-Length: "+str(len(body))])
        conn = Connection(("\r\n".join(headers)+"\r\n\r\n").encode() + (body or b""))
        hooked(conn, ("127.0.0.1", 0), None)
        raw = conn.result.getvalue()
        head, data = raw.split(b"\r\n\r\n", 1)
        code = int(head.split()[1])
        return code, json.loads(data) if b"application/json" in head else data.decode()

    url = "/__tasks/brief?task=" + tid
    post = "/__tasks/handback"
    assert request(url, login=False)[0] == 401
    assert request(post, b"{}", False)[0] == 401
    state = request("/__tasks/state")
    assert state == (200, {"groups": [], "assign": {}, "order": {}, "names": {}})
    code, packet = request(url)
    assert code == 200 and packet["task"] == tid
    result = request(post, json.dumps(dict(packet=packet, evidence="check:1")).encode())
    assert result[0] == 200 and not result[1]["replay"]
    code, form = request(url+"&kind=browser")
    parser = Form()
    parser.feed(form)
    assert code == 200 and parser.packet["task"] == tid
    body = urlencode(dict(packet=json.dumps(parser.packet), evidence="manual:1")).encode()
    assert request(post, body, content="application/x-www-form-urlencoded")[0] == 200
    assert request("/__tasks/state") == state
    assert not (tmp / "groups-state.json").exists()
    assert request(url+"&task=extra")[0] == 400
    assert request(post, b"{")[0] == 400
    assert request(post, b"x"*65537)[0] == 413
    # #199 limits task keys to 20 characters. Round-trip the actual legacy endpoint, not a stub.
    old_id = legacy_row(book.get("project", tid))["id"]
    changes = dict(assign={old_id: "chosen"}, order={"chosen": ["first", old_id]}, qset={old_id: 2},
                   due={old_id: "2026-01-03"}, edits={old_id: "Manual"},
                   remind={old_id: ["2026-01-03T08:00"]})
    assert request("/__tasks/state", json.dumps(changes).encode())[1]["ok"]
    saved = request("/__tasks/state")[1]
    assert all(saved[k] == v for k, v in changes.items())
    imported = import_row(book, Reminders(book), "readback", "todo:1",
                          dict(id=old_id, text="Task", due="2026-01-01"), saved)
    assert legacy_row(imported)["due"] == "2026-01-03" and imported["attrs"]["order"] == 1
    assert Reminders(book).get("readback", imported["id"], "manual:0")["local"] == "2026-01-03T08:00"
    # The actual #199 writer removes keys with an empty list. A full readback is authoritative.
    import time
    with patch("time.time", return_value=time.time()+2):
        assert request("/__tasks/state", json.dumps(dict(changes, remind={old_id: []})).encode())[1]["ok"]
    cleared = request("/__tasks/state")[1]
    assert cleared["remind"] == {} and saved["saved"] < cleared["saved"]
    legacy = dict(id=old_id, text="Task", due="2026-01-01")
    rem = Reminders(book)
    import_row(book, rem, "readback", "todo:1", legacy, cleared)
    assert rem.preview("readback", imported["id"], "manual:0", 11)["state"] == "cancelled"
    from test_tasks_v2 import refused
    refused(import_row, book, rem, "readback", "todo:1", legacy, dict(saved, edits={old_id: "late"}))
    refused(import_row, book, rem, "readback", "todo:1", legacy, dict(cleared, qset={old_id: 1}))
    assert book.get("readback", imported["id"])["attrs"]["edit"] == "Manual"
    # The old page continues to save under the original projected ID after a source rename.
    renamed = dict(legacy, id="new", text="Renamed")
    with patch("time.time", return_value=time.time()+4):
        assert request("/__tasks/state", json.dumps(dict(edits={old_id: "After rename"})).encode())[1]["ok"]
    reset = import_row(book, rem, "readback", "todo:1", renamed, request("/__tasks/state")[1])
    assert legacy_row(reset)["text"] == "After rename" and legacy_row(reset)["id"] == old_id
    assert (reset["attrs"]["group"], reset["attrs"]["order"], reset["attrs"]["q"], reset["attrs"]["due"]) == (
        "other", 0, 4, "2026-01-01")
    with patch("time.time", return_value=time.time()+6):
        assert request("/__tasks/state", json.dumps(dict(done={old_id: "2026-01-03 08:10"})).encode())[1]["ok"]
    final = import_row(book, rem, "readback", "todo:1", renamed, request("/__tasks/state")[1])
    assert final["id"] == imported["id"] and final["state"]["phase"] == "done"
    with patch("subprocess.run") as child:
        child.return_value.returncode = 1
        assert not request("/__tasks/add", b'{"text":"new"}')[1]["ok"]
        assert not request("/__refresh", b"{}")[1]["ok"]
        child.return_value.returncode = 0
        assert request("/__refresh", b"{}")[1]["ok"]
        assert request("/__refresh", b"{}")[1]["ok"]
        assert child.call_count == 3
        for call in child.call_args_list:
            assert call.args[0] == ["/usr/bin/flock", "-n", "/run/infra-gen.lock",
                                    "/usr/bin/python3", str(tmp)+"/gen.py", "--force"]
    # Configuration and history are scoped by the host, never by client-provided identity.
    final_state = request("/__tasks/state")[1]
    from runnorm.actions import Actions
    route = "/__tasks/notifications"
    grants = {"read"}
    access = lambda actor, project, kind: (project, actor) == auth and kind in grants
    ops = Actions(db, lambda _: None, access, lambda: 10)
    hooked = mount(server["H"], lambda h: (intake, auth), lambda: 10, notices=lambda h: (ops, auth))
    assert request(route, login=False)[0] == 401
    code, page = request(route)
    assert code == 200 and not page["editable"] and page["history"] == []
    cfg = page["settings"]
    cfg["routes"]["progress"] = "ntfy"
    body = json.dumps(cfg).encode()
    same = ["Sec-Fetch-Site: same-origin"]
    assert request(route, body, extra=same)[0] == 403
    grants.add("manage_notifications")
    assert request(route, body, False, extra=same)[0] == 401
    assert request(route, body, extra=["Sec-Fetch-Site: cross-site"])[0] == 403
    assert request(route, body)[0] == 403
    assert request(route, body, content="text/plain", extra=same)[0] == 415
    assert request(route, b"a"*4097, extra=same)[0] == 413
    assert request(route, b'{"revision":0,'+body[1:], extra=same)[0] == 400
    assert request(route, json.dumps(dict(cfg, actor="x")).encode(), extra=same)[0] == 400
    code, saved = request(route, body, extra=same)
    assert code == 200 and saved["editable"] and saved["settings"] == dict(cfg, revision=1)
    assert request(route, body, extra=same)[0] == 409 and request(route) == (200, saved)
    grants.remove("read")
    assert request(route)[0] == 403 and request(route, body, extra=same)[0] == 403
    assert request("/__tasks/state")[1] == final_state
    server["A"]["ver"] = 2
    assert request(route)[0] == 401
    assert request(url)[0] == 401
    db.close()

    # Original #199 signature and wake-up, but never spawn a second Markdown writer.
    import hashlib
    import hmac
    from test_sources_v2 import CloseLab
    from runnorm.sources import adapt_todo_close
    with snapshot(CONSOLE) as archive:
        rules = adapt_todo_close(archive.read("console/src/todo_close.py").decode())
    path = tmp/"guarded-todo.py"
    path.write_text(rules, encoding="utf8")
    keeper = CloseLab(tmp/"callback", path)
    try:
        guarded = adapt_refresh(source)
        refused(adapt_refresh, source+"\n")
        assert "todo_close.py" not in guarded and "todo-close-" not in guarded
        secret, wake = tmp/"fixture-key", tmp/"wake"
        secret.write_text("synthetic-only", encoding="utf8")
        guarded = guarded.replace("D='/root/infra-page'", "D="+repr(str(tmp)))
        guarded = guarded.replace("'/root/keys/gh-webhook-secret'", repr(str(secret)))
        guarded = guarded.replace("'/run/infra-gh-kick'", repr(str(wake)))
        original.write_text(guarded, encoding="utf8")
        with patch.dict(sys.modules, bcrypt=SimpleNamespace()), patch("http.server.ThreadingHTTPServer"):
            hooked = runpy.run_path(str(original))["H"]
        live = hooked.do_POST.__globals__
        payload = json.dumps(keeper.payload).encode()

        def callback(event="pull_request", valid=True, data=payload):
            mac = hmac.new(b"synthetic-only", data, hashlib.sha256).hexdigest() if valid else "bad"
            headers = ["X-GitHub-Event: "+event, "X-Hub-Signature-256: sha256="+mac]
            return request("/__gh/hook", data, False, extra=headers)

        from unittest.mock import Mock
        child = Mock(side_effect=AssertionError("unguarded old close"))
        with patch.dict(live, subprocess=SimpleNamespace(Popen=child)):
            assert callback(valid=False)[0] == 401 and callback()[0] == 503
            assert not wake.exists()
            live["runnorm_todo"] = keeper.run
            assert callback("ping") == (200, {"ok": True, "msg": "pong"})
            assert callback("push") == (200, {"ok": True})
            assert callback(data=b"{")[0] == callback(data=b'{"action":1,"action":2}')[0] == 400
            assert callback()[1]["todo"] == "denied" and not keeper.calls
            key = keeper.approve()
            assert callback()[1]["todo"] == callback()[1]["todo"] == "confirmed"
            assert keeper.calls == [key] and not child.called
            assert wake.read_text().splitlines() == ["example/demo push"] + ["example/demo pull_request"]*3
            assert keeper.backup.read_bytes() == keeper.before and keeper.file.read_bytes() == keeper.after
    finally:
        keeper.lab.db.close()
    print("#199 signed hook: signature retained, one conditional close via bound writer, no legacy subprocess")
    print("#199 HTTP: cookie revoke, legacy state, form without scripts, JSON, limits; no listener; synthetic state round-trip")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
