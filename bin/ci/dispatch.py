#!/usr/bin/env python3
"""服务器编译机调度：每分钟看 GOXF 所有私有仓库的排队任务，本机能跑的就临时注册一次性编译机去跑，跑完自动注销、删工作目录。
令牌读 /root/keys/github-pat.txt（只在内存里用）；任务以 ci 用户运行，读不到 /root。重任务个数按设定（可按内存与负载动态派，见 settings.py）。
按机器清单核验身份、禁用和能力；主调度负责卡顿及既有公开记录恢复。见 CI.md，#175。
提醒写 /root/ops/ALERTS.md（不弹窗，Hark 教训检查发现非空即处理时带给用户）。"""
import json, os, shutil, subprocess, sys, threading, time, urllib.request, urllib.error, tarfile, calendar
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import overflow, stuck, settings, bridgerun, reap, caps, guardstate
S = settings.load()   # 机器设定：标签、并发、私密配置路径、架构（见 settings.py，默认 = 主服务器原值）

BASE = "/data/ci"
DIST = f"{BASE}/runner-dist"
JOBS = f"{BASE}/jobs"
CACHE = f"{BASE}/cache"
LABEL = S["label"]
PEERS = S["peer_labels"] | {caps.POOL}   # 别台编译机的标签、公共池标记：排队不算「调度看不见」
PRIMARY = S["role"] == "primary"
ARCH = S["arch"]          # x64 / arm64：决定下载哪个编译机程序、编译机带哪个架构标签
PICK = "ci-pick"   # 只做几秒判断的任务（如「选编译机」）：编译机只带这个标签，接不走重任务，所以不用等同仓库重任务先派
OWNER = "GOXF"
TOKEN_FILE = S["token_file"]
POLL = 60
STATUS = f"{BASE}/status.json"   # 给 ci 用户读的排队状态（不含令牌），仓库流程里的「选编译机」读它
CONFIG = S["config"]
ALERTS = S["alerts"]
OFFLINE_AFTER = 600   # 开发机离线超过这么多秒写一条提醒（只提醒，任务按能力由空闲机器接）
CLAIM_DELAY = S["claim_delay"]   # 非本机标签的任务排队超过这么多秒才接（主服务器 60、A1 0，见 settings.py）
NOBODY_AFTER = 180   # 任务需求没有任何已知编译机能满足、排队超过这么久写一条提醒
def load_config():
    try:
        with open(CONFIG) as f: return json.load(f)
    except FileNotFoundError: return {}
CFG = load_config()
DEV_RUNNERS = CFG.get("dev_runners", {}) if PRIMARY else {}   # 仓库 -> 它自有常驻编译机（开发机），主服务器看在线、写状态
def dev_label(repo):
    v = DEV_RUNNERS.get(repo); return v.get("label") if isinstance(v, dict) else v
LMAP = caps.label_map(CFG)          # 标签 -> 需求（两台都要知道开发机标签算 Windows，免得 Linux 机器接）
MACHINES = caps.load_machines(S["machines"])   # 机器清单（读不到就不派）
caps.apply_capacity(S, caps.find_self(MACHINES, LABEL))   # 清单写了 mem_per_heavy / mem_reserve 就优先用
MY_CAPS = caps.own_caps(S, MACHINES)   # 本机能给什么：清单的 os、arch、labels、tools
NO_REASSIGN = CFG.get("no_reassign", []) if PRIMARY else []   # 主服务器不按能力接的任务（2026-12-13 加，见 reap 同 PR）
def no_reassign(repo, job):
    """私密配置 "no_reassign": ["<仓库>" 或 "<仓库>:<任务名开头>"]：主服务器不接，留给别台（A1 不读这份名单）。"""
    name = job.get("name") or ""
    return any(e == repo or (e.startswith(repo + ":") and name.startswith(e[len(repo) + 1:])) for e in NO_REASSIGN)
MAX_TOTAL = S["max_total"]   # 同时最多几个任务（主服务器 3）
MAX_HEAVY = S["max_heavy"]   # 吃内存的任务（没标 light 的）一次最多几个（主服务器 1）
log = lambda *a: print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)

