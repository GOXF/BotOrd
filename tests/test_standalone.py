"""The standalone checkout must not fall back to the old repository or its built core."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline")]
import inventory
from runnorm.engine import executable
from runnorm.acceptance import CHECKS, TEMPLATES, W09_PAGE, report_gaps
from runnorm.retirement import DAEMON_KEYS, entry_report
from runnorm.store import digest
from runnorm.preview import original
from test_tasks_v2 import refused


def blank_forms(tmp):
    from compat import inventory, pending

    rev = "a"*40
    directory = tmp / "handoff"
    refused(pending, "a"*7, directory)
    refused(pending, rev, ROOT / "unsafe-output")
    assert not directory.exists()
    result = pending(rev, directory)
    assert result["revision"] == rev and len(result["sha256"]) == 2
    forms = {}
    for name, expected in result["sha256"].items():
        raw = (directory / name).read_bytes()
        assert digest(raw) == expected
        forms[name] = json.loads(raw)
    report = forms["RunNorm-W22-pending.json"]
    assert report["revision"] == rev and report["mode"] == "pending" and report["complete"] is False
    assert report["reviewer"] is report["scope"] is report["at"] is None
    assert report["trial"] == dict(page=W09_PAGE, independent=None, result=None)
    assert report["checks"] == {key: dict(passed=None, proof=None) for key in CHECKS}
    assert report["inventory"] == report["results"] == dict(extensions=None, downstream=None, backups=None)
    assert digest({k: v["source"] for k, v in report["units"].items()}) == TEMPLATES
    assert all(value is None for row in report["units"].values() for k, value in row.items() if k != "source")
    assert set(report_gaps(report, rev, 1)) == {"observation", "checks", "units", "trial", "private"}
    old = forms["RunNorm-W24-pending.json"]
    assert old["at"] is None and old["entries"] == inventory() and old["clients"] == dict(downstream={}, dormant={})
    assert set(old["history"]) == {k for k, row in old["entries"].items() if not row["unregistered"]}
    for name, row in old["history"].items():
        assert row["intervals"] == [] and all(v is None for k, v in row.items() if k != "intervals")
        assert ("active" in row) == (name in DAEMON_KEYS or name.startswith("timer:"))
    facts = entry_report(old["entries"], None, old["history"])
    assert facts["used"] is facts["seconds"] is None and facts["gaps"]["G3"] == 64 and facts["gaps"]["G6"] == 2
    try:
        pending(rev, directory)
    except FileExistsError:
        assert all(digest((directory/k).read_bytes()) == v for k, v in result["sha256"].items())
    else:
        raise AssertionError("existing handoff was overwritten")


def exercise(tmp):
    with patch.dict(os.environ, CARGO_TARGET_DIR=str(tmp)):
        assert executable().parent == ROOT / "target" / "release"
        assert executable().is_file()
    with patch("subprocess.Popen", side_effect=AssertionError("no external checkout")), \
            patch("socket.socket.connect", side_effect=AssertionError("offline only")):
        blank_forms(tmp)
        assert 'id="workflow"' in original()
        refused(inventory.snapshot, "0" * 40)
        local = tmp / "fixtures"
        shutil.copytree(inventory.FIXTURES, local)
        with patch.object(inventory, "FIXTURES", local):
            path = local / "console/src/template.html.in"
            data = path.read_bytes()
            with inventory.snapshot(inventory.CONSOLE) as archive:
                assert archive.read("console/src/template.html") == data
            path.write_bytes(data + b"changed")
            refused(inventory.snapshot, inventory.CONSOLE)
            path.unlink()
            refused(inventory.snapshot, inventory.CONSOLE)
            path.write_bytes(data)
            (local / "unexpected.in").write_bytes(b"not approved")
            refused(inventory.snapshot, inventory.CONSOLE)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        exercise(Path(folder))
    print("Local Rust core, pinned #199 render, wrong version / changed / missing / extra input rejected")
