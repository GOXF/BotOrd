"""Personal notes and explicitly marked project facts never share a read path."""
from datetime import timedelta
import json
from uuid import uuid4

from .desk import PROJECT, Stale, day, require, text
from .legacy import legacy_row
from .reflection import Reflection
from .store import encode, reading, writing

DIRECTION = {"anti", "vision", "year", "month", "levers", "rules"}
QUESTIONS = {"09:00": "今天最想完成什么？", "12:00": "上午有什么进展？",
             "15:00": "现在卡在哪里？", "18:00": "今天完成了什么？",
             "20:00": "还有哪件事需要跟进？", "22:00": "明天先做哪件事？"}
ZONE = "Asia/Shanghai"


class Personal:
    def __init__(self, desk):
        self.desk, self.db = desk, desk.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS local_notes (
            day TEXT, slot TEXT, body TEXT, saved TEXT, PRIMARY KEY(day,slot))""")

    def read(self, kind, now):
        with reading(self.db):
            if kind == "direction":
                row = self.db.execute("SELECT body,saved FROM local_notes WHERE day='' AND slot='direction'").fetchone()
                return dict(direction=dict(json.loads(row[0]), saved=row[1]) if row else {})
            recent = (now.date() - timedelta(days=6)).isoformat()
            answers = {}
            for date, slot, body, stamp in self.db.execute(
                    "SELECT day,slot,body,saved FROM local_notes WHERE day>=? AND day<=?",
                    (recent, now.date().isoformat())):
                answers.setdefault(date, {})[slot] = dict(a=body, t=stamp)
            return dict(reflect=answers, questions=[dict(slot=k, q=v) for k, v in QUESTIONS.items()])

    def save(self, kind, data, revision, now):
        require(isinstance(data, dict))
        if kind == "direction":
            require(data.keys() == DIRECTION and all(isinstance(v, str) for v in data.values()))
            body = encode({k: text(v, 2000) if v.strip() else "" for k, v in data.items()})
            date, slot = "", "direction"
        else:
            require(data.keys() == {"date", "slot", "a"} and isinstance(data["slot"], str)
                    and data["slot"] in QUESTIONS and isinstance(data["a"], str))
            date, slot, body = day(data["date"]), data["slot"], data["a"].strip()
            require((now.date() - timedelta(days=6)).isoformat() <= date <= now.date().isoformat())
            if body:
                text(body, 4000)
        with writing(self.db):
            layout = self.desk._head(revision)
            saved = self.desk._commit(now, layout)
            if body:
                self.db.execute("INSERT OR REPLACE INTO local_notes VALUES(?,?,?,?)", (date, slot, body, saved))
            else:
                self.db.execute("DELETE FROM local_notes WHERE day=? AND slot=?", (date, slot))
            return saved


class ProjectReview:
    """Only an explicit task marker can be indexed. No conversation or diary input."""
    def __init__(self, desk):
        self.desk = desk
        self.service = Reflection(desk.book, lambda a, p, use, k:
            a == p == PROJECT and use == "review" and k in {"read", "summary", "adopt", "zone:"+ZONE})

    def read(self, data, revision, now):
        require(isinstance(data, dict) and data.keys() == {"day"} and day(data["day"])
                and "1970-01-01" <= data["day"] <= now.date().isoformat())
        with reading(self.desk.db):
            self.desk._head(revision)
            view = self.service.day(PROJECT, PROJECT, data["day"], ZONE)
            tasks = {t["id"]: t for t in self.desk.book.all(PROJECT)}
            indexed = {r["task"]: r for r in view["rows"]}
            # A later edit must not move a local completion or the original plan to another day.
            previous, moves, activity = {}, {}, {}
            for event in self.desk.book.history(PROJECT):
                tid = event["id"]
                require(tid in tasks)
                a = event["attrs"]
                plan = a.get("plan") if a.get("confirmed") else None
                prior = previous.get(tid)
                if (prior and prior["attrs"].get("confirmed") and prior["attrs"].get("plan") == data["day"]
                        and plan and plan != data["day"]):
                    moves.setdefault(tid, []).append((plan, a.get("deferral") or "原因未记录"))
                previous[tid] = event
                done = event["state"]["phase"] == "done"
                was_done = prior is not None and prior["state"]["phase"] == "done"
                at = self.desk.mark_time(event) if done != was_done else ""
                if at.startswith(data["day"]+" "):
                    activity.setdefault(tid, []).append(dict(at=at, done=done))
                elif plan != data["day"]:
                    continue
                task = tasks[tid]
                if tid not in indexed:
                    old = legacy_row(task)
                    row = dict(task=tid, legacy=old["id"], title=old["text"], planned=False, delivered=False, proofs=[],
                               facts=[], suggestion=None, adopted=None, unknown="未核实交付，不判违规")
                    indexed[tid] = row
                    view["rows"].append(row)
                if plan == data["day"] and not indexed[tid]["planned"]:
                    saved = task["attrs"]
                    indexed[tid]["moved"] = ("已改至 "+saved["plan"] if saved.get("confirmed") else "已取消计划")
                    indexed[tid]["deferred"] = ""
            require(previous == tasks)
            for row in view["rows"]:
                t = tasks[row.pop("task")]
                changes = moves.get(t["id"])
                if changes:
                    if len(changes) == 1 and t["attrs"].get("confirmed") and t["attrs"].get("plan") == changes[0][0]:
                        row["deferred"] = changes[0][1]
                    else:
                        row["deferred"] = "；".join(f"当时改至 {date}：{reason}" for date, reason in changes)
                marks = row["activity"] = activity.get(t["id"], [])
                row["completed"] = marks[-1]["at"] if marks and marks[-1]["done"] else ""
                if row["adopted"]:
                    row["adopted"] = tasks[row["adopted"]]["legacy"]
            return view

    def save(self, data, revision, now):
        require(isinstance(data, dict) and "day" in data)
        if day(data["day"]) != now.date().isoformat():
            raise Stale()
        with writing(self.desk.db):
            layout = self.desk._head(revision)
            if data.keys() == {"day", "id", "marker"}:
                require(data["marker"] in ("纠正", "遗漏", "承诺", "延期") and isinstance(data["id"], str))
                tid = self.desk.book.resolve(PROJECT, "local:"+data["id"])
                require(tid is not None)
                event = uuid4().hex
                self.service.capture(PROJECT, PROJECT, "review", "summary", event,
                    lambda: dict(project=PROJECT, task=tid, at=int(now.timestamp()), kind="summary",
                                 evidence=event, text=data["marker"]+"：手动标记"))
            else:
                require(data.keys() == {"day", "suggestion", "confirm"} and data["confirm"] is True)
                task = self.service.adopt(PROJECT, PROJECT, data["day"], ZONE, text(data["suggestion"], 64),
                                          confirmed=True)
                if not task["legacy"]:
                    key = task["id"][:20]
                    self.desk.book.ingest(PROJECT, "link:"+key, "local:"+key, task["title"],
                                          legacy=key, link=task["id"])
                    self.desk.db.execute("INSERT INTO local_cards VALUES(?,?,?)", (key, now.strftime("%Y-%m-%d %H:%M"), 4))
            return self.desk._commit(now, layout)
