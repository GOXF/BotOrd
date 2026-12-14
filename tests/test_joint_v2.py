"""W22: original #199 parser and templates, unmodified user data, isolated locks."""
from contextlib import closing
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline")]
from inventory import snapshot, CONSOLE
from units import audit
from runnorm.console import overlay
from runnorm.demo import DAY, PROJECT, TITLE, replay
from runnorm.http import adapt_refresh
from runnorm.preview import original
from runnorm.reminders import Reminders
from runnorm.store import open_store
from runnorm.tasks import Book
from runnorm.today import draft
from test_tasks_v2 import refused


def offline(tmp):
    page = tmp / "review.html"
    args = [sys.executable, "-B", "-X", "utf8", "-m", "runnorm", "preview", str(page)]
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=80)
    assert proc.returncode == 0, proc.stderr
    html = page.read_text(encoding="utf8")
    assert "RunNorm · 有序" in html and "未发布测试版本" in html
    assert b'<meta charset="utf-8">' in page.read_bytes()[:1024]
    from runnorm.local_view import page as local_page
    local = local_page()
    # The preview must use the same #199 stylesheet, fonts, navigation and timeline as the desk.
    assert re.search(r"<style>.*?</style>", local, re.S).group() in html
    assert re.search(r"<nav>.*?</nav>", local, re.S).group() in html
    assert "font-src data:" in html and html.count("data:font/woff2;base64,") == 2
    assert '@@DOMAIN@@' not in html and 'id="rn-demo"' in html.partition("</header>")[0]
    assert '<div class="ag-p" id="t1"><div class="ag" id="ag">' in html
    assert html.index('id="ag-man"') < html.index('id="rn-today"') < html.index('id="t2"')
    assert html.index('id="ran"') < html.index('id="rn-reflection"') < html.index('id="ag-expiry"')
    assert '<details class="rn-fold"><summary>今日计划</summary>' in html
    for key in ("rn-today", "rn-reflection", "rn-sync", "rn-shadow", "rn-runs", "rn-health", "rn-notices"):
        assert html.count(f'id="{key}"') == 1
    assert "connect-src 'none'" in html and "fetch(" not in html and "localStorage" not in html
    assert not re.search(r'<a\b[^>]*\bhref="(?!#)', html)
    assert "通知订阅" in html and "/__tasks/notifications" not in html and "@@EXAMPLE@@" not in html
    assert "上次送达" in html and "复核改进" in html and "demo-ack" not in html
    assert "已采纳 · 查看待办" in html and "推送状态未知" in html and "后台未接入" in html
    assert "<!--A:" not in html and "合成复核" in html and "推送状态" in html
    assert "读取规则原文失败" not in html and "候选" in html
    assert "复核交付 1/1" in html and "封闭端 · 加载未知" in html and "synthetic-handoff" not in html
    assert "离线恢复" in html and "已送达 · 加载未知" in html and "已登记 · 无回执" in html
    result = json.loads(proc.stdout)
    assert result["mode"] == "synthetic" and result["real_notifications"] == 0
    assert result["preview"] == str(page) and result["unauthorized_writes"] == 0
    for command in (args, args[:-1], args[:-1]+[str(tmp/"wrong.txt")], args[:-1]+[str(ROOT/"unexpected.html")]):
        assert subprocess.run(command, cwd=ROOT, capture_output=True, timeout=80).returncode != 0
    assert page.read_text(encoding="utf8") == html and not (tmp/"wrong.txt").exists()
    assert not (ROOT/"unexpected.html").exists()
    trial = tmp / "blind.html"
    proc = subprocess.run(args[:-2]+["trial", str(trial)], cwd=ROOT, capture_output=True, timeout=80)
    assert proc.returncode == 0, proc.stderr
    from runnorm.store import digest
    result = json.loads(proc.stdout)
    assert result["sha256"] == digest(trial.read_bytes()) and result["questions"] == 10
    handout = trial.read_text(encoding="utf8")
    assert result["page"] in handout and "@@DASHBOARD@@" not in handout
    assert "connect-src 'none'" in handout and "fetch(" not in handout and "localStorage" not in handout
    assert handout.count("data-task=") == 10 and 'id=&quot;tasks-data&quot;' in handout
    assert subprocess.run(args[:-2]+["trial", str(trial)], cwd=ROOT, capture_output=True).returncode != 0
    assert result["sha256"] == digest(trial.read_bytes())


