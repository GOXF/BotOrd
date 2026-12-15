"""Real public rules and disposable project entries; never open the user's task book."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline")]
from rules_preview import catalog, check_links, rulefp
from runnorm.local_view import page

INIT = ("-m", "runnorm", "init")
LIST = "bin/list-projects.py"
PUBLISH = "bin/init-publish.py"


def cli(*args, code=0, cwd=ROOT):
    env = dict(os.environ, AIW_RULE_ENDPOINT="unavailable", AIW_ROOT="not-the-source", OPS="unused")
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", *args], capture_output=True, cwd=cwd,
                            env=env, input=b"", timeout=20)
    assert result.returncode == code, (args, result.stdout, result.stderr)
    assert b"Traceback" not in result.stderr and b"PRIVATE" not in result.stdout + result.stderr
    if code:
        assert not result.stdout and result.stderr
    return result.stdout.decode()


def exercise(tmp):
    listing = cli(*INIT)
    assert "1. RunNorm" in listing and "项目名或编号" in listing and "等待需求" not in listing
    assert cli(LIST) == listing
    result = cli(*INIT, "RunNorm")
    assert result == cli(*INIT, "1") == cli(*INIT, "runnorm")
    assert "handoff/state.md" in result and "等待需求" in result and "未核" in result
    assert all(f"{n}." in result for n in range(6))
    for name in ("0", "99", "../RunNorm", "unknown"):
        cli(*INIT, name, code=2)

    check_links(ROOT)
    assert not catalog.review(catalog.BY_PATH, (ROOT / "docs/rule-walkthrough.md").read_text(encoding="utf8"))
    total = rulefp.total(rulefp.each(ROOT))
    fp = cli("bin/audit.py", "--fp")
    assert f"规则总指纹 {total}" in fp and fp in result and "指纹 GLOBAL-RULES " in fp
    assert fp in cli("bin/audit.py", "--brief")
    details = cli("bin/audit.py", "--fp", "--all").replace("\\", "/")
    spec = importlib.util.spec_from_file_location("reader", ROOT / "bin/mcp-rules.py")
    reader = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, AIW_RULE_ENDPOINT="", AIW_ROOT=""):
        spec.loader.exec_module(reader)
        assert len(reader.available()) == len(catalog.RULES) == 27
        for name, (path, _) in catalog.RULES.items():
            assert path in details and reader.read_rule(name) == reader.read_rule(path)
            assert reader.read_rule(name)["text"].strip()
        assert set(reader.skill_names(None)) == {*catalog.LEGACY, "aiw-init"}
        assert "aiw-init" not in reader.skill_names({"entries": {"opening": {}}})
        try:
            reader.skill_files("aiw-init", {"entries": {"opening": {}}})
        except ValueError:
            pass
        else:
            raise AssertionError("mixed a restricted snapshot and local skill")

    directory = tmp / "导出"
    cli(PUBLISH, str(directory))
    body = (ROOT / "templates/OPENING.md").read_bytes()
    short = (ROOT / "templates/OPENING-SHORT.md").read_bytes()
    assert re.findall(r"^([0-5])\.", body.decode(), re.M) == list("012345")
    skill = (directory / "skills/aiw-init/SKILL.md").read_bytes()
    assert skill.startswith(b"---\nname: aiw-init\n") and skill.split(b"\n---\n\n", 1)[1] == body
    assert skill == reader.skill_files("aiw-init")["SKILL.md"]
    assert {p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()} == {
        "init.txt", "OPENING-SHORT.md", "skills/aiw-init/SKILL.md"}
    assert (directory / "init.txt").read_bytes() == body
    assert (directory / "OPENING-SHORT.md").read_bytes() == short and "「」" in short.decode()
    cli(PUBLISH, code=2)
    cli(PUBLISH, str(directory), code=2)
    cli(PUBLISH, str(ROOT / "not-an-export"), code=2)
    assert not (ROOT / "not-an-export").exists() and (directory / "init.txt").read_bytes() == body
    workflow = page().split('<section id="workflow">')[1].split("</section>")[0]
    assert short.decode().strip() in workflow and 'id="rn-opening"' in workflow and "登服务器" not in workflow
    assert "/root/ops" not in workflow and "换钥匙" not in workflow
    source = rulefp.source
    def without_workflow(root, name):
        if name == "WORKFLOW.md":
            raise ValueError("missing workflow")
        return source(root, name)
    with patch.object(rulefp, "source", without_workflow):
        damaged = page()
        assert "开场白暂不可用" in damaged and "WORKFLOW.md 不可用" in damaged
        assert 'id="rn-opening"' not in damaged and '<section id="tasks">' in damaged

    project, registry = tmp / "PRIVATE", tmp / "projects.json"
    project.mkdir()
    (project / "README.md").write_text("PRIVATE", encoding="utf8")
    (project / "local.md").write_bytes(b"PRIVATE")
    args = ("--projects", str(registry))
    registry.write_text(json.dumps({"测试项目": str(project), "未挂载": str(tmp / "missing")}), encoding="utf8")
    assert "2. 测试项目" in cli(LIST, *args) == cli(*INIT, *args)
    assert "3. 未挂载" in cli(LIST, *args)
    selected = cli(*INIT, "2", *args)
    assert selected == cli(*INIT, "测试项目", *args) and "handoff/state.md 未核" in selected
    assert rulefp.fp_file(project / "README.md") in selected and "AGENTS.md 未核" in selected
    (project / "handoff").mkdir()
    state = project / "handoff/state.md"
    state.write_bytes(b"  \n")
    assert "handoff/state.md 未核" in cli(*INIT, "2", *args)
    state.write_bytes(b"PRIVATE status")
    assert rulefp.fp_file(state) in cli(*INIT, "2", *args)
    os.link(state, project / "alias")
    cli(*INIT, "2", *args, code=2)
    cli(*INIT, "3", *args, code=2)
    for invalid in ('{"a":"x","a":"y"}', '[]', '{"p":"relative"}', '{"p":"//host/share"}', '{"p":null}',
                    '{"2":"/tmp"}', '{"RunNorm":"/test"}', '{"A":"/a","a":"/b"}', '{"a\\nb":"/b"}'):
        registry.write_text(invalid, encoding="utf8")
        cli(LIST, *args, code=2)

    # A source export has no Git metadata. Incomplete rules cannot become a ready-to-use skill.
    copy = tmp / "复核 [source 1]"
    for folder in ("runnorm", "bin", "docs", "templates", "lessons"):
        shutil.copytree(ROOT / folder, copy / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for name in catalog.BY_PATH:
        if "/" not in name:
            shutil.copyfile(ROOT / name, copy / name)
    assert "Git 未核" in cli(*INIT, "RunNorm", cwd=copy)
    cli(PUBLISH, "../new-start", cwd=copy)
    assert (tmp / "new-start/init.txt").read_bytes() == body
    registry.write_text(json.dumps({"演练": str(copy)}), encoding="utf8")
    assert "2. 演练" in cli(LIST, "--projects", "../projects.json", cwd=copy)
    (copy / "WORKFLOW.md").write_bytes(b"updated\n")
    assert total not in cli("bin/audit.py", "--fp", cwd=copy)
    for invalid in (b"\n ", b"\xff"):
        (copy / "WORKFLOW.md").write_bytes(invalid)
        cli(*INIT, "1", cwd=copy, code=2)
        cli(PUBLISH, str(tmp / "bad-rules"), cwd=copy, code=2)
        assert not (tmp / "bad-rules").exists()
    (copy / "WORKFLOW.md").write_bytes(b"updated\n")
    (copy / "templates/OPENING.md").write_bytes(b"0. missing steps\n")
    cli(PUBLISH, str(tmp / "bad-steps"), cwd=copy, code=2)
    assert not (tmp / "bad-steps").exists()
    (copy / "templates/OPENING.md").write_bytes(body)
    (copy / "GLOBAL-RULES.md").unlink()
    cli(*INIT, "1", cwd=copy, code=2)
    cli(PUBLISH, str(tmp / "missing-rules"), cwd=copy, code=2)
    assert not (tmp / "missing-rules").exists()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        exercise(Path(folder).resolve())
    print("RunNorm init: 27 local rules, 0-5, project selection, handoff, legacy paths, skill and original page")