def mem_avail_gb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"): return int(line.split()[1]) / 1048576
    except OSError: pass
    return None

def room_for_heavy(per=None, reserve=None, mem=None, load=None, cores=None):
    """按容量派（2026-12-13 加）：本机此刻还放得下一个重任务吗。per=0 不看内存（老行为）。
    刚开的任务还没吃满内存，所以同一轮最多新开一个重任务（见 main），下一轮再看。"""
    per = S["mem_per_heavy_gb"] if per is None else per
    if not per: return True
    reserve = S["mem_reserve_gb"] if reserve is None else reserve
    mem = mem_avail_gb() if mem is None else mem
    if mem is not None and mem - reserve < per: return False
    cores = cores or settings.cpu_count()
    if load is None:
        try: load = os.getloadavg()[0]
        except OSError: load = 0
    return load < cores

def alert(msg):
    import datetime
    t = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    log("提醒", msg)
    try:
        with open(ALERTS, "a") as f: f.write(f"- {t} 北京 · {msg}\n")
    except OSError as e: log("写提醒失败", repr(e))

_devnull_warned = False
def check_devnull():
    """/dev/null 不是字符设备（被写成普通文件）时编译机一启动就 Permission denied：提醒一次，不自动修（2026-12-06 加，依据：教训 2026-12-06 一条，用户 2026-12-06 12:04 北京批）。"""
    global _devnull_warned
    import stat
    try: bad = not stat.S_ISCHR(os.stat("/dev/null").st_mode)
    except OSError: bad = True
    if bad and not _devnull_warned:
        alert("/dev/null 不是字符设备（编译会报 Permission denied）：先查谁写的，再 rm -f /dev/null && mknod -m 666 /dev/null c 1 3")
    _devnull_warned = bad

def is_heavy(kind):
    """kind：False 重任务，True 轻任务，PICK 选编译机，("any", 标签) 按能力接的任务（标了 light 算轻，其余算重）。"""
    if isinstance(kind, tuple): return not any(caps.norm(l) == "light" for l in kind[1])
    return kind is False

class DevWatch:
    """开发机离线只提醒，不触发改派。"""
    def __init__(self, now=time.time, msgs=None): self.since, self.now, self.warned, self.msgs = {}, now, set(), msgs
    def update(self, states):
        for repo, st in states.items():
            if st.get("unknown"): continue
            if st.get("online"):
                if repo in self.since and self.since[repo] is None:
                    alert(self.msgs[1] if self.msgs else f"{repo} 开发机编译机恢复在线")
                self.since.pop(repo, None)
            else:
                first = repo not in self.since
                if first: self.since[repo] = self.now()
                elif self.since[repo] is not None and self.now() - self.since[repo] >= OFFLINE_AFTER:
                    alert(self.msgs[0] if self.msgs else f"{repo} 开发机编译机离线超过 {OFFLINE_AFTER // 60} 分钟（它的任务按能力由空闲机器接）")
                    self.since[repo] = None   # None = 已确认离线
    def offline(self, repo): return repo in self.since and self.since[repo] is None

POOL_CAPS = []   # 所有已知编译机的能力（main 里算，桥配置读进来之后）
def warn_nobody(repo, job, need, w):
    """主服务器：任务需求没有任何已知编译机能满足（如只写 ARM64+windows、macos、没人声明的工具），提醒一次（保留原「接不了只提醒」）。"""
    if not PRIMARY or job["id"] in w.warned or not POOL_CAPS or caps.anyone(need, POOL_CAPS): return
    if caps.age(job.get("created_at")) <= NOBODY_AFTER: return
    w.warned.add(job["id"])
    alert(f"{repo} 任务 {job['id']} 需要 {'、'.join(sorted(need)) or '（无）'}，没有自建编译机能跑，继续等（能力来自机器清单的 os、arch、labels、tools）")

