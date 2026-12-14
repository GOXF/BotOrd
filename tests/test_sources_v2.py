"""W10/G03: #199 keyword parser plus explicit project and PR identity; no side effects."""
import runpy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "baseline"), str(ROOT / "tests")]
from inventory import snapshot, CONSOLE
from test_tasks_v2 import refused
from runnorm.sources import Sources, library
from runnorm.tasks import Book
from runnorm.store import open_store
from runnorm.reminders import Reminders


def exercise(tmp):
    public = library()
    assert "teamai-cli" in public and all("skipped" in r and "license" in r and "version" in r for r in public.values())
    with snapshot(CONSOLE) as archive:
        archive.extract("console/src/todo_close.py", tmp)
    keywords = runpy.run_path(str(tmp / "console/src/todo_close.py"))["keywords"]
    db = open_store(tmp / "sources.db")
    book = Book(db)
    rem = Reminders(book)
    both = Sources(book, ["north", "south"])
    north = Sources(book, ["north"])
    for p in ("north", "south"):
        both.register(p, "demo/"+p, "v7", "review only", "group overrides")
    ref = sorted(public)[0]
    link = dict(ticket="T-1", pr="P-1", test="case-3")
    for p in ("north", "south"):
        assert both.adopt(p, "1", ref, "adapter", **link)
        assert not both.adopt(p, "1", ref, "adapter", **link)
    both.adopt("north", "2", ref, "writer", ticket="T-1", pr="P-1", test="", omitted="not licensed")
    assert len(both.search(ref=ref)) == 3 and len(north.search(ref=ref)) == 2
    refused(north.search, "south")
    refused(north.adopt, "south", "3", ref, "new", **link)
    before = both.search(project="north")
    both.rebuild("north")
    assert before == both.search(project="north")
    rows = both.search(ref=ref)
    assert all(x["state"] == "current" and not x["review"] for x in rows)
    assert [x["omitted"] for x in before] == ["", "not licensed"]
    assert len({x["revision"] for x in rows}) == 1
    fields = dict(owner="A", due="2026-01-05", blocked="pending", next="verify")
    task = north.ingest("north", "task1", "todo:1", "修正过期提醒", fields=fields)["id"]
    for i, source in enumerate(("issue:1", "promise:1", "audit:1", "pr:demo/north#8")):
        north.ingest("north", f"related:{i}", source, "同一承诺", link=task)
    refused(north.ingest, "north", "wrong", "pr:demo/south#8", "other", link=task)
    assert len(book.all("north")) == 1
    rem.schedule("north", task, "a", "2026-01-01T09:30", "Asia/Shanghai", channel="test")
    repo = {"full_name": "demo/north"}
    pr = dict(number=8, merged=True, base=dict(repo=repo), merge_commit_sha="a"*40,
              body="关闭待办：修正过期提醒")
    def settle(verified=True, **changes):
        return north.settle("north", dict(repository=repo, action="closed", pull_request=dict(pr, **changes)),
                            verified, keywords, 100)
    assert settle(False) == settle(merged=False) == settle(merge_commit_sha=None) == "read-only"
    assert settle(body="可能已完成") == settle(body="关闭待办：无匹配") == settle(number=88) == "review"
    child = north.split("north", task, "child", "a", "修正另一项")
    assert settle(body="关闭待办：修正") == "review"
    assert settle() == "settled" and settle() == "already-settled"
    assert not rem.get("north", task, "a")["enabled"]
    row = book.get("north", task)
    book.apply("north", task, "reopen", row["rev"], "reopen", "reviewer", row["state"]["generation"], 200, confirm=True)
    assert settle() == "already-settled" and book.get("north", task)["state"]["phase"] == "open"
    assert child["attrs"]["commitment"] == task
    for status in ("failed", "unknown", "confirmed", "failed"):
        north.record_external("north", "todo:1", status, "proof" if status == "confirmed" else "")
    assert db.execute("SELECT status FROM source_checks").fetchone()[0] == "confirmed"
    assert len(book.rebuild("north")) == 2
    db.close()
    print("W10/G03:", len(public), "local references, impact isolation; 5 sources → 1 task; unique merge only")


