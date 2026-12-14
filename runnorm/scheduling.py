"""W14: read-only projection of #199 snapshots. Reservations affect the simulator only."""
from collections import defaultdict, deque
from datetime import datetime
import json
from math import ceil, isfinite
from pathlib import Path
import re
import sys

from .agent import caps
from .console import observed_at, text, time_label
from .engine import decide
from .health import dispatch_limit
from .store import encode, writing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import pick

SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_holds(
 repo TEXT, job TEXT, worker TEXT, generation INTEGER, expires INTEGER,
 memory REAL, disk REAL, temporary REAL, PRIMARY KEY(repo,job));
CREATE TABLE IF NOT EXISTS shadow_choices(
 repo TEXT, job TEXT, decision TEXT, PRIMARY KEY(repo,job));
"""
OBSERVED = dict(in_progress="已在运行", waiting="等待中", pending="待就绪")
REASONS = dict(eligible="满足", policy="身份、项目、时段或能力不符", stale="采集过期", unavailable="探测失败",
               unknown="指标未知", capacity="并发已满", load="负载过高", memory="内存或预留不足",
               storage="磁盘或临时空间不足", production="生产峰值超限")


def collect(raw, probes):
    """Enrich #199 ci-state; retain observation times, never substitute the page refresh time."""
    raw = raw if isinstance(raw, dict) else {}
    probes = probes if isinstance(probes, dict) else {}
    snap = dict(raw, source="ci-state", jobs=[], machines=[])
    if (not isinstance(raw.get("repos"), list) or not raw["repos"]
            or not all(isinstance(repo, str) and repo.strip() for repo in raw["repos"])
            or not isinstance(raw.get("jobs"), list) or not isinstance(raw.get("machines"), list)
            or not all(isinstance(x, dict) for x in raw["jobs"] + raw["machines"])):
        return dict(snap, err="missing collection")
    # #199 reads queued and in-progress runs separately. Validate both before any reservation.
    jobs = {}
    for job in raw["jobs"]:
        repo, url = job.get("repo"), job.get("url", "")
        if not isinstance(url, str) or not isinstance(repo, str) or repo not in raw["repos"]:
            return dict(snap, err="missing job identity")
        match = re.fullmatch(r"https://[^?#\s]+/job/([0-9]{1,16})/*(?:[?#].*)?", url)
        linked = int(match[1]) if match else None
        jid = job.get("id", linked)
        if (type(jid) is not int or not 0 < jid < 2**53 or (url and linked != jid)
                or type(job.get("created")) is not int or not isinstance(job.get("labels"), list)
                or not all(isinstance(label, str) for label in job["labels"])
                or job.get("status") not in ("queued", *OBSERVED)
                or any(number(job.get(key, 0)) is None for key in ("mem", "disk", "tmp"))):
            return dict(snap, err="invalid job observation")
        row = dict(job, id=jid)
        prior = jobs.setdefault((repo, jid), row)
        if prior is not row and encode(prior) != encode(row):
            return dict(snap, err="inconsistent job observations")
    snap["jobs"] = list(jobs.values())
    for entry in raw["machines"]:
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip() or type(entry.get("ok")) is not bool:
            return dict(snap, err="missing machine observation")
        observed = probes.get(name, {})
        if not isinstance(observed, dict) or observed.get("name") != name:
            return dict(snap, err="missing machine observation")
        row = dict(observed, ok=entry.get("ok"))
        for key in ("MEM", "BUSY", "CORES", "LOAD", "DISK", "TMP"):
            if number(row.get(key)) is None:
                row.pop(key, None)
        snap["machines"].append(row)
    return snap


def fair(jobs):
    groups = defaultdict(deque)
    for job in sorted(jobs, key=lambda j: (j["created"], j["repo"], j["id"])):
        groups[job["repo"]].append(job)
    pending = deque(groups.values())
    while pending:
        group = pending.popleft()
        yield group.popleft()
        if group:
            pending.append(group)


def fresh(row, now):
    at = observed_at(row.get("at"), now)
    return (at is not None and now-at <= 300 and not row.get("err") and not row.get("error")
            and isinstance(row.get("source"), str) and bool(row["source"].strip()))


def number(v):
    return v if type(v) in (int, float) and 0 <= v < 2**53 and isfinite(v) else None


