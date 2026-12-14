"""Project subscriptions for the existing #199 sources and W11 ledger. No timer or transport."""
from dataclasses import replace
import json
import re

from .store import digest, encode, reading, writing

EVENTS = {"task": "任务提醒", "progress": "进度汇报", "expiry": "续费到期",
          "reflect": "自问提醒", "pr": "PR 动态", "ci": "CI 状态"}
CHANNELS = {"default": "沿用原通道", "wx": "微信机器人", "ntfy": "ntfy", "sct": "Server酱", "off": "关闭"}
PREFERENCES = """
CREATE TABLE IF NOT EXISTS subscriptions (
 project TEXT PRIMARY KEY, revision INTEGER NOT NULL, routes TEXT NOT NULL, quiet TEXT NOT NULL);
"""
SCHEMA = PREFERENCES + """
CREATE TABLE IF NOT EXISTS notification_routes (
 id TEXT PRIMARY KEY REFERENCES effects(id), route TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS notification_history ON effects(project, kind, touched DESC);
"""


class Conflict(ValueError):
    pass


def _validate(cfg):
    if (not isinstance(cfg, dict) or set(cfg) != {"revision", "routes", "quiet"}
            or type(cfg["revision"]) is not int or cfg["revision"] < 0
            or not isinstance(cfg["routes"], dict) or cfg["routes"].keys() != EVENTS.keys()
            or any(not isinstance(v, str) or v not in CHANNELS for v in cfg["routes"].values())):
        raise ValueError("invalid subscription")
    quiet = cfg["quiet"]
    if quiet is not None and (not isinstance(quiet, list) or len(quiet) != 2 or quiet[0] == quiet[1]
            or not all(isinstance(v, str) and re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", v) for v in quiet)):
        raise ValueError("invalid quiet hours")
    return cfg


def _settings(db, project):
    row = db.execute("SELECT revision,routes,quiet FROM subscriptions WHERE project=?", (project,)).fetchone()
    if not row:
        return dict(revision=0, routes=dict.fromkeys(EVENTS, "default"), quiet=None)
    return _validate(dict(revision=row[0], routes=json.loads(row[1]), quiet=json.loads(row[2])))


def _quiet(interval, now):
    if not interval:
        return False
    start, end = interval
    hour, minute = divmod((int(now) // 60 + 480) % 1440, 60)
    local = f"{hour:02d}:{minute:02d}"
    return start <= local < end if start < end else local >= start or local < end


def event(obj):
    prefix, sep, _ = obj.partition(":")
    return prefix if sep and prefix in EVENTS else "task"


def _access(ops, project, actor):
    if not actor or not project or ops.allowed(actor, project, "read") is not True:
        raise PermissionError("notification read permission required")
    return ops.allowed(actor, project, "manage_notifications") is True


def view(ops, project, actor):
    with reading(ops.db):
        edit = _access(ops, project, actor)
        cfg = _settings(ops.db, project)
        rows = ops.db.execute("""SELECT substr(e.id,1,12),e.object,coalesce(r.route,'default'),
                e.status,e.tries,e.touched FROM effects e LEFT JOIN notification_routes r USING(id)
                WHERE e.project=? AND e.kind='notify' ORDER BY e.touched DESC,e.id LIMIT 50""", (project,))
        history = [dict(ref=key, event=event(obj), route=route, status=status, tries=tries, at=at)
                   for key, obj, route, status, tries, at in rows]
        return dict(settings=cfg, editable=edit, quiet_now=_quiet(cfg["quiet"], ops.clock()), history=history)


def save(ops, project, actor, cfg):
    with writing(ops.db):
        if not _access(ops, project, actor):
            raise PermissionError("notification management permission required")
        _put_settings(ops.db, project, cfg)
        return view(ops, project, actor)


def _put_settings(db, project, cfg):
    if _validate(cfg)["revision"] != _settings(db, project)["revision"]:
        raise Conflict("stale notification settings")
    db.execute("INSERT OR REPLACE INTO subscriptions VALUES(?,?,?,?)",
               (project, cfg["revision"]+1, encode(cfg["routes"]), encode(cfg["quiet"])))


def local_settings(db, project, now, *, change=None):
    """Use the same preferences without instantiating an executor, routes or an outbox."""
    db.execute(PREFERENCES)
    with writing(db) if change is not None else reading(db):
        if change is not None:
            _put_settings(db, project, change)
        cfg = _settings(db, project)
        return dict(settings=cfg, editable=True, quiet_now=_quiet(cfg["quiet"], now), history=[])


def bind(ops, action):
    """The business key never changes with the route. Old intents stay on their original port."""
    old = ops.db.execute("""SELECT coalesce(r.route,'default') FROM effects e
                         LEFT JOIN notification_routes r USING(id) WHERE e.id=?""", (action.key,)).fetchone()
    route = old[0] if old else _settings(ops.db, action.project)["routes"][event(action.object)]
    return replace(action, route=route)


def hold(ops, action):
    cfg = _settings(ops.db, action.project)
    route = cfg["routes"][event(action.object)]
    if route == "off":
        return "disabled"
    if route != action.route:
        return "route-changed"
    if _quiet(cfg["quiet"], ops.clock()):
        return "quiet"


def port_for(ports, action):
    if isinstance(ports, dict):
        return ports.get(action.route)
    return ports if action.route == "default" else None


def panel(data):
    """A live shared page never embeds a reader's configuration or history."""
    from pathlib import Path
    html = Path(__file__).with_name("notifications.html").read_text(encoding="utf8")
    request = """fetch('/__tasks/notifications',cfg ? {method:'POST',headers:{'Content-Type':'application/json'},
         body:JSON.stringify(cfg)} : {cache:'no-store'})"""
    if data is not True and not isinstance(data, dict):
        raise ValueError("expected live view or synthetic snapshot")
    return (html.replace("@@EVENTS@@", json.dumps(EVENTS, ensure_ascii=False))
            .replace("@@CHANNELS@@", json.dumps(CHANNELS, ensure_ascii=False))
            .replace("@@REQUEST@@", request if data is True else "null")
            .replace("@@EXAMPLE@@", "null" if data is True else encode(data).replace("<", "\\u003c")))


def pr_alert(project, repo, number, judgment, at, until, *, eta_state=None):
    """prwatch records the short repository name after handing this occurrence to ALERTS.md."""
    watch = eta_state.get("watch") if isinstance(eta_state, dict) else None
    if not judgment or not judgment[2] or not isinstance(watch, dict):
        return None
    legacy = f"{repo.rsplit('/', 1)[-1]}#{number}".casefold()
    for name, status in watch.items():
        if not isinstance(name, str):
            return None
        if name.casefold() == legacy and (not isinstance(status, str) or status == judgment[0]
                or not re.fullmatch(r"(?:late|stale):[0-9]+|owner:.+", status)):
            return None
    key = f"{repo}#{number}|{judgment[0]}"
    return dict(project=project, event="pr", key=key, active=True, due=at, until=until, detail=judgment[2])


def ci_alert(db, project, worker):
    """One occurrence per open W16 alarm; polling cannot manufacture more notifications."""
    from .health import LABELS
    subject = digest([project, worker])
    row = db.execute("""SELECT a.opened,a.reason,c.snapshot,c.checked FROM alarms a JOIN checks c USING(subject)
                        WHERE a.subject=? AND a.cleared IS NULL""", (subject,)).fetchone()
    if not row:
        return None
    opened, reason, snapshot, checked = row
    report = json.loads(snapshot)
    if (report.get("alert") is not True or (report["project"], report["worker"], report["reason"], report["checked"])
            != (project, worker, reason, checked)):
        return None
    return dict(project=project, event="ci", key=digest([subject, opened]), active=True, due=checked,
                until=min(checked+120, report["next"]), detail=f"{worker} · {LABELS[reason][0]}")


class SourceEvents:
    """The host supplies an already selected occurrence, never a browser-supplied message."""
    def __init__(self, ops, project, actor, kind, read, ports):
        if kind not in EVENTS or kind in ("task", "progress"):
            raise ValueError("use the original task or progress adapter")
        self.ops, self.project, self.actor = ops, project, actor
        self.kind, self.read, self.ports = kind, read, ports

    def _notice(self, key, detail):
        from .actions import Action
        return bind(self.ops, Action(self.project, "notify", self.kind+":"+digest(key),
                                     digest([self.kind, key]), detail))

    def reconcile(self, key, detail):
        """Use the source's original occurrence after cancellation or expiry; never resend it."""
        if self.ops.allowed(self.actor, self.project, "read") is not True:
            return "denied"
        if not isinstance(key, str) or not key.strip():
            return "review"
        try:
            action = self._notice(key, detail)
            if not self.ops.record(action):
                return "review"
        except ValueError:
            return "review"
        port = port_for(self.ports, action)
        if port is None:
            return "unavailable"
        return self.ops._locked_recovery(self.actor, action, None, port, lambda: False)

    def _current(self, key):
        row = self.read(key)
        if (not isinstance(row, dict) or (row.get("project"), row.get("event"), row.get("key"))
                != (self.project, self.kind, key) or row.get("active") is not True
                or type(row.get("due")) is not int or type(row.get("until")) is not int
                or not row["due"] <= self.ops.clock() < row["until"]
                or not isinstance(row.get("detail"), str) or not row["detail"].strip()):
            return None
        return self._notice(key, row["detail"])

    def handle(self, key, *, dry=True):
        ops, actor = self.ops, self.actor
        if ops.allowed(actor, self.project, "read") is not True:
            return "denied"
        if not isinstance(key, str) or not key.strip():
            return "review"
        action = self._current(key)
        if not action:
            return "review"
        try:
            old = ops.record(action)
        except ValueError:
            return "review"
        if old and old["status"] in ("confirmed", "blocked"):
            return old["status"]
        if not old and (reason := hold(ops, action)):
            return reason
        if dry is not False:
            return dict(ops.preview(actor, action), approval=action.expected(actor))
        port = port_for(self.ports, action)
        if port is None:
            return "unavailable"
        if ops.writer is None:
            return "denied"

        def current():
            return ops.allowed(actor, self.project, "read") is True and self._current(key) == action

        if old:
            return ops._locked_recovery(actor, action, action.key, port, current)
        return ops._run(actor, action, action.key, port, current, current)
