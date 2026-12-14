"""W14: the inputs are #199-shaped, no API, daemon or runner writes."""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.console import overlay
from runnorm.preview import original
from runnorm.scheduling import Shadow, collect, fair, metrics, panel
from runnorm.store import open_store

NOW = 1767403800
POLICY = dict(memory=3, peak=1, reserve=2, disk=2, tmp=1)
MACHINE = dict(name="ci", os="linux", arch="x64", projects=["a", "b"], kind="ci", max_heavy=2)
PROBE = dict(name="ci", ONLINE=1, CORES=8, LOAD=2, MEM=8, DISK=4, TMP=2,
             BUSY=0, ARCH="x86_64", at=NOW, source="agent")
JOB = dict(repo="a", created=NOW-60, private=True, status="queued",
           labels=["self-hosted", "goxf-any", "linux"], url="https://example.invalid/a/actions/runs/21/job/41")
SNAP = dict(jobs=[JOB], machines=[dict(name="ci", ok=True)], at=NOW, repos=["a"], err="")


def sample(db, now=NOW):
    other = dict(MACHINE, name="second", kind="server")
    snap = collect(dict(SNAP, machines=SNAP["machines"] + [dict(name="second", ok=True)], at=now),
                   {"ci": dict(PROBE, MEM=3, at=now), "second": dict(PROBE, name="second", at=now)})
    return Shadow(db).compare(snap, [MACHINE, other], {"a": POLICY}, now, {("a", 41): "second"})


def scenarios(tmp):
    db = open_store(tmp / "sched.db")
    shadow = Shadow(db)
    view = sample(db)
    item = view["choices"][0]
    assert (item["current"], item["suggested"], item["actual"]) == ("ci", "second", "second")
    assert item["page"] == ["ci", "second"] and "内存" in item["reasons"]["ci"]
    html = overlay(original(), shadow=view)
    assert html.count('id="rn-shadow"') == 1 and 'id="cilive"' in html and "只读模拟" in html
    assert shadow.release("a", 41, 1)
    policies = {"a": POLICY, "b": POLICY}

    def compare(changes=None, machine=None, job=None, raw=None, at=NOW):
        snap = collect(dict(SNAP, jobs=[dict(JOB, **(job or {}))], **(raw or {})),
                       {"ci": dict(PROBE, **(changes or {}))})
        return shadow.compare(snap, [dict(MACHINE, **(machine or {}))], policies, at)

    for changes in [dict(MEM=5), dict(BUSY=1, MEM=5), dict(TMP=0), dict(LOAD=8), dict(ONLINE=0),
                    *[{field: None} for field in ("MEM", "BUSY", "CORES", "LOAD", "TMP", "DISK")]]:
        row = compare(changes)["choices"][0]
        assert row["suggested"] is None, changes
    for machine in [dict(enabled=False), dict(mem_per_heavy=6), dict(projects=["b"]), dict(paid=True)]:
        assert compare(machine=machine)["choices"][0]["suggested"] is None
    for job in [dict(mem=6), dict(tmp=3), dict(disk=5), dict(arch="arm64"), dict(os="windows"),
                dict(labels=["self-hosted", "windows"])]:
        assert compare(job=job)["choices"][0]["suggested"] is None
    for value in ("8", 10**400, float("inf"), True):
        assert not compare({"MEM": value})["choices"][0]["suggested"]
    assert compare(job={"mem": -1})["state"] == "unknown"
    assert compare({"BUSY": 1})["choices"][0]["suggested"] == "ci"
    assert shadow.release("a", 41, 2)
    for raw in [dict(err="limited"), dict(at=NOW-301), dict(at=NOW+1), dict(machines=[]), dict(repos=[])]:
        result = compare(raw=raw)
        assert result["state"] == "unknown" or result["choices"][0]["reason"] == "项目或采集未知"
    assert compare(dict(at=NOW-305))["state"] == "unknown"
    assert compare(job=dict(url="", id=None))["state"] == "unknown"
    # Multiple projects share the same machine, a partial update never supplies cancellation authority.
    assert compare()["choices"][0]["generation"] == 3
    assert compare()["choices"][0]["reason"] == "已有预留"
    assert not compare(job=dict(id=42, url=JOB["url"][:-2]+"42"))["choices"][0]["suggested"]
    assert compare(at=NOW+60)["choices"][0]["generation"] == 4
    assert not shadow.release("a", 41, 3) and shadow.release("a", 41, 4)
    assert [j["id"] for j in fair([dict(JOB, id=1), dict(JOB, id=2), dict(JOB, repo="b", id=3)])] == [1, 3, 2]
    db.close()
    # Two independent connections race for the same job, not two claims per machine.
    def compete(i):
        local = open_store(tmp / "sched.db")
        try:
            return sample(local)["choices"][0]
        finally:
            local.close()
    with ThreadPoolExecutor(2) as workers:
        claims = list(workers.map(compete, range(2)))
    assert sum(bool(c.get("suggested")) for c in claims) == 1


