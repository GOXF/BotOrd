"""Render only the pinned console template in memory, using the public example variables."""
import json
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from zipfile import ZipFile

from .store import digest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "baseline"))
from inventory import CONSOLE, snapshot


INPUTS = ("console/src/gen.py", "console/src/template.html", "console/render.py",
          "console/vars.example.json", "console/src/wfgen.py")
PIN = "e85cba78212fe88495c5f88bc2c65a545a6ab0983ba9fdee9aa81fa80743e104"
THEME = {
    "theme.py": "2ab712acc08d69c3a41e6813517f48cb7fcb9e2ee6dc0773df6ad0ba5b370ad4",
    "fonts/inter.woff2": "f052ee44c3728dfd23aba8a4567150bc314d23903026fbb6ad089422c2df56af",
    "fonts/space.woff2": "7d707172ce856c4ce5413ba9adb35483106a2f1ad9b4fdd285f3b1540cb4f7e4",
}


def pulse(html, *, local=False):
    """Apply the pinned #199 theme before adding any RunNorm controls."""
    from .console import insert, opening_panel, reference_panel

    base = ROOT / "compat/pulse"
    for name, expected in THEME.items():
        path = base / name
        if path.resolve() != path or digest(path.read_bytes()) != expected:
            raise ValueError("changed #199 theme input")
    theme = runpy.run_path(str(base / "theme.py"))["theme"]
    theme.__globals__["INLINE"] = True
    html = theme(html)
    title = "<title>GOXF 机器全貌</title>"
    brand = 'class="word">GOXF</span><small>机器全貌 · ops.@@DOMAIN@@'
    if html.count(title) != 1 or html.count(brand) != 1 or html.count("data:font/woff2;base64,") != 2:
        raise ValueError("unexpected #199 theme output")
    edition = "本机版" if local else "离线预览"
    # Keep #199's panes, tabs and generated rule cards; replace its server-specific directions only.
    start = html.index('<section id="workflow">')
    end = html.index("</section>", start)
    pane = html[start:end]
    for first, after, replacement in (
        ("<h2>", '<div class="wtabs">', '<h2>AI 工作流（RunNorm）</h2>'
         '<div class="hero"><b>所有项目共用的一套做事方式</b>'
         '<p>在「做事规则」里复制开场白。先选项目、核对本机规则和交接，再等你说需求。不连接旧服务器。</p></div>'),
        ('<p class="wfc-ft">', '</p>', '<p class="wfc-ft">接手先核对当前文件。交接写明已完成、待办和未核事项；发布、合并和部署另行批准。'),
        ('<div class="wpane" data-p="rules">', '</p>',
         '<div class="wpane" data-p="rules">' + opening_panel() +
         '<p class="meta" style="margin:12px 0">以下内容来自本机 WORKFLOW.md。'),
        ('<li><b>WORKFLOW</b>', '</ul>', '<li><b>WORKFLOW</b>：日常协作与回退</li>'
         '<li><b>STANDARD / CI / skills</b>：项目规范、离线验证和技能导出</li>'
         '<li><b>templates/OPENING.md</b>：完整接入步骤</li>'
         '<li><b>handoff/state.md</b>：项目交接与待核事项</li>'),
        ('直接按 CI.md 原文生成', '</p>', '以下内容来自本机 CI.md。外部队列和机器状态未核。'),
    ):
        i = pane.index(first)
        pane = pane[:i] + replacement + pane[pane.index(after, i):]
    html = html[:start] + pane + html[end:]
    html = insert(html, "<b>网盘：</b>", '<span class="meta">原页示例 · 本机未连接　</span>')
    start = html.index('<section id="materials">')
    html = insert(html, html[start:html.index("</section>", start)], reference_panel())
    return html.replace(title, f"<title>RunNorm · 有序｜{edition}</title>").replace(
        brand, f'class="word">RunNorm</span><small>有序 · {edition}')


