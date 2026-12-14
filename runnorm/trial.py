"""Offline W09 exercise. Nothing in a self-reported result attests a human participant."""
from contextlib import closing
from html import escape
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from .console import overlay
from .preview import original, _offline
from .reminders import Reminders
from .store import digest, encode, open_store
from .tasks import Book
from .today import draft

# Hash of the standalone exercise with its page placeholder, before inserting the identifier.
W09_PAGE = "d5b1ef5b79d64d20912a5cf450ddadb4bf873b9d3801868096b63c75b84e4834"
TODAY, NOW = "2026-01-03", 1767403800


def sample(tmp):
    db = open_store(tmp / "day.db")
    book = Book(db)
    reminders = Reminders(book)
    facts = {}
    cases = [
        ("确认本次上线范围", "等待负责人确认", "产品"),
        ("核对回写凭证", "等待核销凭证", "交付"),
        ("恢复工作流同步", "服务加载失败", "平台"),
        ("确认构建队列", "预留容量不足", "编译"),
        ("补充发布检查", "必跑检查缺失", "质量"),
        ("接管离线任务", "执行端未连接", "交付"),
        ("复核来源修订", "上游版本变化", "产品"),
        ("检查构建记录", "作业尚未结束", "编译"),
        ("复核提醒时点", "发送结果未知", "平台"),
        ("验收修复候选", "等待独立复核", "质量"),
    ]
    for i, (title, why, owner) in enumerate(cases):
        p = "有序" if i % 2 == 0 else "协作"
        fields = dict(q=1+(i % 4), group="人工", order=i, owner=owner, minutes=15+i, priority=i%3+1,
                      plan="2026-01-02" if not i else TODAY, due="2026-01-03" if i<3 else "2026-01-08",
                      confirmed=not i, evidence=f"凭据 {100+i}", commitment=f"需求 {20+i}")
        task = book.ingest(p, str(i), f"tracker:{i}", title, fields=fields)["id"]
        facts[p, task] = dict(waiting=why, progress="已提交核验", needs_me=True, at=NOW-60,
                              link=f"https://github.com/example/project/actions/runs/{100+i}",
                              resource="构建队列", check="待核", pr=f"PR {30+i}", receipt="已接收")
        if not i:
            reminders.schedule(p, task, "manual", "2026-01-03T12:30", "Asia/Shanghai", channel="合成通道")
    return db, book, reminders, facts


def render():
    with TemporaryDirectory() as tmp:
        db, book, reminders, facts = sample(Path(tmp))
        with closing(db):
            view = draft(book, reminders, {"有序", "协作"}, TODAY, 120, facts, NOW)
            rows = view["rows"]
            if (len(rows) != 10 or any(len({r[key] for r in rows}) != 10 for key in ("title", "block", "evidence"))):
                raise ValueError("need ten distinct tasks, reasons and proofs")
            # Only the disposable view gets fixed aliases. The real ledger keeps its random IDs.
            for row in rows:
                row["id"] = digest(["RunNorm", "W09", row["order"]])[:32]
                row["legacy"] = row["id"][:20]
            page = _offline(overlay(original(view), today=view), NOW)
    sheet = Path(__file__).with_name("trial.html").read_text(encoding="utf8")
    sheet = sheet.replace("@@DASHBOARD@@", escape(page, quote=True))
    key = digest(sheet.encode())
    if key != W09_PAGE:
        raise ValueError("独立盲测卷已变化，请先复核新卷，不得混用旧答卷")
    return dict(mode="synthetic", questions=10, page=key), sheet.replace("@@PAGE@@", key)


def grade(result, page):
    """Recompute from the ten answers, never from a browser-supplied count or pass flag."""
    if (not isinstance(page, str) or not re.fullmatch("[0-9a-f]{64}", page)
            or not isinstance(result, dict) or set(result) != {"page", "answers"} or result["page"] != page
            or not isinstance(result["answers"], list) or len(result["answers"]) != 10):
        raise ValueError("wrong exercise or incomplete answer set")
    seen, passed = set(), 0
    for row in result["answers"]:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError("invalid result shape")
        task, ms, clicks, wait, proof = row
        if (type(task) is not int or not 0 <= task < 10 or task in seen
                or type(clicks) is not int or clicks < 0):
            raise ValueError("unknown or duplicate question")
        seen.add(task)
        if wait is proof is None and (ms is None or type(ms) is int and ms >= 0):
            continue
        if (type(ms) is not int or ms < 0 or clicks < 1
                or not all(type(i) is int and 0 <= i < 10 for i in (wait, proof))):
            raise ValueError("invalid timing or answer")
        passed += ms <= 10000 and clicks <= 2 and wait == task == proof
    return dict(passed=passed, threshold=passed >= 9, independent_review="required")


if __name__ == "__main__":
    from .actions import guardstate

    try:
        if len(sys.argv) != 2 or sys.argv[1] != W09_PAGE:
            raise ValueError
        result = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        print(encode(grade(result, sys.argv[1])))
    except (ValueError, TypeError, RecursionError, OSError):
        sys.exit("需要本版试卷的卷号及对应的十题匿名结果；旧卷请用原版本复算")
