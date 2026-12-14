"""Synthetic positive and negative contracts only, NOT a real W22 or W23 sign-off."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"baseline")]
from units import audit
from runnorm.acceptance import CHECKS, PERIODS, W09_PAGE, request, unit_gaps
from runnorm.trial import render
from runnorm.actions import Action, Actions
from runnorm.cutover import DAY, Pilot
from runnorm.store import digest
from test_cutover_v2 import Lab
from test_tasks_v2 import refused


class Fixture(Lab):
    def controller(self, db):
        def allowed(actor, project, kind):
            return project == "p" and ((actor == "owner" and kind in self.grants)
                                       or (actor, kind) in {("reviewer", "acceptance"), ("maintainer", "retire")})
        return Pilot(Actions(db, self.tickets.get, allowed, lambda: self.now), self.observe, synthetic=False)

    def observe(self, plan, epoch):
        return {"mode": "observed", **super().observe(plan, epoch)}

    def drain_old(self):
        self.pilot.register("owner", self.plan)
        self.pilot.freeze("owner", 0)
        self.writers = []
        assert not self.pilot.drain("owner")


def fixture(lab):
    attested = {}
    for row in audit()["units"]:
        name = row["name"]
        base, suffix = name.rsplit(".", 1)
        unit = dict(row, loaded=row["rendered"], running=row["rendered"], proof=digest(name),
                    active=base not in PERIODS or suffix == "timer", activation=digest(base))
        if suffix == "timer":
            unit["last_trigger"] = lab.now-30
        elif base in PERIODS:
            unit["last_success"] = lab.now-20
        attested[name] = unit
    checks = {key: dict(passed=True, proof=digest(key)) for key in CHECKS}
    inventory = {key: [digest(key)] for key in ("downstream", "extensions", "backups")}
    results = {key: {item: dict(verified=True, proof=digest(item)) for item in ids} for key, ids in inventory.items()}
    results["backups"][digest("backups")].update(backup=digest("before"), restored=digest("before"))
    answers = [[i, 6000, 1, i, i] for i in range(10)]
    page = W09_PAGE
    trial = dict(independent=True, page=page, result=dict(page=page, answers=answers))
    return dict(mode="observed", at=lab.now, scope=digest(asdict(lab.plan)), revision="rev", reviewer="reviewer",
                checks=checks, trial=trial, inventory=inventory, results=results, units=attested, complete=True)


def diagnostic(lab, report):
    item = deepcopy(report)
    timer = item["units"]["ci-state.timer"]
    timer["last_trigger"] = lab.now-PERIODS["ci-state"]
    assert not unit_gaps(item["units"], lab.now)
    timer["last_trigger"] -= 1
    item["units"]["task-remind.timer"]["active"] = False
    assert unit_gaps(item["units"], lab.now) == {
        "ci-state.timer": ["overdue"], "task-remind.timer": ["inactive"]}
    refused(request, lab.plan, "rev", item, lab.now)
    item["units"]["private-canary.service"] = {}
    item["units"]["infra-tunnel.service"]["active"] = None
    item["units"]["task-watch.service"]["proof"] = "private-canary"
    cmd = [sys.executable, "-B", "-X", "utf8", "-m", "runnorm.acceptance"]
    result = subprocess.run(cmd, cwd=ROOT, input=json.dumps(item).encode(), capture_output=True, timeout=30)
    assert result.returncode == 1 and b"private-canary" not in result.stdout and not result.stderr
    summary = json.loads(result.stdout)
    assert summary["approved"] is False and "templates" in summary["gaps"]["#199"]
    assert summary["gaps"]["infra-tunnel.service"] == ["activity-unknown"]
    broken = subprocess.run(cmd, cwd=ROOT, input=b'{"units":{},"units":{}}', capture_output=True, timeout=30)
    assert broken.returncode == 2 and not broken.stdout and b"Traceback" not in broken.stderr


def report_diagnostics(lab, report):
    issued, html = render()
    assert (issued, html) == render() and issued["page"] == W09_PAGE
    assert W09_PAGE in html and "独立本地版" in html
    for old in ("b4bf596b5c64703bc67f9151c682e101766f28d22d42bf7cffc9791a999ec475",
                "71cfd71a783b934652aa2e3e16b1edc7cd3f7ef8e93f569ed4afc33a4b09d5d4"):
        mixed = deepcopy(report)
        mixed["trial"]["result"]["page"] = mixed["trial"]["page"] = old
        refused(request, lab.plan, "rev", mixed, lab.now)
    for rev in ("", " ", "rev ", None, True):
        refused(request, lab.plan, rev, dict(report, revision=rev), lab.now)
    reused = deepcopy(report)
    reused["checks"]["http"]["proof"] = reused["checks"]["cli"]["proof"]
    refused(request, lab.plan, "rev", reused, lab.now)
    extra = deepcopy(report)
    extra["inventory"]["private-canary"] = []
    refused(request, lab.plan, "rev", extra, lab.now)
    refused(request, lab.plan, "rev", dict(report, results=dict(report["results"], extensions=[])), lab.now)

    def gaps(value, expected="rev"):
        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "runnorm.acceptance", "--report", expected]
        r = subprocess.run(cmd, cwd=ROOT, input=json.dumps(value).encode(), capture_output=True, timeout=15)
        assert not r.stderr and b"private-canary" not in r.stdout and b"reviewer" not in r.stdout
        summary = json.loads(r.stdout)
        assert summary["approved"] is False and r.returncode == int(bool(summary["gaps"]))
        return summary["gaps"]

    assert not gaps(report) and gaps(report, "different") == {"revision": True}
    assert gaps(mixed) == {"trial": True}
    assert gaps(reused) == {"checks": ["cli", "http"]}
    # An activation links a timer to its service, but does not replace either observation.
    duplicate = deepcopy(report)
    units = duplicate["units"]
    units["ci-state.timer"]["proof"] = units["ci-state.service"]["proof"]
    repeated = {name: ["reused-proof"] for name in ("ci-state.service", "ci-state.timer")}
    assert unit_gaps(units, lab.now) == repeated
    assert gaps(duplicate) == {"units": repeated}
    refused(request, lab.plan, "rev", duplicate, lab.now)
    for group, other, expected in (
            ("extensions", "backups", {"private": True}),
            ("downstream", "joint", {"private": True, "checks": ["joint"]}),
            ("backups", "task-watch.service", {"private": True, "units": {"task-watch.service": ["reused-proof"]}}),
            ("task-remind.timer", "cli", {"checks": ["cli"], "units": {"task-remind.timer": ["reused-proof"]}})):
        mixed_proof = deepcopy(report)
        rows = {**mixed_proof["checks"], **mixed_proof["units"],
                **{k: next(iter(v.values())) for k, v in mixed_proof["results"].items()}}
        rows[group]["proof"] = rows[other]["proof"]
        assert gaps(mixed_proof) == expected
        refused(request, lab.plan, "rev", mixed_proof, lab.now)
    extra["checks"]["private-canary"] = {}
    extra["checks"]["windows-x64"]["proof"] = "private-canary"
    extra["units"]["task-remind.timer"]["active"] = False
    extra["units"]["ci-state.timer"]["last_trigger"] = lab.now-121
    assert gaps(extra) == {"private": True, "checks": ["unexpected", "windows-x64"],
                           "units": {"task-remind.timer": ["inactive"], "ci-state.timer": ["overdue"]}}
    assert gaps(dict(report, checks=None, trial=None, units={}, results=[]))["checks"] == sorted(CHECKS)
    print("W22: independent local sheet stable; legacy answers, mixed versions and reused check proofs denied")


def boundaries(lab, report):
    def validate(value):
        return request(lab.plan, "rev", value, lab.now)

    for patch in (dict(mode="synthetic"), dict(reviewer="owner"), dict(reviewer="new"), dict(complete=1),
                  dict(at=lab.now+1), dict(scope="other"), dict(revision="unloaded"), dict(units={}),
                  dict(inventory={}), dict(results={}), dict(checks={}), dict(trial=None)):
        refused(validate, dict(report, **patch))
    for key in CHECKS:
        item = deepcopy(report)
        item["checks"][key]["passed"] = False
        refused(validate, item)
    for key in report["inventory"]:
        item = deepcopy(report)
        item["results"][key].clear()
        refused(validate, item)
    item = deepcopy(report)
    item["results"]["backups"][digest("backups")]["restored"] = digest("stale")
    refused(validate, item)
    for name, patch in (("infra-page-refresh.service", dict(active=False)),
                        ("task-watch.service", dict(loaded=None)), ("infra-tunnel.service", dict(source="drift")),
                        ("ci-state.timer", dict(active=None)), ("ci-state.timer", dict(last_trigger=lab.now-121)),
                        ("task-remind.service", dict(last_success=lab.now-31)),
                        ("task-remind.service", dict(activation=digest("previous"))),
                        ("task-remind.service", dict(running=digest("previous")))):
        item = deepcopy(report)
        item["units"][name].update(patch)
        refused(validate, item)
    item = deepcopy(report)
    for suffix in ("timer", "service"):
        item["units"]["task-remind."+suffix]["activation"] = item["units"]["ci-state.timer"]["activation"]
    refused(validate, item)
    item = deepcopy(report)
    item["trial"]["independent"] = False
    refused(validate, item)
    item["trial"]["independent"] = True
    item["trial"]["result"]["answers"][1][1] = 10001
    validate(item)
    item["trial"]["result"]["answers"][2][2] = 3
    refused(validate, item)
    return validate(report)


def observe_week(lab):
    pilot = lab.pilot
    for day in range(7):
        lab.now += DAY
        lab.overrides["interval"] = dict(start=lab.now-DAY, stop=lab.now, proof=digest(day), executions=1,
                                         receipts=1, single=True, authorized=True)
        pilot.observe_day()
        pilot.observe_day()
        assert pilot.week()["days"] == day+1 and pilot.week()["executions"] == day+1
        if day < 6:
            refused(pilot.signoff)
    assert pilot.signoff().object == "week:" + lab.plan.kind


def exercise(lab):
    pilot = lab.pilot
    lab.overrides = dict(mode="synthetic")
    refused(pilot.register, "owner", lab.plan)
    lab.overrides = {}
    lab.drain_old()
    refused(pilot.request, "new")
    report = fixture(lab)
    diagnostic(lab, report)
    report_diagnostics(lab, report)
    review = boundaries(lab, report)
    # Even a matching review ticket must not admit a substituted page or the outer file hash.
    for page in (digest("another exercise"), "35195afe71cc676ce9deebfb355327b4a67a34bd1b6d2dbf3137cd41c1a6d32d"):
        other = deepcopy(report)
        other["trial"]["result"]["page"] = page
        refused(request, lab.plan, "rev", other, lab.now)
        other["trial"]["page"] = page
        refused(request, lab.plan, "rev", other, lab.now)
        wrong = replace(review, version=digest(other))
        lab.tickets["wrong"] = dict(wrong.expected("reviewer"), expires=4102444800)
        lab.overrides.update(acceptance=other, review_ticket="wrong")
        refused(pilot.request, "new")
        assert pilot.state()["phase"] == "drained" and not lab.calls
    lab.overrides.update(acceptance=report, review_ticket="independent")
    refused(pilot.request, "new")
    lab.tickets["independent"] = dict(review.expected("reviewer"), expires=4102444800)
    assert lab.ops.execute("reviewer", review, "independent", lab) == "denied"
    assert not lab.ops.record(review)
    # Even a matching ticket for a report with reused evidence cannot authorize a handover.
    bad = deepcopy(report)
    bad["units"]["task-watch.service"]["proof"] = bad["checks"]["joint"]["proof"]
    lab.tickets["reused"] = dict(replace(review, version=digest(bad)).expected("reviewer"), expires=4102444800)
    lab.overrides.update(acceptance=bad, review_ticket="reused")
    refused(pilot.request, "new")
    assert pilot.state()["phase"] == "drained" and not lab.calls
    lab.overrides.update(acceptance=report, review_ticket="independent")
    move = pilot.request("new")
    refused(pilot.transfer, "owner", "new", "independent")
    ticket = lab.approve(move)
    report["checks"]["http"]["proof"] = digest("new result")
    refused(pilot.transfer, "owner", "new", ticket)
    report["checks"]["http"]["proof"] = digest("http")

    def drift(key):
        if key == ticket:
            lab.overrides["writers"] = ["other"]
        return lab.tickets.get(key)

    lab.ops.reader = drift
    refused(pilot.transfer, "owner", "new", ticket)
    lab.ops.reader = lab.tickets.get
    del lab.overrides["writers"]
    assert pilot.state()["phase"] == "drained"
    lab.flip("new")
    lab.db.close()
    lab.connect()
    pilot = lab.pilot
    assert pilot.state()["epoch"] == 3
    observe_week(lab)
    lab.overrides["inflight"] = 1
    refused(pilot.signoff)
    del lab.overrides["inflight"]
    lab.tickets["independent"]["revoked"] = True
    writer = pilot.writer("new", 3)
    create = Action("p", "create", "followup", "v2", "fixture only")
    assert writer.execute("owner", create, lab.approve(create), lab) == "denied"
    assert not lab.calls and pilot.state()["phase"] == "frozen"
    assert not lab.db.execute("SELECT 1 FROM effects").fetchone()
    lab.writers = []
    assert pilot.drain("owner") == []
    refused(pilot.request, "new")
    lab.flip("old")
    assert pilot.state()["writer"] == "old"
    print("W22→23 synthetic contract: 15 units, 16 checks, private inventory, independent handback; "
          "incomplete/changed/revoked denied, rollback preserved, no real sign-off or writes")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        lab = Fixture(Path(folder) / "test.db", "create")
        try:
            exercise(lab)
        finally:
            lab.db.close()