def budget(machine, metrics, job, policy, held, now, valid, limit):
    m, s = machine, metrics
    labels = job["labels"]
    windows = caps.norm(m.get("os")) == "windows"
    arch = caps.norm(m.get("arch"))
    data = {k: number(s.get(k)) for k in ("LOAD", "MEM", "DISK", "TMP", "CORES", "BUSY")}
    cap = m.get("max_heavy", 1)
    if cap == "auto":
        cap = max(1, int(data["CORES"] or 0) - 1)
    allowed = (valid and caps.self_hosted(labels)
               and (caps.norm(m["os"]), arch) in {("linux", "arm64"), ("linux", "x64"), ("windows", "x64")}
               and (not job.get("os") or caps.norm(job["os"]) == caps.norm(m["os"]))
               and (not job.get("arch") or caps.norm(job["arch"]) == arch)
               and isinstance(m.get("projects"), list) and job["repo"] in m["projects"] and not m.get("paid")
               and caps.norm(s.get("ARCH")) == arch and arch in ("arm64", "x64")
               and caps.can_run(caps.needs(labels, policy), caps.machine_caps(m))
               and not pick.in_quiet(m.get("quiet"), datetime.fromtimestamp(now, pick.BJ)))
    if limit is not None and type(cap) is int:
        cap = min(cap, limit)
    busy = data["BUSY"]
    return dict(suitable=bool(allowed), production=m["kind"] == "prod", fresh=fresh(s, now),
                ready=s.get("ONLINE") == 1 and (not windows or s.get("BASH") in (1, 2)),
                busy=busy if type(busy) is int else None, slots=cap if type(cap) is int and cap > 0 else 0,
                cores=data["CORES"], load=data["LOAD"], memory=data["MEM"], disk=data["DISK"],
                temporary=data["TMP"], default_mem=max(policy["memory"], m.get("mem_per_heavy", 0)),
                requested_mem=job.get("mem", 0), reserve=max(policy["reserve"], m.get("mem_reserve", 0)),
                peak=policy["peak"], need_disk=max(job.get("disk", 0), policy["disk"]),
                need_tmp=max(job.get("tmp", 0), policy["tmp"]),
                held_mem=held[0], held_disk=held[1], held_tmp=held[2], held_slots=held[3],
                cpu_pct=number(s.get("CPU")), mem_pct=number(s.get("MEM_PCT")),
                cpu_start=number(m.get("peak_cpu_pct")), mem_start=number(m.get("peak_mem_pct")),
                gate=m.get("gate", 80))


