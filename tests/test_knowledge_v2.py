"""W20: explicit instants and opportunities, not a calendar-based effectiveness claim."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.demo import sample_rules
from runnorm.actions import Actions
from runnorm.knowledge import candidates, evaluate, publication, publish_reviewed
from runnorm.releases import Releases
from runnorm.store import encode, open_store
from test_tasks_v2 import refused


def exercise(tmp):
    leads = list(candidates("## 2026-01-01 合成记录\n- [x] 示例 → 规则：WORKFLOW.md「同步」"))
    assert any(x["candidates"] for x in leads) and all(x["effective"] is None for x in leads)
    day = 1767403800
    now = day + 14*86400
    change = dict(rule="R.sync", project="p", kind="rule", effective=day, version="v2", condition="cold",
                  coverage=True, lesson="L1", fix="fix-12", synonyms=["未及时同步"])
    good = dict(rule="R.sync", kind="rule", project="p", version="v2", at=day, condition="cold",
                id="o1", visible=True, recurred=False, proof="trace-1")
    assert evaluate(change, [], now)["status"] == "零样本"
    assert evaluate(dict(change, coverage=False), [], now)["status"] == "不可见"
    assert evaluate(dict(change, effective=None), [good], now)["status"] == "生效时间待核"
    assert evaluate(change, [dict(good, visible=False)], now)["rate"] is None
    assert evaluate(change, [dict(good, at=None)], now)["status"] == "待核"
    assert evaluate(change, [good, good], now)["cases"] == 1
    refused(evaluate, change, [good, dict(good, recurred=True)], now)
    later = dict(good, id="o2", proof="trace-2", rule=None, phrase="未及时同步", recurred=True, at=day+1)
    assert evaluate(change, [later], now)["status"] == "待核"
    samples = [good, dict(later, reviewed=True), dict(good, at=day-1, id="early", recurred=True),
               dict(good, version="v1", id="old", recurred=True), dict(good, condition="warm", id="warm"),
               dict(good, project="other", id="other"), dict(good, kind="script", id="s1")]
    changes = [change, dict(change, kind="script"), dict(change, kind="config")]
    path = tmp / "batch.json"
    path.write_bytes(encode(dict(changes=changes, samples=samples, now=now)).encode())
    response = subprocess.run([sys.executable, "-B", "-X", "utf8", "bin/lesson_effect.py", "--evidence", path],
                              cwd=ROOT, capture_output=True, check=True, timeout=90)
    rows = json.loads(response.stdout)
    assert [(r["status"], r["cases"], r["rate"]) for r in rows] == [
        ("复发", 2, 0.5), ("已验证", 1, 0), ("零样本", 0, None)]
    assert rows[0]["counterexamples"] == ["o2"]
    before = dict(later, at=day-1)
    future = dict(later, id="o3", at=now+1, phrase="", candidate="R.sync")
    assert evaluate(change, [before, future], now) == evaluate(change, [], now)
    assert evaluate(change, [good, before, future], now) == evaluate(change, [good], now)
    for at in (None, day, now):
        row = evaluate(change, [dict(later, at=at)], now)
        assert row["status"] == "待核" and row["pending"] == 1 and not row["cases"]
    assert evaluate(change, [dict(later, reviewed=True, at=now)], now)["rate"] == 1
    bad = [dict(good, id=str(i), proof=value, recurred=bool(i))
           for i, value in enumerate((" \t\u3000", True, 1, ["trace"], {"status": "confirmed"}))]
    hidden = evaluate(change, bad, now)
    assert hidden["status"] == "不可见" and hidden["hidden"] == len(bad)
    assert not hidden["cases"] and not hidden["counterexamples"] and hidden["rate"] is None
    print("W20: dated synonyms limited to observation window; unusable evidence excluded")
    db = open_store(tmp / "rules.db")
    releases = Releases(db)
    permits = {}
    ops = Actions(db, permits.get, lambda a, p, k: a == "publisher" and k == "publish_rule", lambda: now)
    root = sample_rules(tmp / "rules")
    args = ops, releases, "publisher", "test-only", "p", "R.sync", root, 1
    refused(publish_reviewed, *args)
    refused(releases.get)
    op, _ = publication("p", "R.sync", root, 1)
    permits["test-only"] = dict(op.expected("publisher"), expires=4102444800)
    assert publish_reviewed(*args) and releases.get()["seq"] == 1
    refused(publish_reviewed, *args)
    refused(publish_reviewed, *args[:-1], 2)
    db.close()
    print("W20: R3/R4, M01/M02; archive leads", len(leads), "same day 1/2, script 0/1, config 0/0; W04 gate")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
