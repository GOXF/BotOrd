"""在临时目录用固定样例运行 #199 的旧入口；不启动服务器、定时器或真实发送。"""
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import urllib.request

from inventory import CONSOLE, snapshot

NOW = dt.datetime(2026, 1, 3, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def board(src, data):
    g = runpy.run_path(str(src / "gen.py"))["tasks"].__globals__
    g.update(D=str(data), OPS=str(data), now=lambda: NOW)
    save(data / "ops-tasks.json", [dict(q=2, text="demo", you=True)])
    save(data / "daily.json", [dict(time="09:00", title="daily")])
    save(data / "reminders.json", dict(items=[
        dict(unit="once", kind="一次性", name="later", freq="2026-01-04 10:00")], elsewhere=[]))
    save(data / "life/questions.json", [dict(slot="09:00", q="Q"), dict(slot="12:00", q="Q2")])
    save(data / "life/reflect/2026-01-03.json", {"09:00": {"a": "demo"}})
    with patch.dict(sys.modules, ghmark=SimpleNamespace(mark=lambda items: None)), patch.object(sys, "path", sys.path[:]):
        g["tasks"]([])
        tid = read(data / "tasks.json")[0]["id"]
        state = dict(qset={tid: 1}, remind={tid: ["2026-01-03T09:30"]})
        save(data / "groups-state.json", state)
        g["tasks"]([])
        view = g["board"]()
        assert view["tz"] == "Asia/Shanghai" and view["generated"] == "2026-01-03 09:30"
        assert "d:daily" in {x["id"] for x in view["schedule"]} and view["upcoming"][0]["id"] == "once"
        print("日程 OK: 今日手工项、明日一次项分开")
        assert view["reflect"] == dict(today="2026-01-03", answered=1, total=2)
        assert [i["done"] for i in view["schedule"] if i["id"].startswith("reflect:")] == [True, None]
        print("自问 OK: 1/2，已答时段标完成")
        assert [(t["id"], t["q"]) for t in view["tasks"]] == [(tid, 1)]
        state["done"] = {tid: "2026-01-03 09:29"}
        save(data / "groups-state.json", state)
        html = g["tasks"]([])
        assert not g["board"]()["tasks"] and not read(data / "tasks.json") and "页面标完成" in html
        print("任务 OK: 手工象限 2→1，完成后退出日程、明细仍保留")
        return tid


def rules(src, data):
    doc = data / "rules.md"
    doc.write_text("Demo\n\n## Section\n1. <local>\n- check\n", encoding="utf-8")
    wf = runpy.run_path(str(src / "wfgen.py"))
    assert "&lt;local&gt;" in wf["workflow"](doc) and "check" in wf["ci"](doc)
    flow = runpy.run_path(str(src / "flowgen.py"))
    chart = data / "chart.json"
    flow["block"].__globals__.update(F=chart, WF=doc)
    for fingerprint, stale in [("old", True), (flow["wf_sha"](), False)]:
        save(chart, dict(steps=[], lanes=[], workflow_sha=fingerprint))
        assert ("可能过时" in flow["block"](push=False)) == stale
    print("规则页 OK: 原文转义、CI 分节、图与规则版本差异提示")


@contextlib.contextmanager
def services(data):
    # 保留脚本原文；把绝对路径映射到合成目录，令牌只在内存中模拟。
    real_open, exists, move = open, os.path.exists, os.replace

    def local(path):
        if isinstance(path, str) and path.startswith(("/root/infra-page/", "/data/ci/")):
            return data / Path(path).name
        return path

    def opened(path, *args, **kwargs):
        if str(path).startswith("/root/keys/"):
            return io.StringIO("demo")
        return real_open(local(path), *args, **kwargs)

    class Clock(dt.datetime):
        @classmethod
        def utcnow(cls):
            return NOW.astimezone(dt.timezone.utc).replace(tzinfo=None)

    with (patch("builtins.open", opened), patch("os.path.exists", lambda p: exists(local(p))),
          patch("os.replace", lambda a, b: move(local(a), local(b))),
          patch("datetime.datetime", Clock), patch("time.time", return_value=NOW.timestamp()),
          contextlib.redirect_stdout(io.StringIO())):
        yield


def reminders(src, data, tid):
    sent = data / "task-remind-sent.json"
    with services(data), patch("subprocess.run") as send:
        send.return_value = SimpleNamespace(stdout="failed", stderr="")
        runpy.run_path(str(src / "task_remind.py"))
        assert send.call_count == 1 and not sent.exists()
        assert "已从列表消失" in send.call_args.kwargs["input"]
        send.return_value = SimpleNamespace(stdout="outbox", stderr="")
        runpy.run_path(str(src / "task_remind.py"))
        assert list(read(sent)) == [tid + "|2026-01-03T09:30"]
        try:
            runpy.run_path(str(src / "task_remind.py"))
        except SystemExit as e:
            assert e.code == 0
        assert send.call_count == 2
    print("提醒 OK: 失败未记账、成功后去重；旧行为：完成后残留提醒仍入选")


def ci(src, data):
    def api(request, timeout):
        path = request.selector
        if path.startswith("/user/repos?"):
            value = [dict(full_name="GOXF/demo", name="demo", private=False,
                          pushed_at="2026-01-03T01:00:00Z")]
        elif "/jobs?" in path:
            value = dict(jobs=[dict(name="job", status="queued"), dict(name="old", status="completed")])
        else:
            value = dict(workflow_runs=[dict(id=1)] if "status=queued" in path else [])
        reply = io.BytesIO(json.dumps(value).encode())
        reply.headers = {"X-RateLimit-Remaining": "1000"}
        return reply

    save(data / "status.json", {"synthetic": True})
    with (services(data), patch.object(urllib.request, "urlopen", api),
          patch("subprocess.run", return_value=SimpleNamespace(stdout='[{"idle":true}]'))):
        runpy.run_path(str(src / "cistat.py"))
    state = read(data / "ci-state.json")
    assert not state["err"] and state["machines"][0]["idle"] and state["sched"]["synthetic"]
    assert [(j["job"], j["status"]) for j in state["jobs"]] == [("job", "queued")]
    print("CI 实况 OK: 合成队列、机器和调度状态合并，过滤已结束项")


def main():
    if not __debug__ or len(sys.argv) != 1:
        raise SystemExit("运行 python -B -X utf8 baseline/replay.py，不加 -O 或额外参数")
    with TemporaryDirectory() as tmp, snapshot(CONSOLE) as archive:
        root = Path(tmp)
        archive.extractall(root)
        src, data = root / "console/src", root / "fixture"
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "TEMP", "TMP", "TMPDIR") if k in os.environ}
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "tests/test_console.py"],
                       cwd=root, check=True, env=dict(env, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
        blocked = []

        def offline(event, args):
            if (event.startswith("socket.") or event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn")
                    or event == "open" and str(args[0]).startswith(("/root/", "/data/ci/"))):
                blocked.append(event)
                raise PermissionError(event)

        sys.addaudithook(offline)
        tid = board(src, data)
        reminders(src, data, tid)
        rules(src, data)
        ci(src, data)
        assert not blocked, blocked
        print("6/6 合成回放通过，未向真实服务发请求")


if __name__ == "__main__":
    main()
