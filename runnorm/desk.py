"""The #199 task editor backed by a private Book. No delivery ports or shared ledgers."""
from datetime import date, datetime, timedelta, timezone
import json
import re
from uuid import uuid4

from . import today
from .reminders import Reminders, occurrence
from .store import encode, reading, writing
from .tasks import Book, Review

BJ = timezone(timedelta(hours=8))
PROJECT = "本机"
ZONES = ("Asia/Shanghai", "Asia/Tokyo", "Europe/London", "America/New_York", "America/Los_Angeles", "UTC")
LAYOUT = ("groups", "names", "order", "gorder", "showdone")
MAPS = ("assign", "edits", "due", "remind", "done", "qset")
EMPTY = dict(groups=[], names={}, order={}, gorder=[], showdone=False)
PLAN_FIELDS = dict(owner="", project_label="", minutes=0, priority=4, depends=[], commitment="", blocked="", next="")
PLAN_DEFAULTS = dict(PLAN_FIELDS, plan="", deferral="", confirmed=False)


class InvalidPlan(ValueError):
    pass


class Stale(ValueError):
    pass


def require(condition):
    if not condition:
        raise ValueError("invalid local task data")


def text(value, limit=1000):
    require(isinstance(value, str) and value.strip() and len(value) <= limit and "\x00" not in value)
    return value.strip()


def day(value):
    require(isinstance(value, str) and (not value or date.fromisoformat(value).isoformat() == value))
    return value


def quadrant(value):
    require(type(value) is int and value in range(1, 5))
    return value


def minute(t):
    require(isinstance(t, str) and len(t) == 16 and datetime.fromisoformat(t).isoformat(timespec="minutes") == t)
    return t


def completion_time(value):
    """Old desks recorded local completion to the minute, not a clock on every revision."""
    if isinstance(value, str) and len(value) == 16:
        try:
            if datetime.fromisoformat(value).isoformat(" ", timespec="minutes") == value:
                return value
        except ValueError:
            pass
    return ""


def validate(s, ids, auto):
    require(isinstance(s, dict) and s.keys() == set(LAYOUT + MAPS) and type(s["showdone"]) is bool)
    for k in MAPS:
        require(isinstance(s[k], dict) and s[k].keys() <= ids)
    require(isinstance(s["groups"], list) and len(s["groups"]) <= 100)
    groups = set(auto)
    for g in s["groups"]:
        require(isinstance(g, dict) and g.keys() == {"id", "name"} and
                isinstance(g["id"], str) and re.fullmatch("u[a-z0-9]{1,39}", g["id"]) and g["id"] not in groups)
        text(g["name"], 40)
        groups.add(g["id"])
    require(isinstance(s["names"], dict) and s["names"].keys() <= auto)
    for label in s["names"].values():
        text(label, 40)
    require(isinstance(s["order"], dict) and s["order"].keys() <= groups)
    for values, domain in [(s["gorder"], groups), *((v, ids) for v in s["order"].values())]:
        require(isinstance(values, list) and all(isinstance(v, str) and v in domain for v in values)
                and len(values) == len(set(values)))
    for q in s["qset"].values():
        quadrant(q)
    for due in s["due"].values():
        day(due)
    for title in s["edits"].values():
        text(title)
    for g in s["assign"].values():
        require(isinstance(g, str) and g in groups)
    for times in s["remind"].values():
        require(isinstance(times, list) and len(times) <= 20)
        for t in times:
            minute(t)
        require(len(times) == len(set(times)))
    for stamp in s["done"].values():
        require(completion_time(stamp))


