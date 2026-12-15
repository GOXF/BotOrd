"""W03：在新目录预览旧路径与差异。从不写项目目录，也不读取运行配置。"""
import difflib
import json
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bin"), str(ROOT / "baseline")]
from inventory import CONSOLE, snapshot
sys.path.insert(0, str(ROOT))
from runnorm.store import digest
from runnorm.demo import sample_rules
from runnorm.actions import guardstate
import rulecatalog as catalog
import rulefp


def inventory():
    """#199 公开文件逐份登记；运行侧只记录约定路径，绝不枚举实际目录。"""
    catalog.validate()
    rows = {}
    def add(key, path, kind, owner, inputs, access="公开"):
        if key in rows:
            raise ValueError("重复来源：" + key)
        rows[key] = dict(old_path=path, kind=kind, owner=owner, inputs=inputs, visibility=access,
                         requirements=[rid for rid, rule, refs in catalog.REQUIREMENTS if key == rule or key in refs])

    with snapshot(CONSOLE) as archive:
        names = sorted(p for p in archive.namelist() if not p.endswith("/"))
    for key, path, kind, owner, _ in catalog.SOURCES:
        add(key, path, kind, owner, [path], "公开目录；本机版正文，分发演练另用合成样例")
    add("history.lessons", "lessons/archive.md", "历史", "复盘", [], "旧仓只读，不随包")
    for p in names:
        if p.startswith(("console/src/", "console/systemd/")):
            key, kind, owner = "template:" + p, "模板", "控制台"
            rel = p.removeprefix("console/src/").removeprefix("console/")
            add("generated:" + rel, "runtime/" + rel, "生成物", owner,
                [p, "console/render.py", "runtime/console.vars.json"], "运行侧")
        elif p == "console/vars.example.json":
            key, kind, owner = "template:" + p, "模板", "接入"
        else:
            key, kind, owner = "code:" + p, "实现或检查", "控制台" if p.startswith("console/") else "工程"
        add(key, p, kind, owner, [p])
    for key, section, inputs in (
        ("page.workflow", "wfrules", ["WORKFLOW.md", "console/src/wfgen.py"]),
        ("page.ci", "wfci", ["CI.md", "console/src/wfgen.py"]),
        ("chart.workflow", "wfflow", ["WORKFLOW.md", "workflow-flow.json", "console/src/flowgen.py"]),
    ):
        add(key, "runtime/out.html#" + section, "生成物", "控制台",
            inputs + ["console/src/gen.py", "console/src/template.html"], "运行侧")
    for name in ("console.vars.json", "auth.json", "groups-state.json", "ops-tasks.json", "life/"):
        add("private:" + name, "runtime/" + name, "人工状态或配置", "运行方", [], "受限，不可生成")
    add("board", "runtime/board.json", "生成物", "控制台", ["console/src/gen.py", "运行侧状态"], "运行侧")
    return rows


def anchors(text):
    # shortcut: 本目录用普通 ATX 标题和显式 id；遇到扩展语法先人工审查。
    ids = set(re.findall(r"""(?:id|name)=["']([^"']+)["']""", text))
    for h in re.findall(r"(?m)^#{1,6}[ \t]+(.+)$", text):
        slug = re.sub(r"[^\w -]", "", h.strip().lower()).replace(" ", "-")
        key, i = slug, 0
        while key in ids:
            i += 1
            key = f"{slug}-{i}"
        ids.add(key)
    return ids


def check_links(tree):
    for path in catalog.BY_PATH:
        source = rulefp.source(tree, path)
        text = source.read_text(encoding="utf-8")
        for ref in re.findall(r"\]\(([^\s)]+)\)", text):
            if ref.startswith(("https://", "http://", "mailto:")):
                continue
            name, _, anchor = ref.partition("#")
            dst = (source.parent / unquote(name)).resolve() if name else source
            try:
                rel = dst.relative_to(tree.resolve()).as_posix()
                body = rulefp.source(tree, rel).read_text(encoding="utf-8")
            except (ValueError, OSError) as e:
                raise ValueError(f"{path} 的旧链接不可用：{ref}") from e
            if anchor and unquote(anchor) not in anchors(body):
                raise ValueError(f"{path} 的锚点不存在：{ref}")


