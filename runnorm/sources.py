"""W10: project-scoped reference adoption and conservative local settlement of #199 tasks."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

from .actions import Action
from .store import digest, encode, reading, writing
from .tasks import Review, present

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "compat/references-199.json"
HISTORY_PIN = "6205e7f7f542365b4de86f216b6d51b8ef1a3811fa1988a46c289bcbc00077c9"
sys.path.insert(0, str(ROOT / "bin"))
import reflib

SCHEMA = """
CREATE TABLE IF NOT EXISTS consumers (
 project TEXT PRIMARY KEY, repo TEXT UNIQUE, version TEXT, scope TEXT, customization TEXT);
CREATE TABLE IF NOT EXISTS adoption_events (
 project TEXT, ref TEXT, event TEXT, record TEXT, PRIMARY KEY(project,event));
CREATE TABLE IF NOT EXISTS adoption (
 project TEXT, ref TEXT, point TEXT, record TEXT, PRIMARY KEY(project,ref,point));
CREATE TABLE IF NOT EXISTS todo_intents (
 project TEXT, event TEXT, id TEXT UNIQUE, task TEXT, detail TEXT, PRIMARY KEY(project,event));
CREATE TABLE IF NOT EXISTS source_checks (
 project TEXT, source TEXT, status TEXT, proof TEXT, PRIMARY KEY(project,source));