def replay(tmp):
    # Each slot is one minute. Failed assignments cost a minute and retry on the next slot.
    # Oracle is the trace's known 6 GiB total peak, not the simulator's own allow flag.
    side = {"current": [], "suggested": []}
    db = open_store(tmp / "trace.db")
    rows = []
    trace = (3, 4, 8, 7, 8, 5, 6, 9, 8, 7, 6, 8)
    for i, available in enumerate(trace):
        tick = NOW+i*60
        snap = collect(dict(SNAP, at=tick, jobs=[dict(JOB, id=100+i, url=JOB["url"][:-2]+str(100+i))]),
                       {"ci": dict(PROBE, at=tick, MEM=available)})
        rows.append(Shadow(db).compare(snap, [MACHINE], {"a": POLICY}, tick)["choices"][0])
    db.close()
    for name, data in side.items():
        queue = deque(range(8))
        for i, (row, available) in enumerate(zip(rows, trace, strict=True)):
            if not queue or not row[name]:
                continue
            wrong = available < 6
            data.append(dict(done=not wrong, cost=2, wrong=wrong, wait=i*60))
            if not wrong:
                queue.popleft()
        assert not queue
        side[name] = metrics(data, len(rows)*60, len(queue))
    assert side["current"]["wrong"] == 3 and side["suggested"]["wrong"] == 0
    assert side["current"]["cost"] > side["suggested"]["cost"]
    assert side["current"]["p95"] == side["suggested"]["p95"]
    assert metrics([dict(done=True, wait=1, wrong=False)], 1)["cost"] is None
    return side


def late_receipt(tmp):
    from contextlib import closing
    path = tmp / "late.db"
    db = open_store(path)
    choice = sample(db)["choices"][0]
    db.close()
    with closing(open_store(path)) as db:
        shadow = Shadow(db)

        def follow(status, age, actual):
            job = dict(JOB, status=status, runner="page-only")
            snap = collect(dict(SNAP, jobs=[job]), {"ci": PROBE})
            ack = {("a", 41): actual} if actual else None
            return shadow.compare(snap, [MACHINE], {"a": POLICY}, NOW+age, ack)

        for status, age in (("queued", 1), ("in_progress", 90)):
            report = follow(status, age, "accepted")
            row, = report["choices"]
            assert row["reserved"] == choice["suggested"] and row["actual"] == "accepted"
            assert row["generation"] == 1 and not row.get("suggested")
            assert all(row[k] == choice[k] for k in ("current", "page", "reasons"))
            page = overlay(original(), shadow=report)
            assert "<td>ci</td><td>second</td><td>accepted</td>" in page
        assert follow("in_progress", 91, None)["choices"][0]["actual"] is None
        assert not shadow.release("a", 41, True) and shadow.release("a", 41, 1)
        assert follow("in_progress", 92, "accepted")["choices"][0]["generation"] == 1
        assert not follow("in_progress", 301, "accepted")["choices"]
        assert db.execute("SELECT generation,expires FROM shadow_holds").fetchone()[:] == (1, 0)
        # No original candidate is a decision too; a later pickup must not invent one.
        blocked = collect(SNAP, {"ci": dict(PROBE, TMP=0.5)})
        original_choice, = shadow.compare(blocked, [MACHINE], {"a": POLICY}, NOW+93)["choices"]
        assert original_choice["suggested"] is None
        late, = follow("in_progress", 94, "outside")["choices"]
        assert not late.get("reserved") and not late.get("generation") and late["actual"] == "outside"
        assert late["reasons"] == original_choice["reasons"] and "临时空间" in late["reasons"]["ci"]
        assert follow("in_progress", 95, True)["choices"][0]["actual"] is None
    print("W14: late pickup retains original comparison across restart; running never reserves again")


