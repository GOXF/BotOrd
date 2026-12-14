"""W21: paired offline trials and budget holds. No model API or automatic provider change."""
from math import ceil
from .engine import decide
from .store import digest, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_budget(
 project TEXT, period TEXT, unit TEXT, amount INTEGER, PRIMARY KEY(project,period));
CREATE TABLE IF NOT EXISTS model_holds(
 project TEXT, period TEXT, event TEXT, model TEXT, amount INTEGER, comparison TEXT,
 PRIMARY KEY(project,period,event));
"""


def amount(v):
    return type(v) is int and 0 <= v < 2**63


class Routing:
    def __init__(self, db, allowed):
        self.db, self.allowed = db, allowed
        db.executescript(SCHEMA)

    def budget(self, project, period, unit, limit):
        if not all((project, period, unit)) or not amount(limit):
            raise ValueError("integer budget in a single unit required")
        self.db.execute("INSERT INTO model_budget VALUES(?,?,?,?)", (project, period, unit, limit))

    def remaining(self, project, period):
        row = self.db.execute("""SELECT unit,amount-(SELECT coalesce(sum(amount),0) FROM model_holds
                          WHERE project=? AND period=?) FROM model_budget WHERE project=? AND period=?""",
                              (project, period, project, period)).fetchone()
        if not row:
            raise LookupError("no authorized budget")
        return tuple(row)

    def compare(self, project, period, boundary, kind, difficulty, fixed, costs, samples, minimum=3):
        unit, available = self.remaining(project, period)
        if not all((boundary, kind, difficulty)) or type(minimum) is not int or minimum < 2:
            raise ValueError("invalid comparison scope")
        trials = {name: {} for name in costs}
        for s in samples:
            if s.get("project") != project or s.get("model") not in trials:
                continue
            if (s.get("kind"), s.get("difficulty"), s.get("boundary")) != (kind, difficulty, boundary):
                continue
            if (not s.get("case") or not s.get("fixture") or type(s.get("correct")) is not bool
                    or not amount(s.get("latency_ms")) or not amount(s.get("rework"))):
                raise ValueError("incomplete result")
            group = trials[s["model"]]
            if s["case"] in group and group[s["case"]] != s:
                raise ValueError("conflicting trial")
            group[s["case"]] = s
        if fixed not in trials:
            raise ValueError("fixed strategy required")
        cohort = lambda group: {(k, r["fixture"]) for k, r in group.items()}
        reference = cohort(trials[fixed])
        options = []
        for name, records in trials.items():
            items = list(records.values())
            latencies = sorted(s["latency_ms"] for s in items)
            priced = items and all(s.get("unit") == unit and amount(s.get("cost")) for s in items)
            quote = costs[name]
            ceiling = quote.get("ceiling") if quote.get("unit") == unit and amount(quote.get("ceiling")) else None
            options.append(dict(name=name, matched=cohort(records) == reference,
                                allowed=self.allowed(project, boundary, name) is True,
                                cost=sum(s["cost"] for s in items) if priced else None, ceiling=ceiling,
                                count=len(items), correct=sum(s["correct"] for s in items),
                                rework=sum(s["rework"] for s in items),
                                p95_ms=latencies[ceil(.95*len(items))-1] if items else 0))
        result = decide("route", fixed=fixed, budget=available, minimum=minimum, options=options)
        for row in options:
            row["accuracy"] = row["correct"]/row["count"] if row["count"] else None
            if not row["count"]:
                row["p95_ms"] = None
        return dict(result, fixed=fixed, available=available, unit=unit, samples=options,
                    priority=["accuracy", "rework", "cost", "p95_ms", "fixed"],
                    scope=digest([project, period, boundary, kind, difficulty, sorted(reference)]))

    def reserve(self, event, project, period, boundary, *args, **kwargs):
        """Recompute under the same lock. A recommendation itself is not spending authority."""
        if not event:
            raise ValueError("missing request id")
        with writing(self.db):
            previous = self.db.execute("""SELECT * FROM model_holds WHERE project=? AND period=? AND event=?""",
                                       (project, period, event)).fetchone()
            signature = digest([boundary, args, kwargs])
            if previous:
                if previous["comparison"] != signature:
                    raise ValueError("request reused for different work")
                return "already-reserved"
            result = self.compare(project, period, boundary, *args, **kwargs)
            model = result["selected"]
            if not model or self.allowed(project, boundary, model) is not True:
                return "manual"
            self.db.execute("INSERT INTO model_holds VALUES(?,?,?,?,?,?)",
                            (project, period, event, model, result["reserve"], signature))
            return model
