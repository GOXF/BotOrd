"""W22: validate a private, independently observed handback. No server or browser input."""
from dataclasses import asdict
import re

from .actions import Action
from .store import digest, encode
from .trial import grade

# Reproduced by baseline/units.py from the pinned #199 templates, not the rendered examples.
TEMPLATES = "1b9e92bdf828672b80a1483c83678665c15604b5d9f9e609cdc4b2d9b035ff8e"
# Original page issued for #201, not its outer HTML checksum or a value supplied by the reviewer.
W09_PAGE = "b4bf596b5c64703bc67f9151c682e101766f28d22d42bf7cffc9791a999ec475"
PERIODS = {"ci-state": 120, "task-remind": 300, "infra-page-gen": 3600,
           "expiry-remind": 86400, "expiry-whois": 86400, "reflect-push": 50400}
DAEMONS = {"infra-page-refresh", "infra-tunnel", "task-watch"}
CHECKS = {"windows-x64", "linux-x86_64", "linux-arm64", "chat", "file", "browser", "http", "cli", "mcp",
          "legacy", "authorization", "compatibility", "performance", "rollback", "generation_lock", "joint"}


def _hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def unit_gaps(units, at):
    """Return only fixed #199 names and reason codes; never echo private evidence."""
    expected = {base+".service" for base in DAEMONS | PERIODS.keys()} | {base+".timer" for base in PERIODS}
    units = units if isinstance(units, dict) else {}
    rows = {k: v for k, v in units.items() if k in expected and isinstance(v, dict)}
    gaps, activations = {}, {}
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
    return gaps


def _private(report):
    for group in ("extensions", "downstream", "backups"):
        expected, results = report["inventory"][group], report["results"][group]
        if (not isinstance(expected, list) or len(set(expected)) != len(expected)
                or not all(_hash(key) for key in expected) or set(expected) != set(results)
                or (not expected and group != "extensions")):
            raise ValueError("incomplete private inventory")
        for result in results.values():
            if result["verified"] is not True or not _hash(result["proof"]):
                raise ValueError("unverified private item")
            if group == "backups" and (not _hash(result["backup"]) or result["restored"] != result["backup"]):
                raise ValueError("unverified restore")


def request(plan, revision, report, now):
    """Issue only a request. Its digest binds the reviewer, plan, version and every item of evidence."""
    try:
        scope = digest(asdict(plan))
        at = report["at"]
        reviewer = report["reviewer"]
        if (report["mode"] != "observed" or report["scope"] != scope or report["revision"] != revision
                or type(at) is not int or not 0 < at <= now or report["complete"] is not True
                or not isinstance(reviewer, str) or not reviewer or reviewer != reviewer.strip()
                or reviewer in (plan.owner, plan.original, plan.replacement)):
            raise ValueError("wrong scope, version or reviewer")
        checks = report["checks"]
        if set(checks) != CHECKS or any(c["passed"] is not True or not _hash(c["proof"]) for c in checks.values()):
            raise ValueError("missing platform, adapter or joint verification")
        trial = report["trial"]
        if (trial["independent"] is not True or trial["page"] != W09_PAGE
                or not grade(trial["result"], W09_PAGE)["threshold"]):
            raise ValueError("independent W09 result missing")
        if unit_gaps(report["units"], at):
            raise ValueError("unverified W22 units")
        _private(report)
        return Action(plan.project, "acceptance", plan.kind, digest(report),
                      encode(dict(scope=scope, revision=revision, reviewer=reviewer)))
    except (LookupError, TypeError, AttributeError):
        raise ValueError("incomplete W22 evidence") from None


if __name__ == "__main__":
    import json
    import sys
    from .actions import guardstate

    try:
        if len(sys.argv) != 1:
            raise ValueError
        report = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        if not isinstance(report, dict) or not isinstance(report.get("units"), dict):
            raise ValueError
        gaps = unit_gaps(report["units"], report.get("at"))
    except (ValueError, OSError, RecursionError):
        print("需要一份包含 units 的 W22 JSON，字段不可重复", file=sys.stderr)
        sys.exit(2)
    print(encode(dict(mode="unit-diagnostics", approved=False, gaps=gaps)))
    sys.exit(int(bool(gaps)))