class CloseLab:
    """Use real bytes and an exclusive backup, never an installed hook or external service."""
    def __init__(self, root, script):
        import hashlib
        from test_cutover_v2 import Lab
        root.mkdir()
        self.lab = lab = Lab(root/"close.db", "writeback")
        self.script, self.file, self.backup = script, root/"p.md", root/"backup.md"
        self.before = "标题\r\n- [ ] test\r\n* [ ] other\n".encode()
        self.after = "标题\r\n- [x] test（2026-01-03 北京 · PR #8 合并）\r\n* [ ] other\n".encode()
        self.file.write_bytes(self.before)
        alias = hashlib.sha1(b"p|test").hexdigest()[:10]
        lab.book.ingest("p", "doc", "todo:7", "test", legacy=alias)
        repo = dict(full_name="example/demo")
        pr = dict(number=8, merged=True, base=dict(repo=repo), merge_commit_sha="a"*40,
                  merged_at="2026-01-02T23:00:00Z", body="关闭待办：test")
        self.payload = dict(repository=repo, action="closed", pull_request=pr)
        self.remote, self.calls, self.reads, self.receipts = self.payload, [], [], {}
        self.crash = False
        Sources(lab.book, ["p"]).register("p", "example/demo", "v1", "controlled", "")
        lab.pilot.register("owner", lab.plan)
        self.bind()

    def bind(self, *, writer=True):
        from runnorm.sources import TodoClose
        lab = self.lab
        ops = lab.pilot.writer("old", 0) if writer else lab.ops
        self.close = TodoClose(Sources(lab.book, ["p"]), ops, "owner", "p", self.read, self)
        self.run = runpy.run_path(str(self.script), init_globals={"runnorm_close": self.close})["run"]

    def read(self, repo, number):
        assert (repo, number) == ("example/demo", 8)
        return self.remote, self.file.read_bytes()

    def replace(self, key, project, before, after):
        from runnorm.store import digest
        from test_cutover_v2 import Crash
        assert project == "p" and before == self.file.read_bytes() == self.before and after == self.after
        self.calls.append(key)
        with self.backup.open("xb") as f:
            f.write(before)
        self.file.write_bytes(after)
        receipt = dict(key=key, state="confirmed", proof="verified", backup=digest(before), updated=digest(after))
        self.receipts[key] = receipt
        if self.crash:
            raise Crash
        return receipt

    def lookup(self, key):
        self.reads.append(key)
        return self.receipts.get(key)

    def approve(self):
        before = self.lab.db.total_changes
        proposal = self.run(self.payload)
        assert proposal["status"] == "preview" and self.lab.db.total_changes == before and not self.calls
        self.lab.tickets[proposal["id"]] = dict(proposal["approval"], expires=4102444800)
        return proposal["id"]