"""


REPO = re.compile(r"[\w-]+/[\w.-]+")
CONSUMER_FIELDS = {"repo": "A06", "version": "A07", "scope": "A08", "customization": "A09", "owner": "A10"}


def consumer_report(projects, registered, observed):
    """Compare three independent, private inputs. Counts are not approval or evidence of a complete scope."""
    if (not isinstance(projects, list) or not all(isinstance(p, str) and p.strip() == p and p for p in projects)
            or len(set(projects)) != len(projects) or not isinstance(registered, dict) or not isinstance(observed, dict)):
        raise ValueError("invalid inventory")
    scope = set(projects)
    gaps = Counter()
    if not scope:
        gaps["A01"] = 1
    extra = (registered.keys() | observed.keys()) - scope
    if extra:
        gaps["A04"] = len(extra)
    duplicates = set()
    for rows in (registered, observed):
        seen = {}
        for p in scope & rows.keys():
            row = rows[p]
            if not isinstance(row, dict) or row.keys() - CONSUMER_FIELDS.keys():
                raise ValueError("invalid inventory row")
            repo = row.get("repo")
            if isinstance(repo, str) and REPO.fullmatch(repo):
                first = seen.setdefault(repo.casefold(), p)
                if p != first:
                    duplicates.update((p, first))
    matched = 0
    for p in scope:
        reasons = set()
        if p not in registered:
            reasons.add("A02")
        if p not in observed:
            reasons.add("A03")
        if p in duplicates:
            reasons.add("A05")
        if p in registered and p in observed:
            for field, code in CONSUMER_FIELDS.items():
                value = registered[p].get(field)
                if (not isinstance(value, str) or value != observed[p].get(field)
                        or not value.strip() and not (field == "customization" and value == "")
                        or field == "repo" and not REPO.fullmatch(value)):
                    reasons.add(code)
        gaps.update(reasons)
        matched += not reasons
    return dict(projects=len(scope), matched=matched, gaps=dict(gaps), approved=False)


def historical_library():
    """Fixed public metadata, not an authority for current adoption or withdrawal."""
    try:
        if HISTORY.resolve() != HISTORY or not HISTORY.is_file():
            raise Review("invalid reference history")
        raw = HISTORY.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise Review("reference history unavailable") from exc
    if digest(raw) != HISTORY_PIN:
        raise Review("changed reference history")
    data = json.loads(raw)
    return {slug: dict(item, version=f"{data['commit']}:references/items/{slug}.md")
            for slug, item in data["items"].items()}


def library():
    root = ROOT / "references"
    items = root / "items"
    try:
        rows = reflib.load(items)
        if not items.is_dir() or reflib.check(rows, root / "README.md"):
            raise Review("incomplete reference catalog")
    except (OSError, UnicodeError) as exc:
        raise Review("reference catalog unavailable") from exc
    return {x["slug"]: dict(title=x["title"], url=x["url"], license=x["license"], version=x["snapshot"],
            status=x["status"], used=x["sections"]["借鉴了"], skipped=x["sections"]["没借鉴"],
            type=x["type"], revision=digest(x)) for x in rows}


class Sources:
    def __init__(self, book, projects):
        self.book, self.db = book, book.db
        self.projects = frozenset(projects)
        self.db.executescript(SCHEMA)

    @property
    def refs(self):
        return library()

    def require(self, project):
        if project not in self.projects:
            raise PermissionError("project not authorized")

    def register(self, project, repo, version, scope, customization):
        self.require(project)
        if not all((version, scope)) or not REPO.fullmatch(repo):
            raise ValueError("repository and use scope required")
        self.db.execute("INSERT INTO consumers VALUES(?,?,?,?,?)",
                        (project, repo, version, scope, customization))

    def audit_consumers(self, owners, observed):
        """Read only authorized registrations; owner assignments stay with the trusted host."""
        if not isinstance(owners, dict) or not isinstance(observed, dict):
            raise ValueError("invalid inventory")
        for project in owners.keys() | observed.keys():
            self.require(project)
        registered = {}
        with reading(self.db):
            for project in self.projects:
                row = self.db.execute("SELECT repo,version,scope,customization FROM consumers WHERE project=?",
                                      (project,)).fetchone()
                if row:
                    registered[project] = dict(row, owner=owners.get(project))
        return consumer_report(list(self.projects), registered, observed)

    def adopt(self, project, event, ref, point, *, ticket, pr, test, omitted="", historical=False):
        self.require(project)
        if (type(historical) is not bool or not event or not ticket or not pr or not point or not (test or omitted)
                or not self.db.execute("SELECT 1 FROM consumers WHERE project=?", (project,)).fetchone()):
            raise ValueError("missing consumer, evidence or non-adoption reason")
        entry = dict(ref=ref, point=point, ticket=ticket, pr=pr, test=test, omitted=omitted)
        with writing(self.db):
            old = self.db.execute("SELECT record FROM adoption_events WHERE project=? AND event=?",
                                  (project, event)).fetchone()
            if old:
                # Replaying an offline handback must not bind it to a newer catalog revision.
                saved = json.loads(old[0])
                if saved.get("historical", False) != historical or encode({k: saved[k] for k in entry}) != encode(entry):
                    raise Review("conflicting handback")
                return False
            info = self.refs.get(ref)
            if historical:
                # Backfill an unrecorded decision only; never downgrade a newer one.
                if self.db.execute("SELECT 1 FROM adoption WHERE project=? AND ref=? AND point=?",
                                   (project, ref, point)).fetchone():
                    raise Review("adoption already recorded")
                info = historical_library().get(ref)
                entry["historical"] = True
            if not info:
                raise Review("unknown reference")
            record = encode(dict(entry, license=info["license"], version=info["version"], revision=info["revision"]))
            self.db.execute("INSERT INTO adoption_events VALUES(?,?,?,?)", (project, ref, event, record))
            self.db.execute("INSERT OR REPLACE INTO adoption VALUES(?,?,?,?)", (project, ref, point, record))
            return True

    def rebuild(self, project):
        self.require(project)
        with writing(self.db):
            self.db.execute("DELETE FROM adoption WHERE project=?", (project,))
            for ref, record in self.db.execute("SELECT ref,record FROM adoption_events WHERE project=? ORDER BY rowid",
                                               (project,)):
                self.db.execute("INSERT OR REPLACE INTO adoption VALUES(?,?,?,?)",
                                (project, ref, json.loads(record)["point"], record))

    def search(self, project=None, ref=None):
        if project is not None:
            self.require(project)
        try:
            refs = self.refs
        except Review:
            refs = None
        try:
            history = historical_library()
        except Review:
            history = None
        found = []
        for p in sorted(self.projects if project is None else (project,)):
            for slug, body in self.db.execute("SELECT ref,record FROM adoption WHERE project=? ORDER BY ref,point", (p,)):
                if ref is not None and ref != slug:
                    continue
                row = json.loads(body)
                if refs is None:
                    state = "unknown"
                elif slug in refs:
                    state = "current" if row["revision"] == refs[slug]["revision"] else "changed"
                else:
                    # The standalone catalog does not supersede #199's 28 original records.
                    legacy = history is None or history.get(slug, {}).get("revision") == row["revision"]
                    state = "unknown" if legacy else "withdrawn"
                found.append(dict(row, project=p, state=state, review=not row["omitted"] and state != "current"))
        return found

    def ingest(self, project, event, source, title, *, link=None, fields=None):
        self.require(project)
        if not re.fullmatch(r"(todo|issue|pr|audit|promise|split):\S+", source):
            raise Review("unknown source kind")
        if source.startswith("pr:"):
            row = self.db.execute("SELECT repo FROM consumers WHERE project=?", (project,)).fetchone()
            if not row or not source.startswith("pr:" + row[0] + "#"):
                raise Review("wrong repository")
        return self.book.ingest(project, event, source, title, link=link, fields=fields)

    def split(self, project, task, event, part, title):
        self.require(project)
        parent = self.book.get(project, task)
        if not present(parent) or not part:
            raise Review("no active parent")
        return self.ingest(project, event, "split:" + task + ":" + part, title,
                           fields={"commitment": task, "owner": parent["attrs"].get("owner", "")})

    def _merge(self, project, payload):
        self.require(project)
        if not isinstance(payload, dict):
            return None
        pr, repo = payload.get("pull_request"), payload.get("repository")
        target = self.db.execute("SELECT repo FROM consumers WHERE project=?", (project,)).fetchone()
        if not target or not isinstance(pr, dict) or not isinstance(repo, dict):
            return None
        number, sha, base = pr.get("number"), pr.get("merge_commit_sha"), pr.get("base")
        if (payload.get("action") != "closed" or pr.get("merged") is not True
                or type(number) is not int or number <= 0 or not isinstance(sha, str)
                or type(payload.get("number", number)) is not int or payload.get("number", number) != number
                or not re.fullmatch("[a-f0-9]{40}", sha) or repo.get("full_name") != target[0]
                or not isinstance(base, dict) or not isinstance(base.get("repo"), dict)
                or base["repo"].get("full_name") != target[0]):
            return None
        source = f"pr:{target[0]}#{number}"
        return source, "settle:" + source + ":" + sha

    def _candidate(self, project, source, event, names):
        if self.db.execute("SELECT 1 FROM task_events WHERE project=? AND event=?", (project, event)).fetchone():
            return "already-settled"
        task = self.book.resolve(project, source)
        if not task or len(names) != 1 or not names[0]:
            return "review"
        items = [x for x in self.book.all(project) if present(x) and names[0] in x["title"]]
        if len(items) != 1 or items[0]["id"] != task or items[0]["state"]["phase"] != "open":
            return "review"
        return items[0]

    def _finish(self, project, row, event, now):
        source, sha = event.removeprefix("settle:").rsplit(":", 1)
        self.book.apply(project, row["id"], event, row["rev"], "finish", "verified-merge",
                        row["state"]["generation"], now, evidence=source + "@" + sha)

    def settle(self, project, payload, verified, keywords, now):
        """Called *after* webhook verification and merge readback. Never writes markdown or sends."""
        with writing(self.db):
            merge = self._merge(project, payload)
            if verified is not True or not merge:
                return "read-only"
            body = payload["pull_request"].get("body") or ""
            if not isinstance(body, str):
                return "review"
            row = self._candidate(project, *merge, keywords(body))
            if isinstance(row, str):
                return row
            self._finish(project, row, merge[1], now)
        return "settled"

    def recover_external(self, effects, actor, action, ticket, port, current):
        self.require(action.project)
        if action.kind != "writeback" or effects.db is not self.db:
            raise ValueError("not a matching writeback")
        return effects.recover(actor, action, ticket, port, current,
                               lambda proof: self.record_external(action.project, action.key, "confirmed", proof))

    def record_external(self, project, source, status, proof):
        self.require(project)
        if status not in ("unknown", "failed", "confirmed") or (status == "confirmed" and not proof):
            raise ValueError("unverified result")
        self.db.execute("""INSERT INTO source_checks VALUES(?,?,?,?) ON CONFLICT(project,source)
                         DO UPDATE SET status=excluded.status,proof=excluded.proof
                         WHERE source_checks.status!='confirmed'""", (project, source, status, proof))


def adapt_todo_close(source):
    """Reuse only #199's parser, date convention and open-line matcher, not its file or SSH actions."""
    if digest(source.encode()) != "365f81417562113339d5abc940ba30c5026de386902a003d40946ef9587b674e":
        raise Review("unrecognized #199 todo closer")
    rules = source[source.index("KW = "):source.index("def log(")]
    parser = source[source.index("def keywords("):source.index("def md_path(")]
    return "import datetime as dt, re\n" + rules + parser + '''def run(payload, *, dry=True):
    return runnorm_close.handle(payload, keywords, OPEN, bj, dry=dry)
'''


