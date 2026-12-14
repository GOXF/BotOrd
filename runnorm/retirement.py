"""W24. Evaluate evidence only: this module has no deletion, deployment or traffic switch."""
from collections import Counter
from dataclasses import asdict
import json

from .acceptance import DAEMONS
from .actions import Action
from .cutover import DAY
from .store import digest, encode

DAEMON_KEYS = {"service:"+name+".service" for name in DAEMONS}
CLIENTS = {"downstream", "dormant"}
CHANNELS = CLIENTS | {"page", "browser", "callback", "command", "timer", "service"}

# Pinned #199 public routes from baseline.compat.inventory(), excluding private rosters and display copy.
PUBLIC_ROUTES = "eefe27cad7d3f1e9ad2a6c0b9ce63d0df8aa429eca26843ca0faeb0c45b531e8"


def _public(entries):
    routes = {k: row for k, row in entries.items() if row["channel"] not in CLIENTS}
    fields = ("channel", "group", "minimum", "restore", "source")
    if digest({k: [r.get(field) for field in fields] for k, r in routes.items()}) != PUBLIC_ROUTES:
        raise ValueError("incomplete or changed #199 public routes")
    return routes


def _valid_client(key, info, period):
    return (isinstance(key, str) and key.strip() and type(period) is int and period > 0
            and all(isinstance(info.get(k), str) and info[k].strip() for k in ("owner", "restore")))


def register_clients(entries, clients):
    """Replace the two public unknowns by the complete private roster, never a group average."""
    scoped = _public(entries)
    if set(clients) != CLIENTS or not all(clients.values()):
        raise ValueError("unknown roster")
    for channel in ("downstream", "dormant"):
        for key, info in clients[channel].items():
            if not isinstance(info, dict) or not _valid_client(key, info, info.get("period")):
                raise ValueError("unverified client")
            scoped[channel+":"+key] = dict(channel=channel, group="all", minimum=info["period"],
                                            owner=info["owner"], restore=info["restore"])
    return scoped


def _landing(name, row):
    route = name.removeprefix("page:#")
    if route in ("reflect", "expiry", "ag-reflect", "ag-expiry"):
        return row.get("section") == "home" and row.get("panel") == "ag-"+route.removeprefix("ag-")
    if route == "direction":
        return row.get("section") == "tasks" and row.get("panel") == "direction"
    if route.startswith("workflow ["):
        return row.get("section") == "workflow" and row.get("panel") == route.removeprefix("workflow [")[:-1]
    return row.get("section") == route


def _window(segments, at, longest):
    """UTC seconds, [start, stop). Missing evidence is different from observed use."""
    used = False
    if not isinstance(segments, list):
        return False, used
    cursor, seen, complete = at, set(), True
    for segment in reversed(segments):
        if not isinstance(segment, dict):
            complete = False
            continue
        start, stop = segment.get("start"), segment.get("stop")
        if type(start) is not int or type(stop) is not int or not 0 <= start < stop <= at:
            complete = False
            continue
        if stop <= at-longest:
            if stop > cursor:
                complete = False
            continue
        # A coverage gap cannot erase an earlier observed call in the same window.
        calls, proof = segment.get("calls"), segment.get("proof")
        used = used or (type(calls) is int and calls > 0)
        if (stop != cursor or type(calls) is not int or calls < 0 or segment.get("complete") is not True
                or type(proof) is not str or not proof or proof != proof.strip() or proof in seen):
            complete = False
        else:
            seen.add(proof)
        cursor = start
    return complete and cursor <= at-longest, used


def entry_report(entries, at, history, *, period_floor=0):
    """Read-only counts. No project names, owner identities, paths or evidence values in the report."""
    if (at is not None and (type(at) is not int or at <= 0)) or not isinstance(history, dict):
        raise ValueError("missing observation")
    gaps, longest, used = Counter(), max(30*DAY, period_floor), 0
    channels = {row["channel"] for row in entries.values()}
    if not (CHANNELS - CLIENTS) <= channels <= CHANNELS:
        raise ValueError("incomplete public inventory")
    extra = history.keys() - entries.keys()
    if extra:
        gaps["G3"] = len(extra)
    # A caller newer than the pinned inventory can prove use, never complete coverage.
    unmatched = {k for k in extra if isinstance(k, str) and k.partition(":")[0] in CHANNELS
                 and k.partition(":")[2].strip()}
    unknown = (CLIENTS - channels) | (CLIENTS & {k.partition(":")[0] for k in unmatched})
    for name in unmatched:
        row = history[name]
        period = row.get("period") if isinstance(row, dict) else None
        if type(period) is int and period > 0:
            longest = max(longest, period)
        else:
            gaps["G2"] += 1
    for name, entry in entries.items():
        if entry.get("unregistered"):
            unknown.add(entry["channel"])
            continue
        minimum = entry.get("minimum")
        if entry["channel"] in CLIENTS and not _valid_client(name.partition(":")[2], entry, minimum):
            gaps["G6"] += 1
        if type(minimum) is int:
            longest = max(longest, minimum)
        row = history.get(name)
        if not isinstance(row, dict):
            gaps["G2"] += 1
            gaps["G3"] += 1
            continue
        owner, period = row.get("owner"), row.get("period")
        if not isinstance(owner, str) or not owner.strip() or (entry.get("owner") and entry["owner"] != owner):
            gaps["G1"] += 1
        if (type(period) is not int or period <= 0 or
                (minimum is not None and (type(minimum) is not int or period < minimum))):
            gaps["G2"] += 1
        else:
            longest = max(longest, period)
        if (not isinstance(row.get("recovery_proof"), str) or not row["recovery_proof"].strip()
                or row.get("restore") != entry["restore"]):
            gaps["G4"] += 1
        if entry["channel"] == "page" and not _landing(name, row):
            gaps["G5"] += 1
        if (entry["channel"] == "timer" or name in DAEMON_KEYS) and row.get("active") is not True:
            gaps["G7"] += 1
    if unknown:
        gaps["G6"] += len(unknown)
    for name, row in history.items():
        if name in unmatched and isinstance(row, dict) and at is not None:
            used += _window(row.get("intervals"), at, longest)[1]
            continue
        if name not in entries or entries[name].get("unregistered") or not isinstance(row, dict):
            continue
        if at is None:
            gaps["G3"] += 1
            continue
        covered, called = _window(row.get("intervals"), at, longest)
        if row.get("complete") is not True or not covered:
            gaps["G3"] += 1
        used += called
    return dict(approved=False, entries=len(entries)+len(unmatched), gaps=dict(gaps), used=None if at is None else used,
                seconds=None if at is None or gaps["G2"] or gaps["G6"] else longest)


