"""A07/R5/H02：真实候选函数、启动边界和占位 CLI；只传临时清单及模拟动作。"""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin/ci"))

with TemporaryDirectory() as tmp:
    inventory = Path(tmp) / "machines.json"
    os.environ.update(OPS=tmp, GOXF_CI_SETTINGS=tmp + "/settings", GOXF_CI_MACHINES=str(inventory),
                      GOXF_CI_CONFIG=tmp + "/cfg", GOXF_CI_ARCH="x64", GOXF_CI_LABEL="ci-a")
    machine = dict(name="worker", kind="ci", labels=["ci-a"], os="linux", arch="x64")
    win = dict(name="bridge", kind="prod", os="windows")
    disabled = dict(machine, can_run=False)

    def put(*rows):
        inventory.write_text(json.dumps(rows), encoding="utf-8")

    put(machine, win)
    import dispatch as d
    import caps
    import bridgerun

    defaults = d.settings.load(env={})
    assert not any(defaults.get(k) for k in ("config", "machines", "alerts", "token_file"))

    def candidates():
        return [d.classify("demo", dict(id=5, labels=["self-hosted"] + labs,
                                         created_at="2000-01-01T00:00:00Z"), d.watch)
                for labs in (["ci-a"], ["ci-pick"], ["goxf-any", "linux"])]

    assert all(c is not None for c in candidates())
    for rows in ([], [disabled], [dict(machine, disabled=True)], [dict(machine, enabled=False)],
                 [machine, disabled], [machine, dict(machine, name="second")],
                 [machine, dict(machine, labels=["other"], can_run=False)], [dict(machine, name="other")]):
        put(*rows)
        assert candidates() == [None] * 3
        with patch.object(d, "jitconfig") as jit:
            d.run_one("demo", 1, False)
            jit.assert_not_called()
    inventory.write_text("bad")
    assert candidates() == [None] * 3
    assert not caps.pool_caps(d.S, machines=[disabled])
    assert not caps.bridge_caps("bridge", {}, [win, dict(win, can_run=False)])
    assert not caps.bridge_caps("unknown", {}, [win])
    mismatch = bridgerun.BridgeRunners({"bridge_runners": {"bridge": {"bridge_url": "A"}}},
                                        None, None, machines=[dict(win, bridge_url="B")])
    assert not mismatch.wants(["self-hosted", "goxf-win"], 90)

    def revoke(*_):
        put(disabled, dict(win, can_run=False))
        return "synthetic"

    put(machine, win)
    d.JOBS = tmp + "/jobs"
    with (patch.object(d, "jitconfig", side_effect=revoke) as jit,
          patch.object(d.subprocess, "run"), patch.object(d.subprocess, "Popen") as start):
        d.run_one("demo", 5, False)
        jit.assert_called_once()
        start.assert_not_called()

    def bridge(when):
        put(machine, win)
        calls = []
        def run(m, script, timeout):
            calls.append(timeout)
            if when == "probe": revoke()
            return "READY=1\nCPU=1\nMEM=1\nRUNNERS=0\nBASH=1"
        def register(*a):
            calls.append("jit")
            revoke()
            return "synthetic"
        br = bridgerun.BridgeRunners({"bridge_runners": {"bridge": {"gate": 80, "peak_cpu_pct": 8, "peak_mem_pct": 5}}},
                                     register, print, run, [win], lambda: caps.load_machines(inventory))
        if when == "disabled": revoke()
        assert br.step([("2000-01-01T00:00:00Z", "demo", 7, ["self-hosted", "goxf-win"])]) == []
        return calls
    assert bridge("disabled") == []
    assert bridge("probe") == [30]
    assert bridge("jit") == [30, "jit"]
    print("A07/R5 OK: disabled, missing, duplicate, reassigned, revoked before launch (local + bridge)")

    def claim(*args, ok=True):
        c = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "bin/claim.py"), *args],
                           capture_output=True, encoding="utf-8", timeout=10)
        assert c.returncode == (0 if ok else 1), c.stderr
        return c.stdout.split()
    who = ["--who", "agent-a", "--task", "demo-5"]
    def acquire():
        fields = claim("-", "demo-key", *who)
        return fields[2], fields[-1]
    # Local claims do not need the HTTP stack, costly to import on emulated ARM.
    import runpy
    with patch.dict(sys.modules, {"urllib.request": None}):
        runpy.run_path(str(ROOT / "bin/claim.py"))
    claim("example/repo", "offline-only", *who, ok=False)
    assert not (Path(tmp) / "locks").exists()
    name, first = acquire()
    target = Path(tmp) / "locks" / name
    assert first not in " ".join(claim("--list"))
    assert target.exists()
    claim("--release", name, ok=False)
    claim("--renew", name, *who, "--generation", first)
    claim("--release", name, *who, "--generation", first)
    assert not target.exists()
    _, second = acquire()
    assert first != second
    original = target.read_bytes(), target.stat().st_mtime_ns
    for op in ("--release", "--renew"):
        for owner, task, nonce in (("agent-b", "demo-5", second), ("agent-a", "demo-6", second),
                                   ("agent-a", "demo-5", first)):
            claim(op, name, "--who", owner, "--task", task, "--generation", nonce, ok=False)
        claim(op, "../" + name, *who, "--generation", second, ok=False)
        assert (target.read_bytes(), target.stat().st_mtime_ns) == original
    claim("--release", name, *who, "--generation", second)
    print("H02 OK: task, holder and generation required; stale release/renew leave replacement untouched")

    import guardstate
    for entry in ("dispatch", "overflow"):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / f"bin/ci/{entry}.py")],
                                capture_output=True, encoding="utf-8", timeout=10)
        assert result.returncode == 1 and "仅本地" in result.stderr
    for fn, args in ((d.api, ("GET", "/")), (guardstate.github, ("unused", "GET", "/"))):
        with patch("builtins.open", side_effect=AssertionError("credential read")):
            try:
                fn(*args)
            except PermissionError:
                pass
            else:
                raise AssertionError("a live transport is enabled")
    print("Standalone: GitHub transport, remote claims and live CI entry points disabled")

    ledger = Path(tmp) / "ledger.json"
    with guardstate.locked(ledger):
        try:
            with guardstate.locked(ledger):
                raise AssertionError("第二个写者获取了锁")
        except OSError:
            pass
    with guardstate.locked(ledger):
        guardstate.save(ledger, {"fixture": 1})
    assert guardstate.read(ledger) == {"fixture": 1}
    ledger.write_text('{"k":1,"k":2}', encoding="utf-8")
    try:
        guardstate.read(ledger)
        raise AssertionError("重复字段未被拒绝")
    except ValueError:
        pass
    with patch.object(guardstate, "read", side_effect=AssertionError("no implicit host approval")):
        assert not guardstate.permits("fixture", {"action": "merge"})
    assert guardstate.permits("fixture", {"action":"merge"}, lambda _: dict(action="merge", expires=4102444800))
    print("单写者互斥、重复字段拒绝和非受信审批源拒绝通过")