class Shadow:
    def __init__(self, db):
        self.db = db
        self.db.executescript(SCHEMA)

    def release(self, repo, job, generation):
        if type(job) is not int or type(generation) is not int:
            return False
        with writing(self.db):
            return self.db.execute("""UPDATE shadow_holds SET expires=0
                WHERE repo=? AND job=? AND generation=? AND expires>0""", (repo, job, generation)).rowcount == 1

    def compare(self, snap, inventory, policies, now, receipts=None):
        # Never fill a failed round with jobs from the last successful one.
        result = dict(source=snap.get("source"), at=observed_at(snap.get("at"), now), state="unknown", choices=[])
        if (not fresh(snap, now) or not isinstance(snap.get("jobs"), list)
                or any(observed_at(j.get("created"), now) is None for j in snap["jobs"])
                or not snap.get("machines") or not inventory):
            return result
        by_name = {r["name"]: r for r in snap["machines"]}
        if len(by_name) != len(snap["machines"]):
            return result
        valid = [m for m in inventory if m.get("name") in by_name]
        if (not valid or len(valid) != len(inventory)
                or not all(fresh(by_name[m["name"]], now) for m in valid)):
            return result
        result["state"] = "observed"
        jobs = list(fair(j for j in snap["jobs"] if j.get("status") == "queued"))
        jobs.extend(j for j in snap["jobs"] if j["status"] in OBSERVED)
        for job in jobs:
            repo, jid = job["repo"], job["id"]
            policy = policies.get(repo)
            if not policy or repo not in snap.get("repos", ()) or job.get("private") is not True:
                result["choices"].append(dict(repo=repo, job=jid, reason="项目或采集未知"))
                continue
            with writing(self.db):
                old = self.db.execute("SELECT * FROM shadow_holds WHERE repo=? AND job=?", (repo, jid)).fetchone()
                actual = (receipts or {}).get((repo, jid))
                if not isinstance(actual, str) or not actual.strip():
                    actual = None
                observed = OBSERVED.get(job["status"])
                held = old and old["expires"] > now
                saved = self.db.execute("SELECT decision FROM shadow_choices WHERE repo=? AND job=?",
                                        (repo, jid)).fetchone()
                if observed or held or (actual and saved and (not old or old["expires"])):
                    # The runner label is not a receipt; only queued jobs can reserve.
                    reason = observed or ("已有预留" if held else "接单回执已到")
                    row = dict(repo=repo, job=jid, actual=actual, reason=reason)
                    if saved:
                        row.update(json.loads(saved["decision"]))
                    elif old:
                        row.update(generation=old["generation"], reserved=old["worker"])
                    result["choices"].append(row)
                    continue
                row = self._choose(job, policy, valid, inventory, by_name, now)
                row.update(repo=repo, job=jid, actual=actual)
                if row["suggested"]:
                    gen = old["generation"] + 1 if old else 1
                    self.db.execute("INSERT OR REPLACE INTO shadow_holds VALUES(?,?,?,?,?,?,?,?)",
                                    (repo, jid, row["suggested"], gen, now+60, *row.pop("charge")))
                    row["generation"] = gen
                decision = dict(current=row["current"], page=row["page"], reasons=row["reasons"],
                                reserved=row["suggested"], generation=row.get("generation"), decided=snap["at"])
                self.db.execute("INSERT OR REPLACE INTO shadow_choices VALUES(?,?,?)", (repo, jid, encode(decision)))
                result["choices"].append(row)
        return result

    def _choose(self, job, policy, valid, inventory, by_name, now):
        rows, requests = [], []
        for m in valid:
            name = m["name"]
            s = by_name[name]
            holds = self.db.execute("""SELECT coalesce(sum(memory),0),coalesce(sum(disk),0),
                coalesce(sum(temporary),0),count(*) FROM shadow_holds WHERE worker=? AND expires>?""",
                                    (name, now)).fetchone()
            limit = dispatch_limit(self.db, job["repo"], name, now, s.get("health"))
            requests.append(budget(m, s, job, policy, holds, now, caps.identity(inventory, name) is m, limit))
            # Use the old selector unchanged. The page flag is a third, independent observation.
            need = {k: job[k] for k in ("os", "arch", "mem", "disk") if k in job}
            old_input = {k: v for k, v in s.items() if v is not None}
            ok, why = pick.judge(m, old_input, need, datetime.fromtimestamp(now, pick.BJ))
            rows.append(dict(m=m, s=old_input, ok=ok, why=why, stopped=limit == 0))
        current = next((r["m"]["name"] for r in pick.rank(rows) if r["ok"]), None)
        page = [r["m"]["name"] for r in rows if r["s"].get("ok") is True]
        choices = decide("capacity", budgets=requests)["choices"]
        why = {}
        for r, choice, req in zip(rows, choices, requests, strict=True):
            r["ok"] = choice["allow"]
            r["charge"] = [choice["memory"], req["need_disk"], req["need_tmp"]]
            why[r["m"]["name"]] = "巡检停派或证据失效" if r["stopped"] else REASONS[choice["reason"]]
        selected = next((r for r in pick.rank(rows) if r["ok"]), None)
        result = dict(current=current, page=page, reasons=why, suggested=None)
        if selected:
            result.update(suggested=selected["m"]["name"], charge=selected["charge"])
        return result


def metrics(samples, elapsed, pending=0):
    waits = sorted(s["wait"] for s in samples if s["done"])
    costs = [s.get("cost") for s in samples]
    return dict(completed=len(waits), throughput=len(waits) / elapsed,
                p95=waits[ceil(len(waits)*.95)-1] if waits else None,
                cost=sum(costs) if all(number(v) is not None for v in costs) else None,
                wrong=sum(s["wrong"] for s in samples), pending=pending)


def panel(view):
    body = []
    for row in view["choices"]:
        reasons = "；".join(f"{k}：{v}" for k, v in row.get("reasons", {}).items())
        if "decided" in row:
            reasons = f'排队采集 {time_label(row["decided"])} · {reasons}'
        parts = [f'{row["repo"]} / {row["job"]}', "、".join(row.get("page", [])), row.get("current"),
                 row.get("suggested") or row.get("reserved"), row.get("actual"), row.get("generation"),
                 "；".join(filter(None, (row.get("reason"), reasons)))]
        body.append("<tr>" + "".join(f"<td>{text(p or '—')}</td>" for p in parts) + "</tr>")
    label = "数据未知，暂停建议" if view["state"] == "unknown" else "只读模拟，不派单"
    return ('<article class="rn" id="rn-shadow"><h3>调度对照</h3>'
            f'<p>{label} · {text(view["source"] or "无来源")} · {text(time_label(view["at"]))}</p>'
            '<div class="rn-scroll" role="region" tabindex="0" aria-label="调度对照"><table>'
            '<thead><tr><th>作业</th><th>页面</th><th>原选择器</th><th>建议</th><th>接单回执</th>'
            '<th>预留代次</th><th>依据</th></tr></thead><tbody>' + "".join(body) + '</tbody></table></div></article>')