class _Markdown:
    """The private port must back up and conditionally replace exactly the approved bytes."""
    def __init__(self, port, action, change=None):
        self.port, self.action, self.change = port, action, change

    def _check(self, result):
        if isinstance(result, dict) and result.get("state") == "confirmed":
            detail = json.loads(self.action.detail)
            if (result.get("backup") != detail["before"] or result.get("updated") != detail["after"]
                    or not isinstance(result.get("proof"), str) or not result["proof"].strip()):
                return None
        return result

    def apply(self, key, action):
        if not self.change or self.action != action or action.key != key:
            raise Review("missing approved change")
        return self._check(self.port.replace(key, action.project, *self.change))

    def lookup(self, key):
        return self._check(self.port.lookup(key))


class TodoClose:
    """Bound after #199 signature verification. A webhook can wake the reader, never authorize it."""
    def __init__(self, sources, ops, actor, project, read, port):
        sources.require(project)
        if sources.db is not ops.db:
            raise Review("one ledger required")
        self.src, self.ops, self.actor, self.project = sources, ops, actor, project
        self.read, self.port = read, port

    def _request(self, payload, merge, keywords, opened, bj):
        pr = payload["pull_request"]
        body = pr.get("body") or ""
        if not isinstance(body, str):
            return "review"
        names = keywords(body)
        if len(names) != 1 or not self.src.book.resolve(self.project, merge[0]):
            return "review"
        try:
            current, before = self.read(payload["repository"]["full_name"], pr["number"])
            if (self.src._merge(self.project, current) != merge or not isinstance(before, bytes)
                    or any(current["pull_request"].get(k) != pr.get(k) for k in ("body", "merged_at"))):
                return "review"
            row = self.src._candidate(self.project, *merge, names)
            if isinstance(row, str):
                return row
            stamp = pr["merged_at"]
            if not isinstance(stamp, str) or len(stamp) != 20:
                return "review"
            datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
            lines = before.decode("utf8").splitlines(keepends=True)
            (index, match), = [(i, m) for i, line in enumerate(lines)
                               if names[0] in line and (m := opened.fullmatch(line.rstrip("\r\n")))]
            text = match[2].strip()
            # This is the original gen.py key, not an authorization token.
            alias = hashlib.sha1((self.project+"|"+text).encode()).hexdigest()[:10]
            if "legacy:"+alias not in row["sources"]:
                return "review"
            ending = lines[index][len(match[0]):]
            tag = f"（{bj(stamp):%Y-%m-%d} 北京 · PR #{pr['number']} 合并）"
            lines[index] = match[1] + "[x]" + match[2].rstrip() + tag + ending
            after = "".join(lines).encode()
        except (LookupError, ValueError, OSError, TypeError, AttributeError, OverflowError):
            return "review"
        detail = encode(dict(rev=row["rev"], before=digest(before), after=digest(after)))
        return Action(self.project, "writeback", "todo-close:"+row["id"], merge[1], detail), (before, after)

    def _stored(self, event):
        r = self.ops.db.execute("""SELECT i.task,i.detail,c.status FROM todo_intents i JOIN source_checks c
            ON c.project=i.project AND c.source=i.id WHERE i.project=? AND i.event=?""", (self.project, event)).fetchone()
        if r:
            return Action(self.project, "writeback", "todo-close:"+r[0], event, r[1]), r[2]

    def _project(self, action, status):
        if status not in ("confirmed", "blocked"):
            return status
        with writing(self.ops.db):
            saved = self._stored(action.version)
            if not saved or saved[0] != action:
                return "review"
            if saved[1] == "confirmed":
                return "confirmed"
            if status == "blocked":
                self.src.record_external(self.project, action.key, "failed", "")
                return status
            row = self.src.book.get(self.project, action.object.removeprefix("todo-close:"))
            if row["rev"] != json.loads(action.detail)["rev"] or not present(row):
                return "review"  # The write is confirmed; a later local edit must not be overwritten.
            self.src._finish(self.project, row, action.version, self.ops.clock())
            self.src.record_external(self.project, action.key, status, self.ops.record(action)["receipt"])
        return status

    def _recover(self, action):
        result = self.ops._locked_recovery(self.actor, action, None, _Markdown(self.port, action), lambda: False)
        return self._project(action, result)

    def reconcile(self):
        if self.ops.allowed(self.actor, self.project, "read") is not True:
            raise PermissionError("no receipt read authority")
        events = self.ops.db.execute("""SELECT i.event FROM todo_intents i JOIN source_checks c
            ON c.project=i.project AND c.source=i.id WHERE i.project=? AND c.status='unknown'""", (self.project,))
        pending = [self._stored(row[0])[0] for row in events]
        return {action.key: self._recover(action) for action in pending}

    def handle(self, payload, keywords, opened, bj, *, dry):
        if self.ops.allowed(self.actor, self.project, "read") is not True:
            return "denied"
        merge = self.src._merge(self.project, payload)
        if not merge:
            return "read-only"
        saved = self._stored(merge[1])
        if saved:
            action, status = saved
            return self._recover(action) if status == "unknown" and dry is False else status

        def request():
            return self._request(payload, merge, keywords, opened, bj)

        proposed = request()
        if isinstance(proposed, str):
            return proposed
        action, change = proposed
        if dry is not False:
            return dict(self.ops.preview(self.actor, action), approval=action.expected(self.actor))
        if self.ops.writer is None:
            return "denied"

        def prepare():
            self.ops.db.execute("INSERT INTO todo_intents VALUES(?,?,?,?,?)",
                                (self.project, action.version, action.key,
                                 action.object.removeprefix("todo-close:"), action.detail))
            self.src.record_external(self.project, action.key, "unknown", "")
            return True

        def current():
            return self.ops.allowed(self.actor, self.project, "read") is True and request() == proposed

        result = self.ops._run(self.actor, action, action.key, _Markdown(self.port, action, change), prepare, current)
        return self._project(action, result)


if __name__ == "__main__":
    from .actions import guardstate

    try:
        if len(sys.argv) != 1:
            raise ValueError
        data = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        if not isinstance(data, dict) or set(data) != {"projects", "registered", "observed"}:
            raise ValueError
        report = consumer_report(data["projects"], data["registered"], data["observed"])
    except (ValueError, OSError, RecursionError):
        print("需要项目范围、登记和现场配置三份输入，字段不可重复", file=sys.stderr)
        sys.exit(2)
    print(encode(report))
    sys.exit(int(bool(report["gaps"])))