def callback(tmp):
    import json
    from types import SimpleNamespace
    from unittest.mock import patch
    from runnorm.sources import adapt_todo_close
    from test_cutover_v2 import Crash
    with snapshot(CONSOLE) as archive:
        raw = archive.read("console/src/todo_close.py").decode()
        gen = runpy.run_path(archive.extract("console/src/gen.py", tmp))["tasks"].__globals__
    code = adapt_todo_close(raw)
    refused(adapt_todo_close, raw + "\n")
    refused(adapt_todo_close, code)
    assert all(word not in code for word in ("subprocess", "ssh", "open(", "os.remove", "md_path", "push("))
    path = tmp/"guarded.py"
    path.write_text(code, encoding="utf8")
    fixture = CloseLab(tmp/"guard", path)
    lab, event = fixture.lab, fixture.payload
    pr = event["pull_request"]

    def send(**changes):
        return fixture.run(dict(event, pull_request=dict(pr, **changes)), dry=False)

    try:
        (tmp/"projects").mkdir()
        (tmp/"projects/p.md").write_bytes(fixture.before)
        (tmp/"ops-tasks.json").write_bytes(b"[]")
        gen.update(D=str(tmp), OPS=str(tmp))
        with patch.dict(sys.modules, ghmark=SimpleNamespace(mark=lambda _: None)), patch.object(sys, "path", sys.path[:]):
            gen["tasks"]([])
        task, = json.loads((tmp/"tasks.json").read_bytes())
        assert task["proj"] == "p" and lab.book.resolve("p", "legacy:"+task["id"]) == lab.tid
        assert send(merged=False) == send(merge_commit_sha="bad") == send(base={}) == "read-only"
        assert send(number=9) == "review"
        assert fixture.run(dict(event, number=9), dry=False) == "read-only"
        assert send(body="```\n关闭待办：test\n```") == "review"
        for invalid in ("2026-1-2T23:00:00Z", "9999-12-31T23:00:00Z"):
            fixture.remote = dict(event, pull_request=dict(pr, merged_at=invalid))
            assert send(merged_at=invalid) == "review"
        fixture.remote = event
        assert send() == "denied"
        key = fixture.approve()
        from runnorm.actions import Action
        from runnorm.store import digest, encode
        data = encode(dict(rev=lab.book.get("p", lab.tid)["rev"], before=digest(fixture.before),
                           after=digest(fixture.after)))
        action = Action("p", "writeback", "todo-close:"+lab.tid, "settle:pr:example/demo#8:"+"a"*40, data)
        assert key == action.key and fixture.close.ops.permitted("owner", action, key)
        assert fixture.close.ops.execute("owner", action, key, fixture, current=lambda: True) == "denied"
        assert not fixture.close.ops.record(action)
        assert send(body="仅提示") == send(body="关闭待办：test\n关闭待办：other") == "review"
        fixture.remote = dict(event, pull_request=dict(pr, merge_commit_sha="f"*40))
        assert send() == "review"
        fixture.remote = event
        fixture.file.write_bytes(fixture.before+b"- [ ] test-again\n")
        assert send() == "review"
        fixture.file.write_bytes(fixture.before.replace(b"test", b"test-new"))
        assert send() == "review"
        fixture.file.write_bytes(fixture.before)
        fixture.bind(writer=False)
        assert send() == "denied"
        fixture.bind()
        lab.grants.remove("writeback")
        assert send() == "denied" and not lab.db.execute("SELECT * FROM effects").fetchone()
        lab.grants.add("writeback")

        def revoke(ticket):
            if lab.db.execute("SELECT 1 FROM effects").fetchone():
                fixture.file.write_bytes(fixture.before+b"later\n")
            return lab.tickets.get(ticket)

        fixture.close.ops.reader = revoke
        assert send() == "blocked" and not lab.pilot.pending()
        assert not fixture.calls and not fixture.backup.exists() and fixture.file.read_bytes().endswith(b"later\n")
        assert lab.book.get("p", lab.tid)["state"]["phase"] == "open"
        assert lab.db.execute("SELECT status FROM effects WHERE id=?", (key,)).fetchone()[0] == "blocked"
    finally:
        lab.db.close()

    fixture = CloseLab(tmp/"atomic", path)
    lab, event = fixture.lab, fixture.payload
    pr = event["pull_request"]
    try:
        fixture.approve()
        with patch.object(fixture.close.src, "record_external", side_effect=Crash):
            try:
                send()
            except Crash:
                pass
            else:
                raise AssertionError("missing fault at reservation")
        assert not lab.pilot.pending() and not fixture.calls
        assert not lab.db.execute("SELECT 1 FROM todo_intents").fetchone()

        def final_read(*args):
            if lab.db.execute("SELECT 1 FROM effects").fetchone():
                row = lab.book.get("p", lab.tid)
                lab.book.apply("p", lab.tid, "later", row["rev"], "edit", "owner", 0, lab.now,
                               changes={"edit": "changed in final read"})
            return fixture.read(*args)
        fixture.close.read = final_read
        assert send() == "blocked" and not fixture.calls and not lab.pilot.pending()
    finally:
        lab.db.close()

    for mode in ("stable", "interrupted", "edited", "projection"):
        fixture = CloseLab(tmp/mode, path)
        lab, event = fixture.lab, fixture.payload
        pr = event["pull_request"]
        try:
            key = fixture.approve()
            fixture.crash = mode in ("interrupted", "edited")
            if mode == "projection":
                with patch.object(fixture.close, "_project", side_effect=Crash):
                    try:
                        send()
                    except Crash:
                        assert lab.pilot.pending() == ["projection"]
                    else:
                        raise AssertionError("missing interruption after durable receipt")
                lab.db.close()
                lab.connect()
                fixture.bind(writer=False)
                assert fixture.close.reconcile() == {key: "confirmed"} and not fixture.reads
            elif fixture.crash:
                try:
                    send()
                except Crash:
                    assert key in lab.pilot.pending()
                else:
                    raise AssertionError("no crash between writeback and receipt")
                lab.db.close()
                lab.connect()
                lab.grants.remove("writeback")
                fixture.bind(writer=False)
                fixture.remote = None
                lab.grants.remove("read")
                refused(fixture.close.reconcile)
                lab.grants.add("read")
                if mode == "edited":
                    row = lab.book.get("p", lab.tid)
                    lab.book.apply("p", lab.tid, "change", row["rev"], "edit", "owner", 0, lab.now,
                                   changes={"edit": "newer"})
                    assert fixture.close.reconcile() == {key: "review"}
                    assert lab.pilot.pending() and lab.book.get("p", lab.tid)["state"]["phase"] == "open"
                    assert fixture.calls == [key]
                    continue
                action, status = fixture.close._stored("settle:pr:example/demo#8:"+"a"*40)
                assert status == "unknown" and action.key == key
                assert lab.ops.reconcile(action, fixture) == "denied"
                assert lab.ops.recover("owner", action, key, fixture, lambda: True) == "denied"
                assert not fixture.reads
                receipt = fixture.receipts[key]
                fixture.receipts[key] = dict(receipt, backup="bad")
                assert fixture.close.reconcile() == {key: "unknown"} and lab.pilot.pending()
                lab.now += 61
                fixture.receipts[key] = receipt
                assert fixture.close.reconcile() == {key: "confirmed"}
                assert fixture.close.reconcile() == {} and fixture.reads == [key, key]
            else:
                assert send() == "confirmed"
            assert fixture.file.read_bytes() == fixture.after and fixture.backup.read_bytes() == fixture.before
            assert lab.book.get("p", lab.tid)["state"]["phase"] == "done"
            assert not lab.pilot.pending() and not lab.rem.get("p", lab.tid, "manual:0")["enabled"]
            row = lab.book.rebuild("p")[0]
            lab.book.apply("p", lab.tid, "reopen", row["rev"], "reopen", "owner",
                           row["state"]["generation"], lab.now, confirm=True)
            assert send() == "confirmed" and fixture.calls == [key]
            assert lab.book.get("p", lab.tid)["state"]["phase"] == "open"
        finally:
            lab.db.close()
    print("W10/W11/W17: pinned #199 close, exact source, backup and receipt, restart, no replay or notification")


