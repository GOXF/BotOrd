"""只有 MCP 桥的 Windows 机器（生产机等）当一次性编译机（2026-12-13 加）。
依据：用户 2026-12-13 12:30 北京「要，他空着那么多资源不用，只需要保证他在80%的时候不进行这些就行」、12:31「生产机能接什么就接什么。门槛设置好就行」。

只由慈云调度（dispatch.py，primary）调用：GitHub 令牌留在慈云，每个任务现生成一次性注册串（jitconfig）经桥交给那台机器，跑完自动注销。
私密配置 /data/ci/config.json：
  "bridge_runners": {"prod": {"bridge_url": "https://<桥域名>/mcp/", "key_file": "/root/keys/<机器>-keyless-url.txt",
                              "dir": "D:\\aiw-ci", "max": 2, "gate": 80}}
接哪些任务（2026-12-13 改，计划 docs/plans/any-free-machine.md，用户 2026-12-13 14:32 北京「按推荐，批了」；取代原来的
「只接 windows / goxf-win，开发机的任务等它离线或排队超 grace 秒才接」）：用 caps.py 同一套匹配——任务需求 ⊆ 这台能力
（机器清单里同名条目的 os、arch、labels、tools，没有条目按 windows、x64；不另登记，用户 15:17 纠正），且需求里有 windows（Linux 专属、没写系统的不接）；
写了 goxf-win 的马上接，其余（开发机的、公共池 goxf-any 的 Windows 任务）排队超过 claim_delay 秒（默认 120，
生产机风险最高，最后出手，docs/machine-pick.md 第 4 条）才接。
门槛：CPU 使用率或内存使用率任一 ≥ gate%（默认 80）就不接新任务；在跑的编译机 ≥ max 也不接；每轮每台最多发一个（刚起的任务还没吃上资源）。
编译机以低于正常的优先级启动，线上服务先用 CPU；任务目录 <dir>\\jobs\\<任务号>，探测只读，已有目录须先独立核对占用再回收。"""
import json, time, urllib.request
import caps

BASE_LABELS = {"self-hosted", "windows", "x64"}
POOL = "goxf-win"
CLAIM_DELAY = 120   # 非 goxf-win 任务排队超过这么多秒才接；桥机器配置 "claim_delay" 可改


def post(url, body, sid, timeout):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if sid: h["Mcp-Session-Id"] = sid
    r = urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), h), timeout=timeout)
    t = r.read().decode("utf-8", "replace")
    i = t.find("{")
    return r.headers.get("mcp-session-id") or sid, (json.loads(t[i:t.rfind("}") + 1]) if i >= 0 else {})


def run_ps(m, cmd, timeout=40, post=post):
    """经桥跑一段 PowerShell，返回输出文字；连不上返回 None。地址里的密钥只在内存里拼，不打印、不记日志。"""
    try:
        url = m["bridge_url"] + open(m["key_file"]).read().strip()
        sid, _ = post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "goxf-ci", "version": "1"}}}, None, 15)
        post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid, 15)
        _, d = post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": "run_command", "arguments": {"command": cmd, "timeout_sec": timeout}}}, sid, timeout + 10)
    except Exception:
        return None
    res = (d or {}).get("result") or {}
    if not res or res.get("isError"): return None
    return "\n".join(c.get("text", "") for c in res.get("content", []))


def parse(text):
    out = {}
    for line in (text or "").splitlines():
        k, _, v = line.strip().partition("=")
        if k.isupper() and v:
            try: out[k] = float(v)
            except ValueError: pass
    return out


# 只信任受管的 Git for Windows；不要把 WSL 的 bash.exe 当作 Git Bash。
BASH_PROBE = (
    "$gb=Join-Path $env:ProgramFiles 'Git\\bin';"
    "$bash=Join-Path $gb 'bash.exe';$b=0;"
    "if(Test-Path -LiteralPath $bash -PathType Leaf){"
    "$b=2;if((Get-Command bash.exe -CommandType Application -ErrorAction SilentlyContinue|"
    "Select-Object -First 1).Source -eq $bash){$b=1};"
    "& $bash --noprofile --norc -c 'exit 0';if($LASTEXITCODE -ne 0){$b=0}};"
)
BASH_ENV = (
    "if(!$b){throw 'Git Bash unavailable'};"
    "if($b -eq 2){Add-Content -LiteralPath \"$j\\.env\" -Encoding UTF8 -Value ('PATH='+$gb+';'+$env:Path)};"
)


def probe_cmd(d):
    return ("$ErrorActionPreference='Stop';" + BASH_PROBE +
            f"$d='{d}';"
            "$cpu=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
            "$os=Get-CimInstance Win32_OperatingSystem;"
            "$mem=[math]::Round(100-100*$os.FreePhysicalMemory/$os.TotalVisibleMemorySize,1);"
            "$p=@(Get-CimInstance Win32_Process -Filter \"Name='Runner.Listener.exe'\"|?{$_.ExecutablePath -like \"$d\\jobs\\*\"});"
            "'CPU='+$cpu;'MEM='+$mem;'RUNNERS='+$p.Count;'BASH='+$b;'READY='+[int](Test-Path \"$d\\dist\\run.cmd\")")