def preview(previous, source, project, output):
    """previous=上次下发，source=新版，project=项目副本。冲突仅出差异，不覆盖。"""
    if output.exists() or output.is_symlink():
        raise ValueError("预览必须使用全新目录")
    for root in (previous, source, project):
        if output.resolve().is_relative_to(root.resolve()):
            raise ValueError("预览不得写入任何输入目录")
    version = rulefp.applicable(source)
    check_links(source)
    output.mkdir()
    plan = []
    for path in catalog.BY_PATH:
        old = rulefp.source(previous, path).read_bytes()
        new = rulefp.source(source, path).read_bytes()
        missing = anchors(old.decode()) - anchors(new.decode())
        if missing:
            raise ValueError(f"{path} 缺旧锚点，需保留兼容入口：{sorted(missing)}")
        local = rulefp.source(project, path).read_bytes()
        dest = output / "legacy" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        conflict = local != old and local != new
        dest.write_bytes(local if conflict else new)
        backup = output / "before" / path
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(local)
        status = "保留定制" if conflict else "不变" if local == new else "可更新"
        record = dict(path=path, source=catalog.BY_PATH[path], status=status, before=digest(local),
                      after=digest(dest.read_bytes()), proposed=digest(new), backup="before/" + path)
        if conflict:
            patch = output / "review" / (path + ".diff")
            patch.parent.mkdir(parents=True, exist_ok=True)
            lines = difflib.unified_diff(local.decode().splitlines(True), new.decode().splitlines(True),
                                         "project/" + path, "proposal/" + path)
            patch.write_bytes("".join(lines).encode())
            record["review"] = patch.relative_to(output).as_posix()
        plan.append(record)
    if rulefp.applicable(source) != version:
        raise ValueError("来源在预览期间已变化")
    check_links(output / "legacy")
    (output / "restore.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return version, plan


def restore(output):
    """仅接受此预览目录；先校验全量，再恢复，拒绝路径注入或覆盖新修改。"""
    if output.is_symlink() or (output / "restore.json").is_symlink():
        raise ValueError("拒绝链接清单")
    rows = json.loads((output / "restore.json").read_bytes(), object_pairs_hook=guardstate.unique)
    if (not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)
            or [r.get("path") for r in rows] != list(catalog.BY_PATH)):
        raise ValueError("还原清单与目录不符")
    pending = []
    for row in rows:
        name = row["path"]
        for base in ("before", "legacy"):
            if (output / base).resolve() != output.resolve() / base:
                raise ValueError("拒绝链接目录")
        dest = rulefp.source(output / "legacy", name)
        data = rulefp.source(output / "before", name).read_bytes()
        if (dest.stat().st_nlink != 1 or digest(data) != row["before"]
                or digest(dest.read_bytes()) != row["after"]):
            raise ValueError("还原前发生变化：" + name)
        if row["before"] != row["after"]:
            pending.append((dest, data))
    for dest, data in pending:
        dest.write_bytes(data)


def console_demo(checkout, scratch):
    """只在临时目录使用 #199 原脚本及公开的 vars.example.json。"""
    console = checkout / "console"
    render = runpy.run_path(str(console / "render.py"))["main"]
    wf = runpy.run_path(str(console / "src/wfgen.py"))
    flow = runpy.run_path(str(console / "src/flowgen.py"))
    runtime = scratch / "runtime"
    runtime.mkdir()
    manual = ("console.vars.json", "auth.json", "groups-state.json", "ops-tasks.json",
              "life/answers.json", "board.json", "out.html")
    for name in manual:
        path = runtime / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"synthetic")
    args = ["--vars", str(console / "vars.example.json"), "--out", str(runtime)]
    if render(args) != 0:
        raise ValueError("模板首轮生成失败")
    before = {p: p.stat().st_mtime_ns for p in runtime.rglob("*") if p.is_file()}
    if render(args) != 0 or any(p.stat().st_mtime_ns != t for p, t in before.items()):
        raise ValueError("重复渲染改写了已有文件")
    if not all((runtime / p).read_bytes() == b"synthetic" for p in manual):
        raise ValueError("运行配置或人工状态被覆盖")
    doc, chart = scratch / "WORKFLOW.md", scratch / "workflow-flow.json"
    doc.write_text("demo\n\n## Review\n1. before\n", encoding="utf-8")
    flow["block"].__globals__.update(WF=doc, F=chart)
    chart.write_text(json.dumps(dict(workflow_sha=flow["wf_sha"](), lanes=[], steps=[])), encoding="utf-8")
    old = wf["workflow"](doc)
    if "可能过时" in flow["block"](push=False):
        raise ValueError("同版被误判过期")
    doc.write_text("demo\n\n## Review\n1. after\n", encoding="utf-8")
    if ("before" not in old or "after" not in wf["workflow"](doc)
            or "可能过时" not in flow["block"](push=False) or "wr-det" not in wf["ci"](doc)):
        raise ValueError("来源变化未传到规则说明或图版本")
    print("#199 原脚本：规则说明跟随、CI 分节、图过期提示、重复生成和人工状态保护通过")


def main():
    if sys.argv[1:] == ["--manifest"]:
        print(json.dumps(dict(sources=inventory(), requirements=catalog.REQUIREMENTS,
                              relations=catalog.RELATIONS), ensure_ascii=False, indent=2))
        return
    if sys.argv[1:]:
        raise SystemExit("仅接受 --manifest 或无参数的临时回放")
    with TemporaryDirectory() as tmp, snapshot(CONSOLE) as archive:
        base = Path(tmp)
        archive.extractall(base / "console-source")
        previous = sample_rules(base / "old", previous=True)
        source = sample_rules(base / "new")
        project = sample_rules(base / "project", previous=True)
        output = base / "review"
        version, plan = preview(previous, source, project, output)
        restore(output)
        if any((output / "legacy" / p).read_bytes() != (project / p).read_bytes() for p in catalog.BY_PATH):
            raise ValueError("未还原旧目录")
        print("合成适用版本", version, "旧入口", len(plan))
        console_demo(base / "console-source", base)


if __name__ == "__main__":
    main()
