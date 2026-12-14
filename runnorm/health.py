"""W16: run independently from the scheduler; read facts, never kill or transfer a job."""
import json
from pathlib import Path
import sys
import time

from .console import text, time_label
from .engine import decide
from .store import digest, encode, open_store, writing

SCHEMA = """
CREATE TABLE IF NOT EXISTS checks(
 subject TEXT PRIMARY KEY, checked INTEGER, snapshot TEXT, signal TEXT);
CREATE TABLE IF NOT EXISTS alarms(
 subject TEXT, opened INTEGER, reason TEXT, cleared INTEGER, PRIMARY KEY(subject,opened));
"""
LABELS = {
    "loop": ("调度主循环停摆", "停派，独立巡检恢复记录"),
    "lost": ("执行端失联", "隔离，撤销旧写权并核对在途结果"),
    "quarantine": ("等待隔离对账", "确认旧写权已撤销、旧实例已对账"),
    "stale": ("采集已过期", "先恢复采集，不推断空闲"),
    "unknown": ("证据不足", "核实独立信号"),
    "pressure": ("磁盘拥塞", "限制新增重任务，恢复后逐级放量"),
    "approval": ("等待审批", "到时提醒审批人"),
    "dependency": ("等待依赖", "复核依赖和持有人"),
    "heartbeat": ("心跳中断", "独立核实服务存活"),
    "computing": ("静默计算", "继续观察资源与进度"),
    "stalled": ("疑似停滞", "核实持有人、依赖与进展，不自动终止"),
    "running": ("正常", "继续观察"),
}


def dispatch_limit(db, project, worker, now, reported=None):
    """None: not monitored. A missing probe cannot override a recorded stop."""
    reports = [] if reported is None else [reported]
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checks'").fetchone():
        row = db.execute("SELECT checked,snapshot FROM checks WHERE subject=?", (digest([project, worker]),)).fetchone()
        if row:
            try:
                saved = json.loads(row["snapshot"])
            except (TypeError, ValueError):
                return 0
            if not isinstance(saved, dict) or saved.get("checked") != row["checked"]:
                return 0
            reports.append(saved)
    ages = {"collected": 300, "loop_step": 180, "executor": 180, "heartbeat": 180}
    for r in reports:
        if (not isinstance(r, dict) or r.get("project") != project or r.get("worker") != worker
                or r.get("isolated") is not False or r.get("alert") is not False or r.get("stale") is not False
                or r.get("reason") not in ("running", "computing", "approval", "dependency")
                or any(type(r.get(k)) is not int for k in ("limit", "checked", "next", *ages))
                or not 0 < r["limit"] < 2**32 or not 0 <= r["checked"] <= now < min(r["next"], r["checked"]+120)
                or any(not 0 <= r[k] <= r["checked"] or now-r[k] > age for k, age in ages.items())):
            return 0
    return min((r["limit"] for r in reports), default=None)


