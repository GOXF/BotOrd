"""W19: project evidence is opt-in per person, purpose and source. No transcript storage."""
from datetime import date, timedelta
from itertools import combinations

from .actions import has_proof
from .console import text
from .legacy import legacy_row
from .reminders import occurrence
from .store import digest, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS reflection_index (
 actor TEXT, project TEXT, purpose TEXT, kind TEXT, event TEXT, task TEXT, at INTEGER,
 fact TEXT, proof TEXT, PRIMARY KEY(actor,project,purpose,kind,event));
"""
KINDS = {"excerpt", "summary", "receipt", "artifact"}
FACTS = {"correction": "已纠正", "commitment": "已承诺", "omission": "有明确遗漏",
         "delivered": "交付已核验", "deferred": "已延期", "unknown": "未知"}
PREFIXES = {"纠正：": "correction", "承诺：": "commitment", "遗漏：": "omission", "延期：": "deferred"}


def window(day, zone):
    day = date.fromisoformat(day)
    return tuple(occurrence(f"{day + timedelta(days=n)}T00:00", zone, "once") for n in (0, 1))


class Reflection:
    def __init__(self, book, allowed):
        self.book, self.db, self.allowed = book, book.db, allowed
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)

    def _allowed(self, actor, project, purpose, kind):
        return (bool(actor and project) and purpose in ("review", "handoff")
                and self.allowed(actor, project, purpose, kind) is True)

    def purge(self, actor, project, purpose):
        with writing(self.db):
            for kind in KINDS:
                if not self._allowed(actor, project, purpose, "read") or not self._allowed(actor, project, purpose, kind):
                    self.db.execute("""DELETE FROM reflection_index
                        WHERE actor=? AND project=? AND purpose=? AND kind=?""", (actor, project, purpose, kind))

    def capture(self, actor, project, purpose, kind, event, load, *, closed=False, personal=False):
        scope = (actor, project, purpose, kind)
        if (not event or personal is not False or kind not in KINDS or not self._allowed(actor, project, purpose, "read")
                or (closed and kind not in ("artifact", "receipt")) or not self._allowed(*scope)):
            raise PermissionError("no access to that source")
        data = load()
        if (data.get("project") != project or not data.get("task") or data.get("kind") != kind
                or type(data.get("at")) is not int or not has_proof(data.get("evidence")) or data.get("personal")):
            raise ValueError("evidence mismatch")
        self.book.get(project, data["task"])
        if kind in ("artifact", "receipt"):
            fact = "delivered" if data.get("verified") is True and data.get("delivered") is True else "unknown"
        else:
            # Free prose is not a fact. Only explicit, attributed markers are indexed.
            fact = next((v for k, v in PREFIXES.items()
                         if data.get("text", "").strip().startswith(k) and data["text"].strip()[len(k):].strip()),
                        "unknown")
        values = (data["task"], data["at"], fact, digest(data["evidence"]))
        key = (*scope, digest(event))
        with writing(self.db):
            if not self._allowed(*scope) or not self._allowed(actor, project, purpose, "read"):
                raise PermissionError("revoked while collecting")
            prior = self.db.execute("""SELECT task,at,fact,proof FROM reflection_index
                WHERE actor=? AND project=? AND purpose=? AND kind=? AND event=?""", key).fetchone()
            if prior and tuple(prior) != values:
                raise ValueError("conflicting evidence")
            self.db.execute("INSERT OR IGNORE INTO reflection_index VALUES(?,?,?,?,?,?,?,?,?)", (*key, *values))
        return fact

    def recall(self, actor, project, purpose):
        self.purge(actor, project, purpose)
        if not self._allowed(actor, project, purpose, "read"):
            raise PermissionError("purpose not granted")
        return [dict(r) for r in self.db.execute("""SELECT task,at,fact,proof,kind FROM reflection_index
                    WHERE actor=? AND project=? AND purpose=? ORDER BY at,event""", (actor, project, purpose))
                if self._allowed(actor, project, purpose, r["kind"])]

    def _proposal(self, project, task, day, zone, needs):
        # Exact match first, then earlier approvals using only still-visible reasons (at most 7 keys).
        current = None
        for size in range(len(needs), 0, -1):
            for reasons in combinations(needs, size):
                key = digest([project, task, day, zone, reasons])
                current = current or key
                adopted = self.book.resolve(project, "review:"+key)
                if adopted:
                    return key, adopted, key != current
        return current, None, False

    def day(self, actor, project, day, zone):
        if not self._allowed(actor, project, "review", "zone:"+zone):
            raise PermissionError("timezone not granted")
        evidence = self.recall(actor, project, "review")
        begin, end = window(day, zone)
        rows = []
        for t in self.book.all(project):
            fields = t["attrs"]
            planned = fields.get("plan") == day and fields.get("confirmed") is True
            seen = [e for e in evidence if e["task"] == t["id"] and begin <= e["at"] < end]
            if not planned and not seen:
                continue
            facts = [e["fact"] for e in seen]
            known = [FACTS[k] for k in dict.fromkeys(facts) if k != "unknown"]
            delivered = "delivered" in facts
            recurring = len({e["proof"] for e in seen if e["fact"] == "correction"}) >= 2
            needs = [k for k in ("correction", "omission", "deferred") if k in facts]
            suggestion, adopted, new_reasons = self._proposal(project, t["id"], day, zone, needs)
            old = legacy_row(t)
            rows.append(dict(task=t["id"], legacy=old["id"], title=old["text"],
                             planned=planned, delivered=delivered, facts=known, recurring=recurring,
                             adopted=adopted, new_reasons=new_reasons,
                             proofs=[e["proof"] for e in seen],
                             deferred=fields.get("deferral") if "deferred" in facts else None,
                             inference="疑似重复问题，待核对" if recurring else "",
                             unknown="" if delivered else "未核实交付，不判违规", suggestion=suggestion))
        return dict(project=project, day=day, zone=zone, rows=rows)

    def adopt(self, actor, project, day, zone, proposal, confirmed=False):
        if confirmed is not True or not self._allowed(actor, project, "review", "adopt"):
            raise PermissionError("review explicitly before adoption")
        view = self.day(actor, project, day, zone)
        row = next((r for r in view["rows"] if proposal and r["suggestion"] == proposal), None)
        if not row:
            raise ValueError("missing or revoked proposal")
        tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        key = "review:" + proposal
        if not self._allowed(actor, project, "review", "adopt"):
            raise PermissionError("approval revoked")
        if row["adopted"]:
            return self.book.get(project, row["adopted"])
        return self.book.ingest(project, key, key, f"复核改进 · {row['title']} · {tomorrow}",
                                fields=dict(plan=tomorrow, confirmed=True, evidence="task:"+row["task"]))


def panel(view, today):
    authorized = {(r["project"], r["id"]): r["legacy"] for r in today["rows"]}
    rows = []
    for r in view["rows"]:
        if authorized.get((view["project"], r["task"])) != r["legacy"]:
            raise ValueError("missing project task link")
        link = f'<a href="#tasks" data-rn-open="{text(r["legacy"])}">{text(r["title"])}</a>'
        follow = "建议明日复核，待确认" if r["suggestion"] else "—"
        if r["adopted"]:
            key = authorized.get((view["project"], r["adopted"]))
            if not key:
                raise ValueError("missing adopted task link")
            label = "查看原待办 · 新增标记未采纳" if r.get("new_reasons") else "已采纳 · 查看待办"
            follow = f'<a href="#tasks" data-rn-open="{text(key)}">{label}</a>'
        fields = ["已确认" if r["planned"] else "计划未核", "、".join(r["facts"]) or "暂无",
                  "、".join(p[:12] for p in r["proofs"]) or "—", r["deferred"] or "—",
                  r["inference"] or "—", r["unknown"] or "—"]
        rows.append(f"<tr><td>{link}</td>" + "".join(f"<td>{text(v)}</td>" for v in fields)
                    + f"<td>{follow}</td></tr>")
    return ('<article class="rn" id="rn-reflection"><h3>项目复盘 · ' + text(view["project"]) + '</h3>'
            f'<p>{text(view["day"])} · {text(view["zone"])} · 仅依据授权证据，不读取个人自问。</p>'
            '<div class="rn-scroll" role="region" tabindex="0" aria-label="项目复盘"><table>'
            '<thead><tr><th>原任务</th><th>计划</th><th>事实</th><th>证据摘要</th><th>延期原因</th><th>推测</th>'
            '<th>未知</th><th>改进</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div></article>')
