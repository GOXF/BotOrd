"""W22: validate a private, independently observed handback. No server or browser input."""
from collections import Counter
from dataclasses import asdict
import re

from .actions import Action
from .store import digest, encode
from .trial import W09_PAGE, grade

# Reproduced by baseline/units.py from the pinned #199 templates, not the rendered examples.
TEMPLATES = "1b9e92bdf828672b80a1483c83678665c15604b5d9f9e609cdc4b2d9b035ff8e"
PERIODS = {"ci-state": 120, "task-remind": 300, "infra-page-gen": 3600,
           "expiry-remind": 86400, "expiry-whois": 86400, "reflect-push": 50400}
DAEMONS = {"infra-page-refresh", "infra-tunnel", "task-watch"}
CHECKS = {"windows-x64", "linux-x86_64", "linux-arm64", "chat", "file", "browser", "http", "cli", "mcp",
          "legacy", "authorization", "compatibility", "performance", "rollback", "generation_lock", "joint"}


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def unit_gaps(units, at):
    """Return only fixed #199 names and reason codes; never echo private evidence."""
    return _unit_diagnostics(units, at, ())[0]


def _unit_diagnostics(units, at, other_proofs):
    expected = {base+".service" for base in DAEMONS | PERIODS.keys()} | {base+".timer" for base in PERIODS}
    units = units if isinstance(units, dict) else {}
    rows = {k: v for k, v in units.items() if k in expected and isinstance(v, dict)}
    gaps, activations = {}, {}
    counts = Counter(other_proofs)
    counts.update(u["proof"] for u in rows.values() if _hash(u.get("proof")))
    sources = {k: u.get("source") for k, u in rows.items()}
    if set(units) != expected or not all(map(_hash, sources.values())) or digest(sources) != TEMPLATES:
        gaps["#199"] = ["templates"]
    timed = type(at) is int and at > 0
    if not timed:
        gaps.setdefault("#199", []).append("observation-time")

    for name in sorted(expected):
        if name not in rows:
            gaps[name] = ["missing"]
            continue
        unit, reasons = rows[name], []
        rendered = unit.get("rendered")
        if not _hash(rendered) or not rendered == unit.get("loaded") == unit.get("running"):
            reasons.append("definition")
        if not _hash(unit.get("proof")):
            reasons.append("proof")
        elif counts[unit["proof"]] > 1:
            reasons.append("reused-proof")
        base, suffix = name.rsplit(".", 1)
        if (suffix == "timer" or base in DAEMONS) and unit.get("active") is not True:
            reasons.append("inactive" if unit.get("active") is False else "activity-unknown")
        if suffix == "timer":
            service = rows.get(base+".service", {})
            trigger, success = unit.get("last_trigger"), service.get("last_success")
            if not timed or type(trigger) is not int or not 0 < trigger <= at:
                reasons.append("trigger")
            else:
                if at-trigger > PERIODS[base]:
                    reasons.append("overdue")
                if type(success) is not int or not trigger <= success <= at:
                    reasons.append("success")
            activation = unit.get("activation")
            if not _hash(activation) or service.get("activation") != activation:
                reasons.append("activation")
            else:
                activations.setdefault(activation, []).append(name)
        if reasons:
            gaps[name] = reasons
    for names in activations.values():
        if len(names) > 1:
            for name in names:
                gaps.setdefault(name, []).append("reused-activation")
    return gaps, counts


def _private(report):
    proofs = []
    groups = {"extensions", "downstream", "backups"}
    if any(not isinstance(report[k], dict) or report[k].keys() != groups for k in ("inventory", "results")):
        raise ValueError("unknown private inventory")
    for group in groups:
        expected, results = report["inventory"][group], report["results"][group]
        if (not isinstance(results, dict) or not isinstance(expected, list) or len(set(expected)) != len(expected)
                or not all(_hash(key) for key in expected) or set(expected) != set(results)
                or (not expected and group != "extensions")):
            raise ValueError("incomplete private inventory")
        for result in results.values():
            if result["verified"] is not True or not _hash(result["proof"]):
                raise ValueError("unverified private item")
            proofs.append(result["proof"])
            if group == "backups" and (not _hash(result["backup"]) or result["restored"] != result["backup"]):
                raise ValueError("unverified restore")
    return proofs


def report_gaps(report, revision, now):
    """Only fixed field labels leave the restricted environment. Not a reviewer or scope check."""
    if not isinstance(report, dict):
        raise ValueError("missing report")
    gaps = {}
    at, reviewer = report.get("at"), report.get("reviewer")
    if (report.get("mode") != "observed" or report.get("complete") is not True
            or not _hash(report.get("scope")) or type(at) is not int or not 0 < at <= now
            or not isinstance(reviewer, str) or not reviewer or reviewer != reviewer.strip()):
        gaps["observation"] = True
    if (not isinstance(revision, str) or not revision or revision != revision.strip()
            or report.get("revision") != revision):
        gaps["revision"] = True

    checks = report.get("checks")
    checks = checks if isinstance(checks, dict) else {}
    missing = {"unexpected"} if checks.keys() - CHECKS else set()
    proofs = {}
    for key in CHECKS:
        item = checks.get(key)
        if not isinstance(item, dict) or item.get("passed") is not True or not _hash(item.get("proof")):
            missing.add(key)
            continue
        proofs[key] = item["proof"]

    try:
        trial = report["trial"]
        if (trial["independent"] is not True or trial["page"] != W09_PAGE
                or not grade(trial["result"], W09_PAGE)["threshold"]):
            gaps["trial"] = True
    except (ValueError, LookupError, TypeError):
        gaps["trial"] = True
    try:
        private = _private(report)
    except (ValueError, LookupError, TypeError):
        private = []
        gaps["private"] = True

    # Only evidence references are independent. Definition hashes and paired activations must agree.
    units, counts = _unit_diagnostics(report.get("units"), at, [*proofs.values(), *private])
    missing.update(key for key, proof in proofs.items() if counts[proof] > 1)
    if missing:
        gaps["checks"] = sorted(missing)
    if units:
        gaps["units"] = units
    if any(counts[proof] > 1 for proof in private):
        gaps["private"] = True
    return gaps


def request(plan, revision, report, now):
    """Only a request. Verify actual scope and independence in addition to the offline diagnostics."""
    scope = digest(asdict(plan))
    if report_gaps(report, revision, now):
        raise ValueError("incomplete W22 evidence")
    reviewer = report["reviewer"]
    if report["scope"] != scope or reviewer in (plan.owner, plan.original, plan.replacement):
        raise ValueError("wrong scope or reviewer")
    return Action(plan.project, "acceptance", plan.kind, digest(report),
                  encode(dict(scope=scope, revision=revision, reviewer=reviewer)))


if __name__ == "__main__":
    import json
    import sys
    import time
    from .actions import guardstate

    try:
        full = len(sys.argv) == 3 and sys.argv[1] == "--report"
        if not full and len(sys.argv) != 1:
            raise ValueError
        report = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        if not isinstance(report, dict) or not isinstance(report.get("units"), dict):
            raise ValueError
        gaps = (report_gaps(report, sys.argv[2], int(time.time())) if full
                else unit_gaps(report["units"], report.get("at")))
    except (ValueError, OSError, RecursionError):
        print("需要一份包含 units 的 W22 JSON，字段不可重复", file=sys.stderr)
        sys.exit(2)
    mode = "report-diagnostics" if full else "unit-diagnostics"
    print(encode(dict(mode=mode, approved=False, gaps=gaps)))
    sys.exit(int(bool(gaps)))
