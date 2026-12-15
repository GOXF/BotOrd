"""Build W24's public source-only packages. Never copy a working or running directory."""
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile, ZipInfo

from inventory import CONSOLE, snapshot
from restore import sha
from units import TIMES, audit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.acceptance import CHECKS, DAEMONS, PERIODS, W09_PAGE
from runnorm.retirement import DAEMON_KEYS
from runnorm.preview import INPUTS, PIN, THEME
from runnorm.releases import catalog
from runnorm.sources import HISTORY, HISTORY_PIN
from runnorm.store import digest, encode

MODULES = """__init__ __main__ acceptance actions agent console cutover demo desk engine execution handoff health http
             legacy local local_notes local_view notifications onboarding preview pull reflection releases reminders retirement
             scheduling sources store tasks today trial work"""
GUARDS = "bridgerun caps dispatch guardstate overflow owner reap settings stuck"
PUBLIC = ("""README.md handoff/state.md bin/list-projects.py bin/audit.py bin/init-publish.py bin/mcp-rules.py
             Cargo.toml Cargo.lock core/Cargo.toml baseline/main.rs
             baseline/reminders.tsv baseline/inventory.py baseline/restore.py bin/claim.py bin/rulecatalog.py
             bin/rulefp.py bin/reflib.py bin/pick.py runnorm/UPGRADE.md runnorm/trial.html runnorm/notifications.html
             RunNorm.cmd runnorm/local.js runnorm/local_plan.js tests/test_local.py tests/clock-browser.cjs
             tests/test_action_guards.py tests/test_tasks_v2.py tests/test_cutover_v2.py""".split()
          + list(catalog.BY_PATH)
          + ["runnorm/"+k+".py" for k in MODULES.split()] + ["bin/ci/"+k+".py" for k in GUARDS.split()]
          + ["core/src/"+k+".rs" for k in "capacity health main routing task".split()]
          + ["compat/pulse/"+name for name in THEME] + [HISTORY.relative_to(ROOT).as_posix()])
DIFF = dict(page="保留原深链、四象限和历史；推送明细按授权启用订阅，不另起发送服务",
            browser="保留原接口与原认证；手工状态按旧键上限回读，强制刷新共锁",
            callback="保留接收和补扫；触发不是许可，核销须验证唯一关联与回执",
            command="保留原生成命令；示例渲染只在临时目录，发布另批",
            timer="保留原时刻；未决先查回执，已完成的旧提醒不得重发",
            service="保留原服务；模板、渲染、加载与运行分别核对，不自动安装",
            downstream="私下逐仓登记实际使用人、证据和恢复入口；未核不切",
            dormant="私下逐端登记最长休眠、唤醒及回执；未覆盖不退役")


def inventory():
    entries = {}

    def add(channel, name, source, restore, group="all", minimum=None):
        key = channel+":"+name
        if key in entries:
            raise ValueError("duplicate inventory entry")
        entries[key] = dict(channel=channel, source=source, restore=restore, group=group, minimum=minimum,
                            owner=None, observation=None, recommendation="keep", difference=DIFF[channel],
                            unregistered=channel in ("downstream", "dormant"))

    with snapshot(CONSOLE) as z:
        template, handler = "console/src/template.html", "console/src/refresh.py"
        html = z.read(template).decode()
        http = z.read(handler).decode()
        pages = set(re.findall(r'<section id="([\w-]+)"', html)) | set(re.findall(r'href="#([\w-]+)"', html))
        pages.update(("reflect", "expiry", "ag-reflect", "ag-expiry", "direction"))
        for page in sorted(pages):
            group = {"tasks": "tasks", "workflow": "ci", "expiry": "expiry", "ag-expiry": "expiry",
                     "reflect": "life", "ag-reflect": "life", "direction": "life"}.get(page, "all" if page=="home" else page)
            add("page", "#"+page, template, "runnorm.preview.original → #"+page, group)
        for tab in sorted(set(re.findall(r'class="wtab[^"]*"[^>]*data-p="([\w-]+)"', html))):
            add("page", "#workflow ["+tab+"]", template, "#workflow → "+tab, "ci")
        methods = {"GET": http.split("def do_GET(self):")[1].split("def do_POST(self):")[0],
                   "POST": http.split("def do_POST(self):")[1]}
        for verb, body in methods.items():
            for route in sorted(set(re.findall(r"""['"](/__[\w/-]+)['"]""", body)) - {"/__", "/__gh/hook"}):
                group = route.split("/")[1][2:]
                add("browser", verb+" "+route, handler, "原认证处理器 + runnorm.http.mount",
                    group if group in ("tasks", "life", "ci") else "all")
        for name in ("ping", "push", "pull_request", "other"):
            add("callback", "POST /__gh/hook "+name, handler, "原受验回调 → watch / 唯一核销")
        for name in ("render.py", "render.py --dry-run", "gen.py", "gen.py --force", "gen.py --dry"):
            source = "console/" + ("" if name.startswith("render") else "src/") + name.split()[0]
            if source not in z.namelist():
                raise ValueError("missing rendering command")
            add("command", name, source, "冻结写入后比对原模板与已核备份")
        if set(PERIODS) != set(TIMES):
            raise ValueError("timer coverage changed")
        for path in sorted(z.namelist()):
            if path.startswith("console/systemd/") and not path.endswith("/"):
                unit = Path(path)
                group = {"ci": "ci", "expiry": "expiry", "reflect": "life", "task": "tasks"}
                add(unit.suffix[1:], unit.name, path, "原单元及受限备份 → 核对加载版本与状态",
                    group.get(unit.stem.split("-")[0], "all"), PERIODS.get(unit.stem) if unit.suffix == ".timer" else None)
        add("callback", "watch poll", "console/src/watch.py", "原轮询入口 → 核对最近成功回执", minimum=600)
        add("downstream", "registered repositories", "受限仓库清单", "按已签收的原仓库接入记录恢复")
        add("dormant", "offline clients", "受限客户端清单", "恢复旧别名与补扫，撤权不回滚")
    return entries


