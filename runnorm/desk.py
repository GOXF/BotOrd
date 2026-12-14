"""The #199 task editor backed by a private Book. No delivery ports or shared ledgers."""
from datetime import date, datetime, timedelta, timezone
import json
import re
from uuid import uuid4

from .reminders import Reminders
from .store import encode, reading, writing
from .tasks import Book, Review

BJ = timezone(timedelta(hours=8))
PROJECT = "本机"
LAYOUT = ("groups", "names", "order", "gorder", "showdone")
MAPS = ("assign", "edits", "due", "remind", "done", "qset")
EMPTY = dict(groups=[], names={}, order={}, gorder=[], showdone=False)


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
        require(isinstance(stamp, str) and len(stamp) == 16 and
                datetime.fromisoformat(stamp).isoformat(" ", timespec="minutes") == stamp)


class Desk:
    def __init__(self, db):
        self.db = db
        self.book = Book(db)
        self.rem = Reminders(self.book)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS local_page (
            id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, saved TEXT, layout TEXT);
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

    def read(self):
        with reading(self.db):
            rev, saved, layout = self.db.execute("SELECT revision,saved,layout FROM local_page").fetchone()
            state = dict(json.loads(layout), **{k: {} for k in MAPS})
            cards = []
            tasks = {t["legacy"]: t for t in self.book.all(PROJECT)}
            for key, added, q in self.db.execute("SELECT * FROM local_cards ORDER BY rowid DESC"):
                task = tasks[key]
                a = task["attrs"]
                cards.append(dict(id=key, text=task["title"], full=task["title"], proj=PROJECT,
                                  q=q, qa=q, auto="other", due=task["original_due"], added=added))
                for name, attr, base in (("qset", "q", q), ("due", "due", task["original_due"]),
                                         ("edits", "edit", ""), ("assign", "group", "other")):
                    if a.get(attr, base) != base:
                        state[name][key] = a[attr]
                if task["state"]["phase"] == "done":
                    state["done"][key] = a["evidence"]
            keys = {t["id"]: k for k, t in tasks.items()}
            for tid, at in self.db.execute("""SELECT task,local FROM reminders WHERE project=?
                    AND enabled=1 AND channel IS NULL ORDER BY next_at""", (PROJECT,)):
                state["remind"].setdefault(keys[tid], []).append(at)
            return dict(tasks=cards, state=state, saved=saved, revision=rev)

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
            before = self.read()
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
        times = set(state["remind"].get(k, []))
        for name, at, rev, enabled in self.db.execute(
                "SELECT name,local,revision,enabled FROM reminders WHERE project=? AND task=?",
                (PROJECT, tid)).fetchall():
            if enabled and at not in times:
                self.rem.cancel(PROJECT, tid, name, rev)
            elif at in times:
                times.remove(at)
                if not enabled:
                    self.rem.schedule(PROJECT, tid, name, at, "Asia/Shanghai", expected=rev)
        for at in sorted(times):
            self.rem.schedule(PROJECT, tid, "local:"+at, at, "Asia/Shanghai")