def exercise(tmp):
    with snapshot(CONSOLE) as archive:
        path = archive.extract("console/src/todo_close.py", tmp)
        parser = runpy.run_path(path)["keywords"]
        raw = archive.read("console/src/refresh.py").decode()
        refused(adapt_refresh, adapt_refresh(raw))
        refused(adapt_refresh, raw.replace("--force", "--different"))
    db_path = tmp / "joint.db"
    report = replay(db_path, parser)
    assert report == dict(mode="synthetic", original_tasks=1, manual_preserved=True, old_time_sent=0,
                          delayed_sent=1, receipt_reads=1, no_channel="unarranged", after_done_sent=0,
                          tomorrow=1, authorized_evidence=True, unauthorized_writes=0, real_notifications=0)
    refused(replay, db_path)
    with closing(open_store(db_path)) as db:
        book = Book(db)
        view = draft(book, Reminders(book), {PROJECT}, DAY, 60, {}, 1767403800)
        assert len(view["rows"]) == 2
        html = overlay(original(view), today=view)
        assert all(label in html for label in ("示例资源", "合成日程", "合成复核"))
        data = json.loads(re.search(r'<script id="tasks-data" type="application/json">(.*?)</script>', html, re.S)[1])
        row, = [r for r in data["tasks"] if r["id"] == "old-7"]
        assert (row["text"], row["q"], row["auto"], row["due"], row["fin"]) == (TITLE, 2, "手工", DAY, "已完成")
        assert {r[0] for r in db.execute("SELECT status FROM slots")} == {"cancelled", "delivered"}
        assert db.execute("SELECT count(*) FROM effects WHERE status='confirmed'").fetchone()[0] == 1
    units = audit()
    assert units["restored"] == 15 and all(u["loaded"] is u["active"] is None for u in units["units"])
    if sys.platform == "linux":
        import fcntl
        lock = tmp / "isolated.lock"
        cmd = [sys.executable, "-I", "-c", "import fcntl,sys; f=open(sys.argv[1],'a'); "
               "fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)", str(lock)]
        with lock.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            denied = subprocess.run(cmd, capture_output=True, timeout=30)
            assert denied.returncode != 0 and b"BlockingIOError" in denied.stderr
        subprocess.run(cmd, check=True, timeout=30)
        print("Linux flock: second process blocked; acquired after release")
    print("W22: 1 commitment; 0/1/0 sent; 1 recovery read; 1 adoption; 9 services + 6 timers restored; live unknown")


