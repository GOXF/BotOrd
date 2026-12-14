"""The standalone checkout must not fall back to the old repository or its built core."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline")]
import inventory
from runnorm.engine import executable
from runnorm.preview import original
from test_tasks_v2 import refused


def exercise(tmp):
    with patch.dict(os.environ, CARGO_TARGET_DIR=str(tmp)):
        assert executable().parent == ROOT / "target" / "release"
        assert executable().is_file()
    with patch("subprocess.Popen", side_effect=AssertionError("no external checkout")), \
            patch("socket.socket.connect", side_effect=AssertionError("offline only")):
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