def original(today=None, *, local=False):
    if local:
        today = {"rows": []}  # The private ledger is read by the local host, never by the generator.
    packed = ROOT / "baseline" / "preview.zip"
    with TemporaryDirectory() as folder, (ZipFile(packed) if packed.exists() else snapshot(CONSOLE)) as archive:
        if digest({name: digest(archive.read(name)) for name in INPUTS}) != PIN:
            raise ValueError("unrecognized console inputs")
        root = Path(folder)
        for path in INPUTS:
            archive.extract(path, root)
        source = root / "console/src"
        render = runpy.run_path(str(root / "console/render.py"))["render"]
        var = json.loads((root / "console/vars.example.json").read_bytes())
        template = render((source / "template.html").read_bytes().decode(), var)
        wf = runpy.run_path(str(source / "wfgen.py"))
        runtime = root / "demo"
        runtime.mkdir()
        (runtime / "template.html").write_bytes(template.encode())
        upcoming = dict(unit="demo", kind="一次性", name="合成复核", freq="2026-01-04 10:00",
                        cat="推送通道", when="明日", ctl="未启用", script="未启用", what="合成复核")
        if today is None:
            upcoming["host"] = "慈云"
        expiry = dict(name="示例资源", type="域名", price="—", due="2026-03-01T10:00")
        for name, value in {"ops-tasks.json": [], "daily.json": [dict(time="09:00", title="合成日程")],
                            "expiry.json": [expiry], "reminders.json": dict(items=[upcoming], elsewhere=[],
                                chain="仅预览", machine="合成端", stopped="无")}.items():
            if local:
                value = (dict(items=[], elsewhere=[], chain="", machine="本机", stopped="未接入")
                         if name == "reminders.json" else [])
            (runtime / name).write_text(json.dumps(value), encoding="utf-8")
        generator = source / "gen.py"
        if today is not None:
            from .today import adapt_generator
            generator.write_bytes(adapt_generator(generator.read_bytes().decode()).encode())
        ns = runpy.run_path(str(generator))["board"].__globals__
        if today is not None:
            from .today import join_items
            ns["runnorm_items"] = lambda items, stamp: join_items(items, today, stamp, ns["AUTO"])
        stamp = datetime(2026, 1, 3, 9, 30, tzinfo=timezone(timedelta(hours=8)))
        if local:
            stamp = datetime.now(stamp.tzinfo)
            ns["SCHED"] = []

        def observed(args, **kwargs):
            if args[:3] != ["systemctl", "show", "demo"]:
                raise AssertionError("unexpected host command")
            return SimpleNamespace(stdout="ActiveState=unknown")

        ns.update(D=str(runtime), OPS=str(runtime), now=lambda: stamp, rstat=lambda _: {},
                  sites=lambda: "", changelog=lambda: "合成记录", wf_last=lambda: "未发布测试版本",
                  logtime=lambda *_: "未知", subprocess=SimpleNamespace(run=observed))
        def local_card(kind, name):
            from .releases import rulefp
            try:
                return wf[kind](rulefp.source(ROOT, name))
            except (OSError, ValueError, RuntimeError, IndexError):
                return f'<p class="meta">{name} 不可用，请先核对本机规则。</p>'

        modules = dict(ghmark=SimpleNamespace(mark=lambda _: None),
                       flowgen=SimpleNamespace(block=lambda: "离线预览 · 未接入流程图"),
                       wfgen=SimpleNamespace(workflow=lambda: local_card("workflow", "WORKFLOW.md"),
                                             ci=lambda: local_card("ci", "CI.md")))
        if local:
            ns.update(changelog=lambda: "本机未接入运维记录", wf_last=lambda: "本机版 · 未接入远端")
            modules["flowgen"].block = lambda: "未接入在线流程图"
        with (patch.dict(sys.modules, **modules), patch.object(sys, "path", sys.path[:]),
              patch.object(sys, "argv", [str(generator)])):
            page = ns["build"]()
        board = json.loads((runtime / "board.json").read_bytes())
        tasks = json.loads((runtime / "tasks.json").read_bytes())
        if [(t["id"], t["text"]) for t in tasks] != [(t["id"], t["title"]) for t in board["tasks"]]:
            raise ValueError("inconsistent #199 task projections")
        return page


