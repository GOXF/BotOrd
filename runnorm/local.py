"""User-started #199 workspace, only on this computer. No production or messaging adapter."""
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import webbrowser

from . import notifications
from .desk import BJ, PROJECT, Desk, InvalidPlan, Stale
from .local_notes import Personal, ProjectReview
from .engine import executable
from .local_view import ROOT, SNAPSHOT, page
from .store import encode, open_store, writing
from .tasks import Review


PERSONAL = ("__life/direction", "__life/reflect")
WRITES = {"__tasks/add": Desk.add, "__tasks/state": Desk.save, "__tasks/plan": Desk.set_plan,
          "__tasks/capacity": Desk.capacity, "__tasks/reminder": Desk.adjust}


def database():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    folder = base / "RunNorm"
    if (not base.is_absolute() or str(base).startswith(("\\\\", "//")) or
            folder.resolve() != folder or ROOT in folder.parents or folder == ROOT):
        raise ValueError("请选择本机用户目录，不在代码目录保存数据。")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder / "local.db"


class Handler(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass  # The private launch path and task text must never be logged.

    def reply(self, status, value, html=False):
        body = (value if html else encode(value)).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                         "form-action 'none'; connect-src 'self'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; img-src data:; font-src data:")
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        if (self.headers.get_all("Host") != [self.server.host] or
                not self.path.startswith(self.server.prefix)):
            return None
        return self.path[len(self.server.prefix):]

    def do_GET(self):
        route = self.route()
        if route not in ("", "__tasks/state", "__tasks/notifications", *PERSONAL):
            return self.reply(404, {"ok": False})
        try:
            with closing(open_store(self.server.path)) as db:
                desk = Desk(db)
                if route in PERSONAL:
                    data = Personal(desk).read(route.split("/")[1], datetime.now(BJ))
                elif route == "__tasks/notifications":
                    data = notifications.local_settings(db, PROJECT, int(datetime.now(BJ).timestamp()))
                else:
                    data = desk.read()
        except (OSError, sqlite3.Error, ValueError, KeyError):
            return self.reply(500, {"ok": False, "msg": "本机账本读取失败，未重建或清空。"})
        if route:
            return self.reply(200, data)
        safe = encode(data).replace("<", r"\u003c")
        html = self.server.template.replace(SNAPSHOT, SNAPSHOT.replace("</script>", safe+"</script>"), 1)
        self.reply(200, html, html=True)

    def do_POST(self):
        route = self.route()
        if (route not in (*WRITES, *PERSONAL, "__tasks/draft", "__tasks/notifications",
                          "__tasks/review", "__tasks/reflect", "__tasks/history", "__exit") or
                self.headers.get_all("Origin") != [self.server.origin] or
                self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding")):
            return self.reply(403, {"ok": False})
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 7:
            return self.reply(400, {"ok": False})
        n = int(lengths[0])
        if not 0 < n <= 2_000_000:
            return self.reply(413, {"ok": False, "msg": "内容超出本机保存上限。"})
        try:
            buf = self.rfile.read(n)
            if len(buf) != n:
                raise ValueError
            data = json.loads(buf.decode("utf-8"))
            if route == "__exit":
                if data != {}:
                    raise ValueError
                self.reply(200, {"ok": True})
                self.server.shutdown()
                return
            now = datetime.now(BJ)
            with closing(open_store(self.server.path)) as db:
                desk = Desk(db)
                if route == "__tasks/notifications":
                    if not isinstance(data, dict):
                        raise ValueError
                    result = notifications.local_settings(db, PROJECT, int(now.timestamp()), change=data)
                    return self.reply(200, result)
                rev = int(self.headers.get("If-Match", ""))
                if route in ("__tasks/history", "__tasks/review"):
                    history = route == "__tasks/history"
                    try:
                        view = desk.history(data, rev) if history else ProjectReview(desk).read(data, rev, now)
                    except Stale:
                        raise
                    except (ValueError, LookupError, OverflowError):
                        label = "这条任务的记录" if history else "当天的复盘记录"
                        return self.reply(400, {"ok": False, "msg": f"无法核对{label}，原数据未改动。"})
                    return self.reply(200, {"ok": True, "revision": rev, "view": view})
                if route == "__tasks/draft":
                    return self.reply(200, {"ok": True, "revision": rev, "view": desk.preview(data, rev, now)})
                result = {"ok": True, "revision": rev+1}
                if route in PERSONAL:
                    saved = Personal(desk).save(route.split("/")[1], data, rev, now)
                elif route == "__tasks/reflect":
                    saved = ProjectReview(desk).save(data, rev, now)
                else:
                    with writing(db):
                        saved = WRITES[route](desk, data, rev, now)
                        if route == "__tasks/plan":
                            result["plan"] = desk.read(now)["plans"][data["id"]]
                        if route in ("__tasks/reminder", "__tasks/state"):
                            snapshot = desk.read(now)
                            result["schedules"] = snapshot["schedules"]
                            if route == "__tasks/reminder":
                                result["remind"] = snapshot["state"]["remind"].get(data["id"], [])
                            else:
                                result["updated"] = {k: p["updated"] for k, p in snapshot["plans"].items()}
        except (Stale, notifications.Conflict):
            return self.reply(409, {"ok": False, "msg": "其他窗口已保存，请先复制改动，再刷新核对。"})
        except InvalidPlan as error:
            return self.reply(400, {"ok": False, "msg": str(error)})
        except Review:
            return self.reply(400, {"ok": False, "msg": "任务重名或已完成，请核对原任务。"})
        except (ValueError, OverflowError, RecursionError):
            return self.reply(400, {"ok": False, "msg": "请检查任务内容、日期、分组或提醒时间。"})
        except (sqlite3.Error, OSError, RuntimeError, subprocess.SubprocessError):
            return self.reply(500, {"ok": False, "msg": "本机写入失败，请检查磁盘和程序，原记录保留。"})
        self.reply(200, dict(result, saved=saved))


def server(path):
    template = page()
    with closing(open_store(path)) as db:
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone() and
                not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_page'").fetchone()):
            raise ValueError("拒绝将其他数据库当作本机任务账本。")
        Desk(db).read()
    app = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    app.host = "127.0.0.1:" + str(app.server_port)
    app.origin = "http://" + app.host
    app.prefix = "/" + secrets.token_urlsafe(24) + "/"
    app.path, app.template = path, template
    return app


def run():
    if not executable().is_file():
        raise SystemExit("本机核心尚未构建，请从 RunNorm.cmd 打开。")
    with server(database()) as app:
        url = app.origin + app.prefix
        print("RunNorm · 有序｜本机版（未发布测试版本）\n只在本机保存，不发送通知。退出请点页面右上角「退出」或按 Ctrl+C。")
        print("页面关闭后可重新打开：", url, flush=True)
        webbrowser.open(url)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass
