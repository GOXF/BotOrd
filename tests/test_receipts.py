"""W06 | real endpoint reads, process reload and independent readback in a temp directory."""
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from runnorm.console import load_and_verify, receipts, overlay
from runnorm.handoff import Intake
from runnorm.tasks import Book
from runnorm.preview import original
from runnorm.store import open_store
from runnorm.releases import Releases
from runnorm.work import Work
from runnorm.demo import sample_rules
from test_release_sync import rejected


def preview(tmp):
    with closing(open_store(tmp / "state.db")) as db:
        return exercise(tmp, db)


def exercise(tmp, db):
    epoch = 1767402000
    rules = Releases(db)
    work = Work(rules)
    book = Book(db)
    task = book.ingest("示例", "input", "issue:170", "复核交付")["id"]
    intake = Intake(book, work.handoff)
    identity = ("示例", "review")
    intake.grant(*identity, submit=True)
    loads = []

    def loader(files):
        loads.append(len(files))
        return json.loads(subprocess.run([sys.executable, "-I", "-B", "-c",
            "import sys,json,hashlib; data=json.load(sys.stdin.buffer); "
            "assert '每 30 分钟' in data['workflow'];"
            "print(json.dumps({k:hashlib.sha256(v.encode()).hexdigest() for k,v in data.items()}))"],
            input=json.dumps(files).encode(), capture_output=True, check=True, timeout=30).stdout)

    sample_rules(tmp / "old", previous=True)
    sample_rules(tmp / "new")
    rules.publish(tmp / "old", 1)
    for name, mode in (("在线端", "managed"), ("恢复端", "offline"), ("聊天端", "chat"),
                       ("故障端", "managed"), ("未连接", "offline"), ("待加载", "managed")):
        rules.register(name, "示例", mode)
        rules.assign(name, task, ["workflow"], "running")
    rules.register("another-project", "separate")
    rules.sync("恢复端", epoch + 100)
    token = work.start("示例", task, "聊天端", "review", epoch + 100)
    old = work.current("示例", task)
    rules.publish(tmp / "new", 2)
    hooks = {"在线端": loader, "故障端": lambda _: (_ for _ in ()).throw(OSError())}
    rules.sweep(epoch + 200, "push", loaders=hooks)
    rules.sweep(epoch + 201, "poll", loaders=hooks)
    assert loads == [27] and rules.endpoint("故障端")["error"] == "reload failed"
    names = ["未登记"]
    initial = receipts(rules, "示例", names)
    assert len(initial) == 7 and any(r["reason"] == "待补齐" for r in initial)
    rules.sync("恢复端", epoch + 203, "resume")
    assert load_and_verify(rules, "恢复端", epoch + 204, loader)
    result = work.check("示例", task, "review", token, old, epoch + 205)
    assert not result["ok"]
    assert work.check("示例", task, "review", token, result["required"], epoch + 206)["ok"]

    def reviewed():
        return any("复核交付" in r["next"] for r in receipts(rules, "示例", names))
    assert not reviewed()  # Passing the version gate is not evidence of a delivery.
    packet = intake.issue(identity, task, "chat", epoch + 206)
    submitted = intake.submit(identity, packet, "external-receipt", epoch + 206)
    assert not submitted["replay"] and not reviewed()
    assert intake.review(identity, packet, "independent", epoch + 206, lambda t, proof, version:
                         (t, proof, version) == (task, "external-receipt", result["required"]))
    rows = receipts(rules, "示例", names)
    assert [r["reason"] for r in rows].count("验证通过") == 2
    assert {"未登记", "未发布到服务", "已登记 · 无回执", "封闭端 · 加载未知", "已送达 · 加载未知"} <= {r["reason"] for r in rows}
    assert not any(r["endpoint"] == "another-project" for r in rows)
    template = original()
    assert overlay(template) == template
    html = overlay(template, sync=rows)
    assert html.count('id="rn-sync"') == 1
    for tab in ("flow", "rules", "live", "ci"):
        assert f'class="wtab" data-p="{tab}"' in html
    assert "未发布到服务" in html and "another-project" not in html and "复核交付 1/1" in html
    assert "external-receipt" not in html and receipts(rules, "示例", names) == rows
    assert "无通道 · 进度未安排" in html
    # A failed reload invalidates even a previous success for the same revision.
    def status():
        return next(row["reason"] for row in receipts(rules, "示例", names) if row["endpoint"] == "在线端")
    rules.acknowledge("在线端", 2, "loaded", epoch + 207, error=True)
    assert status() == "未发布到服务"
    rejected(rules.acknowledge, "在线端", 2, "verified", epoch + 207)
    rules.acknowledge("在线端", 2, "loaded", epoch + 208)
    assert status() == "已加载 · 待验证"
    rules.acknowledge("在线端", 2, "verified", epoch + 209)
    assert status() == "验证通过"
    rules.acknowledge("在线端", 2, "loaded", epoch + 210)
    assert status() == "已加载 · 待验证"
    rules.acknowledge("在线端", 2, "verified", epoch + 210, error=True)
    assert status() == "验证失败"
    rules.acknowledge("在线端", 2, "loaded", epoch + 211)
    assert status() == "已加载 · 待验证"
    rules.disable_rule("diagrams")
    assert load_and_verify(rules, "在线端", epoch + 212, loader)
    assert loads == [27, 27, 26] and status() == "验证通过" and reviewed()

    def overlap(files):
        assert rules.endpoint("在线端")["verified"] is None
        assert "diagrams" not in files
        assert load_and_verify(rules, "在线端", epoch + 213, loader)
        return {}  # Late failure from the previous attempt.

    assert not load_and_verify(rules, "在线端", epoch + 213, overlap)
    assert status() == "验证通过"
    intake.grant(*identity, submit=True)
    assert not reviewed()
    late = intake.issue(identity, task, "chat", epoch + 214)
    intake.submit(identity, late, "second", epoch + 214)
    assert intake.review(identity, late, "auditor", epoch + 215, lambda *args: True)
    assert reviewed()
    work.take("示例", task, "review", token, "new", "聊天端")
    assert not reviewed()
    rules.disable_rule("workflow")
    assert status() == "适用规则已停用"

    def withdrawn(files):
        rules.revoke("恢复端")
        return {}

    assert not load_and_verify(rules, "恢复端", epoch + 216, withdrawn)
    danger = overlay(template, sync=[dict(rows[0], endpoint="<script>invalid</script>")])
    assert "&lt;script&gt;invalid" in danger and "<script>invalid</script>" not in danger
    print("U08/U10: online + offline verified, chat reviewed with load unknown; 4 original tabs, 7 rows")
    return html, rows


