"""Local-only #199 subscriptions, single-writer decisions and private receipt projections."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.demo import sample_rules
from runnorm.actions import Action, Actions
from runnorm.console import overlay
from runnorm.legacy import TaskTimer, import_row
from runnorm.notifications import EVENTS, SourceEvents, save, view
from runnorm.preview import original
from runnorm.releases import Releases
from runnorm.store import encode, open_store
from test_actions_v2 import Stub
from test_cutover_v2 import Lab
from test_tasks_v2 import refused
from test_work import Port, approve, bind


def configure(lab, quiet=None, **routes):
    cfg = view(lab.ops, "p", "owner")["settings"]
    cfg["routes"].update(routes)
    return save(lab.ops, "p", "owner", dict(cfg, quiet=quiet))


def settings(lab):
    assert not view(lab.ops, "p", "owner")["editable"]
    cfg = view(lab.ops, "p", "owner")["settings"]
    assert cfg == dict(revision=0, quiet=None, routes=dict.fromkeys(EVENTS, "default"))
    refused(save, lab.ops, "p", "owner", cfg)
    refused(view, lab.ops, "other", "owner")
    refused(view, lab.ops, "p", "another")
    lab.grants.add("manage_notifications")
    for bad in (dict(quiet=[]), dict(quiet=["10:00", "10:00"]), dict(quiet=["24:00", "07:30"]),
                dict(quiet=["9:00", "10:00"]), dict(quiet=True), dict(revision=True), dict(routes={}),
                dict(routes=dict(cfg["routes"], task="url")), dict(routes=dict(cfg["routes"], extra="wx")),
                dict(actor="owner"), dict(quiet=["20:00", None])):
        refused(save, lab.ops, "p", "owner", dict(cfg, **bad))
    assert view(lab.ops, "p", "owner")["settings"] == cfg
    with closing(open_store(lab.path)) as db:
        other = Actions(db, lab.tickets.get, lab.ops.allowed, lambda: lab.now)
        stale = view(other, "p", "owner")["settings"]
        saved = configure(lab, ["22:00", "10:00"], task="ntfy")
        assert saved["quiet_now"] and saved["settings"]["revision"] == 1
        refused(save, other, "p", "owner", stale)
        assert view(other, "p", "owner") == saved
    start = lab.now
    for minute, quiet in [(29, True), (30, False), (749, False), (750, True), (870, True), (1470, False)]:
        lab.now = start+minute*60
        assert view(lab.ops, "p", "owner")["quiet_now"] is quiet
    lab.now = start
    assert configure(lab, ["09:30", "09:31"])["quiet_now"]
    lab.now += 60
    assert not view(lab.ops, "p", "owner")["quiet_now"]
    page = original()
    live = overlay(page, notices=True)
    assert live.count('id="rn-notices"') == 1 and live.count("fetch('/__tasks/notifications'") == 1
    assert live.index('<section id="flow">') < live.index('id="rn-notices"') < live.index('class="hs-ch"')
    assert overlay(page) == page and "rn-notices" not in page
    refused(overlay, live, notices=True)
    refused(overlay, page.replace("<h2>推送明细</h2>", ""), notices=True)


def grant(lab, proposal):
    assert proposal["status"] == "preview"
    lab.tickets[proposal["id"]] = dict(proposal["approval"], expires=4102444800)


def task(lab):
    state = dict(saved="2026-01-03 09:00:00", remind={"x": ["2026-01-03T09:30"]})
    row = dict(id="x", proj="p", text="private synthetic note")
    item = import_row(lab.book, lab.rem, "p", "todo:8", row, state, channel="original")
    lab.pilot.register("owner", lab.plan)
    lab.grants.add("manage_notifications")
    ports = {"default": Stub(), "ntfy": Stub(), "wx": Stub()}
    key = "x|2026-01-03T09:30"

    def timer(channels):
        return TaskTimer(lab.rem, lab.pilot.writer("old", 0), "owner", "p", lambda: (state, [row], {}), channels)

    before = timer(ports).handle(key, dry=True)
    assert "route" not in before["approval"]
    grant(lab, before)
    configure(lab, task="off")
    assert timer(ports).handle(key, dry=False) == "disabled"
    configure(lab, ["22:00", "10:00"], task="ntfy")
    assert timer(ports).handle(key, dry=False) == "quiet"
    assert not lab.db.execute("SELECT 1 FROM slots").fetchone() and not lab.pilot.pending()
    assert not view(lab.ops, "p", "owner")["history"]
    lab.db.close()
    lab.connect()
    lab.now += 1800
    assert timer(ports["default"]).handle(key, dry=False) == "unavailable"
    assert timer(ports).handle(key, dry=False) == "denied"  # Old ticket is for the default port.
    proposal = timer(ports).handle(key, dry=True)
    assert proposal["id"] == before["id"] and proposal["approval"]["route"] == "ntfy"
    grant(lab, proposal)
    lab.db.execute("""CREATE TRIGGER stop_route BEFORE INSERT ON notification_routes
                      BEGIN SELECT RAISE(ABORT,'fixture'); END""")
    try:
        timer(ports).handle(key, dry=False)
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("missing atomicity failure")
    assert not lab.db.execute("SELECT 1 FROM effects").fetchone() and not ports["ntfy"].calls
    lab.db.execute("DROP TRIGGER stop_route")
    ports["ntfy"].mode = "queued"
    assert timer(ports).handle(key, dry=False) == "queued"
    record, = view(lab.ops, "p", "owner")["history"]
    assert record["route"] == "ntfy" and record["status"] == "queued" and record["event"] == "task"
    assert "private synthetic" not in encode(record) and "ack-" not in encode(record)
    configure(lab, ["09:00", "11:00"], task="wx")
    lab.db.close()
    lab.connect()
    lab.grants.remove("notify")
    k = proposal["id"]
    assert timer({"wx": ports["wx"]}).reconcile() == {k: "unavailable"}
    ports["ntfy"].results[k]["state"] = "confirmed"
    assert timer(ports).reconcile() == {k: "confirmed"} and timer(ports).reconcile() == {}
    assert timer(ports).handle(key, dry=False) == "review"
    assert lab.rem.preview("p", item["id"], "manual:0", lab.now)["state"] == "delivered"
    latest, = view(lab.ops, "p", "owner")["history"]
    assert latest == dict(record, status="confirmed") and not lab.pilot.pending()
    assert [len(p.calls) for p in ports.values()] == [0, 1, 0]


def progress(lab):
    rules = Releases(lab.db)
    rules.publish(sample_rules(lab.path.with_suffix(".rules")), 1)
    rules.register("agent", "p")
    rules.assign("agent", "t", ["workflow"], "running")
    rules.sync("agent", 0)
    rules.acknowledge("agent", 1, "loaded", 1)
    rules.acknowledge("agent", 1, "verified", 2)
    lab.pilot.register("owner", lab.plan)
    lab.grants.add("manage_notifications")
    work = bind(lab)
    token = work.start("p", "t", "agent", "a", 0, "approved-original")
    args = ("p", "t", "a", token, work.current("p", "t"))
    assert work.tick(*args, 1800)["due"] == [1800]
    ports = {"default": Port(), "sct": Port()}
    configure(lab, progress="off")
    assert work.deliver(*args, 1800, 1800, ports) == "disabled"
    configure(lab, ["09:00", "10:00"], progress="sct")
    assert work.deliver(*args, 1800, 1800, ports) == "quiet"
    assert not any(p.reads for p in ports.values())
    lab.now += 1800
    assert approve(work, lab, 1800, "a").route == "sct"
    assert work.deliver(*args, 1800, 1800, ports["default"]) == "unavailable"
    ports["sct"].drop = True
    assert work.deliver(*args, 1800, 1800, ports) == "unknown"
    configure(lab, progress="off")
    ports["sct"].drop = False
    work.finish("p", "t", "a", token)
    assert list(work.reconcile("owner", "p", ports).values()) == ["delivered"]
    assert not ports["default"].sent and len(ports["sct"].sent) == 1
    row, = view(lab.ops, "p", "owner")["history"]
    assert (row["event"], row["route"], row["status"]) == ("progress", "sct", "confirmed")


def sources(lab):
    lab.pilot.register("owner", lab.plan)
    lab.grants.add("manage_notifications")
    ports = {"default": Stub(), "wx": Stub(), "ntfy": Stub(), "sct": Stub()}
    routes = dict(expiry="wx", reflect="ntfy", ci="sct", pr="default")
    configure(lab, **routes)
    ops = lab.pilot.writer("old", 0)
    for kind in ("task", "progress", "anything"):
        refused(SourceEvents, ops, "p", "owner", kind, None, ports)
    for kind, route in routes.items():
        key = "same-opaque-occurrence"
        data = dict(project="p", event=kind, key=key, active=True, due=lab.now, until=lab.now+60, detail="private")
        current = deepcopy(data)
        source = SourceEvents(ops, "p", "owner", kind, lambda _: current, ports)
        for bad in (dict(project="other"), dict(event="task"), dict(key="wrong"), dict(active=False),
                    dict(due=True), dict(until=lab.now), dict(due=lab.now+1), dict(detail="")):
            current = dict(data, **bad)
            assert source.handle(key, dry=False) == "review"
        current = data
        proposal = source.handle(key)
        assert source.handle(key, dry=False) == "denied"
        grant(lab, proposal)
        port = ports[route]
        port.mode = "queued"
        assert source.handle(key, dry=False) == "queued"
        port.results[proposal["id"]]["state"] = "confirmed"
        data["active"] = False
        assert source.handle(key, dry=False) == "review"
        assert source.reconcile(key, data["detail"]) == "confirmed"
        data["active"] = True
        assert source.handle(key, dry=False) == "confirmed" and len(port.calls) == 1
        data["detail"] = "changed"
        assert source.handle(key, dry=False) == "review"
    history = view(lab.ops, "p", "owner")["history"]
    assert len(history) == 4 and {r["event"]: r["route"] for r in history} == routes
    assert all(r["status"] == "confirmed" for r in history)
    assert "private" not in encode(history) and "ack-" not in encode(history)
    # Revoke on the last permit read; no port call after the preference changed.
    original = ops.reader
    def revoke(ticket):
        if lab.db.execute("SELECT 1 FROM effects WHERE id=?", (ticket,)).fetchone():
            configure(lab, ci="off")
        return original(ticket)
    ops.reader = revoke
    current = dict(data, event="ci", key="late")
    source = SourceEvents(ops, "p", "owner", "ci", lambda _: current, ports)
    grant(lab, source.handle("late"))
    assert source.handle("late", dry=False) == "blocked" and len(ports["sct"].calls) == 1
    assert not lab.pilot.pending()


def retry(lab):
    lab.pilot.register("owner", lab.plan)
    lab.grants.add("manage_notifications")
    ports = {"default": Stub(), "wx": Stub(), "ntfy": Stub()}
    configure(lab, expiry="wx")
    data = dict(project="p", event="expiry", key="renewal", active=True,
                detail="synthetic renewal", due=lab.now, until=lab.now+3600)
    source = SourceEvents(lab.pilot.writer("old", 0), "p", "owner", "expiry", lambda _: data, ports)
    proposal = source.handle(data["key"])
    grant(lab, proposal)
    original = ports["wx"]
    original.mode = "failed"
    def send():
        return source.handle(data["key"], dry=False)
    assert send() == "failed"
    original.results[proposal["id"]].update(applied=False, retryable=True, attempt=1)
    lab.now += 61
    configure(lab, ["09:00", "10:00"], expiry="wx")
    assert send() == "quiet"
    configure(lab, expiry="ntfy")
    assert send() == "route-changed"
    assert source.reconcile("renewal", "different message") == "review"
    assert len(original.calls) == 1 and not ports["ntfy"].calls
    configure(lab, expiry="wx")
    original.mode = "confirmed"
    assert send() == send() == "confirmed"
    row, = view(lab.ops, "p", "owner")["history"]
    assert row["tries"] == 2 and row["status"] == "confirmed" and len(original.calls) == 2
    assert not ports["default"].calls and not ports["ntfy"].calls


def original_sources(lab):
    import runpy
    from unittest.mock import patch
    from inventory import snapshot, CONSOLE
    from runnorm.health import Monitor
    from runnorm.legacy import adapt_notice_selector
    from runnorm.notifications import ci_alert, pr_alert
    import prwatch

    lab.pilot.register("owner", lab.plan)
    ops = lab.pilot.writer("old", 0)
    port = Stub()
    now = lab.now
    with snapshot(CONSOLE) as archive:
        for kind, file, items, expected in (
                ("expiry", "expiry_remind.py", [
                    dict(name="renew", type="域名", due="2026-02-02"),
                    dict(name="skip", type="site", due="2026-02-02")], "renew|2026-02-02|30"),
                ("reflect", "reflect_push.py", [dict(slot="11:00", q="A"), dict(slot="13:30", q="B")],
                 "2026-01-03|11:00")):
            raw = archive.read("console/src/"+file).decode()
            refused(adapt_notice_selector, kind, raw+"\n")
            code = adapt_notice_selector(kind, raw)
            assert not any(word in code for word in ("subprocess", "ssh", "urllib", "open(", "analysis"))
            path = lab.path.parent / file
            path.write_text(code, encoding="utf8")
            select = runpy.run_path(str(path))["select"]
            sent = {}
            def read(key):
                return select("p", items, sent, now, now+60).get(key)
            assert list(select("p", items, sent, now, now+60)) == [expected]
            refused(select, "p", items+items, sent, now, now+60)
            host = SourceEvents(ops, "p", "owner", kind, read, port)
            grant(lab, host.handle(expected))
            sent[expected] = "outbox"
            assert host.handle(expected, dry=False) == "review"
            sent.clear()
            assert host.handle(expected, dry=False) == "confirmed"

    pr = dict(number=7, isDraft=True, createdAt=now-3600, commits=dict(nodes=[]), author=dict(login="fixture"),
              url="https://example.invalid/7", body="负责：tool/fixture · 预计 2026-01-03 10:00 北京")
    state = {"watch": {}}

    def pull(_):
        return pr_alert("p", "example/demo", 7, prwatch.judge(pr, now, int), now, now+60, eta_state=state)

    key = pull(None)["key"]
    host = SourceEvents(ops, "p", "owner", "pr", pull, port)
    grant(lab, host.handle(key))
    alerts, comments = [], []
    with patch.object(prwatch, "prs", return_value=[("demo", pr)]), patch.object(prwatch, "alert", alerts.append):
        prwatch.step(state, now, None, lambda *a: comments.append(a), lambda *a: None, "example", int)
    assert len(comments) == len(alerts) == 1
    recorded = state
    for state in (recorded, None, {}, {"watch": []}, {"watch": {"Demo#7": recorded["watch"]["demo#7"]}},
                  {"watch": {"demo#7": None}}, {"watch": {"demo#7": "unknown"}}):
        assert host.handle(key, dry=False) == "review" and len(port.calls) == 2
    state = {"watch": {"demo#7": "stale:1"}}
    assert host.handle(key, dry=False) == "confirmed"
    pr["isDraft"] = False
    assert host.handle(key, dry=False) == "review"

    pr.update(isDraft=True, createdAt=now-4000)
    changed = pull(None)["key"]
    assert changed != key
    grant(lab, host.handle(changed))
    original_reader = ops.reader

    def registered(ticket):
        state["watch"]["demo#7"] = prwatch.judge(pr, now, int)[0]
        return original_reader(ticket)

    ops.reader = registered
    assert host.handle(changed, dry=False) == "blocked" and len(port.calls) == 3
    ops.reader = original_reader

    monitor = Monitor(lab.db)
    def ci(_):
        return ci_alert(lab.db, "p", "worker")
    def alarm(at):
        signals = dict(heartbeat=at, executor=at, progress=at, pressure=False, computing=False)
        return monitor.check("p", "worker", dict(at=at, sched=dict(at=at-181)), signals, at)
    assert ci(None) is None
    assert alarm(now)["alert"] and ci_alert(lab.db, "other", "worker") is None
    host = SourceEvents(ops, "p", "owner", "ci", ci, port)
    key = ci(None)["key"]
    grant(lab, host.handle(key))
    assert host.handle(key, dry=False) == "confirmed"
    lab.now += 5
    assert alarm(lab.now)["alert"] and ci(None)["key"] == key
    assert host.handle(key, dry=False) == "confirmed" and len(port.calls) == 4
    lab.now += 121
    assert host.handle(key, dry=False) == "review"


def legacy_history(lab):
    for n in range(60):
        lab.db.execute("INSERT INTO effects VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (str(n), "p", "notify", "progress:old", "digest", "confirmed", "private", 1, n, ""))
    for project, kind in (("other", "notify"), ("p", "create")):
        lab.db.execute("INSERT INTO effects VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (project, project, kind, "other", "digest", "confirmed", "private", 1, 100, ""))
    rows = view(lab.ops, "p", "owner")["history"]
    assert len(rows) == 50 and rows[0]["at"] == 59 and rows[-1]["at"] == 10
    assert all(x["event"] == "progress" and x["route"] == "default" for x in rows)
    assert "private" not in encode(rows)
    refused(Action, "p", "create", "id", "v", "details", route="ntfy")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        for exercise in (settings, task, progress, sources, retry, original_sources, legacy_history):
            lab = Lab(Path(tmp)/(exercise.__name__+".db"), "notify")
            try:
                exercise(lab)
                print(exercise.__name__, "OK")
            finally:
                lab.db.close()
    print("Six events; original stores and guards; no network or real deliveries")
