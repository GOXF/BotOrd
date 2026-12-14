"""W03: exercise old reads and three-way preview on generated rules, not the original rule tree."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import importlib.util
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline")]
import rules_preview as preview
from rules_preview import catalog, rulefp, sample_rules
from test_tasks_v2 import refused


def exercise(tmp):
    previous = sample_rules(tmp / "old", previous=True)
    source = sample_rules(tmp / "source")
    project = sample_rules(tmp / "downstream", previous=True)
    spec = importlib.util.spec_from_file_location("reader", ROOT / "bin/mcp-rules.py")
    reader = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, AIW_ROOT=str(source), AIW_RULE_ENDPOINT=""):
        spec.loader.exec_module(reader)
        assert len(catalog.RULES) == len(reader.available()) == len(rulefp.each(source)) == 27
        assert set(catalog.LEGACY) <= reader.available().keys()
        for name, (path, _) in catalog.RULES.items():
            record = reader.read_rule(name)
            assert record == reader.read_rule(path) and record["fingerprint"] == rulefp.fp_file(source / path)
            assert record["text"].encode() == (source / path).read_bytes()
        for path in ("../GLOBAL-RULES.md", "local.md", "runtime/auth.json"):
            refused(reader.read_rule, path)
    refused(catalog.validate, catalog.SOURCES + (catalog.SOURCES[0],))
    refused(catalog.validate, catalog.SOURCES, catalog.REQUIREMENTS + (("R.ci", "workflow", ()),))
    refused(catalog.validate, catalog.SOURCES, (("R.ci", "page.ci", ()),))
    refused(catalog.validate, catalog.SOURCES, catalog.REQUIREMENTS,
            catalog.RELATIONS + (("global-rules", "覆盖", "agents"),))
    entries = preview.inventory()
    assert len({row["old_path"] for row in entries.values()}) == len(entries)
    assert entries["workflow"]["old_path"] == "WORKFLOW.md"
    assert "WORKFLOW.md" in entries["chart.workflow"]["inputs"] and not entries["private:auth.json"]["inputs"]
    assert "R.lessons" in entries["history.lessons"]["requirements"]
    assert all(p in {v["old_path"] for v in entries.values()} for p in catalog.BY_PATH)
    with preview.snapshot(preview.CONSOLE) as archive:
        assert set(archive.namelist()) <= {row["old_path"] for row in entries.values()}
        archive.extractall(tmp / "compat")
    with redirect_stdout(StringIO()):
        preview.console_demo(tmp / "compat", tmp)

    version = rulefp.applicable(source)
    total = rulefp.total(rulefp.each(source))
    for name in ("skills.md", "lessons/README.md"):
        f = source / name
        f.write_bytes(f.read_bytes() + b"changed\n")
        assert version != rulefp.applicable(source) and total != rulefp.total(rulefp.each(source))
        version, total = rulefp.applicable(source), rulefp.total(rulefp.each(source))
        assert catalog.impacts(name) == (True, True)
        assert len(catalog.review([name], "不涉及旧端，无需走查")) == 6
        body = "## 走查\n" + "".join(f"- {role}：结果已核\n" for role, _ in catalog.PERSONAS)
        assert catalog.review([name], body) == ["GLOBAL-RULES.md"]
        assert not catalog.review([name, "GLOBAL-RULES.md"], body)
        assert catalog.review([name, "GLOBAL-RULES.md"], "## 走查\nMCP、能 SSH、代理、浏览器、聊天：通")
    assert not catalog.review(["src/view.py"], "")
    extra = source / "docs/unlisted.md"
    extra.write_bytes(b"unregistered")
    refused(rulefp.applicable, source)
    extra.unlink()

    rel = "templates/OPENING.md"
    custom = (project / rel).read_bytes() + b"downstream-only\n"
    (project / rel).write_bytes(custom)
    (source / rel).write_bytes((source / rel).read_bytes() + b"upstream-only\n")
    doc = "docs/diagrams.md"
    (previous / doc).write_bytes(b"## Intro\n")
    (source / doc).write_bytes(b"# Changed\n")
    refused(preview.preview, previous, source, project, tmp / "missing")
    (source / doc).write_bytes(b"## Intro\n[local](#absent)\n")
    refused(preview.check_links, source)
    (source / doc).write_bytes(b'## Intro\n<a id="old"></a>\n[local](#old)\n')
    (project / doc).write_bytes((previous / doc).read_bytes())
    (project / "local.md").write_bytes(b"do not copy")
    out = tmp / "review"
    before = {n: (project / n).read_bytes() for n in catalog.BY_PATH}
    version, plan = preview.preview(previous, source, project, out)
    assert len(plan) == 27 and version == rulefp.applicable(source)
    assert (out / "legacy" / rel).read_bytes() == custom and not (out / "legacy/local.md").exists()
    diff = (out / "review" / (rel+".diff")).read_text(encoding="utf8")
    assert "-downstream-only" in diff and "+upstream-only" in diff
    assert (out / "legacy/skills.md").read_bytes() == (source / "skills.md").read_bytes()
    refused(preview.preview, previous, source, project, out)
    refused(preview.preview, previous, source, project, project / "unsafe")
    manifest = out / "restore.json"
    saved = manifest.read_bytes()
    manifest.write_bytes(saved.replace(b'"path":', b'"path":"unexpected","path":', 1))
    refused(preview.restore, out)
    manifest.write_bytes(saved)
    late = out / "legacy/lessons/README.md"
    content = late.read_bytes()
    late.write_bytes(b"local edit")
    refused(preview.restore, out)
    assert (out / "legacy/skills.md").read_bytes() == (source / "skills.md").read_bytes()
    late.write_bytes(content)
    preview.restore(out)
    assert all((out / "legacy" / n).read_bytes() == (project / n).read_bytes() == b for n, b in before.items())


if __name__ == "__main__":
    with TemporaryDirectory() as d, patch("socket.socket.connect", side_effect=AssertionError("offline only")):
        exercise(Path(d))
    print("W03: 27 legacy reads; five review roles, anchors, #199 page/chart, custom diff and byte restore")
