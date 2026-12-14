"""Read #199 task/board formats. The caller supplies reviewed source IDs, never title matching."""
from datetime import datetime
import json
import re

from . import notifications
from .store import digest, encode, writing
from .tasks import FINAL, Review, valid_patch

FIELDS = {"assign": "group", "qset": "q", "edits": "edit", "due": "due", "order": "order"}


def _manual(row, manual, aliases, current, last):
    # #199 hashes the source text, but the browser keeps saving under the original projected ID.
    overrides = {}
    for name in (*FIELDS, "done", "remind"):
        mapping = manual.get(name, {})
        if not isinstance(mapping, dict):
            raise Review("invalid #199 control map")
        if name == "order":
            continue
        values = [mapping[k] for k in aliases if k in mapping]
        if values:
            if any(v != values[0] for v in values[1:]):
                raise Review("conflicting controls for renamed task")
            overrides[FIELDS.get(name, name)] = values[0]
    base = row.get("grp", row.get("auto", last.get("group", "other")))
    group = overrides.get("group", base if "assign" in manual else current.get("group", base))
    if not isinstance(group, str):
        raise Review("invalid group")
    order = manual.get("order", {}).get(group, [])
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        raise Review("invalid group order")
    positions = [n for n, k in enumerate(order) if k in aliases]
    if len(positions) > 1:
        raise Review("ambiguous order for renamed task")
    if positions:
        overrides["order"] = positions[0]
    defaults = dict(group=base, order=len(order), edit="", q=row.get("qa", row.get("q", last.get("q", 4))),
                    due=row.get("due", last.get("due", "")))
    valid_patch(defaults)
    done = bool(overrides.pop("done", None)) or row.get("fin") in ("正本已勾", "页面标完成")
    times = overrides.pop("remind", None)
    if isinstance(times, str):
        times = [times]
    if times is not None and (not isinstance(times, list) or len(times) > 20 or
                              not all(isinstance(t, str) and t for t in times)):
        raise Review("invalid reminder list")
    return defaults, overrides, done, times


def _changes(attrs, defaults, overrides, applied, manual, full, last):
    changes = {}
    for name, field in FIELDS.items():
        current = attrs.get(field)
        prior = applied.get(field)
        local = prior is not None and digest(current) != prior
        if field in overrides:
            value = overrides[field]
            if local and digest(value) == prior:
                continue  # An unrelated save must not undo a later internal edit.
            if local and value != current:
                raise Review("conflicting manual edits")
            applied[field] = digest(value)
        elif full and name in manual and prior is not None:
            del applied[field]
            if local:
                continue
            value = defaults[field]
        elif prior is None and field in ("group", "q", "due") and field in last and current == last[field]:
            # Only follow changed source defaults while the value is still automatic.
            value = defaults[field]
        else:
            continue
        if value != current:
            changes[field] = value
    return changes


