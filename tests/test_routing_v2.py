"""W21/M04: comparable cohort, actual sample denominators, no external model calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.routing import Routing
from runnorm.store import open_store
from test_tasks_v2 import refused


def exercise(tmp):
    path = tmp / "routing.db"
    db = open_store(path)
    denied = {"private"}
    allowed = lambda p, b, m: p == "p" and b == "local" and m not in denied
    chooser = Routing(db, allowed)
    chooser.budget("p", "month", "unit", 9)
    costs = {k: dict(ceiling=8 if k != "expensive" else 10, unit="unit")
             for k in ("fixed", "new", "easy", "unknown", "foreign", "private", "expensive", "partial")}
    cases = [dict(project="p", model=k, case=str(i), fixture=f"same-{i}", boundary="local", kind="check",
                  difficulty="low" if k == "easy" else "high", correct=(i > 0 or k != "fixed"),
                  latency_ms=100+i, rework=int(k == "fixed"), cost=None if k == "unknown" else 2,
                  unit="other" if k == "foreign" else "unit") for k in costs for i in range(3)
             if k != "partial" or i < 2]
    scope = ("p", "month", "local", "check", "high", "fixed", costs)
    result = chooser.compare(*scope, cases)
    assert result["ranking"] == ["new", "fixed"] and result["selected"] == "new"
    assert result["reasons"] == dict(fixed="comparable", new="comparable", easy="unmatched",
        unknown="unknown-cost", foreign="unknown-cost", private="denied", expensive="over-budget", partial="unmatched")
    assert result["samples"][0]["accuracy"] == 2/3 and result["samples"][1]["p95_ms"] == 102
    assert not chooser.compare(*scope, cases, minimum=4)["ranking"]
    assert chooser.compare(*scope, [dict(s, cost=None) if s["model"] == "fixed" else s for s in cases])["mode"] == "manual"
    denied.add("new")
    assert chooser.compare(*scope, cases)["mode"] == "fixed"
    denied.remove("new")
    refused(chooser.compare, *scope, cases+[dict(cases[0], cost=1)])
    refused(chooser.compare, "other", *scope[1:], cases)
    assert chooser.remaining("p", "month")[1] == 9
    db.close()
    def hold(event):
        con = open_store(path)
        try:
            return Routing(con, allowed).reserve(event, *scope, cases)
        finally:
            con.close()
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(hold, ("r1", "r2")))
    assert sorted(outcomes) == ["manual", "new"]
    assert hold(("r1", "r2")[outcomes.index("new")]) == "already-reserved"
    db = open_store(path)
    assert Routing(db, allowed).remaining("p", "month") == ("unit", 1)
    db.close()
    print("W21: matched pairs 3; fixed 2/3 vs proposed 3/3; unknown/foreign/unmatched excluded; 1/2 reservations")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        exercise(Path(td))