def local_ready(labels=()):
    fresh = caps.load_machines(S["machines"])
    old, current = caps.find_self(MACHINES, LABEL), caps.find_self(fresh, LABEL)
    if not current or not old or current["name"] != old["name"] or current["kind"] != old["kind"]:
        return False
    have = caps.own_caps(dict(S, label=LABEL), fresh)
    return caps.can_run({"linux", caps.norm(ARCH)} | caps.needs(labels, lmap=LMAP), have)


def classify(repo, job, w):
    """排队中的一个任务该怎么派：返回 kind，或 None 表示本机这轮不接。"""
    labels = job["labels"]
    if not caps.self_hosted(labels) or not local_ready(): return None
    if PICK in labels: return PICK if local_ready(labels) else None
    if LABEL in labels: return ("light" in labels) if local_ready(labels) else None
    need = caps.needs(labels, lmap=LMAP)
    if not caps.can_run(need, MY_CAPS) or not local_ready(labels):
        warn_nobody(repo, job, need, w); return None
    if no_reassign(repo, job):
        if job["id"] not in w.warned:
            w.warned.add(job["id"]); log("登记了不改派主服务器，留给别台", repo, job["id"])
        return None
    if caps.age(job.get("created_at")) <= CLAIM_DELAY: return None   # 风险低的机器先出手（machine-pick.md 第 4 条）
    return ("any", tuple(labels))

def api(method, path, body=None):
    return guardstate.github(TOKEN_FILE, method, path, body)
_repos, _repos_at = [], 0
def private_repos():
    global _repos, _repos_at
    if time.time() - _repos_at > 600:
        out, page = [], 1
        while True:
            rs = api("GET", f"/user/repos?affiliation=owner&per_page=100&page={page}")
            out += [r["name"] for r in rs if r["private"] and not r["archived"] and r["owner"]["login"] == OWNER]
            if len(rs) < 100: break
            page += 1
        _repos, _repos_at = out, time.time()
    return _repos

watch = DevWatch()
JOBINFO = {}   # job_id -> {"age", "event", "run", "pr"}：排队提醒与卡顿识别
QUEUED_RUNS = []  # [(仓库, run)]：本轮看到的排队中的运行，给 stuck 查卡住的
PEER_RUNS = set() # 有任务排给别台编译机的运行：stuck 不当它「看不见」
WIN_QUEUED = []   # [(排队时间, 仓库, job_id, 标签)]：只有桥的 Windows 机器能接的排队任务（bridgerun.py，2026-12-13）
RECENT_N = 20     # 另看最近这么多条运行（不带 status 筛选）

def candidate_runs(repo):
    """要看的运行：status=queued / in_progress 筛选，再补最近 RECENT_N 条里没结束的。
    2026-12-05 加，依据：教训 2026-12-04 status=queued 筛选查不到一条排队中的运行，调度没派。"""
    runs = {}
    for st in ("queued", "in_progress"):
        for run in api("GET", f"/repos/{OWNER}/{repo}/actions/runs?status={st}&per_page=10")["workflow_runs"]:
            runs[run["id"]] = run
    for run in api("GET", f"/repos/{OWNER}/{repo}/actions/runs?per_page={RECENT_N}")["workflow_runs"]:
        if run.get("status") in ("queued", "in_progress"): runs.setdefault(run["id"], run)
    for run in runs.values():
        if run.get("status") == "queued": QUEUED_RUNS.append((repo, run))
    return list(runs.values())

def waiting_jobs(repo):
    """返回 [(排队时间, 仓库, job_id, 是否轻任务)]。一个 run 的第一个任务开跑后 run 就是 in_progress，所以两种都看（见 candidate_runs）。"""
    out = []
    for run in candidate_runs(repo):
        for j in api("GET", f"/repos/{OWNER}/{repo}/actions/runs/{run['id']}/jobs?filter=latest")["jobs"]:
            if j["status"] == "queued":
                if PEERS & set(j["labels"]) or (caps.self_hosted(j["labels"]) and caps.anyone(caps.needs(j["labels"], lmap=LMAP), POOL_CAPS)):
                    PEER_RUNS.add(run["id"])   # 有机器能接（可能只是还在等 claim_delay）：stuck 不当它「看不见」
                kind = classify(repo, j, watch)
                if PRIMARY and BR.machines and kind is None and BR.wants(j["labels"], caps.age(j.get("created_at"))):
                    WIN_QUEUED.append((j.get("created_at") or "", repo, j["id"], list(j["labels"])))
                    PEER_RUNS.add(run["id"])   # 有机器能接，stuck 不当它「看不见」
                if kind is not None or dev_label(repo) in j["labels"]:
                    if kind is not None: out.append((j.get("created_at") or "", repo, j["id"], kind))
                    c = j.get("created_at")
                    JOBINFO[j["id"]] = {"age": time.time() - calendar.timegm(time.strptime(c, "%Y-%m-%dT%H:%M:%SZ")) if c else 0,
                                        "event": run["event"], "run": run["id"],
                                        "pr": (run.get("pull_requests") or [{}])[0].get("number")}
    return out