def timer(tmp):
    """Run the #199 selector against the ID produced by the original generator, without a sender."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from runnorm.legacy import TaskTimer, adapt_task_remind, import_row
    from test_cutover_v2 import Lab
    from test_recovery_v2 import Interrupted, InterruptedBeforeCommit

    with snapshot(CONSOLE) as archive:
        raw = archive.read("console/src/task_remind.py").decode()
        gen = runpy.run_path(archive.extract("console/src/gen.py", tmp))["tasks"].__globals__
    path = tmp / "task_remind.py"
    adapted = adapt_task_remind(raw)
    refused(adapt_task_remind, raw + "\n")
    refused(adapt_task_remind, adapted)
    assert "subprocess" not in adapted and "ssh" not in adapted and "open(" not in adapted
    path.write_text(adapted, encoding="utf-8")
    (tmp / "projects").mkdir()
    (tmp / "ops-tasks.json").write_text("[]", encoding="utf-8")
    gen.update(D=str(tmp), OPS=str(tmp))

    def generate(title):
        (tmp / "projects/p.md").write_text("- [ ] "+title+"\n", encoding="utf-8")
        with patch.dict(sys.modules, ghmark=SimpleNamespace(mark=lambda _: None)), patch.object(sys, "path", sys.path[:]):
            gen["tasks"]([])
        row, = json.loads((tmp / "tasks.json").read_bytes())
        return row

    row = generate("Before")
    tid = row["id"]
    at = "2026-01-03T09:30"
    state = dict(saved="2026-01-03 09:00:00", remind={tid: [at, at]}, done={})
    rows, sent = [row], {}
    lab = Lab(tmp/"timer.db", "notify")
    port = Interrupted()

    def tick(*args, writer=None):
        adapter = TaskTimer(lab.rem, writer or lab.pilot.writer("old", 0), "owner", "p",
                            lambda: (state, rows, sent), port)
        with patch.object(sys, "argv", [str(path), *args]):
            return runpy.run_path(str(path), init_globals={"runnorm_timer": adapter})["results"]

    def approve():
        before = lab.db.total_changes
        proposal, = tick("--dry")
        assert proposal["status"] == "preview" and lab.db.total_changes == before
        lab.tickets[proposal["id"]] = dict(proposal["approval"], expires=4102444800)

    try:
        item = import_row(lab.book, lab.rem, "p", "todo:8", row, state, channel="stub")
        rows[:] = [generate("After")]
        assert rows[0]["id"] != tid
        updated = import_row(lab.book, lab.rem, "p", "todo:8", rows[0], state, channel="stub")
        assert updated["id"] == item["id"]
        lab.pilot.register("owner", lab.plan)
        assert tick() == ["denied"] and not port.calls
        lab.now -= 1
        assert tick("--dry") == []
        lab.now += 48*3600+1
        assert tick("--dry") == []
        lab.now -= 48*3600
        approve()
        # A direct send with the same valid ticket cannot skip the #199 source reread.
        writer = lab.pilot.writer("old", 0)
        adapter = TaskTimer(lab.rem, writer, "owner", "p", lambda: (state, rows, sent), port)
        notice, slot, _ = adapter._match(tid+"|"+at)
        with patch.object(lab.rem, "reserve", return_value=True) as reservation:
            assert writer.send("owner", notice, notice.key, port, lab.rem, slot) == "denied"
            assert not writer.record(notice) and not reservation.called
        assert tick(writer=lab.ops) == ["denied"]
        sent[rows[0]["id"]+"|"+at] = "outbox"
        assert tick() == ["review"]
        sent.clear()
        active = rows.pop()
        assert tick() == ["review"]
        rows.append(dict(active, proj="other"))
        assert tick() == ["review"]
        rows[:] = [active]
        state["done"][tid] = "2026-01-03 09:29"
        assert tick() == ["review"]
        state["done"].clear()
        state["saved"] = "2026-01-03 09:30:00"
        assert tick() == ["review"]
        state["saved"] = "2026-01-03 09:00:00"
        assert not port.calls and not lab.db.execute("SELECT 1 FROM slots").fetchone()
        try:
            tick()
        except InterruptedBeforeCommit:
            assert len(port.calls) == 1
        else:
            raise AssertionError("expected interruption after the receipt")
        lab.db.close()
        lab.connect()
        assert tick() == ["confirmed"] and len(port.calls) == 1
        assert tick() == ["review"] and len(port.calls) == 1
        assert lab.rem.preview("p", item["id"], "manual:0", lab.now)["state"] == "delivered"
        # A new slot becomes ineligible while the last ticket is being read, without another import.
        state.update(saved="2026-01-03 09:31:00", remind={tid: ["2026-01-03T09:35"]})
        lab.now += 300
        import_row(lab.book, lab.rem, "p", "todo:8", active, state, channel="stub")
        approve()
        writer = lab.pilot.writer("old", 0)

        def read(ticket):
            if lab.db.execute("SELECT 1 FROM slots WHERE status='unknown'").fetchone():
                state["done"][tid] = "2026-01-03 09:35"
            return lab.tickets.get(ticket)
        writer.reader = read
        assert tick(writer=writer) == ["blocked"] and len(port.calls) == 1
        assert not lab.db.execute("SELECT 1 FROM slots WHERE status='unknown'").fetchone()
        # Keep the original business key even if the page no longer lists the reminder.
        state.update(saved="2026-01-03 09:36:00", done={}, remind={tid: ["2026-01-03T09:40"]})
        lab.now += 300
        import_row(lab.book, lab.rem, "p", "todo:8", active, state, channel="stub")
        approve()
        try:
            tick()
        except InterruptedBeforeCommit:
            assert len(port.calls) == 2
        else:
            raise AssertionError("expected interruption on the second notification")
        state.update(saved="2026-01-03 09:41:00", remind={}, edits={tid: "Later"}, done={tid: "done"})
        finished = import_row(lab.book, lab.rem, "p", "todo:8", active, state, channel="stub")
        assert finished["state"]["phase"] == "done"
        rows.clear()
        lab.now += 3*86400
        lab.db.close()
        lab.connect()
        lab.grants.remove("notify")
        timer = TaskTimer(lab.rem, lab.ops, "owner", "p", None, port)
        lab.grants.remove("read")
        refused(timer.reconcile)
        lab.grants.add("read")
        assert timer.reconcile() == {port.calls[-1][0]: "confirmed"}
        assert timer.reconcile() == {} and not lab.pilot.pending() and len(port.calls) == 2
        # No corresponding action record: do not invent a delivery or lose the pending item.
        orphan = lab.rem.queue("p", lab.tid, "manual:0", 1767403800)["slot"]
        assert lab.rem.reserve(orphan, 1767403800)
        from runnorm.store import digest
        assert timer.reconcile() == {digest(["p", "notify", lab.tid, digest(orphan)]): "review"}
        assert lab.db.execute("SELECT count(*) FROM slots WHERE status='delivered'").fetchone()[0] == 2
    finally:
        lab.db.close()
    print("W07/W17: pinned #199 timer, rename, final reread, two independent receipts, no replay across restart")
    shifted_timer(tmp, path)


def shifted_timer(tmp, path):
    """The 48 h selection window moves with the trigger, not the old #199 key."""
    from unittest.mock import patch
    from runnorm.legacy import TaskTimer, import_row
    from test_actions_v2 import Stub
    from test_cutover_v2 import Lab

    original = "2026-01-03T09:30"
    state = dict(saved="2026-01-03 09:15:00", remind={"old7": [original, original]})
    row = dict(id="renamed", proj="p", text="Updated", due="2026-01-05")
    sent = {}

    def tick(*args):
        timer = TaskTimer(lab.rem, lab.pilot.writer("old", 0), "owner", "p", lambda: (state, [row], sent), port)
        with patch.object(sys, "argv", [str(path), *args]):
            return runpy.run_path(str(path), init_globals={"runnorm_timer": timer})["results"]

    for mode in ("delay", "resume"):
        lab, port = Lab(tmp/(mode+".db"), "notify"), Stub()
        try:
            import_row(lab.book, lab.rem, "p", "todo:7", row, state, channel="simulation")
            lab.pilot.register("owner", lab.plan)
            key = "p", lab.tid, "manual:0"
            later = lab.now + 72*3600
            if mode == "delay":
                lab.rem.delay(*key, 1, later)
            else:
                rev = lab.rem.pause(*key, 1)
                lab.rem.resume(*key, rev, lab.now, to=later)
            assert tick("--dry") == []
            lab.db.close()
            lab.connect()
            lab.now = later - 1
            assert tick("--dry") == []
            lab.now = later
            proposal, = tick("--dry")
            assert proposal["status"] == "preview" and tick() == ["denied"]
            lab.tickets[proposal["id"]] = dict(proposal["approval"], expires=4102444800)
            sent["old7|"+original] = "outbox"
            assert tick() == [] and not port.calls
            sent.clear()
            lab.now = later + 48*3600 - 1
            assert tick("--dry") == [proposal]
            if mode == "resume":
                lab.now += 1
                assert tick() == [] and not port.calls
            else:
                assert tick() == ["confirmed"] and tick() == []
                assert port.calls == [(proposal["id"], "notify")]
        finally:
            lab.db.close()
    print("W07/W22: delayed and resumed #199 slots use the effective 48h window and original receipt key")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        exercise(Path(folder))
        offline(Path(folder))
        timer(Path(folder))
        print("W22: #199 build() with synthetic ports, six projections, offline CLI denies overwrite")
