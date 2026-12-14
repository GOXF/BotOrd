"""D01–D06, A11: signals come from distinct sources, including a separate process."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.console import overlay
from runnorm.health import Monitor
from runnorm.preview import original
from runnorm.scheduling import Shadow, collect
from runnorm.store import encode, open_store
from test_scheduling_v2 import SNAP, PROBE, NOW, MACHINE, POLICY
from test_tasks_v2 import refused


def signals(now):
    return dict(heartbeat=now, executor=now, progress=now-901, pressure=False, computing=False, changed=True)


def sample(db):
    monitor = Monitor(db)
    base = dict(at=NOW, sched=dict(at=NOW))
    return [monitor.check("a", "loop", dict(base, sched=dict(at=NOW-181)), signals(NOW), NOW),
            monitor.check("a", "approval", base, dict(signals(NOW), approval="PR 12", remind=NOW+60), NOW),
            monitor.check("a", "old", dict(base, at=NOW-301), signals(NOW), NOW)]


def exercise(tmp):
    db = open_store(tmp / "monitor.db")
    monitor = Monitor(db)
    loop, wait, stale = sample(db)
    assert loop["alert"] and loop["reason"] == "loop" and loop["heartbeat"] == NOW and loop["limit"] == 0
    assert not wait["alert"] and wait["reason"] == "approval" and wait["next"] == NOW+60
    assert stale["reason"] == "stale" and stale["limit"] == 0
    assert sample(db) == [loop, wait, stale]
    page = overlay(original(), health=[loop, wait, stale])
    for label in ("调度主循环停摆", "采集已过期", "等待审批", "PR 12", "下次检查"):
        assert label in page
    assert db.execute("SELECT count(*) FROM alarms").fetchone()[0] == 1

    def observe(name, delta=0, **kw):
        now = NOW + delta
        return monitor.check("a", name, dict(at=now, sched=dict(at=now)), dict(signals(now), **kw), now, 3)

    assert observe("silent", computing=True)["reason"] == "computing"
    assert observe("dependency", dependency="upstream")["reason"] == "dependency"
    assert observe("slow")["reason"] == "stalled"
    assert observe("unknown", progress=None)["reason"] == "unknown"
    assert observe("future", executor=NOW+1)["limit"] == 0
    lost = observe("offline", executor=NOW-181)
    assert lost["reason"] == "lost" and lost["isolated"]
    waiting = observe("offline", 60, fenced=True, computing=True)
    assert waiting["reason"] == "quarantine" and waiting["next"] == NOW+120
    assert observe("offline", 180, fenced=True, reconciled=True, computing=True)["limit"] == 1
    pressure = observe("ci", pressure=True)
    assert pressure["reason"] == "pressure" and pressure["limit"] == 0
    snap = collect(SNAP, {"ci": dict(PROBE, health=pressure)})
    assert not Shadow(db).compare(snap, [MACHINE], {"a": POLICY}, NOW)["choices"][0]["suggested"]
    assert observe("ci", 5, computing=True)["limit"] == 0
    assert observe("ci", 60, computing=True)["limit"] == 1
    assert observe("ci", 180, computing=True)["limit"] == 2
    assert observe("ci", 300, computing=True)["limit"] == 3
    refused(observe, "ci", 10)
    assert db.execute("SELECT count(*) FROM alarms WHERE cleared IS NOT NULL").fetchone()[0] >= 2
    db.close()

    now = int(time.time())
    payload = dict(project="a", worker="local", ci=dict(at=now, sched=dict(at=now-600)), signals=signals(now))
    proc = subprocess.run([sys.executable, "-B", "-m", "runnorm.health", str(tmp / "separate.db")],
                          cwd=ROOT, input=encode(payload).encode(), capture_output=True, timeout=60)
    assert proc.returncode == 1 and json.loads(proc.stdout)["reason"] == "loop", proc.stderr
    status = tmp / "status.json"
    for i, (data, expected) in enumerate(((encode({"at": now}), "stalled"), ("{", "unknown"),
                                          (encode({"at": now-600}), "loop"), ('{"at": true}', "unknown"))):
        status.write_text(data, encoding="utf-8")
        if expected != "stalled":
            payload["ci"]["sched"]["at"] = now
        proc = subprocess.run([sys.executable, "-B", "-m", "runnorm.health", str(tmp / f"direct{i}.db"), str(status)],
                              cwd=ROOT, input=encode(payload).encode(), capture_output=True, timeout=60)
        assert proc.returncode == int(expected in ("loop", "stalled")) and proc.stdout, proc.stderr
        observed = json.loads(proc.stdout)
        assert observed["reason"] == expected and observed["direct_loop"] and not observed["limit"]
        assert status.read_text(encoding="utf-8") == data
    for i, packet in enumerate((dict(project="a", worker="local"), dict(payload, ci=None, signals=None))):
        args = [sys.executable, "-B", "-m", "runnorm.health", str(tmp / f"lost{i}.db")]
        if i:
            args.append(str(status))
        proc = subprocess.run(args, cwd=ROOT, input=encode(packet).encode(), capture_output=True, timeout=60)
        assert proc.returncode == 0 and not proc.stderr
        result = json.loads(proc.stdout)
        assert not result["limit"] and result["reason"] == "stale" and result["direct_loop"] == bool(i)
    bad_db = tmp / "invalid.db"
    for raw in (b"null", b'{"worker":"demo"}', b'{"worker":"demo","project":"p","maximum":true}',
                b'{"worker":"demo","project":"p","ci":{},"ci":{}}'):
        proc = subprocess.run([sys.executable, "-B", "-m", "runnorm.health", str(bad_db)],
                              cwd=ROOT, input=raw, capture_output=True, timeout=60)
        assert proc.returncode == 2 and not proc.stdout and b"Traceback" not in proc.stderr and not bad_db.exists()
    print("W16: separate monitor; D01–D06 + stale + A11; zero termination; pressure recovery 0/1/2/3")


def clocks(db):
    from runnorm.console import time_label
    from runnorm.health import panel
    monitor = Monitor(db)
    frozen = dict(at=NOW, sched=dict(at=NOW))

    def check(name, age=0, ci=frozen, **changes):
        t = NOW + age
        return monitor.check("a", name, ci, dict(signals(t), computing=True, **changes), t, 3)

    for age, expected in ((180, "computing"), (181, "unknown"), (300, "unknown"), (301, "stale")):
        row = check(str(age), age)
        assert row["reason"] == expected and not row["alert"] and row["limit"] == int(age == 180)
    stopped = dict(frozen, sched=dict(at=NOW-181))
    assert check("error", ci=dict(stopped, err="failed"))["reason"] == "stale"
    assert check("fresh", ci=stopped, loop_step=NOW)["reason"] == "computing"
    assert check("unknown", loop_step=None)["reason"] == "unknown"
    assert check("direct", 301, loop_step=NOW)["reason"] == "loop"
    assert check("miss", 301, executor=NOW)["isolated"]
    for i, change in enumerate((dict(heartbeat=True), dict(executor="now"), dict(pressure=0), dict(loop_step=-1))):
        assert check(f"invalid-{i}", **change)["reason"] == "unknown"
    assert check("corrupt-ci", ci=dict(frozen, at=10**30))["reason"] == "stale"
    for i, unavailable in enumerate((None, [], "not a snapshot")):
        row = check(f"missing-ci-{i}", ci=unavailable)
        assert row["reason"] == "stale" and not row["limit"] and row["collected"] is None
        assert "采集已过期" in panel([row])
        missing = monitor.check("a", f"missing-signals-{i}", frozen, unavailable, NOW)
        assert missing["reason"] == "unknown" and not missing["limit"]
    assert check("failed-ci", ci=dict(frozen, error="unavailable"))["reason"] == "stale"
    assert check("ramp", pressure=True)["limit"] == 0
    assert check("ramp", 1, ci=dict(at=NOW+1, sched=dict(at=NOW+1)), approval="PR", remind=NOW+2)["limit"] == 0
    assert check("ramp", 2, ci=dict(at=NOW+2, sched=dict(at=NOW+2)))["limit"] == 0
    assert check("ramp", 60, ci=dict(at=NOW+60, sched=dict(at=NOW+60)))["limit"] == 1
    wait = check("tomorrow", approval="PR <12>", remind=NOW+86400)
    assert wait["next"] == NOW+120 and wait["remind"] == NOW+86400
    html = panel([wait])
    assert "PR &lt;12&gt;" in html and "下次提醒" in html and time_label(NOW+86400) in html
    due = check("due", approval="PR", remind=NOW)
    assert due["next"] == NOW+120 and "提醒已到期" in panel([due])
    from runnorm.store import digest
    alarms = lambda: [tuple(r) for r in db.execute("SELECT opened,cleared FROM alarms WHERE subject=?",
                                                  (digest(["a", "gap"]),))]
    assert check("gap", ci=stopped)["alert"]
    assert check("gap", 1, loop_step=None)["reason"] == "unknown" and alarms() == [(NOW, None)]
    assert check("gap", 2, ci=stopped)["alert"] and alarms() == [(NOW, None)]
    assert check("gap", 62, loop_step=NOW+62)["limit"] == 1 and alarms() == [(NOW, NOW+62)]
    for i, (name, at) in enumerate(((" ", NOW), (12, NOW), ("PR", -1), ("PR", True), ("PR", 10**20))):
        assert check("bad-"+str(i), approval=name, remind=at)["reason"] != "approval"
    print("W16: frozen collector vs direct loop; separate approval reminder and health expiry")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
        with closing(open_store(Path(td) / "clocks.db")) as db:
            clocks(db)