_ver_at = 0
def ensure_dist():
    """装好/更新编译机程序（每天看一次新版本）。"""
    global _ver_at
    if os.path.exists(f"{DIST}/run.sh") and time.time() - _ver_at < 86400:
        return
    _ver_at = time.time()
    rel = api("GET", "/repos/actions/runner/releases/latest")
    ver = rel["tag_name"].lstrip("v")
    cur = open(f"{DIST}/.version").read().strip() if os.path.exists(f"{DIST}/.version") else ""
    if cur == ver: return
    url = f"https://github.com/actions/runner/releases/download/v{ver}/actions-runner-linux-{ARCH}-{ver}.tar.gz"
    log("下载编译机程序", ver)
    tmp = f"{BASE}/runner-new"
    shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    tgz = f"{tmp}.tgz"
    urllib.request.urlretrieve(url, tgz)
    with tarfile.open(tgz) as t: t.extractall(tmp)
    os.remove(tgz)
    with open(f"{tmp}/.version", "w") as f: f.write(ver)
    with open(f"{tmp}/.env", "w") as f:   # 缓存都放 /data/ci/cache，跑完保留
        f.write(f"RUNNER_TOOL_CACHE={CACHE}/toolcache\nXDG_CACHE_HOME={CACHE}/xdg\n"
                f"npm_config_cache={CACHE}/npm\nnpm_config_store_dir={CACHE}/pnpm-store\n"
                f"HOME={BASE}/home\nLANG=C.UTF-8\n")
        f.write("".join(f"{k}={v}\n" for k, v in S["runner_env"].items()))   # 默认没有，主服务器 .env 不变
    shutil.rmtree(DIST, ignore_errors=True); os.rename(tmp, DIST)
    subprocess.run(["chown", "-R", "ci:ci", DIST])

def tidy():
    """数据盘空间里用了超过 80% 就清缓存。"""
    st = os.statvfs(BASE)
    used = 1 - st.f_bavail / st.f_blocks
    if used > 0.8:
        log(f"空间已用 {used:.0%}，清缓存")
        shutil.rmtree(CACHE, ignore_errors=True)
        os.makedirs(CACHE); subprocess.run(["chown", "ci:ci", CACHE])

def jitconfig(repo, name, labels, permitted):
    return guardstate.jitconfig(api, OWNER, repo, name, labels, permitted)

PENDING_WARN = 600   # 任务排队超过 10 分钟写提醒（2026-12-03 教训：PR 任务 pending 16 分钟没人知道）
_pending_warned = set()
def warn_pending(alljobs):
    for _, repo, jid, _ in alljobs:
        info = JOBINFO.get(jid, {})
        if info.get("age", 0) > PENDING_WARN and jid not in _pending_warned:
            _pending_warned.add(jid)
            pr = f" PR #{info['pr']}" if info.get("pr") else ""
            alert(f"{repo}{pr} 任务 {jid} 已排队 {int(info['age'] // 60)} 分钟（先跑 python3 bin/machines-idle.py，云电脑等别处空着就改派或并行先跑，见 docs/machine-pick.md、CI.md）")

