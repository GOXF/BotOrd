"""W13: run installed native core per platform; never register with a runner service."""
from pathlib import Path
import os
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.agent import Agent, caps, eligibility, install
from runnorm.engine import executable
from runnorm.store import digest, open_store
from test_tasks_v2 import refused
import bridgerun as bridge


def windows(tmp):
    parent_path = os.environ["PATH"]
    git = Path(os.environ["ProgramFiles"]) / "Git/bin"
    assert (git / "bash.exe").is_file(), "need Git for Windows for G02"
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    for state in (1, 2, 0):
        folder = tmp / str(state)
        folder.mkdir()
        env = dict(os.environ, TEST_PROGRAMFILES=str(git.parent.parent if state else tmp),
                   PATH=str(git) if state == 1 else str(tmp), TEST_FOLDER=str(folder))
        probe = ("$ErrorActionPreference='Stop';$env:ProgramFiles=$env:TEST_PROGRAMFILES;"
                 "$j=$env:TEST_FOLDER;" + bridge.BASH_PROBE
                 + "'BASH='+$b;if($b -eq 0){exit 2};" + bridge.BASH_ENV)
        p = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", probe],
                           env=env, capture_output=True, timeout=30)
        assert p.returncode == (0 if state else 2), (state, p.stderr)
        assert f"BASH={state}".encode() in p.stdout
        dot = folder / ".env"
        assert dot.exists() == (state == 2) and not (folder / ".path").exists()
        if state == 2:
            prefix, path = dot.read_text(encoding="utf-8-sig").strip().split("=", 1)
            assert prefix == "PATH" and path == str(git) + ";" + str(tmp)
            env["PATH"] = path
        if state:
            check = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                                    bridge.BASH_PROBE + "if($b -ne 1){exit 1}"], env=env, timeout=30)
            assert check.returncode == 0
        assert os.environ["PATH"] == parent_path
    print("G02: Git Bash ready, runner .env only, absent -> reject; parent PATH unchanged")


def connection(tmp):
    os_arch = caps.local_os(), caps.norm(platform.machine())
    row = dict(name="test", os=os_arch[0], arch=os_arch[1], kind="ci", tools=["synthetic"])
    labels = ["self-hosted", *os_arch, "synthetic"]
    inventory = [row]
    expected = digest(executable().read_bytes())
    folder = tmp / "install"
    refused(install, folder, "unknown")
    assert not folder.exists()
    target = install(folder, expected)
    status = dict(READY=1, BASH=1, tmp_mb=128)
    db = open_store(tmp / "local.db")

    def boot():
        return Agent(db, "test", target, expected, lambda: inventory, lambda: status)

    agent = boot()
    assert agent.platform == os_arch
    facts = dict(authorized=True, active=True, owner=True, verified=True, required="v2",
                 supplied="v2", closed=False, write=False)
    refused(agent.step, 1, labels, facts)
    assert agent.resume(labels) == ("eligible", 0)
    assert agent.step(1, labels, facts) == "ack"
    agent.disconnect()
    refused(agent.step, 2, labels, facts)
    db.close()
    db = open_store(tmp / "local.db")
    agent = boot()
    assert agent.resume(labels) == ("eligible", 1)
    assert agent.step(1, labels, facts) == "duplicate"
    refused(agent.step, 1, labels, dict(facts, required="x"))
    refused(agent.step, 3, labels, facts)
    row["can_run"] = False
    refused(agent.step, 2, labels, facts)
    assert agent.check(labels) == "disabled-or-unknown"
    row["can_run"] = True
    status.update(READY=0, display_online=True)
    assert agent.check(labels) == "probe-failed"
    refused(agent.step, 2, labels, facts)
    status.update(READY=1, tmp_mb=None)
    assert agent.check(labels) == "temporary-space-unknown"
    refused(agent.step, 2, labels, facts)
    status["tmp_mb"] = 128
    assert agent.check(labels + ["unavailable"]) == "missing-capability"
    inventory.append(dict(row))
    assert agent.check(labels) == "disabled-or-unknown"
    inventory.pop()
    assert agent.step(2, labels, facts) == "ack"
    refused(agent.uninstall)
    agent.drain()
    assert agent.resume(labels) == ("drained", 2)
    agent.uninstall()
    assert not folder.exists() and db.execute("SELECT serial FROM agent_offsets").fetchone()[0] == 2
    db.close()
    print("W13:", *os_arch, "installed -> verified -> offline -> resume at 1 -> drain -> uninstalled")


def production():
    machine = dict(name="w", os="windows", arch="x64", kind="prod", peak_cpu_pct=5, peak_mem_pct=10)
    example = dict(READY=1, CPU=74, MEM=69, BASH=1, RUNNERS=0, tmp_mb=1)
    def reason(**patch):
        return eligibility([machine], "w", ("windows", "x64"), ["self-hosted", "goxf-win"], dict(example, **patch))
    assert reason() == reason(BASH=2) == "eligible"
    assert reason(BASH=0) == "bash-unavailable"
    for failure in [dict(MEM=70), dict(CPU=75), dict(CPU=-1), dict(RUNNERS=1)]:
        assert reason(**failure) == "production-budget"
    machine.pop("peak_cpu_pct")
    assert reason() == "production-budget"
    assert "Remove-Item" not in bridge.probe_cmd("D:\\demo")
    assert "Remove-Item" not in bridge.start_cmd("D:\\demo", 5, "example")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        connection(Path(temp))
        production()
        if os.name == "nt":
            windows(Path(temp))