def coverage(entries, at, history):
    report = entry_report(entries, at, history)
    if report["gaps"] or report["used"]:
        raise ValueError("legacy use or incomplete observation")
    return report["seconds"]


class Review:
    """The host supplies a verified private inventory and independent measurement reader."""
    def __init__(self, pilot, entries, observe):
        self.pilot, self.entries, self.observe = pilot, entries, observe

    def request(self, name, week_ticket):
        plan = self.pilot.state()["plan"]
        ops = self.pilot.ops
        _public(self.entries)
        if any(r["group"] != "all" for r in self.entries.values() if r["channel"] in CLIENTS):
            raise ValueError("private clients must cover every group")
        entry = self.entries[name]
        week = self.pilot.signoff()
        if not ops.permitted(plan.owner, week, week_ticket):
            raise PermissionError("pilot owner sign-off missing")
        scope = digest([asdict(plan), self.entries])
        sample = self.observe(scope)
        if (not isinstance(sample, dict) or sample.get("mode") != "observed" or sample.get("scope") != scope
                or sample.get("complete") is not True or type(sample.get("at")) is not int
                or not 0 <= ops.clock()-sample["at"] <= 60):
            raise ValueError("not a fresh, complete observation")
        history = sample["history"]
        if set(history) != set(self.entries):
            raise ValueError("unknown or unobserved caller")
        # Shared rendering, callback, timer and client paths remain blockers even for a quiet page.
        group = entry["group"]
        related = {k: v for k, v in self.entries.items()
                   if group == "all" or v["group"] in ("all", group)}
        longest = coverage(related, sample["at"], {k: history[k] for k in related})
        detail = dict(scope=scope, evidence=digest(sample), owner=history[name]["owner"],
                      recover=entry["restore"], period=longest, week=digest(week.detail))
        return Action(plan.project, "retire", name, digest(detail), encode(detail))

    def decide(self, name, week_ticket=None, approval=None):
        keep = dict(entry=name, recommendation="keep")
        try:
            action = self.request(name, week_ticket)
            owner = json.loads(action.detail)["owner"]
            if not approval or approval == week_ticket or not self.pilot.ops.permitted(owner, action, approval):
                return dict(keep, reason="separate retirement approval missing")
            # An approval lookup may outlive a freeze, revocation or a new legacy call.
            if self.request(name, week_ticket) != action:
                return dict(keep, reason="retirement evidence changed")
        except (TypeError, ValueError, OSError, LookupError, AttributeError) as exc:
            return dict(keep, reason=type(exc).__name__+": incomplete or unapproved evidence")
        return dict(entry=name, recommendation="eligible for controlled retirement", proof=action.version)


if __name__ == "__main__":
    import sys
    from .actions import guardstate

    try:
        if len(sys.argv) != 1:
            raise ValueError
        data = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        if not isinstance(data, dict) or set(data) != {"entries", "clients", "history", "at"}:
            raise ValueError
        public = _public(data["entries"])
        floor = 0
        try:
            entries = register_clients(public, data["clients"])
        except (ValueError, TypeError, AttributeError):
            entries = public
            # An incomplete roster cannot qualify either group, but may lengthen the window.
            clients = data["clients"]
            for group in CLIENTS:
                rows = clients.get(group) if isinstance(clients, dict) else None
                if isinstance(rows, dict):
                    for row in rows.values():
                        if isinstance(row, dict) and type(row.get("period")) is int:
                            floor = max(floor, row["period"])
        report = entry_report(entries, data["at"], data["history"], period_floor=floor)
    except (ValueError, TypeError, LookupError, AttributeError, OSError, RecursionError):
        print("需要固定入口清单、受限分组和同次观察记录，字段不可重复", file=sys.stderr)
        sys.exit(2)
    print(encode(report))
    sys.exit(int(bool(report["gaps"] or report["used"])))