def packed(files):
    buf = BytesIO()
    with ZipFile(buf, "w") as dest:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            dest.writestr(info, data)
    return buf.getvalue()


def packages(public, revision):
    if set(public) != set(PUBLIC) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("not the approved file set")
    if any(sha(public["compat/pulse/"+name]) != expected for name, expected in THEME.items()):
        raise ValueError("wrong #199 theme revision")
    if sha(public[HISTORY.relative_to(ROOT).as_posix()]) != HISTORY_PIN:
        raise ValueError("wrong #199 reference history")
    with snapshot(CONSOLE) as z:
        inputs = {path: z.read(path) for path in INPUTS}
    if digest({n: digest(b) for n, b in inputs.items()}) != PIN:
        raise ValueError("wrong console revision")
    routes = inventory()
    files = dict(public)
    files["baseline/preview.zip"] = packed(inputs)
    files["ENTRIES.json"] = encode(routes).encode()
    manifest = dict(format="runnorm-compat-v1", revision=revision, console=CONSOLE,
                    files={k: sha(v) for k, v in files.items()})
    files["MANIFEST.json"] = encode(manifest).encode()
    compat = packed(files)
    recovery = packed({"compatibility.zip": compat, "compatibility.sha256": sha(compat).encode(),
                       "UPGRADE.md": public["runnorm/UPGRADE.md"], "restore.py": public["baseline/restore.py"]})
    return {"compatibility.zip": compat, "recovery.zip": recovery, "ENTRIES.json": files["ENTRIES.json"],
            "UPGRADE.md": public["runnorm/UPGRADE.md"], "restore.py": public["baseline/restore.py"]}


def _write_files(directory, output):
    directory.mkdir(exist_ok=False)
    hashes = {}
    for name, data in output.items():
        path = directory / name
        with path.open("xb") as f:
            f.write(data)
        if path.read_bytes() != data:
            raise OSError("readback mismatch")
        hashes[name] = sha(data)
    return hashes


def pending(revision, directory):
    """Generate unobserved forms from the checked-in baseline, also in a Git-free source export."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or directory.resolve().is_relative_to(ROOT):
        raise ValueError("need a full candidate revision and a new directory outside the project")
    units = {}
    for row in audit()["units"]:
        name = row["name"]
        unit = dict(source=row["source"], rendered=None, loaded=None, running=None, proof=None)
        if name.endswith(".timer"):
            unit.update(active=None, last_trigger=None, activation=None)
        elif name.removesuffix(".service") in DAEMONS:
            unit.update(active=None)
        else:
            unit.update(last_success=None, activation=None)
        units[name] = unit
    private = dict(extensions=None, downstream=None, backups=None)
    report = dict(mode="pending", at=None, scope=None, revision=revision, reviewer=None, complete=False,
                  checks={k: dict(passed=None, proof=None) for k in sorted(CHECKS)},
                  trial=dict(independent=None, page=W09_PAGE, result=None), inventory=private, results=private, units=units)
    entries, history = inventory(), {}
    for key, entry in entries.items():
        if entry["unregistered"]:
            continue
        row = dict(owner=None, period=None, restore=None, recovery_proof=None, complete=None, intervals=[])
        if entry["channel"] == "page":
            row.update(section=None, panel=None)
        if entry["channel"] == "timer" or key in DAEMON_KEYS:
            row.update(active=None)
        history[key] = row
    legacy = dict(at=None, entries=entries, clients=dict(downstream={}, dormant={}), history=history)
    output = {f"RunNorm-{name}-pending.json": (json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode()
              for name, data in (("W22", report), ("W24", legacy))}
    return dict(revision=revision, sha256=_write_files(directory, output))


def build(directory):
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT,
                                       env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL=""))
    revision = git("rev-parse", "HEAD").decode().strip()
    if git("status", "--porcelain"):
        raise ValueError("build from a clean, reviewed commit")
    with ZipFile(BytesIO(git("-c", "core.autocrlf=false", "archive", "--format=zip", revision, "--", *PUBLIC))) as z:
        output = packages({name: z.read(name) for name in PUBLIC}, revision)
    hashes = _write_files(directory, output)
    facts = dict(revision=revision, console=CONSOLE, sha256=hashes, channels=Counter(
        x["channel"] for x in json.loads(output["ENTRIES.json"]).values()))
    (directory / "SHA256.json").write_text(encode(facts), encoding="utf-8")
    return facts


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "inventory":
        print(encode(inventory()))
    elif len(sys.argv) == 3 and sys.argv[1] == "build":
        print(encode(build(Path(sys.argv[2]))))
    elif len(sys.argv) == 4 and sys.argv[1] == "pending":
        try:
            print(encode(pending(sys.argv[2], Path(sys.argv[3]))))
        except (ValueError, OSError):
            print("需要完整版本号和项目外不存在的新目录；请检查固定输入与写入权限", file=sys.stderr)
            sys.exit(2)
    else:
        raise SystemExit("compat.py inventory | build NEW_DIRECTORY | pending REVISION NEW_DIRECTORY")