def import_row(book, reminders, project, source, row, manual, zone="Asia/Shanghai", channel=None, *, sent=None):
    legacy = row.get("id")
    if (not isinstance(legacy, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", legacy)
            or row.get("proj", project) != project or reminders.db is not book.db):
        raise Review("missing legacy ID, wrong project or different ledger")
    if not isinstance(manual, dict) or (sent is not None and not isinstance(sent, dict)):
        raise Review("invalid legacy snapshot or delivery ledger")
    with writing(book.db):
        known = book.resolve(project, source)
        prior = book.get(project, known) if known else {}
        aliases = {legacy} | {s[7:] for s in prior.get("sources", ()) if s.startswith("legacy:")}
        controls = book.db.execute("SELECT defaults,applied,removed FROM legacy_controls WHERE project=? AND task=?",
                                   (project, known)).fetchone()
        last, applied, removed = map(json.loads, controls) if controls else ({"due": prior.get("original_due", "")}, {}, {})
        defaults, overrides, done, times = _manual(row, manual, aliases, prior.get("attrs", {}), last)
        missing = bool(row.get("fin")) and not done
        fields = dict(defaults, **{k: v for k, v in overrides.items() if k != "due"})
        stamp = manual.get("saved")
        key = digest([source, legacy, row["text"], fields, overrides, done, missing, times, stamp])
        old = book.db.execute("SELECT task FROM task_events WHERE project=? AND event=?",
                              (project, "import:"+key)).fetchone()
        if old:
            result = book.get(project, old[0])
        else:
            result = book.ingest(project, "import:"+key, source, row["text"], legacy=legacy, fields=fields)
        task = result["id"]
        if result["state"]["phase"] in FINAL:
            return result
        if old:
            if result["visible"] and sent:
                _times(reminders, result, None, zone, channel, sent)
            return result
        identity = project, task
        previous = book.db.execute("SELECT saved,checksum FROM legacy_reads WHERE project=? AND task=?",
                                   identity).fetchone()
        if stamp is not None:
            if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", stamp):
                raise Review("invalid #199 save time")
            datetime.fromisoformat(stamp)
            checksum = digest(manual)
            if previous and (stamp < previous[0] or (stamp == previous[0] and checksum != previous[1])):
                raise Review("stale or ambiguous #199 snapshot")
            book.db.execute("INSERT OR REPLACE INTO legacy_reads VALUES(?,?,?,?)", (*identity, stamp, checksum))
            if times is None and "remind" in manual:
                times = []
        elif previous and (overrides or times is not None or aliases.intersection(manual.get("done", {}))):
            raise Review("unversioned manual changes after a dated snapshot")
        full = stamp is not None and (not previous or stamp > previous[0])
        generation = result["state"]["generation"]
        if (done or missing) and result["state"]["phase"] == "held":
            # A legacy save cannot impersonate the holder. Reconcile before any more sends.
            return book.apply(project, task, "status:"+key, result["rev"], "missing", "import", generation, 0)
        changes = _changes(result["attrs"], defaults, overrides, applied, manual, full, last if controls else {})
        if changes:
            result = book.apply(project, task, "manual:"+key, result["rev"], "edit", "import", generation, 0,
                                changes=changes)
        if done or missing:
            result = book.apply(project, task, "status:"+key, result["rev"], "finish" if done else "missing",
                                "import", generation, 0, evidence="legacy:"+legacy)
        elif result["visible"]:
            _times(reminders, result, times, zone, channel, sent or {}, removed if full else None)
        book.db.execute("INSERT OR REPLACE INTO legacy_controls VALUES(?,?,?,?,?)",
                        (*identity, encode(defaults), encode(applied), encode(removed)))
        return result


def _times(reminders, item, times, zone, channel, sent, removed=None):
    key = item["project"], item["id"]
    current = list(reminders.db.execute("""SELECT name,local,revision,enabled FROM reminders
                                         WHERE project=? AND task=? AND name LIKE 'manual:%'""", key))
    aliases = [s[7:] for s in item["sources"] if s.startswith("legacy:")]
    ids = {r["local"]: r["name"] for r in current}
    if len(ids) != len(current):
        raise Review("duplicate historical reminder times")
    if times is not None:
        # The array index changes on reorder. Reuse each original time's slot instead.
        index = 0
        names = set(ids.values())
        for value in dict.fromkeys(times):
            if value not in ids:
                while f"manual:{index}" in names:
                    index += 1
                name = f"manual:{index}"
                reminders.schedule(*key, name, value, zone, channel=channel)
                ids[value] = name
                names.add(name)
            elif removed is not None and ids[value] in removed:
                name = ids[value]
                revision = removed.pop(name)
                r = reminders.get(*key, name)
                if r["revision"] == revision and r["change"] == "cancelled":
                    reminders.schedule(*key, name, value, zone, channel=channel, expected=revision)
        for r in current:
            if r["local"] not in times and (r["enabled"] or reminders.get(*key, r["name"])["change"] == "paused"):
                revision = reminders.cancel(*key, r["name"], r["revision"])
                if removed is not None and r["enabled"]:
                    removed[r["name"]] = revision
    for value, name in ids.items():
        if any(legacy+"|"+value in sent for legacy in aliases):
            reminders.legacy_sent(*key, name)


def legacy_row(item):
    attrs = item["attrs"]
    # #199 truncates task keys at 20 in groups-state. Keep the full ID in the book.
    return dict(id=item["legacy"] or item["id"][:20], stable_id=item["id"], text=attrs.get("edit") or item["title"],
                proj=item["project"], q=attrs.get("q", 4), grp=attrs.get("group", "other"),
                due=attrs.get("due", ""), fin={"done": "已完成", "cancelled": "已取消"}.get(item["state"]["phase"], ""),
                sources=item["sources"], order=attrs.get("order", 0), plan=attrs.get("plan", ""),
                status=item["state"]["phase"] if item["visible"] else "需对账")


def adapt_notice_selector(kind, source):
    """Extract only #199's selectors; never run the original file readers, outbox or senders."""
    from textwrap import dedent, indent
    pins = {"expiry": "ed37c54d8b04b28a4c58242584c01095a8cc81487a4ab201ea67aa1562febc30",
            "reflect": "1e54f8e85d48e1f621da9a2dec4a0964de527bb46183691acd64e62e233d8cb8"}
    if digest(source.encode()) != pins.get(kind):
        raise Review("unrecognized #199 notification source")
    header = """import datetime as dt
def select(project, items, sent, at, until):
    if not isinstance(sent, dict) or not isinstance(items, list):
        raise ValueError("source and original delivery register required")
    now = dt.datetime.fromtimestamp(at, dt.timezone.utc) + dt.timedelta(hours=8)
    today = now.date()
    output = {}
    def add(key, text):
        if key in output:
            raise ValueError("ambiguous occurrence")
        if key not in sent:
            output[key] = dict(project=project, event=%r, key=key, active=True, due=at, until=until, detail=text)
""" % kind
    if kind == "expiry":
        code = source[source.index("hits = []"):source.index("if not hits:")]
        return header + "    st = sent\n" + indent(code, "    ") + """    for left, it, key in hits:
        add(key, it['name'] + ' · 到期时间 ' + it['due'])
    return output
"""
    code = dedent(source[source.index("    if '--slot'"):source.index("    i = Q.index")])
    return header + "    Q, a = items, []\n" + indent(code, "    ") + """    if sum(x['slot']==q['slot'] for x in Q)!=1:
        raise ValueError("ambiguous question slot")
    add(today.isoformat()+'|'+q['slot'], '自问 · '+q['slot']+' · '+q['q'])
    return output
"""


def adapt_task_remind(source):
    """Keep the pinned #199 due-window selector, but never its direct send or unverified outbox writer."""
    if digest(source.encode()) != "1680ebcd891b0ce733a30aaa479b18f731e903bf41821ed58203824292d3eef4":
        raise Review("unrecognized #199 task timer")
    selector = source[source.index("hits = []"):source.index("if not hits:")]
    # Shift only the window and sort time. The original tid|w still identifies the old outbox entry.
    selector = selector.replace("dt.datetime.fromisoformat(w)",
                                "beijing(shifted[tid, w]) if (tid, w) in shifted else dt.datetime.fromisoformat(w)")
    return '''import datetime as dt, sys
if "runnorm_timer" not in globals() or sys.argv[1:] not in ([], ["--dry"]):
    raise SystemExit("requires a bound #199 timer and optionally --dry")
def beijing(at):
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)
st, sent, shifted = runnorm_timer.selection()
now = beijing(runnorm_timer.ops.clock())
''' + selector + '''keys = dict.fromkeys(k for _, _, k in sorted(hits))
results = [runnorm_timer.handle(k, dry="--dry" in sys.argv) for k in keys]
'''


class TaskTimer:
    """Trusted host binding for the original timer. A projected row can veto, never authorize, a send."""
    def __init__(self, reminders, ops, actor, project, read, port):
        if reminders.db is not ops.db:
            raise Review("timer and writer require one ledger")
        self.rem, self.ops, self.actor, self.project = reminders, ops, actor, project
        self.read, self.port = read, port

    def snapshot(self):
        if self.ops.allowed(self.actor, self.project, "read") is not True:
            raise PermissionError("no timer read authority")
        manual, rows, sent = self.read()
        if (not isinstance(manual, dict) or not isinstance(manual.get("remind"), dict)
                or not isinstance(rows, list) or not isinstance(sent, dict)):
            raise Review("incomplete #199 timer inputs")
        return manual, rows, sent

    def selection(self):
        manual, _, sent = self.snapshot()
        # Drive the lookup by alias: scanning all aliases per changed time is quadratic.
        rows = self.rem.db.execute("""SELECT a.source, r.local, r.next_at FROM aliases a
            CROSS JOIN reminder_changes c USING(project,task)
            JOIN reminders r USING(project,task,name,revision)
            WHERE a.project=? AND c.due=r.next_at AND c.kind IN ('deferred','resumed')
            AND r.enabled=1 AND r.name LIKE 'manual:%' AND r.period='once'
            AND r.zone='Asia/Shanghai' AND a.source GLOB 'legacy:*'""", (self.project,))
        return manual, sent, {(source[7:], local): at for source, local, at in rows}

    def _notice(self, item, slot, channel):
        from .actions import Action
        detail = encode(dict(text=legacy_row(item)["text"], channel=channel, at=slot[-1]))
        return notifications.bind(self.ops, Action(self.project, "notify", item["id"], digest(slot), detail))

    def reconcile(self):
        """Read back pending timer receipts even after a rename, completion or the 48-hour window."""
        if self.ops.allowed(self.actor, self.project, "read") is not True:
            raise PermissionError("no receipt read authority")
        results = {}
        db = self.rem.db
        for row in db.execute("""SELECT project,task,name,revision,due FROM slots
            WHERE project=? AND name LIKE 'manual:%' AND status='unknown'""", (self.project,)).fetchall():
            slot = tuple(row)
            # A slot with unknown delivery cannot be rescheduled, so its channel is still bound.
            channel = self.rem.get(*slot[:3])["channel"]
            for snapshot, checksum in db.execute("""SELECT snapshot,checksum FROM task_events
                    WHERE project=? AND task=? ORDER BY rev DESC""", slot[:2]):
                item = json.loads(snapshot)
                if digest(item) != checksum or (item["project"], item["id"]) != slot[:2]:
                    raise Review("damaged task history")
                action = self._notice(item, slot, channel)
                try:
                    record = self.ops.record(action)
                except ValueError:
                    continue  # Newer text cannot replace the exact content bound to this intent.
                # No ticket: this path may confirm the old effect, never send or retry.
                results[action.key] = (self.ops.recover_send(self.actor, action, None, self.port, self.rem, slot)
                                       if record else "review")
                break
            else:
                results[digest(slot)] = "review"
        return results

    def _match(self, key):
        try:
            legacy, local = key.split("|")
            book, project = self.rem.book, self.project
            task = book.resolve(project, "legacy:"+legacy)
            if not task:
                return None
            manual, rows, sent = self.snapshot()
            item = book.get(project, task)
            aliases = {s[7:] for s in item["sources"] if s.startswith("legacy:")}
            saved = book.db.execute("SELECT checksum FROM legacy_reads WHERE project=? AND task=?",
                                    (project, task)).fetchone()
            times = manual["remind"].get(legacy, [])
            if (not saved or saved[0] != digest(manual) or not item["visible"]
                    or item["state"]["phase"] in FINAL or local not in (times if isinstance(times, list) else [times])
                    or any(manual.get("done", {}).get(i) or i+"|"+local in sent for i in aliases)):
                return None
            row, = [r for r in rows if r["id"] in aliases]
            if (row["proj"] != project or row.get("fin")
                    or row["text"] not in (item["title"], legacy_row(item)["text"])):
                return None
            (name,), = book.db.execute("""SELECT name FROM reminders WHERE project=? AND task=? AND name LIKE 'manual:%'
                                        AND local=? AND zone='Asia/Shanghai' AND period='once' AND enabled=1""",
                                       (project, task, local))
            view = self.rem.preview(project, task, name, self.ops.clock())
            if view["state"] not in ("due", "queued", "unknown"):
                return None
            action = self._notice(item, view["slot"], view["channel"])
            return action, view["slot"], view["state"]
        except (LookupError, ValueError, TypeError, AttributeError, OSError):
            return None

    def handle(self, key, *, dry):
        match = self._match(key)
        if not match:
            return "review"
        action, slot, state = match
        if state != "unknown" and (reason := notifications.hold(self.ops, action)):
            return reason
        if dry is not False:
            return dict(self.ops.preview(self.actor, action), approval=action.expected(self.actor))
        if self.ops.writer is None:
            return "denied"

        def current():
            observed = self._match(key)
            return observed is not None and observed[:2] == (action, slot)

        if state == "due":
            if notifications.port_for(self.port, action) is None:
                return "unavailable"
            if not self.ops.permitted(self.actor, action, action.key):
                return "denied"
            queued = self.rem.queue(*slot[:3], self.ops.clock())
            if queued["state"] != "queued" or queued["slot"] != slot:
                return "review"
        if state == "unknown":
            try:
                if not self.ops.record(action):
                    return "review"
            except ValueError:
                return "review"
        send = self.ops.recover_send if state == "unknown" else self.ops.send
        return send(self.actor, action, action.key, self.port, self.rem, slot, source_current=current)