def historical_catalog(tmp):
    from contextlib import closing
    from unittest.mock import patch
    import json
    from runnorm import sources
    from runnorm.store import encode

    history = sources.historical_library()
    assert len(history) == 28 and {r["type"] for r in history.values()} == {"文章", "项目", "工具"}
    assert all(set(r) == {"title", "tags", "license", "seen", "type", "status", "revision", "version"}
               and r["version"] == f"{CONSOLE}:references/items/{slug}.md" for slug, r in history.items())
    assert all(word not in encode(history) for word in ("server:", "http:", "https:"))
    ref = "teamai-cli"
    assert history[ref]["seen"] == "2026-12-11" and history[ref]["revision"] != library()[ref]["revision"]
    proof = dict(ticket="T", pr="P", test="C")
    with closing(open_store(tmp/"past.db")) as db:
        src = Sources(Book(db), ["p", "q"])
        for p in ("p", "q"):
            src.register(p, "demo/"+p, "v1", "read", "")
        args = "p", "1", ref, "reader"
        assert src.adopt(*args, historical=True, **proof)
        assert not src.adopt(*args, historical=True, **proof)
        refused(src.adopt, *args, **proof)
        refused(src.adopt, *args, historical="false", **proof)
        refused(src.adopt, "p", "2", "botark", "reader", **proof)
        assert src.adopt("q", "2", "botark", "reader", historical=True, **proof)
        assert src.adopt("q", "3", "botark", "writer", historical=True, ticket="T", pr="P", test="", omitted="scope")
        old, = src.search(project="p")
        assert old["version"] == history[ref]["version"] and old["state"] == "changed" and old["review"]
        prior = src.search(ref="botark")
        assert [(x["state"], x["review"]) for x in prior] == [("unknown", True), ("unknown", False)]
        assert not Sources(src.book, ["p"]).search(ref="botark")
        # A saved adoption from the old edition has no historical flag.
        item = {k: v for k, v in prior[0].items() if k not in ("state", "review", "project", "historical")}
        db.execute("UPDATE adoption_events SET record=? WHERE project='q' AND event='2'", (encode(item),))
        src.rebuild("q")
        assert src.search(ref="botark")[0]["state"] == "unknown"
        assert src.adopt("p", "4", ref, "reader", **proof)
        refused(src.adopt, "p", "5", ref, "reader", historical=True, **proof)
        current, = src.search(project="p")
        assert current["state"] == "current" and current["revision"] == library()[ref]["revision"]
        altered = tmp/"changed.json"
        with patch.object(sources, "HISTORY", altered):
            for raw in (None, b"{}", b"\xff"):
                if raw is not None:
                    altered.write_bytes(raw)
                refused(sources.historical_library)
                refused(src.adopt, "q", "6", "botark", "other", historical=True, **proof)
                assert not src.adopt(*args, historical=True, **proof)
                assert src.search(project="p") == [current]
                assert all(x["state"] == "unknown" for x in src.search(project="q"))
        src.rebuild("p")
        assert src.search(project="p") == [current]
        assert json.loads(db.execute("SELECT record FROM adoption_events WHERE project='p' AND event='1'").fetchone()[0])[
            "revision"] == history[ref]["revision"]
    print("W10: 28 pinned #199 citations, legacy evidence not withdrawn, explicit handback never replaces active version")