class Monitor:
    def __init__(self, db):
        self.db = db
        db.executescript(SCHEMA)

    def check(self, project, worker, ci, signals, now, maximum=1):
        if (not all(isinstance(v, str) and v.strip() for v in (project, worker))
                or type(now) is not int or now < 0 or type(maximum) is not int or not 1 <= maximum < 2**32):
            raise ValueError("invalid observation")

        def stamp(value):
            return value if type(value) is int and 0 <= value <= now else None

        ci = ci if isinstance(ci, dict) else {}
        signals = signals if isinstance(signals, dict) else {}
        key = digest([project, worker])
        with writing(self.db):
            row = self.db.execute("SELECT * FROM checks WHERE subject=?", (key,)).fetchone()
            previous = json.loads(row["snapshot"]) if row else {}
            fingerprint = digest([ci, signals, maximum])
            if row and now <= row["checked"]:
                if row["checked"] == now and row["signal"] == fingerprint:
                    return previous
                raise ValueError("observation time did not advance")
            # sched.at is written by dispatch.write_status after its loop, not by cistat or watch.
            approval, remind = signals.get("approval"), signals.get("remind")
            waiting = isinstance(approval, str) and bool(approval.strip()) and type(remind) is int and remind >= 0
            if waiting:
                try:
                    time_label(remind)
                except (OverflowError, OSError, ValueError):
                    waiting = False
            sched = ci.get("sched")
            step = stamp(signals.get("loop_step", sched.get("at") if isinstance(sched, dict) else None))
            pressure, computing = signals.get("pressure"), signals.get("computing")
            facts = dict(now=now, collected=stamp(ci.get("at")), error=bool(ci.get("err") or ci.get("error")),
                         loop_step=step, direct_loop="loop_step" in signals, heartbeat=stamp(signals.get("heartbeat")),
                         executor=stamp(signals.get("executor")), progress=stamp(signals.get("progress")),
                         pressure=pressure if type(pressure) is bool else None,
                         computing=computing if type(computing) is bool else None,
                         approval=waiting, dependency=bool(signals.get("dependency")),
                         previous_limit=previous.get("limit", 0), max_heavy=maximum)
            report = decide("health", facts=facts)
            if previous.get("isolated") and not (signals.get("fenced") is True and signals.get("reconciled") is True):
                report.update(isolated=True, alert=True, limit=0, next=now+60)
                if report["reason"] not in ("lost", "loop"):
                    report.update(reason="quarantine")
            if report["limit"] > previous.get("limit", 0) and previous:
                due = previous.get("raise_at", min(previous["next"], previous["checked"]+120))
                if now < due or step <= (previous["loop_step"] or 0):
                    report["limit"] = previous["limit"]
                    if now < due:
                        report["next"] = min(report["next"], due)
            if report["reason"] == "approval":
                report.update(approval=approval, remind=remind)
                if now < remind < report["next"]:
                    report.update(raise_at=report["next"], next=remind)
            report.update(project=project, worker=worker, checked=now, collected=facts["collected"],
                          loop_step=step, direct_loop=facts["direct_loop"], progress=facts["progress"],
                          heartbeat=facts["heartbeat"], executor=facts["executor"], changed=bool(signals.get("changed")))
            # An inconclusive sample is not recovery, nor a reason to reopen the same alarm.
            if report["alert"] or report["limit"]:
                active = self.db.execute("SELECT reason FROM alarms WHERE subject=? AND cleared IS NULL", (key,)).fetchone()
                if active and active["reason"] != report["reason"]:
                    self.db.execute("UPDATE alarms SET cleared=? WHERE subject=? AND cleared IS NULL", (now, key))
                if report["alert"] and (not active or active["reason"] != report["reason"]):
                    self.db.execute("INSERT INTO alarms VALUES(?,?,?,NULL)", (key, now, report["reason"]))
            self.db.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)", (key, now, encode(report), fingerprint))
            return report


def panel(health):
    rows = []
    for item in health:
        label, advice = LABELS[item["reason"]]
        if item.get("approval"):
            remind = item.get("remind", item["next"])
            label_time = "下次提醒" if remind > item["checked"] else "提醒已到期"
            advice += f' · {item["approval"]} · {label_time} {time_label(remind)}'
        source = "独立读取" if item.get("direct_loop") else "随采集"
        cells = [item["worker"], label, time_label(item["collected"]), time_label(item["loop_step"]) + " · " + source,
                 time_label(item["executor"]), time_label(item["progress"]), "告警" if item["alert"] else "观察",
                 time_label(item["next"]), advice]
        rows.append("<tr>" + "".join(f"<td>{text(v)}</td>" for v in cells) + "</tr>")
    return ('<article class="rn" id="rn-health"><h3>独立巡检</h3><p>页面变化不代表任务进展。只读，不自动终止。</p>'
            '<div class="rn-scroll" role="region" tabindex="0" aria-label="独立巡检"><table>'
            '<thead><tr><th>机器</th><th>判断</th><th>采集</th><th>主循环</th><th>执行端</th><th>进展</th>'
            '<th>告警</th><th>下次检查</th><th>建议</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div></article>')


def main(argv):
    if len(argv) not in (1, 2) or not all(Path(arg).is_absolute() for arg in argv):
        raise SystemExit("usage: python -m runnorm.health ABSOLUTE_PRIVATE_DB [ABSOLUTE_DISPATCH_STATUS] < observation.json")
    from .actions import guardstate
    try:
        payload = json.load(sys.stdin.buffer, object_pairs_hook=guardstate.unique)
        if (not isinstance(payload, dict) or type(payload.get("maximum", 1)) is not int
                or not 0 < payload.get("maximum", 1) < 2**32
                or not all(isinstance(payload.get(k), str) and payload[k].strip() for k in ("project", "worker"))):
            raise ValueError
    except (ValueError, RecursionError):
        print("需要有效的巡检对象和并发上限，字段不可重复", file=sys.stderr)
        return 2
    signals = payload.get("signals")
    if not isinstance(signals, dict):
        signals = {}
    if len(argv) == 2:
        # Read dispatch.write_status directly. A failed independent read must not use cached success.
        path = Path(argv[1])
        try:
            status = (json.loads(path.read_bytes(), object_pairs_hook=guardstate.unique)
                      if path.is_file() and not path.is_symlink() else None)
        except (OSError, ValueError, RecursionError):
            status = None
        signals["loop_step"] = status.get("at") if isinstance(status, dict) else None
    db = open_store(argv[0])
    try:
        report = Monitor(db).check(payload["project"], payload["worker"], payload.get("ci"), signals,
                                   int(time.time()), payload.get("maximum", 1))
        print(encode(report))
        return 1 if report["alert"] else 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
