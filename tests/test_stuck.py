"""A09/A10：所有写入均到进程内假服务，不读取真实凭据。"""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin/ci"))
import stuck

BASE = dict(id=12, status="queued", run_attempt=1, head_sha="a"*40, created_at="1970-01-01T00:00:01Z")
proof = dict(action="confirm_cancel", repo="O/r", run=12, attempt=1, sha="a"*40,
             request_id="fixture", expires=4102444800)


def invalid_record(**changes):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cancel"
        row = dict(repo="r", stage="accepted", attempt=1, sha="a"*40, at=950, request_id="fixture")
        row.update(changes)
        path.write_text(json.dumps({"12": row}), encoding="utf8")
        before = path.read_bytes()
        writes = []

        def api(method, route):
            if method != "GET":
                writes.append(route)
            return dict(BASE, status="completed", conclusion="cancelled")

        receipt = dict(proof, request_id=row["request_id"], attempt=row["attempt"])
        worker = stuck.Stuck(api, "O", lambda _: None, str(path), lambda: 1000, reader=lambda _: receipt)
        try:
            worker.check([], set())
        except ValueError:
            pass
        assert not writes and path.read_bytes() == before, changes


def scenario(case):
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "state.json"
        calls, alerts = [], []
        run = BASE.copy()
        receipt = proof.copy()
        if case == "bad-proof": receipt["request_id"] = "other"
        if case == "expired": receipt["expires"] = 2
        if case == "already-green":
            run.update(status="completed", conclusion="success")

        def api(method, path):
            if method == "GET":
                return run.copy()
            action = path.split("/")[-1]
            assert method == "POST" and action in ("cancel", "rerun")
            calls.append(action)
            # 模拟在网络写入边界进程丢失：磁盘必须已经有对应代次的意图。
            saved = json.loads(file.read_text())["12"]
            assert saved["stage"] == action + "_intent" and saved["attempt"] == 1
            if case == "crash-" + action:
                raise TimeoutError
            return {"accepted": case != "ambiguous", "request_id": " " if case == "blank" else "fixture"}

        reads = 0

        def read(ticket):
            nonlocal reads
            reads += 1
            if reads == 2 and case == "withdrawn":
                receipt.update(revoked=True)
            if reads == 2 and case == "late-green":
                run.update(conclusion="success")
            return receipt if ticket == "cancel-12-1" else {}

        def controller(t=1000):
            return stuck.Stuck(api, "O", alerts.append, str(file), lambda: t,
                               reader=read)

        inputs = [("r", BASE)]
        controller(550).check(inputs, set())
        assert not alerts and not calls
        early = controller(670)
        early.check(inputs, set()); early.check(inputs, set())
        assert len(alerts) == 1 and not calls
        controller().check(inputs, {12})
        assert not calls
        if case == "disk-failure":
            with patch.object(stuck.guardstate, "save", side_effect=OSError):
                try: controller().check(inputs, set())
                except OSError: pass
                else: raise AssertionError
            assert not calls
            return
        try: controller().check(inputs, set())
        except TimeoutError: assert case == "crash-cancel"
        if case == "already-green":
            assert not calls
            return
        assert calls == ["cancel"]
        if case == "blank":
            assert json.loads(file.read_bytes())["12"]["stage"] == "cancel_intent"
        controller().check(inputs, set())
        assert calls == ["cancel"]
        run.update(status="completed", conclusion="cancelled")
        if case in ("success", "failure", "timed_out"): run["conclusion"] = case
        if case == "different-attempt": run["run_attempt"] = 2
        if case == "different-sha": run["head_sha"] = "b"*40
        if case == "different-run": run["id"] = 13
        try: controller().check([], set())
        except TimeoutError: assert case == "crash-rerun"
        controller().check(inputs, set())
        assert calls == (["cancel", "rerun"] if case in ("confirmed", "crash-rerun") else ["cancel"]), case


for value in (True, "", "  ", ["ok"], None, 1):
    invalid_record(request_id=value)
for value in (True, 1.0):
    invalid_record(attempt=value)
for value in (True, None, -1, 1001):
    invalid_record(at=value)

for case in ("blank", "withdrawn", "late-green", "already-green", "success", "failure", "timed_out", "different-attempt",
             "different-run", "different-sha", "ambiguous", "bad-proof", "expired",
             "crash-cancel", "crash-rerun", "disk-failure", "confirmed"):
    scenario(case)
with tempfile.TemporaryDirectory() as tmp:
    ledger = Path(tmp) / "ledger"
    ledger.write_text("{broken")
    try: stuck.Stuck(None, "O", None, str(ledger))
    except ValueError: pass
    else: raise AssertionError("损坏记录不能清空重做")
    assert ledger.read_text() == "{broken"
with tempfile.TemporaryDirectory() as tmp:
    ledger = Path(tmp) / "ledger"
    stored = {"12": {"stage": "cancelled"}, "13": {"stage": "finished"}}
    ledger.write_text(json.dumps(stored))
    worker = stuck.Stuck(None, "O", None, str(ledger))
    del stored["12"]
    ledger.write_text(json.dumps(stored))
    try:
        worker.check([], set())
    except ValueError:
        assert 12 in worker.state
    else:
        raise AssertionError("silently lost cancellation intent")
print("A09/A10 OK: fresh reads, receipt, attempt, durable intent, restart, corrupt ledger")