def run_one(repo, job_id, light):
    base = ["self-hosted", "linux", "x64" if ARCH == "x64" else "ARM64"]
    if isinstance(light, tuple):   # 按能力接：带上任务要的全部标签（含原定机器标签），GitHub 才会派给它
        labels = base + [l for l in light[1] if l.lower() not in [b.lower() for b in base]]
    else:
        labels = base + ([PICK] if light == PICK else [LABEL] + (["light"] if light else []))
    if not local_ready(labels): return
    d = f"{JOBS}/{job_id}"
    if type(job_id) is not int or job_id <= 0 or os.path.lexists(d): return
    cfg = jitconfig(repo, f"{S['name_prefix']}-{repo}-{job_id}", labels, lambda: local_ready(labels))
    if not local_ready(labels): return
    os.mkdir(d, 0o700)
    subprocess.run(["cp", "-a", DIST + "/.", d], check=True)
    log("开跑", repo, job_id, ("接" + ("轻" if not is_heavy(light) else "重")) if isinstance(light, tuple) else "选" if light == PICK else "轻" if light else "重")
    if not local_ready(labels):
        shutil.rmtree(d, ignore_errors=True)
        return
    p = subprocess.Popen(["runuser", "-u", "ci", "--", f"{d}/run.sh", "--jitconfig", cfg], cwd=d)
    RP.add(job_id, repo, f"{S['name_prefix']}-{repo}-{job_id}", p, d)   # GitHub 已结束本机还在跑就收尾（reap.py）
    try:
        p.wait(timeout=3 * 3600)
    except subprocess.TimeoutExpired:
        log("运行已满 3 小时，保留占位，等待独立终态核对", repo, job_id)
        p.wait()
    RP.drop(job_id)
    shutil.rmtree(d, ignore_errors=True)
    log("结束并清理", repo, job_id)

def dev_runner_state():
    """各仓库常驻开发机编译机在不在线、忙不忙；查不到时 online 记 False 并标 unknown（不算离线计时，免得接口出错就改派）。"""
    out = {}
    for repo in DEV_RUNNERS:
        label = dev_label(repo)
        try:
            rs = api("GET", f"/repos/{OWNER}/{repo}/actions/runners?per_page=100")["runners"]
            mine = [r for r in rs if label in [l["name"] for l in r["labels"]]]
            out[repo] = {"online": any(r["status"] == "online" for r in mine),
                         "busy": all(r["busy"] for r in mine if r["status"] == "online") if mine else False}
        except Exception as e:
            log("查常驻编译机失败", repo, repr(e))
            out[repo] = {"online": False, "busy": False, "unknown": True}
    return out

def write_status(alljobs, devs):
    with lock:
        heavy_running = sum(1 for v in running.values() if is_heavy(v))
    heavy_waiting = sum(1 for _, _, jid, l in alljobs if is_heavy(l) and jid not in running)
    st = {"at": int(time.time()), "heavy_running": heavy_running, "heavy_waiting": heavy_waiting,
          "dev_runner": next(iter(devs.values()), {}), "dev_runners": devs,
          "dev_offline": sorted(r for r in devs if watch.offline(r))}
    tmp = STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATUS)

RP = reap.Reaper(lambda *a: api(*a), OWNER, lambda *a: log(*a))
running = {}          # job_id -> 是否轻任务
lock = threading.Lock()

BR = bridgerun.BridgeRunners(CFG if PRIMARY else {}, lambda *a: jitconfig(*a), lambda *a: log(*a), machines=MACHINES, inventory=lambda: caps.load_machines(S["machines"]))
POOL_CAPS[:] = caps.pool_caps(S, CFG, BR.machines, MACHINES)
_br_busy = threading.Lock()
def bridge_step():
    """只有桥的 Windows 机器：过 80% 门槛才发任务。经桥要几秒，放后台线程，上一轮没做完就跳过。"""
    if not BR.machines or not _br_busy.acquire(blocking=False): return
    q = list(WIN_QUEUED)
    def go():
        try: BR.step(q, [j for _, _, j, _ in q])
        except Exception as e: log("桥编译机出错", repr(e))
        finally: _br_busy.release()
    threading.Thread(target=go, daemon=True).start()

