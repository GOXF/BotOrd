"""W18: evidence and a bounded one-site draft. Only trusted isolated test ports run code."""
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import PurePosixPath
import re

from .actions import Action
from .store import digest, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnoses(
 project TEXT, signature TEXT, file TEXT, author TEXT, state TEXT, original TEXT,
 candidate TEXT, patch TEXT, reviewer TEXT, outcome TEXT,
 PRIMARY KEY(project,signature));
CREATE TABLE IF NOT EXISTS failures(
 project TEXT, event TEXT, signature TEXT, at INTEGER, evidence TEXT, PRIMARY KEY(project,event));
"""


@dataclass(frozen=True)
class Draft:
    file: str
    before: str
    after: str

    @property
    def patch(self):
        return "".join(unified_diff(self.before.splitlines(True), self.after.splitlines(True),
                                    fromfile="a/"+self.file, tofile="b/"+self.file))

    def action(self, project):
        return Action(project, "repair", self.file, digest(self.before), self.patch)


class Repairs:
    def __init__(self, actions):
        self.actions = actions
        self.db = actions.db
        self.db.executescript(SCHEMA)

    def record(self, project, signature):
        row = self.db.execute("SELECT * FROM diagnoses WHERE project=? AND signature=?",
                              (project, signature)).fetchone()
        if not row:
            raise LookupError("unknown fault")
        return dict(row)

    def failure(self, project, event, path, error, evidence, author):
        if (not all((project, event, error, author, evidence)) or not re.fullmatch(r"[\w./-]+", path)
                or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts):
            raise ValueError("scoped evidence required")
        sig = digest([path, error])
        with writing(self.db):
            prev = self.db.execute("SELECT signature,evidence FROM failures WHERE project=? AND event=?",
                                   (project, event)).fetchone()
            if prev:
                if tuple(prev) != (sig, digest(evidence)):
                    raise ValueError("different evidence under same event")
                return sig
            self.db.execute("INSERT INTO failures VALUES(?,?,?,?,?)",
                            (project, event, sig, self.actions.clock(), digest(evidence)))
            row = self.db.execute("SELECT state FROM diagnoses WHERE project=? AND signature=?",
                                  (project, sig)).fetchone()
            if not row:
                self.db.execute("INSERT INTO diagnoses VALUES(?,?,?,?,'seen',NULL,NULL,NULL,NULL,NULL)",
                                (project, sig, path, author))
            elif row[0] == "seen":
                self._set(project, sig, "halted", "repeated fault")
            elif row[0] in ("confirmed", "reviewed", "draft", "pending"):
                self._set(project, sig, "recurrence", "stop expansion")
        return sig

    def _set(self, project, sig, state, outcome):
        self.db.execute("UPDATE diagnoses SET state=?,outcome=? WHERE project=? AND signature=?",
                        (state, outcome, project, sig))

    def draft(self, project, sig, source, old, new, probe):
        row = self.record(project, sig)
        if row["state"] != "halted" or not old or source.count(old) != 1 or old == new:
            raise ValueError("need a repeated fault and one exact edit")
        if max(len(x.splitlines()) for x in (old, new)) > 10:
            raise ValueError("change outside minimum scope")
        if probe(source) != sig:
            raise ValueError("same fault not reproduced")
        proposal = Draft(row["file"], source, source.replace(old, new))
        result = probe(proposal.after)
        with writing(self.db):
            if self.record(project, sig) != row:
                raise ValueError("fault changed")
            self.db.execute("""UPDATE diagnoses SET original=?, candidate=?, patch=?
                WHERE project=? AND signature=?""",
                            (digest(source), digest(proposal.after), digest(proposal.patch), project, sig))
            if result != "pass":
                self._set(project, sig, "stopped", "candidate failed; retain baseline")
                return None
            self._set(project, sig, "draft", "reproduced then passed locally")
            return proposal

    def _matching(self, project, sig, proposal):
        row = self.record(project, sig)
        if (row["file"], row["original"], row["candidate"], row["patch"]) != (
                proposal.file, digest(proposal.before), digest(proposal.after), digest(proposal.patch)):
            raise ValueError("different candidate")
        return row

    def review(self, project, sig, proposal, reviewer, verify):
        row = self._matching(project, sig, proposal)
        if (row["state"] != "draft" or not reviewer or reviewer == row["author"]
                or self.actions.allowed(reviewer, project, "review") is not True):
            raise PermissionError("independent review required")
        passed = verify(proposal.before) == sig and verify(proposal.after) == "pass"
        with writing(self.db):
            if self.record(project, sig) != row or self.actions.allowed(reviewer, project, "review") is not True:
                raise PermissionError("review changed")
            self.db.execute("UPDATE diagnoses SET reviewer=? WHERE project=? AND signature=?", (reviewer, project, sig))
            self._set(project, sig, "reviewed" if passed else "stopped",
                      "independent pass, draft only" if passed else "review failed; retain baseline")
            return passed

    def authorize(self, project, sig, proposal, ticket, port):
        row = self._matching(project, sig, proposal)
        if row["state"] not in ("reviewed", "pending"):
            return "stopped"
        op = proposal.action(project)

        def current():
            return (port.baseline(project, row["file"]) == row["original"]
                    and self.record(project, sig)["state"] == "reviewed"
                    and self.actions.allowed(row["reviewer"], project, "review") is True)

        status = self.actions.execute(row["author"], op, ticket, port, current=current)
        if status != "denied":
            with writing(self.db):
                if self.record(project, sig)["state"] in ("reviewed", "pending"):
                    state = "confirmed" if status == "confirmed" else "pending" if status in ("queued", "unknown") else "stopped"
                    self._set(project, sig, state, status)
        return status