def synthetic():
    """Rebuild the demo from scratch; never accept a production ledger or state directory."""
    from contextlib import closing
    from .demo import replay
    from .store import open_store
    with TemporaryDirectory() as folder:
        path = Path(folder) / "preview.db"
        report = replay(path)
        with closing(open_store(path)) as db:
            return report, _snapshot(db)


def _snapshot(db):
    from .actions import Actions
    from .console import overlay
    from .demo import ACTOR, DAY, OLD, PROJECT, ZONE, review_for
    from .execution import Run, Runs
    from .health import Monitor
    from .notifications import view as subscriptions
    from .reminders import Reminders, occurrence
    from .scheduling import Shadow, collect
    from .tasks import Book
    from .today import draft

    book = Book(db)
    task = book.resolve(PROJECT, OLD)
    review = review_for(book).day(ACTOR, PROJECT, DAY, ZONE)
    now = occurrence(DAY+"T09:30", ZONE, "once")
    row = book.ingest(PROJECT, "queue", "issue:41", "核对构建队列",
                      fields=dict(plan=DAY, confirmed=True, minutes=25, owner="构建组", priority=1, due=DAY,
                                  next="确认可用内存", commitment="需求 41", evidence="合成检查 41"))
    tid = row["id"]
    held = book.apply(PROJECT, tid, "claim", 1, "claim", "构建组", 0, now-60, until=now+600)
    worker = "ci"
    run = Run.from_claim(held, 41, worker)
    link = "https://github.com/example/demo/actions/runs/21/job/41"
    runs = Runs(book, Actions(db, lambda _: None, lambda *_: False, lambda: now), lambda: True)
    runs.register(run, link, now-60, now+300)
    job = dict(repo=PROJECT, created=now-60, status="queued", private=True, url=link,
               labels=["self-hosted", "goxf-any", "linux"])
    ci = dict(at=now, sched=dict(at=now), machines=[dict(name=worker, ok=True)], jobs=[job], repos=[PROJECT])
    probe = dict(name=worker, at=now, source="agent", CORES=8, LOAD=2, MEM=3, DISK=4, TMP=2,
                 ONLINE=1, BUSY=0, ARCH="x86_64")
    machine = dict(name=worker, os="linux", arch="x64", projects=[PROJECT], kind="ci", max_heavy=2)
    policy = dict(memory=3, peak=1, reserve=2, disk=2, tmp=1)
    signals = dict(heartbeat=now, executor=now, progress=now-60, pressure=False, computing=False, dependency="容量")
    health = Monitor(db).check(PROJECT, worker, ci, signals, now)
    shadow = Shadow(db).compare(collect(ci, {worker: probe}), [machine], {PROJECT: policy}, now)
    rem = Reminders(book)
    rem.schedule(PROJECT, tid, "weekday", DAY+"T10:00", ZONE, "daily", "演示通道")
    rem.delay(PROJECT, tid, "weekday", 1, now+3600)
    facts = {(PROJECT, task): dict(at=now, pr="示例 PR 9", progress="已核销", receipt="已回读"),
             (PROJECT, tid): dict(at=now, link=link, check="等待", resource=worker, progress="排队中",
                                  waiting=shadow["choices"][0]["reasons"][worker], needs_me=True)}
    view = draft(book, rem, {PROJECT}, DAY, 60, facts, now)
    reader = Actions(db, lambda _: None, lambda a, p, k: (a, p) == (ACTOR, PROJECT)
                     and k in ("read", "manage_notifications"), lambda: now)
    html = overlay(pulse(original(view)), today=view, reflection=review, runs=runs.view(PROJECT), shadow=shadow,
                   health=[health], sync=_receipts(db, PROJECT, tid, now), notices=subscriptions(reader, PROJECT, ACTOR))
    return _offline(html, now)