def overlap(tmp):
    from contextlib import closing
    with closing(open_store(tmp / "overlap.db")) as db:
        shadow = Shadow(db)

        def scan(*jobs, receipt=None):
            raw = dict(SNAP, jobs=list(jobs), repos=["a", "b"])
            return shadow.compare(collect(raw, {"ci": PROBE}), [MACHINE], {"a": POLICY, "b": POLICY},
                                  NOW, {("a", 41): receipt})

        def ledger():
            return [db.execute("SELECT * FROM " + t).fetchall() for t in ("shadow_holds", "shadow_choices")]

        running = dict(JOB, status="in_progress")
        other = dict(JOB, repo="b")
        cases = [(JOB, running), (running, JOB), (other, JOB, running), (JOB, dict(JOB, mem=8)),
                 (JOB, dict(JOB, private=1)), (dict(JOB, status="unexpected"),), (dict(JOB, id=42),),
                 (dict(JOB, repo=[]),), (dict(JOB, labels=[None]),), (dict(JOB, url=None),)]
        for partial in (dict(repos=None), dict(repos=[]), dict(machines=[{"name": []}]),
                        dict(machines=SNAP["machines"] * 2)):
            snap = collect(dict(SNAP, **partial), {"ci": PROBE})
            assert shadow.compare(snap, [MACHINE], {"a": POLICY}, NOW)["state"] == "unknown"
        for raw, probes in ((None, {}), ([], {}), (SNAP, None), (SNAP, [])):
            report = shadow.compare(collect(raw, probes), [MACHINE], {"a": POLICY}, NOW)
            assert report["state"] == "unknown" and "暂停建议" in panel(report)
        for stamp in (NOW+1, 10**30, True, None, 0, -1):
            report = shadow.compare(collect(dict(SNAP, at=stamp), {"ci": PROBE}), [MACHINE], {"a": POLICY}, NOW)
            assert report["at"] is None and "无回执" in panel(report)
        for bad in ("false", None, 1):
            raw = dict(SNAP, machines=[dict(name="ci", ok=bad)])
            assert shadow.compare(collect(raw, {"ci": PROBE}), [MACHINE], {"a": POLICY}, NOW)["state"] == "unknown"
        cases += [(JOB, dict(other, created=NOW+1)), (dict(JOB, created=0),),
                  (JOB, dict(other, repo="outside")), (JOB, dict(other, mem=10**400))]
        for jobs in cases:
            view = scan(*jobs)
            assert view["state"] == "unknown" and not view["choices"], jobs
        assert ledger() == [[], []]
        for status, label in (("waiting", "等待"), ("pending", "待就绪")):
            row, = scan(dict(JOB, status=status))["choices"]
            assert label in row["reason"] and not row.get("suggested") and not row.get("generation")
        assert ledger() == [[], []]
        row, = scan(JOB, dict(reversed(list(JOB.items()))), dict(JOB, id=41))["choices"]
        assert row["suggested"] == "ci" and row["generation"] == 1
        saved = ledger()
        for invalid in ((JOB, running), (other, dict(JOB, created=NOW+1)), (dict(other, repo="outside"),)):
            assert scan(*invalid)["state"] == "unknown" and ledger() == saved
        for status in ("waiting", "pending", "in_progress"):
            job = dict(JOB, status=status)
            row, = scan(job, job, receipt="desk")["choices"]
            assert (row["reserved"], row["generation"], row["actual"]) == ("ci", 1, "desk")
            assert not row.get("suggested") and ledger() == saved
        rows = scan(JOB, other)["choices"]
        assert [(r["repo"], r["job"]) for r in rows] == [("a", 41), ("b", 41)]
    print("W14: overlapping #199 scans deduplicated; conflicts pause before writes; waiting and pending only observed")


def health_gate(tmp):
    from runnorm.health import Monitor
    from contextlib import closing
    path = tmp / "health-gate.db"
    with closing(open_store(path)) as db, closing(open_store(path)) as other:
        shadow, monitor = Shadow(db), Monitor(other)

        def choose(t=NOW, **extra):
            raw = collect(dict(SNAP, at=t), {"ci": dict(PROBE, at=t, **extra)})
            row, = shadow.compare(raw, [MACHINE], {"a": POLICY}, t)["choices"]
            assert row["current"] == "ci" and row["page"] == ["ci"]
            return row

        ci = dict(at=NOW, sched=dict(at=NOW))
        signals = dict(heartbeat=NOW, executor=NOW, progress=NOW, pressure=False, computing=True)
        good = monitor.check("a", "ci", ci, signals, NOW, 2)
        assert not choose(BUSY=1)["suggested"]
        for bad in ([], True, dict(good, limit=True), dict(good, worker="other"), dict(good, alert=True),
                    dict(good, checked=NOW+1), dict(good, next="tomorrow"), dict(good, limit=0)):
            assert not choose(health=bad)["suggested"]
        assert not choose(NOW+120)["suggested"]
        assert choose()["suggested"] == "ci" and shadow.release("a", 41, 1)
        monitor.check("a", "ci", ci, dict(signals, pressure=True), NOW+1)
        for data in ({}, {"health": good}):
            row = choose(NOW+1, **data)
            assert not row["suggested"] and "巡检" in row["reasons"]["ci"]
        db.execute("UPDATE checks SET snapshot='not-json'")
        assert not choose(NOW+2)["suggested"]
    print("W14: stored health wins over missing, malformed, stale or conflicting evidence")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        scenarios(Path(folder))
        print("W14: original / shadow, 12 simulated minutes, cost units:", json.dumps(replay(Path(folder))))
        late_receipt(Path(folder))
        overlap(Path(folder))
        health_gate(Path(folder))
