"""A12/A13：只收回已知记录，隔离测试不使用任何公网 API。"""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin/ci"))
import overflow


def test(mode):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.json"
        entry = {"since": 1, "runs": [10]}
        calls, alerts = [], []
        data = {"state": {"app": entry}, "cool": {}, "version": 1}
        private = mode == "already"
        path.write_text(json.dumps(data))

        def api(method, route, body=None):
            nonlocal private
            assert route == "/repos/O/app"
            calls.append((method, route, body))
            if method == "GET":
                if mode == "read-error": raise TimeoutError
                return dict(full_name="O/other" if mode == "wrong" else "O/app",
                            id=42 if mode != "recreated" or not private else 43, private=private)
            assert method == "PATCH" and body == {"visibility": "private"}
            if mode != "no-change": private = True
            if mode in ("timeout", "no-change"): raise TimeoutError
            return {}

        def load():
            return overflow.Overflow(api, "O", alerts.append, {"overflow": ["other"]}, tmp, "unused",
                                     now=lambda: 8000)
        ov = load()
        ov.consider("other", [dict(age=9999, event="pull_request", run=10, pr=7)])
        assert not calls and ov.public() == {"app"}
        done = overflow.recover(api, alerts.append, tmp, "O")
        assert done == (mode in ("already", "recover", "timeout"))
        assert load().public() == (set() if done else {"app"})
        assert json.loads(path.read_text())["version"] == 1
        if not done:
            if mode in ("no-change", "recreated"):
                entry["repo_id"] = 42
                entry["restore_attempts"] = 1
                entry["restore_at"] = json.loads(path.read_text())["state"]["app"]["restore_at"]
                assert entry["restore_at"] > 0
            assert json.loads(path.read_text()) == data
            if mode == "recreated": assert not load().tick()
        else:
            load().tick()
        assert sum(c[0] == "PATCH" for c in calls) == int(mode not in ("already", "wrong", "read-error"))
        assert alerts


def incomplete_record(**patch):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.json"
        entry = dict(since=20, runs=[7], repo_id=42)
        entry.update(patch)
        path.write_text(json.dumps(dict(state={"app": entry})), encoding="utf8")
        original = path.read_bytes()
        calls = []

        def api(method, route, body=None):
            calls.append(method)
            return dict(full_name="O/app", id=42, private=False)

        ov = overflow.Overflow(api, "O", lambda _: None, {}, tmp, None, now=lambda: 300)
        assert not ov.tick() and "PATCH" not in calls and path.read_bytes() == original, patch


for bad in (dict(restore_attempts=1), dict(restore_at=50), dict(restore_attempts=1, restore_at=19),
            dict(restore_attempts=1, restore_at=True), dict(restore_attempts=True, restore_at=50),
            dict(restore_attempts=0, restore_at=50), dict(restore_attempts=1, restore_at=301),
            dict(restore_attempts=3, restore_at=50), dict(runs=[True]), dict(runs=[0])):
    incomplete_record(**bad)

for mode in ("already", "recover", "timeout", "wrong", "no-change", "recreated", "read-error"):
    test(mode)
assert overflow.scan("host synthetic", ["synthetic"], "x")
with tempfile.TemporaryDirectory() as tmp:
    assert not overflow.recover(None, lambda s: None, tmp, "O")
    path = Path(tmp) / "state.json"
    path.write_text("{")
    try: overflow.recover(None, lambda s: None, tmp, "O")
    except ValueError: pass
    else: raise AssertionError
    assert path.read_text() == "{"
# A running inspector must notice a truncated/replaced ledger, even if it is still valid JSON.
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "state.json"
    path.write_text(json.dumps(dict(state={"app": dict(since=10, runs=[])})))
    worker = overflow.Overflow(None, "O", lambda _: None, {}, tmp, None)
    path.write_text('{"state":{}}')
    assert worker.tick() is False and worker.public() == {"app"}
    assert path.read_text() == '{"state":{}}'
    path.unlink()
    assert not worker.tick() and worker.public() == {"app"}
    empty = overflow.Overflow(None, "O", lambda _: None, {}, tmp, None)
    assert not empty.tick()

assert overflow.precheck()  # 旧预检不能成为公开许可
print("A12/A13 OK: no public writes, independent recovery, timeouts and mismatches retained")
