"""Read-only local intake. Only the explicit export command creates files."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from .actions import guardstate
from .releases import catalog, rulefp
from .store import digest

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DOCS = ("README.md", "AGENTS.md", "handoff/state.md")


def rules():
    version = rulefp.applicable(ROOT)
    pairs = rulefp.each(ROOT)
    if any(value == "缺失" for _, value in pairs) or version != rulefp.applicable(ROOT):
        raise ValueError("核对时规则变化，请重新运行")
    return pairs


def audit(pairs, details=False):
    values = dict(pairs)
    lines = [f"规则总指纹 {rulefp.total(pairs)}（{len(pairs)} 份本机规则与文档）",
             "指纹 " + " · ".join(key + " " + values[key + ".md"]
                                for key in ("GLOBAL-RULES", "onboarding", "WORKFLOW"))]
    if details:
        lines.extend(f"{name} {fp}" for name, fp in pairs)
    return "\n".join(lines)


def opening():
    version = rulefp.applicable(ROOT)
    body, head, short = (rulefp.source(ROOT, catalog.RULES[key][0]).read_bytes()
                         for key in ("opening", "opening-skill", "opening-short"))
    if (re.findall(r"^([0-5])\.", body.decode(), re.M) != list("012345")
            or not head.decode().startswith("---\nname: aiw-init\n") or not head.rstrip().endswith(b"\n---")
            or "aiw-init" not in short.decode() or version != rulefp.applicable(ROOT)):
        raise ValueError("开场白或技能头不完整，请先核对本机模板")
    return {"OPENING-SHORT.md": short, "init.txt": body,
            "skills/aiw-init/SKILL.md": head.rstrip() + b"\n\n" + body}


def local_path(value):
    path = Path(value)
    if (not path.is_absolute() or path.as_posix().startswith("//") or ".." in path.parts
            or ":" in path.as_posix()[len(path.drive):]):
        raise ValueError("只接受本机绝对路径，不接受共享地址或上级目录")
    return path


def external(value):
    # A sibling export (../RunNorm-start) is valid; registered project roots stay absolute.
    path = local_path(os.path.abspath(value))
    if path.resolve() != path or path.is_relative_to(ROOT):
        raise ValueError("请选择 RunNorm 目录外的本机路径，不要使用链接")
    return path


def export(value):
    directory = external(value)
    files = opening()
    directory.mkdir(exist_ok=False)
    (directory / "skills/aiw-init").mkdir(parents=True)
    for name, data in files.items():
        dest = directory / name
        with dest.open("xb") as handle:
            handle.write(data)
        if dest.read_bytes() != data:
            raise OSError("回读失败")
    return "已导出到新目录，未安装、未上传：\n" + "\n".join(files)


def read_file(path):
    if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_size > 1024 * 1024):
        raise ValueError("文件不可用：只读不超过 1 MiB 的普通文件，不接受链接")
    return path.read_bytes()


def projects(registry):
    items = {"RunNorm": ROOT}
    if registry is not None:
        path = external(registry)
        if path.suffix.lower() != ".json":
            raise ValueError("请指定独立的 JSON 项目清单")
        data = json.loads(read_file(path).decode("utf-8-sig"), object_pairs_hook=guardstate.unique)
        if not isinstance(data, dict):
            raise ValueError("项目清单应为项目名到本机绝对目录的映射")
        names = {"runnorm"}
        for name, value in data.items():
            if (not re.fullmatch(r"[\w][\w .-]{0,79}", name) or name != name.strip()
                    or name.isdecimal() or not isinstance(value, str)):
                raise ValueError("请检查项目名或路径，项目名不能是编号")
            if name.casefold() in names:
                raise ValueError("项目名称重复")
            names.add(name.casefold())
            items[name] = local_path(value)
    return items


def revision(directory):
    # Never run a command inside a registered third-party project or inherit a parent repository.
    if directory == ROOT and (ROOT / ".git").is_dir() and (ROOT / ".git").resolve() == ROOT / ".git":
        try:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            head = subprocess.check_output(["git", "--no-replace-objects", "rev-parse", "--verify", "HEAD"],
                   cwd=ROOT, stderr=subprocess.DEVNULL, timeout=4,
                   env=dict(env, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")).decode().strip()
            if re.fullmatch("[0-9a-f]{40,64}", head):
                return "本地 HEAD " + head
        except (OSError, subprocess.SubprocessError):
            pass
    return "Git 未核"


def report(name=None, registry=None):
    items = projects(registry)
    if not name:
        labels = [f"{i}. {key}" for i, key in enumerate(items, 1)]
        return "\n".join(["已登记的本机项目：", *labels, "请回复项目名或编号。"])
    selected = next((key for i, key in enumerate(items, 1) if name == str(i) or name.casefold() == key.casefold()), None)
    if not selected:
        raise ValueError("没有这个项目，请先不带项目名运行 init 查看编号")
    directory = items[selected]
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("项目目录不可用或含链接，请核对项目清单")
    pairs = rules()
    docs = []
    for rel in PROJECT_DOCS:
        path = directory / rel
        if path.resolve() != path:
            raise ValueError("项目资料含链接：" + rel)
        data = read_file(path) if path.exists() else b""
        docs.append(rel + " " + (digest(data)[:12] if data.decode("utf-8-sig").strip() else "未核"))
    return "\n".join(["0. 自检：本机命令可运行。平台与能力档由接手者确认（甲：命令和 Git，乙：仅仓库，丙：仅对话）。",
                      "1. 来源：RunNorm 本机版，只读核对，不连接旧服务。",
                      f"2. 项目：{selected} · {revision(directory)}",
                      "3. 项目资料（仅核文件指纹，正文由接手者阅读）：", *docs,
                      "4. 核验：", audit(pairs), "未核：远端、现场回执及操作权限。指纹不代表已读或已授权。",
                      "5. 按 templates/reply.md 说明已读、未核和交接待办，汇报后等待需求。"])


def cli(action, argv=None):
    parser = argparse.ArgumentParser(description="RunNorm 本机接入；不连接服务器，不上传")
    if action in ("init", "list"):
        if action == "init":
            parser.prog = "python -m runnorm init"
            parser.add_argument("project", nargs="?", help="项目名或编号；留空列出本机项目")
        parser.add_argument("--projects", metavar="FILE", help="可选：仓库外的本机 JSON 清单")
    elif action == "audit":
        parser.add_argument("--brief", action="store_true", help="简短核对本机规则")
        parser.add_argument("--fp", action="store_true", help="只显示指纹")
        parser.add_argument("--all", action="store_true", help="逐份列出文件指纹")
    elif action == "export":
        parser.add_argument("directory", help="仓库外不存在的新目录")
    args = parser.parse_args(argv)
    try:
        if action == "export":
            print(export(args.directory))
        elif action == "audit":
            print(audit(rules(), args.all))
            if not args.fp:
                print("仅核本机规则目录；远端、机器与回执未核。")
                if not args.brief:
                    print("加 --fp --all 查看每份文件的指纹。")
        else:
            print(report(getattr(args, "project", None), args.projects))
    except FileExistsError:
        parser.error("导出目录已存在，请更换新目录；未覆盖原文件")
    except (OSError, UnicodeError, json.JSONDecodeError, RuntimeError):
        parser.error("请检查本机目录、UTF-8 文件、项目清单格式和访问权限")
    except ValueError as error:
        parser.error(str(error))
