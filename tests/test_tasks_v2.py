"""W07/H01/H02: durable events, racing owners, late receipts, DST, cancellations and #199."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.legacy import import_row, legacy_row
from runnorm.reminders import Reminders, occurrence
from runnorm.store import open_store
from runnorm.tasks import Book, Review


def refused(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except (ValueError, LookupError, PermissionError):
        return
    raise AssertionError("unverified action accepted")


def legacy_updates(path):
    first = dict(id="before", proj="p", text="First", grp="auto", q=3, due="2026-12-01")
    a, b, c = ["2026-11-30T0%d:00" % n for n in (7, 8, 9)]
    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "p", "todo:1"
        refused(import_row, *args, dict(first, proj="other"), {})
        refused(import_row, *args, first, {"remind": {"before": [a, "invalid"]}})
        assert not book.all("p") and not db.execute("SELECT 1 FROM reminders").fetchone()
        manual = dict(edits={"before": "人工"}, qset={"before": 2}, due={"before": "2026-12-05"},
                      remind={"before": [a, b, b]})
        sent = {"before|"+a: "2026-11-30 07:03"}
        task = import_row(*args, first, manual, channel="stub", sent=sent)
        assert task["original_due"] == first["due"] and task["attrs"]["due"] == "2026-12-05"
        tid = task["id"]
        key = "p", tid
        assert db.execute("SELECT count(*) FROM reminders").fetchone()[0] == 2
        early = rem.get(*key, "manual:0")["next_at"]
        queued = rem.queue(*key, "manual:1", early+3600)["slot"]
        prior = rem.queue(*key, "manual:0", early)
        assert prior["state"] == "recorded" and not prior["last"]
        assert not rem.reserve(prior["slot"], early)
        renamed = dict(first, id="after", text="Changed")
        change = dict(qset={"after": 1}, edits={"after": "人工更新"}, remind={"after": [c, a]})
        saved = import_row(*args, renamed, change, channel="stub", sent=sent)
        assert not rem.reserve(queued, early+3600)
        assert (saved["id"], saved["legacy"], saved["attrs"]["q"], saved["attrs"]["edit"]) == (
            tid, "before", 1, "人工更新")
        assert saved["attrs"]["due"] == "2026-12-05"
        assert book.resolve("p", "legacy:after") == tid
        assert import_row(*args, first, manual, channel="stub", sent=sent) == saved
        assert rem.preview(*key, "manual:0", early)["state"] == "recorded"
        assert rem.preview(*key, "manual:1", early)["state"] == "cancelled"
        assert rem.get(*key, "manual:2")["local"] == c
        assert book.rebuild("p") == [saved]
        assert not db.execute("SELECT 1 FROM slots WHERE status='delivered'").fetchone()
        stopped = import_row(*args, renamed, {"remind": {"after": []}}, channel="stub", sent=sent)
        assert rem.preview(*key, "manual:2", early+7200)["state"] == "cancelled"
        assert import_row(*args, renamed, change, channel="stub", sent=sent) == stopped
        assert rem.preview(*key, "manual:2", early+7200)["state"] == "cancelled"
        late = "2026-12-01T10:00"
        changed = {"remind": {"after": [late]}}
        import_row(*args, renamed, changed, channel="stub", sent={})
        paused = rem.pause(*key, "manual:3", 1)
        import_row(*args, renamed, changed, channel="stub", sent={"before|"+late: "outbox"})
        assert rem.preview(*key, "manual:3", early)["state"] == "recorded"
        refused(rem.resume, *key, "manual:3", paused, early)


def reminder_controls(path):
    db = open_store(path)
    book = Book(db)
    rem = Reminders(book)
    tid = book.ingest("p", "init", "todo:1", "Follow-up", fields={"plan": "2026-11-01"})["id"]
    key = "p", tid, "daily"
    rem.schedule(*key, "2026-11-01T01:30", "America/New_York", "daily", "stub")
    at = rem.get(*key)["next_at"]
    old = rem.queue(*key, at)["slot"]
    paused = rem.pause(*key, 1)
    assert paused == 2 and not rem.reserve(old, at)
    refused(rem.pause, *key, 1)
    db.close()
    db = open_store(path)
    book = Book(db)
    rem = Reminders(book)
    assert rem.queue(*key, at+3600)["state"] == "paused"
    refused(rem.resume, *key, True, at)
    rev = rem.resume(*key, paused, at+3600)
    assert rev == 3 and rem.get(*key)["next_at"] == at+25*3600
    assert rem.queue(*key, at+3600)["state"] == "future"
    next_at = at+25*3600
    rev = rem.delay(*key, rev, next_at+300)
    assert rem.preview(*key, next_at)["deferred"]
    new = rem.queue(*key, next_at+300)["slot"]
    assert rem.reserve(new, next_at+300)
    refused(rem.delay, *key, rev, next_at+400)
    assert rem.confirm(new, "receipt-internal", next_at+301)
    view = rem.preview(*key, next_at+302)
    assert view["state"] == "future" and not view["deferred"]
    assert view["last"]["at"] == next_at+300 and "receipt-internal" not in str(view)
    due = view["at"]
    queued = rem.queue(*key, due)["slot"]
    assert rem.queue(*key, due+48*3600)["state"] == "missed"
    assert not rem.reserve(queued, due+48*3600)
    assert rem.get(*key)["next_at"] > due+48*3600
    rev = rem.cancel(*key, rev)
    assert rem.preview(*key, due)["state"] == "cancelled"
    refused(rem.resume, *key, rev, due)
    refused(rem.cancel, *key, rev-1)
    single = "p", tid, "once"
    rem.schedule(*single, "2026-11-01T05:30", "UTC", channel="stub")
    paused = rem.pause(*single, 1)
    refused(rem.resume, *single, paused, at+1)
    rev = rem.resume(*single, paused, at+1, to=at+100)
    slot = rem.queue(*single, at+100)["slot"]
    book.apply("p", tid, "new-plan", 1, "edit", "planner", 0, at+100,
               changes={"plan": "2026-11-02", "confirmed": True, "deferral": "move"})
    assert not rem.reserve(slot, at+100) and rem.preview(*single, at+100)["state"] == "stopped"
    refused(rem.resume, *single, rev, at+100)
    db.close()


def exercise(tmp):
    path = tmp / "tasks.db"
    db = open_store(path)
    book = Book(db)
    reminders = Reminders(book)
    first = dict(id="old", text="First", q=2, due="2026-05-01", grp="auto")
    state = dict(assign={"old": "chosen"}, order={"chosen": ["older", "old"]}, qset={"old": 1},
                 edits={"old": "Manual"}, remind={"old": ["2026-04-28T09:00", "2026-04-29T18:10"]})
    item = import_row(book, reminders, "p", "issue:1", first, state, channel="fake")
    assert import_row(book, reminders, "p", "issue:1", first, state, channel="fake") == item
    tid = item["id"]
    assert book.resolve("p", "legacy:old") == tid
    refused(book.ingest, "p", "second", "issue:2", "First")
    refused(book.ingest, "p", "second", "issue:2", "Different", legacy="old")
    renamed = book.ingest("p", "rename", "issue:1", "New name", legacy="new")
    assert renamed["id"] == tid and renamed["attrs"] == item["attrs"]
    assert book.resolve("p", "legacy:new") == tid
    assert book.resolve("p", "legacy:old") == tid and not book.resolve("other", "legacy:new")
    old = legacy_row(renamed)
    assert old["id"] == "old"
    assert (old["text"], old["order"], old["q"], old["grp"], old["due"]) == ("Manual", 1, 1, "chosen", "2026-05-01")
    planned = book.apply("p", tid, "plan", 2, "edit", "owner", 0, 1,
                         changes=dict(plan="2026-04-29", priority=2, minutes=45, capacity=70, depends=[],
                                      deferral="waiting", commitment="first", confirmed=True))
    assert planned["original_due"] == "2026-05-01"
    barrier = threading.Barrier(2)
    def race(actor):
        conn = open_store(path)
        other = Book(conn)
        barrier.wait()
        try:
            return other.apply("p", tid, "claim:"+actor, 3, "claim", actor, 0, 2, until=30)
        except Review:
            return None
        finally:
            conn.close()
    with ThreadPoolExecutor(2) as pool:
        winners = [i for i in pool.map(race, ("A", "B")) if i]
    assert len(winners) == 1
    holder = winners[0]["state"]["holder"]
    refused(book.apply, "p", tid, "early", 4, "take", "C", 1, 20, until=90, confirm=True)
    refused(book.apply, "p", tid, "expired", 4, "take", "C", 1, 35, until=90, confirm=True)
    book.apply("p", tid, "contact", 4, "contact", "C", 1, 36, evidence="note/1")
    refused(book.apply, "p", tid, "unconfirmed", 5, "take", "C", 1, 38, until=90)
    taken = book.apply("p", tid, "confirmed", 5, "take", "C", 1, 40, until=90, confirm=True)
    assert taken["state"]["attempt"] == 1 and taken["state"]["generation"] == 2
    refused(book.apply, "p", tid, "release", 6, "release", holder, 1, 42)
    refused(book.apply, "p", tid, "release", 6, "release", holder, 2, 42)
    r = ("p", tid, "manual:0")
    at = reminders.get(*r)["next_at"]
    slot = reminders.queue(*r, at)["slot"]
    assert reminders.delay(*r, 1, at+300) == 2
    assert not reminders.reserve(slot, at)
    db.close()
    db = open_store(path)
    book = Book(db)
    reminders = Reminders(book)
    assert book.rebuild("p") == [taken]
    assert reminders.preview(*r, at)["state"] == "future"
    now = at+300
    key = reminders.queue(*r, now)["slot"]
    assert reminders.preview(*r, now)["state"] == "queued"
    assert reminders.reserve(key, now) and not reminders.reserve(key, now)
    assert reminders.confirm(key, "receipt", now)
    assert not reminders.confirm(key, "receipt", now)
    refused(reminders.confirm, key, "another", now)
    r2 = ("p", tid, "manual:1")
    later = reminders.get(*r2)["next_at"]
    queued = reminders.queue(*r2, later)["slot"]
    done = book.apply("p", tid, "done", 6, "finish", "C", 2, 60, evidence="proof")
    assert not reminders.reserve(queued, later)
    assert not reminders.get(*r2)["enabled"]
    refused(book.apply, "p", tid, "late", 7, "edit", "C", 3, 75, changes={"q": 2})
    assert book.rebuild("p") == [done]
    assert book.ingest("p", "late-source", "issue:1", "older")["title"] == "New name"
    b = book.ingest("p", "source2", "issue:2", "DST")
    dst = ("p", b["id"], "daily")
    reminders.schedule(*dst, "2026-11-01T01:30", "America/New_York", "daily", "stub")
    due = reminders.get(*dst)["next_at"]
    assert due == occurrence("2026-11-01T05:30", "UTC", "once")
    k = reminders.queue(*dst, due)["slot"]
    assert reminders.reserve(k, due)
    assert reminders.confirm(k, "first-fold", due)
    assert reminders.preview(*dst, due+3600)["state"] == "future"
    assert reminders.get(*dst)["next_at"] == due + 25*3600
    book.apply("p", b["id"], "missing", 1, "missing", "import", 0, 100)
    assert reminders.queue(*dst, due+25*3600)["state"] == "reconcile"
    c = book.ingest("p", "third", "issue:3", "no-channel")
    no_channel = ("p", c["id"], "ping")
    reminders.schedule(*no_channel, "2026-01-01T12:10", "Asia/Shanghai")
    assert reminders.queue(*no_channel, now)["state"] == "unarranged"
    old_done = import_row(book, reminders, "p", "legacy-task", dict(first, id="z", text="old done"),
                          {"done": {"z": "yes"}, "remind": {"z": ["2026-01-01T10:00"]}})
    assert old_done["state"]["phase"] == "done"
    refused(reminders.get, "p", old_done["id"], "manual:0")
    db.close()
    print("W07: 2 claimants → 1 owner; stale release denied; event rebuild; 2 old IDs; DST +25h; done stops slots")


def legacy_state(path):
    """A renamed #199 row still uses the projected key when the original browser saves it."""
    first = dict(id="old", proj="p", text="Before", auto="auto", q=3, due="2026-01-10")
    second = dict(first, id="middle", text="Middle")
    third = dict(first, id="new", text="After")
    a, b = "2026-01-03T08:00", "2026-01-03T09:00"

    def save(n, **values):
        data = dict(assign={}, order={}, qset={}, edits={}, due={}, done={}, remind={},
                    saved="2026-01-01 07:00:%02d" % n)
        data.update(values)
        return data

    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "p", "todo:1"
        initial = save(1, remind={"old": [a]})
        item = import_row(*args, first, initial, channel="stub")
        key = "p", item["id"]
        when = rem.get(*key, "manual:0")["next_at"]
        queued = rem.queue(*key, "manual:0", when)["slot"]
        import_row(*args, second, initial, channel="stub")
        update = save(2, assign={"old": "chosen"}, order={"chosen": ["other", "old"]},
                      qset={"middle": 1}, edits={"middle": "Manual"}, remind={"middle": [b]})
        changed = import_row(*args, third, update, channel="stub")
        assert changed["id"] == key[1] and changed["legacy"] == "old"
        assert legacy_row(changed)["text"] == "Manual"
        assert tuple(changed["attrs"][k] for k in ("group", "order", "q")) == ("chosen", 1, 1)
        assert not rem.reserve(queued, when)
        assert rem.get(*key, "manual:1")["local"] == b
        assert rem.queue(*key, "manual:1", when+3600)["state"] == "queued"
        for conflicting in ({"edits": {"old": "A", "new": "B"}}, {"remind": {"middle": [a], "new": [b]}},
                            {"order": {"auto": ["old", "new"]}}):
            refused(import_row, *args, third, save(3, **conflicting))
            assert book.get(*key) == changed
        old = rem.preview(*key, "manual:1", when+3600)["slot"]
        done = import_row(*args, third, save(4, done={"old": "2026-01-01 07:00"}, remind={"old": [b]}))
        assert done["state"]["phase"] == "done" and not rem.reserve(old, when+3600)
        assert rem.preview(*key, "manual:1", when+3600)["state"] == "stopped"
        assert book.rebuild("p") == [done]
        assert import_row(*args, third, update) == done

    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "q", "todo:1"
        row = dict(first, proj="q", qa=3, q=1)
        initial = save(1, assign={"old": "chosen"}, order={"chosen": ["first", "old"]}, qset={"old": 1},
                       edits={"old": "Overlay"}, due={"old": "2026-01-17"}, remind={"old": [a]})
        obj = import_row(*args, row, initial, channel="stub")
        key = "q", obj["id"]
        assert obj["attrs"]["edit"] == "Overlay"
        partial = import_row(*args, row, {"saved": save(2)["saved"]})
        assert partial["attrs"] == obj["attrs"]
        # The old tasks.json only has id, proj, text. Absence is not a new default.
        thin = {k: row[k] for k in ("id", "proj", "text")}
        cleared = import_row(*args, thin, save(3))
        assert tuple(cleared["attrs"][k] for k in ("group", "order", "q", "edit", "due")) == (
            "auto", 0, 3, "", first["due"])
        assert cleared["original_due"] == first["due"]
        changed = import_row(*args, row, save(4, edits={"old": "Second"}))
        book.apply(*key, "manual:local", changed["rev"], "edit", "planner", 0, 1, changes={"edit": "Local"})
        assert import_row(*args, row, save(5, edits={"old": "Second"}))["attrs"]["edit"] == "Local"
        refused(import_row, *args, row, save(6, edits={"old": "Conflict"}))
        assert import_row(*args, row, save(7))["attrs"]["edit"] == "Local"

    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "r", "todo:1"
        row = dict(first, proj="r")
        obj = import_row(*args, row, save(1, remind={"old": [a, b]}), channel="stub")
        key = "r", obj["id"]
        slot = rem.queue(*key, "manual:0", when)["slot"]
        rem.cancel(*key, "manual:1", 1)  # A local cancellation is not a #199 deletion.
        import_row(*args, row, save(2), channel="stub")
        assert rem.preview(*key, "manual:0", when)["state"] == "cancelled"
    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        args = book, rem, "r", "todo:1"
        again = save(3, remind={"old": [a, b]})
        import_row(*args, row, again, channel="stub")
        assert rem.preview(*key, "manual:0", when)["state"] == "due"
        assert rem.preview(*key, "manual:1", when)["state"] == "cancelled"
        assert not rem.reserve(slot, when)
        fresh = rem.queue(*key, "manual:0", when)["slot"]
        assert fresh != slot and rem.reserve(fresh, when)
        rem.confirm(fresh, "receipt", when)
        import_row(*args, row, save(4), channel="stub")
        import_row(*args, row, save(5, remind={"old": [a]}), channel="stub")
        assert rem.preview(*key, "manual:0", when)["state"] == "delivered"

        # A late outbox record while removed must also suppress a later re-add, even after restart.
        args = book, rem, "s", "todo:1"
        row = dict(first, proj="s")
        initial = save(1, remind={"old": [a]})
        obj = import_row(*args, row, initial, channel="stub")
        key = "s", obj["id"]
        import_row(*args, row, save(2), channel="stub")
        import_row(*args, row, save(2), channel="stub", sent={"old|"+a: "outbox"})
        assert rem.preview(*key, "manual:0", when)["state"] == "recorded"
    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        import_row(book, rem, "s", "todo:1", row, save(3, remind={"old": [a]}), channel="stub")
        assert rem.queue(*key, "manual:0", when)["state"] == "recorded"

        args = book, rem, "held", "todo:1"
        obj = import_row(*args, dict(first, proj="held"), initial, channel="stub")
        key = "held", obj["id"]
        owner = book.apply(*key, "claim", obj["rev"], "claim", "holder", 0, 1, until=when+1)
        slot = rem.queue(*key, "manual:0", when)["slot"]
        pending = import_row(*args, dict(second, proj="held"), save(2, done={"old": "2026-01-01 07:00"}))
        assert pending["state"] == owner["state"] and not pending["visible"]
        assert rem.preview(*key, "manual:0", when)["state"] == "reconcile" and not rem.reserve(slot, when)


