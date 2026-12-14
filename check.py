"""Build the project-local Rust binary and run offline checks against synthetic inputs."""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("AIW_", "GOXF_", "GH_", "GITHUB_", "ETA_"))
           and k not in {"OPS", "CARGO_TARGET_DIR", "PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE",
                         "GIT_DIR", "GIT_WORK_TREE"}}
    env.update(CARGO_NET_OFFLINE="true", GIT_ALLOW_PROTOCOL="file", GIT_NO_LAZY_FETCH="1",
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    py = [sys.executable, "-B", "-X", "utf8"]
    cargo = ["--offline", "--locked", "--target-dir", "target"]
    tests = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_*.py"))
    if not tests:
        raise SystemExit("Missing offline tests")
    commands = [["cargo", "build", "--release", "-p", "runnorm-core", *cargo],
                ["cargo", "test", *cargo], py + ["-m", "runnorm", "demo"],
                py + ["baseline/replay.py"], py + ["baseline/units.py"]]
    commands.extend(py + [name] for name in tests)
    for i, cmd in enumerate(commands, 1):
        print(f"[{i}/{len(commands)}] {' '.join(cmd)}", flush=True)
        subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    print(f"RunNorm: {len(commands)} offline checks passed; no field sign-off.")


if __name__ == "__main__":
    main()