def _receipts(db, project, task, now):
    from .console import receipts
    from .handoff import Intake
    from .releases import Releases, load_and_verify
    from .tasks import Book
    from .work import Work
    if (ROOT / "baseline/preview.zip").is_file():
        return []  # Recovery bundles have local instructions, not the managed rule ledger.
    from .demo import sample_rules

    rules = Releases(db)
    with TemporaryDirectory() as tmp:
        rules.publish(sample_rules(Path(tmp) / "rules"), 1)
    for name, mode in (("在线演示", "managed"), ("等待联网", "offline"), ("离线恢复", "offline"),
                       ("待加载", "managed"), ("纯聊天", "chat")):
        rules.register(name, project, mode)
        rules.assign(name, task, ["workflow"], "queued")

    def loader(files):
        return {k: digest(v.encode()) for k, v in files.items()}

    rules.sweep(now-3, "push", loaders={"在线演示": loader})
    rules.sync("离线恢复", now-2, "resume")
    load_and_verify(rules, "离线恢复", now-1, loader)
    work = Work(rules)
    book = Book(db)
    identity = project, book.get(project, task)["state"]["holder"]
    work.start(project, task, "纯聊天", identity[1], now-2)
    intake = Intake(book, work.handoff)
    intake.grant(*identity, submit=True)
    packet = intake.issue(identity, task, "chat", now-1)
    intake.submit(identity, packet, "synthetic-handoff", now-1)
    intake.review(identity, packet, "演示复核人", now, lambda t, proof, version:
                  (t, proof, version) == (task, "synthetic-handoff", work.current(project, task)))
    return receipts(rules, project, ["未登记样例"])


def _offline(html, now):
    from .console import PULSE_META

    # Only the disposable export gets synthetic browser ports. The host keeps #199 login and routes.
    if html.count("fetch(") != 8 or html.count('<meta charset="utf-8">') != 1:
        raise ValueError("unrecognized #199 browser ports")
    html = html.replace("fetch(", "rnLocal(").replace("localStorage", "rnMemory").replace("sessionStorage", "rnMemory")
    html = html.replace("new Date()", f"new Date({now*1000})").replace("Date.now()", f"({now*1000})")
    html = re.sub(r'(<a\b[^>]*?) href="(?!#)[^"]*"', r'\1 aria-disabled="true"', html)
    html = html.replace("GOXF 机器全貌", "RunNorm · 有序")
    head = """<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'none'; base-uri 'none';
  form-action 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<style>header #rf,header .lo{display:none}a[aria-disabled]{opacity:.68;cursor:default}
#rn-demo{padding:8px 16px;text-align:center;background:#fff5dc;color:#754910;font-size:14px}</style>
<script>const rnMemory={getItem:()=>null,setItem:()=>{},removeItem:()=>{}};
function rnLocal(url,options){
 const data=options?.method==='POST'?{ok:false,msg:'离线预览不会保存'}:
   url==='/__tasks/state'?{assign:{},showdone:true}:url==='/__ci/state'?{err:'offline'}:{};
 return Promise.resolve({ok:true,json:()=>Promise.resolve(data),headers:{get:()=>null}})}
document.addEventListener('click',function(e){
 const a=e.target.closest('a[href]');if(a&&!a.getAttribute('href').startsWith('#'))e.preventDefault()},true);
</script>"""
    if PULSE_META in html:
        head = head.replace("img-src data:", "img-src data:; font-src data:")
        note = '<span id="rn-demo" title="本地候选 · 未发布测试版本 · 合成快照，不派工、不发送">预览 · 不保存</span>'
        return html.replace('<meta charset="utf-8">', head, 1).replace("</header>", note+"</header>", 1)
    # The separately versioned W09 exercise must remain byte-for-byte reproducible.
    note = '<div id="rn-demo">本地候选 · 未发布测试版本 · 合成快照 2026-01-03 09:30 北京 · 离线预览，不保存、不派工、不发送</div>'
    return html.replace('<meta charset="utf-8">', head, 1).replace("</header>", "</header>"+note, 1)
