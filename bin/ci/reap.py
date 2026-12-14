"""收尾已结束的本地编译机（2026-12-13 加，依据：教训 2026-12-13 GitHub 已把任务标 failure，本机 pytest 还跑了 8 分钟，
占着唯一重任务名额让别的 PR 排队 40 分钟；手动结束后 1 分钟内接上。用户 2026-12-13 13:17 北京「那就按建议来」）。
调度每轮调 step()：本机在跑的每个任务，每 INTERVAL 秒查一次它在 GitHub 上的状态；
已 completed、是本机这台编译机跑的、结束超过 GRACE 秒（给编译机自己正常退出留时间），就结束本地进程树，名额随之释放。
保守：查接口出错、任务是别的编译机跑的（一次性编译机可能接走同标签的另一个任务）、还没结束，一律不动。
没接到活（2026-12-13 加，计划 docs/plans/any-free-machine.md 第 3 条，用户 2026-12-13 14:32 北京「按推荐，批了」）：
两台同时为一个任务起了编译机，GitHub 只派给一个。本机编译机起来超过 IDLE 秒、任务已不在排队且不是本机编译机接的
（被别的编译机接走或已结束）、本机编译机下面没有 Runner.Worker 子进程（没在跑任何任务），就结束进程、从 GitHub 注销这台编译机，
任务目录由 run_one 收尾删掉，名额随之释放。"""
import calendar, os, signal, time

INTERVAL = 120   # 每个任务多久查一次 GitHub
GRACE = 90       # GitHub 标结束后再等这么久，编译机还没自己退出才结束它
TERM_WAIT = 10   # SIGTERM 后等这么久，还在就 SIGKILL
IDLE = 180       # 编译机起来超过这么久还没接到本任务、也没在跑别的任务，就注销
WORKER = "Runner.Worker"   # 编译机真正跑任务的子进程名（/proc/<pid>/comm，不读命令行）


def _ts(s):
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ")) if s else None


def _children():
    """{父 pid: [子 pid]}，读 /proc。"""
    out = {}
    for p in os.listdir("/proc"):
        if not p.isdigit(): continue
        try:
            with open(f"/proc/{p}/stat") as f: ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError): continue
        out.setdefault(ppid, []).append(int(p))
    return out


def _in_dir(workdir):
    """当前目录或程序在任务目录里的进程（父进程已退、被收养到 1 号的也算）。"""
    hit, root = [], os.path.realpath(workdir) + os.sep
    for p in os.listdir("/proc"):
        if not p.isdigit(): continue
        for link in ("cwd", "exe"):
            try:
                if (os.path.realpath(os.readlink(f"/proc/{p}/{link}")) + os.sep).startswith(root):
                    hit.append(int(p)); break
            except OSError: pass
    return hit


def tree(pid, workdir=None, children=None, in_dir=None):
    """pid 和它全部后代，再加任务目录里的进程。"""
    kids = _children() if children is None else children
    seen, todo = set(), [pid]
    while todo:
        p = todo.pop()
        if p in seen: continue
        seen.add(p); todo += kids.get(p, [])
    if workdir: seen |= set((_in_dir if in_dir is None else in_dir)(workdir))
    seen.discard(os.getpid())
    return seen


def _comm(pid):
    try:
        with open(f"/proc/{pid}/comm") as f: return f.read().strip()
    except OSError: return ""


def has_worker(proc, workdir, comm=_comm, tree_of=None):
    """本机这台编译机有没有在跑任务：它的进程树里有没有 Runner.Worker。"""
    return any(comm(p) == WORKER for p in (tree_of or tree)(proc.pid, workdir))


def kill_tree(proc, workdir, sleep=time.sleep):
    """先 TERM 整棵树，等 TERM_WAIT 秒，还在的 KILL。返回结束的进程数。"""
    pids = tree(proc.pid, workdir)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in sorted(pids):
            try: os.kill(p, sig)
            except (ProcessLookupError, PermissionError): pass
        if sig == signal.SIGTERM:
            sleep(TERM_WAIT)
            pids = {p for p in pids if os.path.exists(f"/proc/{p}")} | tree(proc.pid, workdir)
            if not pids: break
    return len(pids)


class Reaper:
    def __init__(self, api, owner, log, now=time.time, kill=kill_tree, busy=has_worker):
        self.api, self.owner, self.log, self.now, self.kill, self.busy = api, owner, log, now, kill, busy
        self.jobs = {}   # job_id -> {"repo", "runner", "proc", "dir", "checked", "reaped"}

    def add(self, job_id, repo, runner, proc, workdir):
        self.jobs[job_id] = {"repo": repo, "runner": runner, "proc": proc, "dir": workdir,
                             "checked": self.now(), "started": self.now(), "reaped": False}

    def drop(self, job_id):
        self.jobs.pop(job_id, None)

    def reaped(self, job_id):
        return self.jobs.get(job_id, {}).get("reaped", False)

    def step(self):
        now = self.now()
        for jid, j in list(self.jobs.items()):
            if j["reaped"] or now - j["checked"] < INTERVAL: continue
            if j["proc"].poll() is not None: continue   # 已自己退出，worker 会收尾
            j["checked"] = now
            try:
                st = self.api("GET", f"/repos/{self.owner}/{j['repo']}/actions/jobs/{jid}")
            except Exception as e:
                self.log("查任务状态失败，不动", j["repo"], jid, repr(e)); continue
            if st.get("runner_name") != j["runner"]:
                taken = st.get("status") == "completed" or bool(st.get("runner_name"))   # 已结束，或已有别的编译机接走
                if taken and now - j["started"] >= IDLE and not self.busy(j["proc"], j["dir"]):
                    self.idle(jid, j, st)
                continue
            if st.get("status") != "completed": continue
            done = _ts(st.get("completed_at"))
            if done is None or not st.get("conclusion") or now - done < GRACE: continue
            if self.jobs.get(jid) is not j or j["proc"].poll() is not None: continue
            j["reaped"] = True
            n = self.kill(j["proc"], j["dir"])
            self.log("收尾", j["repo"], jid, f"GitHub 已结束（{st.get('conclusion')}），本机还在跑，结束 {n} 个进程，释放名额")

    def idle(self, jid, j, st):
        """没接到活的编译机：结束进程、从 GitHub 注销（注销失败只记日志，GitHub 会自己清离线的一次性编译机）。"""
        if self.jobs.get(jid) is not j or j["proc"].poll() is not None: return
        j["reaped"] = True
        n = self.kill(j["proc"], j["dir"])
        why = "已结束" if st.get("status") == "completed" else "被别的编译机接走"
        self.log("没接到活", j["repo"], jid, f"任务{why}（{st.get('runner_name') or '无编译机'}），本机编译机空等，结束 {n} 个进程并注销")
        try:
            path = f"/repos/{self.owner}/{j['repo']}/actions/runners"
            for r in self.api("GET", f"{path}?per_page=100").get("runners", []):
                if (r.get("name") == j["runner"] and r.get("busy") is False
                        and r.get("status") == "offline" and self.jobs.get(jid) is j):
                    self.api("DELETE", f"{path}/{r['id']}")
        except Exception as e:
            self.log("注销编译机失败", j["repo"], j["runner"], repr(e))