def worker(repo, job_id, light):
    try:
        run_one(repo, job_id, light)
    except Exception as e:
        log("任务出错", repo, job_id, repr(e))
    finally:
        with lock:
            running.pop(job_id, None)

def main():
    ov = overflow.Overflow(api, OWNER, alert, CFG, f"{BASE}/overflow", TOKEN_FILE)
    sk = stuck.Stuck(api, OWNER, alert, f"{BASE}/stuck.json")
    log("启动", LABEL, S["role"], ARCH, f"重任务 {MAX_HEAVY} / 共 {MAX_TOTAL}", "能力", ",".join(sorted(MY_CAPS)), "（机器清单）" if caps.find_self(MACHINES, LABEL) else "（未核实，禁止接单）", f"接别台等 {CLAIM_DELAY:g} 秒")
    # 重启不等于旧任务退出。保留未知目录，核对归属与终态后再释放。
    os.makedirs(JOBS, exist_ok=True)
    subprocess.run(["chown", "ci:ci", JOBS])
    while True:
        try:
            JOBINFO.clear(); QUEUED_RUNS.clear(); PEER_RUNS.clear(); WIN_QUEUED.clear()
            if PRIMARY:
                ov.tick()  # 先恢复；不依赖调度 API、队列是否可读或编译机是否空闲
            with lock:
                idle = not running
            check_devnull()
            try: RP.step()   # 先收尾 GitHub 已结束的本地编译机，名额这一轮就能用
            except Exception as e: log("收尾出错", repr(e))
            if idle:          # 有任务在跑时不更新程序、不清缓存
                ensure_dist(); tidy()
            # 2026-12-01 改：所有仓库的等待任务合在一起按排队先后派，避免排前面的仓库一直占着重任务名额把别的仓库饿死
            devs = dev_runner_state()
            watch.update(devs)
            alljobs = []
            for repo in [r for r in private_repos() if r not in ov.public()]:   # 临时公开的仓库不派自建编译机
                alljobs += waiting_jobs(repo)
            alljobs.sort()
            heavy_waiting_repos = {r for _, r, _, l in alljobs if is_heavy(l)}
            started_heavy = False   # 按容量派：一轮最多新开一个重任务，等它吃上内存下一轮再看余量
            started_any = False     # 按能力接别台 / 公共池的任务：一轮最多新开一个（两台同时接时浪费有上限，计划第 3 条）
            for _, repo, jid, light in alljobs:
                with lock:
                    if jid in running or len(running) >= MAX_TOTAL:
                        continue
                    heavy_now = sum(1 for v in running.values() if is_heavy(v))
                    if is_heavy(light) and heavy_now >= MAX_HEAVY:
                        continue
                    if is_heavy(light) and S["mem_per_heavy_gb"] and heavy_now and (started_heavy or not room_for_heavy()):
                        continue   # 已在跑重任务时才看余量：一个都没跑时总能开一个，不会饿死
                    # 轻编译机也能接重任务；同仓库还有重任务在排队时先不开轻编译机，免得它把重任务接走
                    if light is True and repo in heavy_waiting_repos:
                        continue
                    if isinstance(light, tuple):
                        if started_any: continue
                        started_any = True
                    if is_heavy(light): started_heavy = True
                    running[jid] = light
                threading.Thread(target=worker, args=(repo, jid, light), daemon=True).start()
            bridge_step(); WIN_QUEUED.clear()
            warn_pending(alljobs)
            if PRIMARY:   # 卡住检查、溢出只由主服务器做（secondary 不碰别人的运行）
                try:
                    sk.check(QUEUED_RUNS, {i["run"] for i in JOBINFO.values()} | PEER_RUNS)
                except Exception as e:
                    log("卡住检查出错", repr(e))
            try:
                write_status(alljobs, devs)
            except Exception as e:
                log("写排队状态失败", repr(e))
        except urllib.error.HTTPError as e:
            log("GitHub 接口错误", e.code, e.reason)
        except Exception as e:
            log("出错", repr(e))
        time.sleep(POLL)

if __name__ == "__main__":
    if len(sys.argv) != 1: raise SystemExit("巡检请使用 overflow.py --recover-private")
    main()