def changed_defaults(path):
    with closing(open_store(path)) as db:
        book = Book(db)
        rem = Reminders(book)
        def change(n, **extra):
            source = dict(id=f"key{n}", text=f"Task {n}", grp=f"auto{n}", q=n, due=f"2026-01-0{n}")
            state = dict(saved=f"2026-01-01 01:02:0{n}", **extra)
            return import_row(book, rem, "p", "todo:1", source, state)
        first = change(1)
        second = change(2)
        assert second["id"] == first["id"] and second["original_due"] == "2026-01-01"
        assert [second["attrs"][k] for k in ("q", "group", "due")] == [2, "auto2", "2026-01-02"]
        book.apply("p", second["id"], "manual", second["rev"], "edit", "owner", 0, 1,
                   changes={"q": 4, "group": "Local", "due": "2026-01-25"})
        third = change(3)
        assert [third["attrs"][k] for k in ("q", "group", "due")] == [4, "Local", "2026-01-25"]
        assert third["original_due"] == "2026-01-01" and book.rebuild("p") == [third]


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp))
        changed_defaults(Path(tmp) / "changed.db")
        print("W07: new source defaults follow renames, local choices and original deadline survive")
        legacy_state(Path(tmp) / "snapshots.db")
        print("W07: #199 stable aliases, complete resets, explicit reschedule, no stale reservation")
        legacy_updates(Path(tmp) / "legacy.db")
        print("W07: atomic #199 imports, human edits and rename, outbox != proof, no replay")
        reminder_controls(Path(tmp) / 'controls.db')
        print('W07: pause/restart/resume, skipped DST fold, 48h expiry, receipts, cancellation and plan revision')