def start_cmd(d, job_id, cfg):
    j = f"{d}\\jobs\\{int(job_id)}"
    return ("$ErrorActionPreference='Stop';" + BASH_PROBE +
            f"$j='{j}';if(Test-Path -LiteralPath $j){{throw 'job directory occupied'}};"
            f"Copy-Item -LiteralPath '{d}\\dist' -Destination $j -Recurse;"
            f"Set-Content -Encoding UTF8 \"$j\\.env\" \"RUNNER_TOOL_CACHE={d}\\cache\\toolcache`nnpm_config_cache={d}\\cache\\npm`nnpm_config_store_dir={d}\\cache\\pnpm-store\";"
            + BASH_ENV +
            f"$p=Start-Process -FilePath \"$j\\run.cmd\" -ArgumentList '--jitconfig','{cfg}' -WorkingDirectory $j -WindowStyle Hidden -PassThru;"
            "Start-Sleep 3;Get-CimInstance Win32_Process -Filter \"Name='Runner.Listener.exe'\"|?{$_.ExecutablePath -like \"$j\\*\"}|"
            "%{(Get-Process -Id $_.ProcessId).PriorityClass='BelowNormal'};'STARTED=1'")


def accepts(labels, mcaps, waited=0, delay=CLAIM_DELAY, lmap=None):
    """这台 Windows 机器能不能接：自托管、需求 ⊆ 能力、需求里有 windows；goxf-win 马上接，其余排队超过 delay 秒。"""
    if not caps.self_hosted(labels): return False
    need = caps.needs(labels, lmap=caps.label_map() if lmap is None else lmap)
    if "windows" not in need or not caps.can_run(need, mcaps): return False
    return POOL in {caps.norm(l) for l in labels} or waited > delay


def gate_ok(st, gate):
    return (bool(st) and st.get("READY") == 1 and 0 < gate <= 80
            and all(0 <= st.get(k, 100) < gate for k in ("CPU", "MEM")))


def start_ok(st, machine):
    if not gate_ok(st, machine.get("gate", 80)) or st.get("BASH") not in (1, 2):
        return False
    if not 0 <= st.get("RUNNERS", -1) < machine.get("max", 1):
        return False
    for k, field in (("CPU", "peak_cpu_pct"), ("MEM", "peak_mem_pct")):
        peak = machine.get(field)
        if type(peak) not in (float, int) or not 0 < peak < machine.get("gate", 80) - st[k]:
            return False
    return True


class BridgeRunners:
    def __init__(self, cfg, jitconfig, log, run=run_ps, machines=None, inventory=None):
        self.machines = cfg.get("bridge_runners", {}) or {}
        self.jitconfig, self.log, self.run = jitconfig, log, run
        self.inventory = inventory or (lambda: machines)
        self.sent = {}   # job_id -> (机器名, 交出时间)：已交出去的任务，不再重复发
        self.lmap = caps.label_map(cfg)
        self.caps = {n: caps.bridge_caps(n, cfg, machines) for n in self.machines}

    def ok(self, name, labels, waited):
        entry = self.machines[name]
        inventory = self.inventory()
        machine = caps.identity(inventory, name)
        if not machine or any(k in machine and entry.get(k) != machine[k] for k in ("bridge_url", "key_file")):
            return False
        fresh = caps.bridge_caps(name, machines=inventory)
        return (caps.enabled(entry) and bool(fresh) and fresh == self.caps[name]
                and accepts(labels, fresh, waited, entry.get("claim_delay", CLAIM_DELAY), self.lmap))

    def wants(self, labels, waited):
        """有没有哪台桥机器能接这个任务（dispatch 据此放进 WIN_QUEUED）。"""
        return any(self.ok(n, labels, waited) for n in self.machines)

    def step(self, queued, now_ids=()):
        """queued: [(排队时间 created_at, 仓库, job_id, 标签列表)]。每台机器只挑自己能接的，过门槛就发一个。返回 [(job_id, 机器名)]。"""
        live, now = set(now_ids), time.time()   # 交出去 10 分钟还没被接走（起编译机失败）就允许重发
        self.sent = {j: v for j, v in self.sent.items() if j in live and now - v[1] < 600}
        out = []
        for name, m in self.machines.items():
            todo = [q for q in sorted(queued) if q[2] not in self.sent and self.ok(name, q[3], caps.age(q[0]))]
            if not todo: continue
            d = m.get("dir", "D:\\aiw-ci")
            st = parse(self.run(m, probe_cmd(d), 30))
            if not start_ok(st, m):
                continue
            _, repo, jid, labels = todo[0]
            want = ["self-hosted", "Windows", "X64", POOL] + [l for l in labels if l.lower() not in BASE_LABELS | {POOL}]
            if not self.ok(name, labels, caps.age(todo[0][0])): continue
            cfg = self.jitconfig(repo, f"{name}-{repo}-{jid}", want,
                                 lambda: self.ok(name, labels, caps.age(todo[0][0])))
            if not self.ok(name, labels, caps.age(todo[0][0])): continue
            if not start_ok(parse(self.run(m, probe_cmd(d), 30)), m): continue
            if not self.ok(name, labels, caps.age(todo[0][0])): continue
            r = self.run(m, start_cmd(d, jid, cfg), 40)
            if r and "STARTED=1" in r:
                self.sent[jid] = (name, time.time()); out.append((jid, name))
                self.log("交给", name, repo, jid, f"CPU {st.get('CPU')}% 内存 {st.get('MEM')}%")
            else:
                self.log("交给", name, "失败", repo, jid)
        return out