def catalog_changes(tmp):
    from contextlib import closing
    from unittest.mock import patch
    from runnorm import sources

    root = tmp / "references"
    items, index = root/"items", root/"README.md"
    items.mkdir(parents=True)
    index.write_text("# synthetic\n", encoding="utf-8")
    md = items / "sample.md"
    body = sources.reflib.template("sample", "Sample", "https://example.invalid/demo", tags="local")

    def reindex():
        sources.reflib.write_index(sources.reflib.load(items), index)

    md.write_text(body.replace("snapshot: ", "snapshot: https://example.invalid/v1"), encoding="utf-8")
    reindex()
    with patch.object(sources, "ROOT", tmp), closing(open_store(tmp / "catalog.db")) as db:
        assert set(library()) == {"sample"}
        book = Book(db)
        src = Sources(book, ["p", "q"])
        args = "p", "one", "sample", "parser"
        proof = dict(ticket="T1", pr="P1", test="readback")
        for project in ("p", "q"):
            src.register(project, "demo/"+project, "v1", "local", "")
            assert src.adopt(project, *args[1:], **proof)
        src.adopt("q", "two", "sample", "ui", ticket="T1", pr="P1", test="", omitted="not needed")
        old, = src.search(project="p")
        assert old["state"] == "current" and old["version"].endswith("/v1")
        md.write_text(body.replace("snapshot: ", "snapshot: https://example.invalid/v2"), encoding="utf-8")
        reindex()
        rows = src.search(ref="sample")
        assert all(x["state"] == "changed" for x in rows)
        assert [(x["project"], x["point"], x["test"]) for x in rows if x["review"]] == [
            ("p", "parser", "readback"), ("q", "parser", "readback")]
        assert rows[-1]["omitted"] == "not needed" and not rows[-1]["review"]
        assert not Sources(book, ["p"]).adopt(*args, **proof)
        refused(src.adopt, *args, **dict(proof, pr="different"))
        assert src.adopt("p", "new", "sample", "parser", **proof)
        assert not src.adopt(*args, **proof)
        current, = src.search(project="p")
        assert current["version"].endswith("/v2") and not current["review"]
        for path in (md, index):
            original = path.read_bytes()
            path.write_bytes(b"\xff")
            assert all(x["state"] == "unknown" for x in src.search())
            assert not src.adopt(*args, **proof)
            refused(src.adopt, "p", "invalid", "sample", "bad", **proof)
            refused(src.adopt, *args, **dict(proof, test="different"))
            path.write_bytes(original)
            assert src.search(project="p") == [current]
        md.rename(root/"absent.md")
        assert all(x["state"] == "unknown" for x in src.search())
        refused(src.adopt, "p", "gap", "sample", "bad", **proof)
        reindex()
        assert all(x["state"] == "withdrawn" for x in src.search())
        refused(src.adopt, "p", "newer", "sample", "bad", **proof)
        root.rename(tmp/"disconnected")
        assert not src.adopt(*args, **proof)
        assert all(x["state"] == "unknown" and x["review"] == (not x["omitted"]) for x in src.search())
        assert db.execute("SELECT count(*) FROM adoption_events").fetchone()[0] == 4
        (tmp/"disconnected").rename(root)
        (root/"absent.md").rename(md)
        reindex()
        src.rebuild("p")
        assert src.search(project="p") == [current]
        assert src.search(project="q") == rows[1:]
    print("W10: current catalog, revision and withdrawal, inaccessible != removed, replay keeps original evidence")