def consistent_receipts(tmp):
    from unittest.mock import patch
    from runnorm.console import receipt_panel
    from runnorm.store import writing

    path = tmp / "concurrent.db"
    with closing(open_store(path)) as db, closing(open_store(path)) as writer:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        rules, other = Releases(db), Releases(writer)
        other.register("edge", "p")
        other.register("private", "other")
        other.publish(tmp / "old", 1)
        other.assign("edge", "old", ["workflow"], "running")
        other.assign("private", "secret", ["workflow"], "running")
        other.sync("edge", 1)
        other.acknowledge("edge", 1, "loaded", 2)
        other.acknowledge("edge", 1, "verified", 3)

        def publish_after_tip():
            tip = Releases.get(rules)
            other.publish(tmp / "new", 2)
            other.assign("edge", "new", ["workflow"], "queued")
            return tip

        before = db.total_changes
        with patch.object(rules, "get", publish_after_tip):
            row, = receipts(rules, "p", [])
        assert row["expected"] == 1 and row["reason"] == "验证通过" and row["tasks"] == ["old"], row
        assert not db.in_transaction and db.total_changes == before
        with writing(db):
            rules.register("pending", "p")
            refreshed, pending = receipts(rules, "p", [])
            assert db.in_transaction and pending["reason"] == "已登记 · 无回执"
            assert not writer.execute("SELECT 1 FROM endpoints WHERE name='pending'").fetchone()
            assert refreshed["reason"] == "待补齐" and refreshed["expected"] == 2
            assert refreshed["verified"] == 1 and refreshed["tasks"] == ["new", "old"]
        for i in range(32):
            other.register(str(i), "p")
        statements = []
        db.execute("PRAGMA query_only=ON")
        db.set_trace_callback(statements.append)
        rows = receipts(rules, "p", [])
        db.set_trace_callback(None)
        assert len(rows) == 34 and "secret" not in str(rows) and not db.in_transaction
        assert sum("FROM assignments" in s for s in statements) == 1
        assert not any("IMMEDIATE" in s for s in statements)
        writer.execute("UPDATE releases SET checksum='bad' WHERE seq=2")
        damaged = next(r for r in receipts(rules, "p", []) if r["endpoint"] == "edge")
        assert damaged["expected"] is None and damaged["verified"] == 1
        assert damaged["reason"] == "发布版本未知" and not db.in_transaction
        writer.execute("UPDATE assignments SET scope='bad' WHERE project='p'")
        rejected(receipts, rules, "p", [])  # A broken task is not a missing release.
        assert not db.in_transaction

    with closing(open_store(tmp / "empty.db")) as db:
        rules = Releases(db)
        assert "未接入规则账本" in receipt_panel(receipts(rules, "p", []))
        rules.register("a", "p")
        rules.register("b", "p")
        rules.revoke("b")
        rows = receipts(rules, "p", ["c"])
        assert [r["reason"] for r in rows] == ["尚未发布规则", "已撤权", "未登记"]
        assert all(r["expected"] is None for r in rows) and "验证通过" not in receipt_panel(rows)
    print("W06 snapshot: one version, one assignment read, unknown tip preserves independent receipts")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        preview(Path(d))
        consistent_receipts(Path(d))
