"""只对同一仓库、运行、提交和代次处理卡顿。意图先落盘，写入结果不明时只读对账。"""
import calendar
import re
import time

import guardstate

ALERT_AFTER = 600
RERUN_AFTER = 900
KEEP = 7 * 86400


def age(run, now):
    t = run.get("run_started_at") or run.get("created_at")
    return now - calendar.timegm(time.strptime(t, "%Y-%m-%dT%H:%M:%SZ")) if t else 0


def valid_receipt(value):
    return isinstance(value, str) and bool(value.strip())


def same(run, rid, state):
    return (type(run.get("id")) is int and type(run.get("run_attempt")) is int
            and run["id"] == rid and run.get("head_sha") == state["sha"]
            and run.get("run_attempt") == state["attempt"])


class Stuck:
    def __init__(self, api, owner, alert, state_file, now=time.time, reader=None):
        self.api, self.owner, self.alert, self.file, self.now = api, owner, alert, state_file, now
        self.reader = reader
        self.alerted = set()
        self.load()

    def load(self):
        data = guardstate.read(self.file)
        if any(not re.fullmatch("[1-9][0-9]*", k) or not isinstance(v, dict)
               or not isinstance(v.get("stage"), str) for k, v in data.items()):
            raise ValueError("卡顿账本无法核验")
        current = {int(k): v for k, v in data.items()}
        if getattr(self, "state", {}).keys() - current.keys():
            raise ValueError("卡顿账本缺项，不能重发")
        self.state = current

    def stage(self, state, name):
        state.update(stage=name, at=self.now())
        guardstate.save(self.file, self.state)

    def cancel(self, repo, run, known):
        rid, elapsed = run["id"], age(run, self.now())
        if rid in known or run.get("status") != "queued" or elapsed <= ALERT_AFTER:
            return
        if rid not in self.alerted:
            self.alerted.add(rid)
            self.alert(f"{repo} 运行 {rid} 已排队 {int(elapsed // 60)} 分钟，调度看不见它的任务")
        attempt, sha = run.get("run_attempt"), run.get("head_sha")
        if (rid in self.state or not RERUN_AFTER < elapsed < KEEP
                or type(attempt) is not int or attempt != 1 or type(rid) is not int or rid <= 0
                or not re.fullmatch("[a-f0-9]{40}", sha or "") or not re.fullmatch(r"[\w.-]+", repo)
                or repo in (".", "..")):
            return
        path = f"/repos/{self.owner}/{repo}/actions/runs/{rid}"
        state = dict(repo=repo, sha=sha, attempt=attempt)
        latest = self.api("GET", path)
        if (not same(latest, rid, state) or latest.get("status") != "queued"
                or latest.get("conclusion") is not None or not RERUN_AFTER < age(latest, self.now()) < KEEP):
            return
        self.state[rid] = state
        self.stage(state, "cancel_intent")
        result = self.api("POST", path + "/cancel")
        if isinstance(result, dict) and result.get("accepted") is True and valid_receipt(result.get("request_id")):
            state["request_id"] = result["request_id"]
            self.stage(state, "accepted")
        else:
            self.alert(f"{repo} 运行 {rid} 取消未核实，禁止重发")

    def reconcile(self, rid, state, known):
        if state.get("stage") not in ("accepted", "cancel_intent", "rerun_intent"):
            return  # 旧 cancelled 记录无代次或独立凭据，绝不补写。
        repo, sha = state.get("repo"), state.get("sha")
        if (not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+", repo) or repo in (".", "..")
                or type(state.get("attempt")) is not int or state["attempt"] != 1
                or not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{40}", sha)):
            raise ValueError("无法确认取消对象")
        path = f"/repos/{self.owner}/{repo}/actions/runs/{rid}"
        run = self.api("GET", path)
        if not same(run, rid, state):
            self.stage(state, "changed")
            return
        if run.get("status") != "completed":
            return
        if run.get("conclusion") != "cancelled":
            self.stage(state, "finished")
            return
        at = state.get("at")
        if (state["stage"] != "accepted" or rid in known or not valid_receipt(state.get("request_id"))
                or type(at) not in (int, float) or not 0 <= at <= self.now() < at + KEEP):
            return
        # 202 和 cancelled 不能区分同时发生的人工取消；另核本次请求的受信回执。
        proof = dict(action="confirm_cancel", repo=f"{self.owner}/{repo}", run=rid,
                     attempt=state["attempt"], sha=state["sha"], request_id=state["request_id"])
        if not guardstate.permits(f"cancel-{rid}-{state['attempt']}", proof, self.reader):
            if (rid, "proof") not in self.alerted:
                self.alerted.add((rid, "proof"))
                self.alert(f"{repo} 运行 {rid} 缺本次取消的独立回执，暂停重跑")
            return
        self.stage(state, "rerun_intent")
        if not guardstate.permits(f"cancel-{rid}-{state['attempt']}", proof, self.reader):
            return
        latest = self.api("GET", path)
        if (not same(latest, rid, state) or latest.get("status") != "completed"
                or latest.get("conclusion") != "cancelled" or not at <= self.now() < at + KEEP):
            self.stage(state, "changed")
            return
        self.api("POST", path + "/rerun")
        self.stage(state, "rerun")
        self.alert(f"{repo} 运行 {rid} 已请求重跑一次")

    def check(self, queued_runs, known_runs):
        with guardstate.locked(self.file):
            self.load()
            for repo, run in queued_runs:
                self.cancel(repo, run, known_runs)
            for rid, state in list(self.state.items()):
                self.reconcile(rid, state, known_runs)