class Desk:
    def __init__(self, db):
        self.db = db
        self.book = Book(db, independent_previews=True)
        self.rem = Reminders(self.book)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS local_page (
            id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, saved TEXT, layout TEXT);
          CREATE TABLE IF NOT EXISTS local_capacity (day TEXT PRIMARY KEY, minutes INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS local_cards (
            id TEXT PRIMARY KEY, added TEXT, original_q INTEGER);
        """)
        db.execute("INSERT OR IGNORE INTO local_page VALUES(1,0,'',?)", (encode(EMPTY),))

    def _head(self, revision):
        current, _, layout = self.db.execute("SELECT revision,saved,layout FROM local_page").fetchone()
        if type(revision) is not int or current != revision:
            raise Stale("页面已有新内容，请刷新后再改。")
        return json.loads(layout)

    def _commit(self, now, layout):
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        self.db.execute("UPDATE local_page SET revision=revision+1,saved=?,layout=?", (stamp, encode(layout)))
        return stamp

    def _updated(self, item, added=""):
        clock = item.get("event_time")
        if isinstance(clock, dict) and clock.get("rev") == item["rev"] and type(clock.get("at")) is int:
            try:
                return self._stamp(clock["at"]).replace("T", " ")
            except OverflowError:
                pass
        return added if item["rev"] == 1 else ""

    def mark_time(self, item):
        at = self._updated(item)
        if not at and item["state"]["phase"] == "done":
            return completion_time(item["attrs"].get("evidence"))
        return at

    def read(self, now=None):
        now = now or datetime.now(BJ)
        with reading(self.db):
            rev, saved, layout = self.db.execute("SELECT revision,saved,layout FROM local_page").fetchone()
            state = dict(json.loads(layout), **{k: {} for k in MAPS})
            cards, plans = [], {}
            tasks = {t["legacy"]: t for t in self.book.all(PROJECT)}
            keys = {t["id"]: k for k, t in tasks.items()}
            for key, added, q in self.db.execute("SELECT * FROM local_cards ORDER BY rowid DESC"):
                task = tasks[key]
                a = task["attrs"]
                plans[key] = {k: a.get(k, v) for k, v in PLAN_DEFAULTS.items()}
                plans[key]["updated"] = self._updated(task, added)
                plans[key]["depends"] = [keys[tid] for tid in plans[key]["depends"]]
                cards.append(dict(id=key, text=task["title"], full=task["title"], proj=a.get("project_label") or PROJECT,
                                  q=q, qa=q, auto="other", due=task["original_due"], added=added))
                for name, attr, base in (("qset", "q", q), ("due", "due", task["original_due"]),
                                         ("edits", "edit", ""), ("assign", "group", "other")):
                    if a.get(attr, base) != base:
                        state[name][key] = a[attr]
                if task["state"]["phase"] == "done":
                    state["done"][key] = a["evidence"]
            schedules = {}
            for r in self._visible():
                k = keys[r["task"]]
                info = self._time(r, now)
                schedules.setdefault(k, []).append(info)
                if r["period"] == "once" and r["enabled"]:
                    state["remind"].setdefault(k, []).append(info["at"])
            return dict(tasks=cards, state=state, plans=plans, schedules=schedules, zones=ZONES,
                        saved=saved, revision=rev)

    def history(self, data, revision):
        """Only selected local card fields, never the underlying snapshots or delivery evidence."""
        require(isinstance(data, dict) and data.keys() == {"id"} and isinstance(data["id"], str))
        key = data["id"]
        with reading(self.db):
            self._head(revision)
            card = self.db.execute("SELECT added FROM local_cards WHERE id=?", (key,)).fetchone()
            tid = self.book.resolve(PROJECT, "local:"+key)
            require(card and tid)
            rows, previous, done, last = [], {}, False, None
            for item in self.book.history(PROJECT, task=tid):
                a = item["attrs"]
                plan = a.get("plan", "")
                if plan:
                    plan = ("已确认 " if a.get("confirmed") else "草稿 ") + plan
                fields = {"名称": a.get("edit") or item["title"], "截止": a.get("due", item["original_due"]),
                          "计划": plan, "改期原因": a.get("deferral", "")}
                changes = []
                for label, value in fields.items():
                    old = previous.get(label, "")
                    if value != old:
                        change = (old or "未设")+" → "+(value or "未设") if previous else value
                        changes.append(label+"："+change)
                finished = item["state"]["phase"] == "done"
                if finished != done:
                    changes.append("标完成" if finished else "取消完成")
                    at = self.mark_time(item)
                else:
                    at = self._updated(item, card["added"])
                if changes:
                    rows.append(dict(rev=item["rev"], at=at, changes=changes))
                previous, done, last = fields, finished, item
            # A valid prefix is not sufficient if the latest event is missing.
            require(last and last["legacy"] == key and last == self.book.get(PROJECT, tid))
            return dict(id=key, rows=rows[::-1])

    def add(self, data, revision, now):
        require(isinstance(data, dict) and data.keys() - {"remind"} == {"text", "q", "due", "group"})
        at = data.get("remind", "")
        if at != "":
            minute(at)
        title, q, due = text(data["text"]), quadrant(data["q"]), day(data["due"])
        key = uuid4().hex[:20]
        with writing(self.db):
            layout = self._head(revision)
            group = data["group"]
            require(isinstance(group, str) and (not group or group in self.auto | {g["id"] for g in layout["groups"]}))
            item = self.book.ingest(PROJECT, "add:"+key, "local:"+key, title, legacy=key,
                                    fields=dict(q=q, due=due, group=group or "other"))
            if at:
                self.rem.schedule(PROJECT, item["id"], "local:"+at, at, "Asia/Shanghai")
            self.db.execute("INSERT INTO local_cards VALUES(?,?,?)", (key, now.strftime("%Y-%m-%d %H:%M"), q))
            return self._commit(now, layout)

    auto = {"renew", "ops", "fork", "ci", "pr", "test", "dev", "login", "doc", "other"}

    def save(self, state, revision, now):
        with writing(self.db):
            self._head(revision)
            before = self.read(now)
            ids = {t["id"] for t in before["tasks"]}
            validate(state, ids, self.auto)
            for card in before["tasks"]:
                k = card["id"]
                if any(state[m].get(k) != before["state"][m].get(k) for m in MAPS):
                    self._edit(card, state, now)
            return self._commit(now, {k: state[k] for k in LAYOUT})

    def _edit(self, card, state, now):
        k = card["id"]
        tid = self.book.resolve(PROJECT, "local:"+k)
        item = self.book.get(PROJECT, tid)
        changes = dict(q=state["qset"].get(k, card["q"]),
                       due=state["due"].get(k, card["due"]),
                       group=state["assign"].get(k, card["auto"]),
                       edit=state["edits"].get(k, "").strip())

        def apply(action, **kw):
            return self.book.apply(PROJECT, tid, uuid4().hex, item["rev"], action, PROJECT,
                                   item["state"]["generation"], int(now.timestamp()), **kw)

        if item["state"]["phase"] == "done":
            if k in state["done"]:
                raise Review("请先取消完成再修改这条任务。")
            item = apply("reopen", confirm=True)
        if any(item["attrs"].get(a, "") != v for a, v in changes.items()):
            item = apply("edit", changes=changes)
        if k in state["done"]:
            apply("finish", evidence=now.strftime("%Y-%m-%d %H:%M"))
            return
        self._sync_times(tid, set(state["remind"].get(k, [])))

    def _sync_times(self, tid, times):
        rows = self._visible(tid)
        inactive = [r for r in rows if not r["enabled"] or r["period"] != "once"]
        if len(inactive) + len(times) > 20:
            raise InvalidPlan("每条任务最多 20 个提醒，含暂停和周期提醒。")
        for r in rows:
            if r["period"] != "once":
                continue
            at = self._stamp(r["next_at"])
            if not r["enabled"]:
                if at in times:
                    raise InvalidPlan("该时点已暂停，请从「管理提醒」恢复。")
            elif at in times:
                times.remove(at)
            else:
                self.rem.cancel(PROJECT, tid, r["name"], r["revision"])
        for at in sorted(times):
            self.rem.schedule(PROJECT, tid, "local:"+uuid4().hex, at, "Asia/Shanghai")

    @staticmethod
    def _capacity(value):
        require(type(value) is int and 0 <= value <= 1440)
        return value

    def capacity(self, data, revision, now):
        require(isinstance(data, dict) and data.keys() == {"day", "capacity"})
        if day(data["day"]) != now.date().isoformat():
            raise Stale()
        with writing(self.db):
            layout = self._head(revision)
            self.db.execute("INSERT OR REPLACE INTO local_capacity VALUES(?,?)",
                            (data["day"], self._capacity(data["capacity"])))
            return self._commit(now, layout)

    def preview(self, data, revision, now):
        require(isinstance(data, dict) and data.keys() <= {"capacity"})
        stamp, current = int(now.timestamp()), now.date().isoformat()
        with reading(self.db):
            layout = self._head(revision)
            row = self.db.execute("SELECT minutes FROM local_capacity WHERE day=?", (current,)).fetchone()
            capacity = self._capacity(data.get("capacity", row[0] if row else 480))
            tasks = self.book.all(PROJECT)
            groups = list(dict.fromkeys(layout["gorder"] + list(layout["order"])))
            order = {k: i for i, k in enumerate(k for g in groups for k in layout["order"].get(g, []))}
            keys = {(PROJECT, t["id"]): t for t in tasks}
            ordering = {k: order.get(t["legacy"], len(order)) for k, t in keys.items()}
            # Only the local ledger was read. A fresh local observation is not a CI or delivery receipt.
            facts = {k: dict(at=stamp, pr="未知") for k in keys}
            view = today.draft(self.book, self.rem, {PROJECT}, current, capacity, facts, stamp,
                               ordering=ordering)
            for r in view["rows"]:
                item = keys[PROJECT, r.pop("id")]
                r["project"] = item["attrs"].get("project_label") or PROJECT
                r["id"] = r.pop("legacy")
                del r["aliases"]
            return view

    def _fields(self, data, item, tasks):
        require(isinstance(data, dict) and data.keys() <= PLAN_FIELDS.keys())
        fields = {}
        for k, value in data.items():
            if k == "minutes":
                require(type(value) is int and 0 <= value <= 100000)
            elif k == "priority":
                require(type(value) is int and 1 <= value <= 4)
            elif k == "depends":
                require(isinstance(value, list) and len(value) <= 100 and
                        all(isinstance(v, str) and v in tasks for v in value) and len(value) == len(set(value)))
                value = [tasks[v]["id"] for v in value]
                graph = {t["id"]: t["attrs"].get("depends", []) for t in tasks.values()}
                pending, seen = value.copy(), set()
                while pending:
                    dep = pending.pop()
                    if dep == item["id"]:
                        raise InvalidPlan("不能依赖自己，或让几条任务互相等待。")
                    if dep not in seen:
                        seen.add(dep)
                        pending.extend(graph[dep])
            else:
                value = text(value, 60 if k in ("owner", "project_label") else 300) if value != "" else ""
            fields[k] = value
        return fields

    def set_plan(self, data, revision, now):
        require(isinstance(data, dict) and {"id", "action"} <= data.keys()
                <= {"id", "action", "fields", "plan", "reason", "day"})
        require(isinstance(data["id"], str) and data["action"] in ("save", "confirm", "clear"))
        if "day" in data and day(data["day"]) != now.date().isoformat():
            raise Stale()
        with writing(self.db):
            layout = self._head(revision)
            tasks = {t["legacy"]: t for t in self.book.all(PROJECT)}
            require(data["id"] in tasks)
            item = tasks[data["id"]]
            require(item["visible"] and item["state"]["phase"] == "open")
            attrs, tid = item["attrs"], item["id"]
            prior = attrs.get("plan") or now.date().isoformat()
            fields = self._fields(data.get("fields", {}), item, tasks)
            action = data["action"]
            chosen = day(data.get("plan", attrs.get("plan", "")))
            reason = data.get("reason", attrs.get("deferral", "") if prior == chosen else "")
            reason = text(reason, 300) if reason != "" else ""
            if action == "clear":
                require(data.keys() <= {"action", "id", "day"})
                fields.update(plan="", confirmed=False, deferral="")
            elif action == "save":
                if attrs.get("confirmed") and chosen != prior:
                    raise InvalidPlan("这条计划已确认。改期请填写原因并点「确认计划」，或先取消计划。")
                fields.update(plan=chosen, deferral=reason if chosen else "")
            elif not chosen or (chosen != prior and not reason):
                raise InvalidPlan("请选计划日。改到其他日期时，请写明原因。")
            stamp = int(now.timestamp())
            if any(attrs.get(k, PLAN_DEFAULTS[k]) != v for k, v in fields.items()):
                item = self.book.apply(PROJECT, tid, uuid4().hex, item["rev"], "edit", PROJECT,
                                       item["state"]["generation"], stamp, changes=fields)
            if action == "confirm":
                row = dict(id=tid, rev=item["rev"], project=PROJECT, prior=prior)
                today.confirm(self.book, row, PROJECT, stamp, chosen, item["rev"], uuid4().hex, reason)
            return self._commit(now, layout)

    def _visible(self, tid=None):
        return self.db.execute("""SELECT r.*, c.kind AS change FROM reminders r
            LEFT JOIN reminder_changes c ON (r.project,r.task,r.name,r.revision,r.next_at)=
                                             (c.project,c.task,c.name,c.revision,c.due)
            WHERE r.project=? AND (? IS NULL OR r.task=?) AND r.channel IS NULL
              AND (r.enabled OR c.kind='paused') ORDER BY r.next_at""", (PROJECT, tid, tid)).fetchall()

    @staticmethod
    def _stamp(at):
        return (datetime(1970, 1, 1, 8, tzinfo=BJ) + timedelta(seconds=at)).isoformat(timespec="minutes")[:16]

    def _time(self, r, now):
        at, stamp = r["next_at"], int(now.timestamp())
        start = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        repeating = r["period"] != "once"
        if repeating and r["enabled"] and at < start:
            _, at = self.rem.following(r, start-1)
        upcoming = at if at >= stamp else None
        if repeating and r["enabled"] and upcoming is None:
            _, upcoming = self.rem.following(r, stamp-1)
        return dict(name=r["name"], revision=r["revision"], zone=r["zone"], period=r["period"],
                    local=r["local"], at=self._stamp(at), paused=not r["enabled"],
                    deferred=r["change"] == "deferred" and at == r["next_at"],
                    upcoming=self._stamp(upcoming) if r["enabled"] and upcoming is not None else "")

    def adjust(self, data, revision, now):
        require(isinstance(data, dict) and {"id", "action"} <= data.keys() and isinstance(data["id"], str))
        with writing(self.db):
            layout = self._head(revision)
            tid = self.book.resolve(PROJECT, "local:"+data["id"])
            require(tid and self.book.get(PROJECT, tid)["state"]["phase"] == "open")
            rows = self._visible(tid)
            action = data["action"]
            if action == "repeat":
                require(data.keys() == {"id", "action", "local", "zone", "period"})
                zone, period, at = data["zone"], data["period"], minute(data["local"])
                require(zone in ZONES and period in ("daily", "weekly") and 1970 <= int(at[:4]) <= 9998)
                if len(rows) >= 20 or any((r["zone"], r["period"], r["local"]) == (zone, period, at) for r in rows):
                    raise InvalidPlan("周期提醒已存在，或该任务已有 20 个提醒。")
                self.rem.schedule(PROJECT, tid, "cycle:"+uuid4().hex, at, zone, period)
            else:
                require(data.keys() == {"id", "action", "name", "revision"} and type(data["revision"]) is int)
                row = next((r for r in rows if r["name"] == data["name"]), None)
                if not row or row["revision"] != data["revision"]:
                    raise Stale()
                args = PROJECT, tid, row["name"], row["revision"]
                stamp = int(now.timestamp())
                if action == "pause":
                    self.rem.pause(*args)
                elif action == "cancel":
                    self.rem.cancel(*args)
                elif action == "resume":
                    if row["period"] == "once" and row["next_at"] <= stamp:
                        raise InvalidPlan("原提醒已经过时，请选择「10 分钟后恢复」。")
                    self.rem.resume(*args, stamp)
                elif action in ("later", "resume_later"):
                    due = row["next_at"]
                    if row["period"] != "once":
                        due = occurrence(self._time(row, now)["at"], "Asia/Shanghai", "once")
                    at = max(stamp-stamp%60, due)
                    if any(r["name"] != row["name"] and r["next_at"] == at+600 for r in rows):
                        raise InvalidPlan("该时点已有提醒。")
                    if action == "resume_later":
                        require(row["period"] == "once" and row["next_at"] <= stamp)
                        self.rem.resume(*args, stamp, to=at+600)
                    else:
                        self.rem.delay(*args, at+600)
                else:
                    raise ValueError("unknown reminder action")
            return self._commit(now, layout)