def consumer_audit(tmp):
    import json
    import subprocess
    from runnorm.sources import consumer_report

    project = "PRIVATE-project"
    row = dict(repo="fixture/north", version="v7", scope="PRIVATE-scope", customization="", owner="PRIVATE-owner")
    roster = {project: row}
    ok = dict(projects=1, matched=1, gaps={}, approved=False)
    assert consumer_report([project], roster, roster) == ok
    assert consumer_report([], {}, {})["gaps"] == {"A01": 1}
    assert consumer_report([project], {}, {})["gaps"] == {"A02": 1, "A03": 1}
    assert consumer_report([project], roster, dict(roster, extra=row))["gaps"] == {"A04": 1}
    for field, code in zip(("repo", "version", "scope", "customization", "owner"), ("A06", "A07", "A08", "A09", "A10")):
        missing = {k: v for k, v in row.items() if k != field}
        for bad in (missing, dict(row, **{field: "PRIVATE-other"}), dict(row, **{field: None})):
            result = consumer_report([project], roster, {project: bad})
            assert result == dict(ok, matched=0, gaps={code: 1})
            assert "PRIVATE" not in json.dumps(result)
        assert consumer_report([project], {project: missing}, {project: missing})["matched"] == 0
    for bad in (dict(row, version=" "), dict(row, owner=False), dict(row, repo="bad"), dict(row, scope=[])):
        assert not consumer_report([project], {project: bad}, {project: bad})["matched"]
    twin = dict(roster, second=dict(row, repo=row["repo"].upper()))
    assert consumer_report(list(twin), twin, twin) == dict(ok, projects=2, matched=0, gaps={"A05": 2})
    other = dict(row, repo="fixture/other")
    mixed = dict(roster, second=other)
    drift = dict(roster, second=dict(other, owner="PRIVATE-old", version="v6"))
    assert consumer_report(list(mixed), mixed, drift) == dict(ok, projects=2, gaps={"A07": 1, "A10": 1})
    assert consumer_report(list(mixed), mixed, roster) == dict(ok, projects=2, gaps={"A03": 1})
    refused(consumer_report, [project, project], roster, roster)
    refused(consumer_report, [None], {}, {})
    refused(consumer_report, [project], roster, [])
    db = open_store(tmp / "audit.db")
    try:
        scoped = Sources(Book(db), [project])
        scoped.register(project, row["repo"], row["version"], row["scope"], "")
        Sources(scoped.book, ["hidden"]).register("hidden", "fixture/hidden", "v1", "read", "")
        db.execute("PRAGMA query_only=ON")
        owners = {project: row["owner"]}
        assert scoped.audit_consumers(owners, roster) == ok
        assert scoped.audit_consumers({}, roster)["gaps"] == {"A10": 1}
        refused(scoped.audit_consumers, dict(owners, hidden="PRIVATE"), roster)
        refused(scoped.audit_consumers, owners, dict(roster, hidden=row))
        assert not db.in_transaction
        db.execute("BEGIN")
        assert scoped.audit_consumers(owners, roster) == ok and db.in_transaction
        db.rollback()
    finally:
        db.close()

    def cli(raw, code):
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "runnorm.sources"],
                           input=raw.encode(), cwd=ROOT, capture_output=True, timeout=15)
        assert p.returncode == code and b"PRIVATE" not in p.stdout+p.stderr and b"fixture/" not in p.stdout+p.stderr
        if code == 2:
            assert not p.stdout and p.stderr
        else:
            assert not p.stderr
            return json.loads(p.stdout)

    data = dict(projects=[project], registered=roster, observed=roster)
    assert cli(json.dumps(data), 0) == ok
    assert cli(json.dumps(dict(data, registered={})), 1) == dict(ok, matched=0, gaps={"A02": 1})
    cli(json.dumps(data).replace('"version":', '"version":"PRIVATE-old","version":'), 2)
    cli('{"PRIVATE":0}', 2)
    print("W10: scoped read-only consumer comparison, missing roster, four-field drift and anonymous counts")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        consumer_audit(Path(tmp))
        historical_catalog(Path(tmp))
        catalog_changes(Path(tmp))
        exercise(Path(tmp))
        callback(Path(tmp))
