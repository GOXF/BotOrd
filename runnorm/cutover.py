"""W23. One pilot per durable ledger, shared by both adapters. No service manager."""
from dataclasses import asdict, dataclass
import json

from .acceptance import request as acceptance_request
from .actions import Action, Actions, guardstate
from .store import digest, encode, writing

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS writer_events (
 epoch INTEGER PRIMARY KEY, phase TEXT, writer TEXT, at INTEGER, reason TEXT, proof TEXT);
CREATE TABLE IF NOT EXISTS writer_reviews (epoch INTEGER PRIMARY KEY, evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS writer_checks (
 epoch INTEGER, start INTEGER, stop INTEGER, executions INTEGER, proof TEXT UNIQUE,
 PRIMARY KEY(epoch,start));
"""


@dataclass(frozen=True)
class Plan:
    project: str
    repository: str
    kind: str
    source: str
    original: str
    replacement: str
    owner: str
    recovery: str

    def __post_init__(self):
        parts = self.repository.split("/") if type(self.repository) is str else []
        if (self.kind not in {"notify", "writeback", "create", "render"} or self.replacement == self.original
                or len(parts) != 2 or not all(parts) or any(x in (".", "..") for x in parts)
                or not all(type(x) is str and x.strip() for x in asdict(self).values())):
            raise ValueError("need one repository, one action and distinct writers")


@dataclass(frozen=True)
class Lease:
    binding: tuple
    lock: object


class Pilot:
    """Observe is a trusted independent reader, never a browser claim or a file-presence test."""
    def __init__(self, actions, observe, *, synthetic=True):
        self.ops, self.db, self.observe = actions, actions.db, observe
        self.mode = "observed" if synthetic is False else "synthetic"
        path = self.db.execute("PRAGMA database_list").fetchone()["file"]
        if not path or actions.writer is not None:
            raise ValueError("use a durable controller ledger")
        self.lock = lambda: guardstate.locked(path+".writer")
        self.db.executescript(SCHEMA)

    def state(self):
        row = self.db.execute("SELECT * FROM pilot").fetchone()
        if not row:
            raise LookupError("no pilot")
        result = dict(row)
        config = json.loads(result["plan"])
        if config["mode"] != self.mode:
            raise ValueError("exercise and observations cannot share a pilot")
        result["plan"] = Plan(**config["plan"])
        return result

    def _accepted(self, plan, sample):
        report = sample.get("acceptance")
        review = acceptance_request(plan, sample["running"], report, self.ops.clock())
        if not self.ops.permitted(report["reviewer"], review, sample.get("review_ticket")):
            raise PermissionError("independent W22 acceptance required")
        return review.version

    def _read(self, plan, epoch, writers):
        sample = self.observe(plan, epoch)
        now = self.ops.clock()
        if (not isinstance(sample, dict) or sample.get("scope") != digest(asdict(plan))
                or (self.mode == "observed" and sample.get("mode") != "observed")
                or type(sample.get("epoch")) is not int or sample["epoch"] != epoch
                or type(sample.get("at")) is not int or not 0 <= now-sample["at"] <= 60
                or sample.get("sensitive") is not False or sample.get("writers") != writers
                or not all(type(sample.get(k)) is str and sample[k].strip()
                           for k in ("original", "candidate", "rendered", "loaded", "running"))
                or sample["original"] != sample["candidate"]
                or not sample["rendered"] == sample["loaded"] == sample["running"]
                or type(sample.get("inflight")) is not int or sample["inflight"] < 0):
            raise ValueError("single writer, live revision or current source unverified")
        if self.mode == "observed" and writers == [plan.replacement]:
            accepted = self.db.execute("SELECT evidence FROM writer_reviews WHERE epoch=?", (epoch,)).fetchone()
            if not accepted or self._accepted(plan, sample) != accepted[0]:
                raise ValueError("W22 sign-off changed")
        return sample

    def _event(self, phase, writer, epoch, reason, proof):
        now = self.ops.clock()
        self.db.execute("UPDATE pilot SET phase=?,writer=?,epoch=?,since=?", (phase, writer, epoch, now))
        self.db.execute("INSERT INTO writer_events VALUES(?,?,?,?,?,?)",
                        (epoch, phase, writer, now, reason, digest(proof)))

    def register(self, actor, plan):
        if actor != plan.owner or self.ops.allowed(actor, plan.project, "cutover") is not True:
            raise PermissionError("owner required")
        with writing(self.db):
            if self.db.execute("SELECT 1 FROM pilot").fetchone():
                raise ValueError("pilot already registered")
            sample = self._read(plan, 0, [plan.original])
            if sample["inflight"] or self._pending(plan):
                raise ValueError("unresolved prior activity")
            config = encode(dict(plan=asdict(plan), mode=self.mode))
            self.db.execute("INSERT INTO pilot VALUES(1,?,?,?,'active',?,0,?)",
                            (plan.project, plan.kind, config, plan.original, self.ops.clock()))
            self._event("active", plan.original, 0, "comparison", sample)
        return self.state()

    def _pending(self, plan):
        keys = [r[0] for r in self.db.execute("""SELECT id FROM effects WHERE project=? AND kind=?
               AND status NOT IN ('confirmed','blocked') ORDER BY id""", (plan.project, plan.kind))]
        # A confirmed port receipt can still be missing its local projection after a crash.
        tables = {"notify": (("slots", "status"), ("reports", "state")), "writeback": (("source_checks", "status"),)}
        for table, field in tables.get(plan.kind, ()):
            if (self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                    and self.db.execute(f"SELECT 1 FROM {table} WHERE project=? AND {field}='unknown'",
                                        (plan.project,)).fetchone()):
                keys.append("projection")
                break
        return keys

    def pending(self):
        return self._pending(self.state()["plan"])

    def _freeze(self, epoch, reason):
        with writing(self.db):
            state = self.state()
            if state["epoch"] != epoch or state["phase"] != "active":
                return False
            self._event("frozen", state["writer"], epoch+1, reason, state["writer"])
        return True

    def freeze(self, actor, epoch):
        plan = self.state()["plan"]
        if self.ops.allowed(actor, plan.project, "cutover") is not True:
            raise PermissionError("no freeze authority")
        return self._freeze(epoch, "operator stop")

    def writer(self, name, epoch):
        state = self.state()
        plan = state["plan"]
        if (type(epoch) is not int or (state["writer"], state["epoch"], state["phase"]) != (name, epoch, "active")):
            raise PermissionError("stale writer")
        lease = Lease((plan.project, plan.kind, name, epoch), self.lock)

        def allowed(actor, project, kind):
            if self.ops.allowed(actor, project, kind) is not True or project != plan.project:
                return False
            if kind == "read":
                return True
            if kind != plan.kind:
                return False
            try:
                self._read(plan, epoch, [name])
            except (ValueError, OSError, TypeError, LookupError):
                self._freeze(epoch, "unverified writer")
                return False
            return True
        return Actions(self.db, self.ops.reader, allowed, self.ops.clock, writer=lease)

    def drain(self, actor):
        with self.lock(), writing(self.db):
            s = self.state()
            p = s["plan"]
            if s["phase"] != "frozen" or self.ops.allowed(actor, p.project, "cutover") is not True:
                raise PermissionError("freeze before drain")
            sample = self._read(p, s["epoch"], [])
            if sample["inflight"]:
                raise ValueError("in-flight calls")
            self._event("drained", s["writer"], s["epoch"]+1, "idle", sample)
        return self.pending()

    def request(self, target):
        s = self.state()
        plan = s["plan"]
        if s["phase"] != "drained" or target not in (plan.original, plan.replacement) or self._pending(plan):
            raise ValueError("drain and resolve every receipt first")
        sample = self._read(plan, s["epoch"], [])
        if sample["inflight"]:
            raise ValueError("not idle")
        detail = dict(plan=asdict(plan), mode=self.mode, target=target, state=sample["original"],
                      revision=sample["running"])
        if self.mode == "observed" and target == plan.replacement:
            detail["acceptance"] = self._accepted(plan, sample)
        return Action(plan.project, "cutover", plan.kind, str(s["epoch"]), encode(detail))

    def transfer(self, actor, target, ticket):
        with self.lock(), writing(self.db):
            s = self.state()
            action = self.request(target)
            if actor != s["plan"].owner or not self.ops.permitted(actor, action, ticket):
                raise PermissionError("separate owner approval required")
            if self.request(target) != action:
                raise ValueError("observation changed during approval")
            if self.mode == "observed" and target == s["plan"].replacement:
                self.db.execute("INSERT INTO writer_reviews VALUES(?,?)",
                                (s["epoch"]+1, json.loads(action.detail)["acceptance"]))
            self._event("active", target, s["epoch"]+1, "approved", action.expected(actor))
        return self.state()

    def observe_day(self):
        """Only contiguous, completed 24-hour intervals backed by an independent rollup count."""
        s = self.state()
        p = s["plan"]
        if s["phase"] != "active" or s["writer"] != p.replacement:
            raise ValueError("not observing a replacement")
        try:
            sample = self._read(p, s["epoch"], [p.replacement])
            r = sample["interval"]
            if (not all(type(r[k]) is int for k in ("start", "stop", "executions", "receipts"))
                    or not 0 <= r["executions"] < 2**63 or r["receipts"] != r["executions"]
                    or not isinstance(r["proof"], str) or not r["proof"] or r["proof"] != r["proof"].strip()
                    or r["stop"] - r["start"] != DAY or r["stop"] > sample["at"] or r["start"] < s["since"]
                    or r["single"] is not True or r["authorized"] is not True or self.pending()):
                raise ValueError("unverified interval")
            with writing(self.db):
                if self.state() != s or self.pending():
                    raise ValueError("pilot changed")
                row = (s["epoch"], r["start"], r["stop"], r["executions"], digest(r["proof"]))
                prior = self.db.execute("""SELECT * FROM writer_checks WHERE proof=?
                    OR (epoch=? AND start<? AND stop>?)""", (row[-1], row[0], row[2], row[1])).fetchone()
                if prior:
                    if tuple(prior) == row:
                        return
                    raise ValueError("reused proof or overlapping observation")
                self.db.execute("INSERT INTO writer_checks VALUES(?,?,?,?,?)", row)
        except (ValueError, OSError, TypeError, LookupError, OverflowError):
            self._freeze(s["epoch"], "unsafe observation")
            raise ValueError("frozen: incomplete execution or receipt evidence") from None

    def week(self):
        s = self.state()
        p = s["plan"]
        end, days, count, proofs = 0, 0, 0, []
        for r in self.db.execute("SELECT * FROM writer_checks WHERE epoch=? ORDER BY start", (s["epoch"],)):
            if r["start"] != end:
                days, count, proofs = 0, 0, []
            days, end, count = days+1, r["stop"], count+r["executions"]
            proofs.append(r["proof"])
        ready = (self.mode == "observed" and days >= 7 and count > 0 and 0 <= self.ops.clock()-end < DAY
                 and s["phase"] == "active" and s["writer"] == p.replacement and not self.pending())
        return dict(mode=self.mode, days=days, executions=count, end=end, ready=ready, proof=digest(proofs))

    def signoff(self):
        s = self.state()
        report = self.week()
        if not report["ready"] or self.state() != s:
            raise ValueError("no current week of independent evidence")
        p = s["plan"]
        sample = self._read(p, s["epoch"], [p.replacement])
        if sample["inflight"] or self.week() != report or self.state() != s:
            raise ValueError("pilot is not idle")
        return Action(p.project, "cutover", "week:"+p.kind, str(s["epoch"]), encode([asdict(p), report]))
