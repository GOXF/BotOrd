"""「谁空谁跑」的探测与比法（docs/machine-pick.md），machines-idle.py 和 bin/ci/dispatch.py 共用。只读：只跑查看命令。"""
import json, subprocess, urllib.request
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))
# 风险从低到高：同分时风险低的先用（用户 2026-12-10 12:33 北京定的比法：能跑→空闲→风险→快和省）
RISK = {"sandbox": 0, "github": 0, "ci": 1, "server": 2, "dev": 3, "local": 4, "prod": 5}

LINUX_PROBE = (
    "echo CORES=$(nproc); echo LOAD=$(cut -d' ' -f1 /proc/loadavg); "
    "echo MEM=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo); "
    "echo DISK=$(df -Pk {path} | awk 'NR==2{print int($4/1048576)}'); "
    "echo ARCH=$(uname -m); echo BUSY=$(pgrep -cx Runner.Worker || true)"
)
WIN_PS = (   # PowerShell 本体：经桥时直接交给桥（桥本身就在 PowerShell 里跑，再套一层会把 $ 变量吃掉，2026-12-13 实测）
    "$c=(Get-CimInstance Win32_Processor|Measure-Object NumberOfLogicalProcessors -Sum).Sum;"
    "$l=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
    "$m=[int]((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1048576);"
    "$d=[int]((Get-PSDrive {drive}).Free/1GB);"
    "$b=@(Get-Process Runner.Worker -ErrorAction SilentlyContinue).Count;"
    "'CORES='+$c;'LOAD='+[math]::Round($c*$l/100,2);'MEM='+$m;'DISK='+$d;'ARCH=x86_64';'BUSY='+$b"
)
WIN_PROBE = "powershell -NoProfile -Command \"" + WIN_PS + "\""   # 经 SSH 时用


def parse(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.strip().split("=", 1)
            try:
                out[k] = float(v) if "." in v else int(v)
            except ValueError:
                out[k] = v
    return out


def in_quiet(quiet, now=None):
    """quiet 形如 "09:00-18:00"（北京），这段时间不派活；可跨午夜。"""
    if not quiet:
        return False
    now = now or datetime.now(BJ)
    a, b = quiet.split("-")
    t = now.strftime("%H:%M")
    return (a <= t < b) if a <= b else (t >= a or t < b)


def probe(m, timeout=12):
    if m.get("can_run", True) is not True or m.get("disabled", False) is not False or m.get("enabled", True) is not True:
        return {}  # 规则禁止派活的不连（甲骨文这类连只读也省掉）
    if m.get("kind") in ("sandbox", "github"):
        return {"ONLINE": 1, "BUSY": 0}  # 不用查：各自独立、按需起
    if m.get("connect") == "mcp-bridge":
        return probe_bridge(m, timeout)
    win = m.get("os") == "windows"
    cmd = WIN_PROBE.replace("{drive}", m.get("drive", "C")) if win else LINUX_PROBE.replace("{path}", m.get("path", "/"))
    if m.get("connect") == "local":
        argv = ["sh", "-c", cmd]
    else:
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=accept-new"]
        if m.get("port"):
            argv += ["-p", str(m["port"])]
        if m.get("key"):
            argv += ["-i", m["key"]]
        if not m.get("host") or not m.get("user"):
            return {"ONLINE": 0}
        argv += [f"{m['user']}@{m['host']}", cmd]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return {"ONLINE": 0}
    if r.returncode != 0:
        return {"ONLINE": 0}
    d = parse(r.stdout)
    d["ONLINE"] = 1
    return d


def judge(m, s, need, now=None):
    """返回 (能不能派, 原因)。"""
    if m.get("can_run", True) is not True or m.get("disabled", False) is not False or m.get("enabled", True) is not True:
        return False, "规则禁止派活"
    if need.get("os") and m.get("os", "linux") != need["os"]:
        return False, "系统不对"
    arch = s.get("ARCH") or m.get("arch")
    if need.get("arch") and arch and arch != need["arch"]:
        return False, "架构不对"
    if not s.get("ONLINE"):
        return False, "连不上"
    if in_quiet(m.get("quiet"), now):
        return False, "不碰时段"
    cores = s.get("CORES")
    cap = m.get("max_heavy", 1)
    if cap == "auto":   # 按容量（2026-12-13 加）：上限 = 核数-1，另看内存余量
        cap = max(1, int(cores) - 1) if cores else 1
    if s.get("BUSY", 0) >= cap:
        return False, "有重任务在跑"
    per = m.get("mem_per_heavy") or 0
    if per and s.get("BUSY", 0) and "MEM" in s and s["MEM"] - m.get("mem_reserve", 1) < per:
        return False, "内存不够"
    if cores and s.get("LOAD", 0) >= cores:
        return False, "负载高"
    if "MEM" in s and s["MEM"] < need.get("mem", 0):
        return False, "内存不够"
    if "DISK" in s and s["DISK"] < need.get("disk", 0):
        return False, "磁盘不够"
    if m.get("kind") == "github" and m.get("paid"):
        return False, "要花钱，先问用户"
    return True, "空闲"


def rank(rows):
    """能派的在前；再按风险低、免费、核数多、负载低排。"""
    def key(r):
        m, s, ok = r["m"], r["s"], r["ok"]
        return (not ok, RISK.get(m.get("kind"), 9), bool(m.get("paid")),
                -(s.get("CORES") or 0), s.get("LOAD") or 0)
    return sorted(rows, key=key)


def _bridge_post(url, body, sid, timeout):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if sid: h["Mcp-Session-Id"] = sid
    r = urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), h), timeout=timeout)
    t = r.read().decode("utf-8", "replace")
    i = t.find("{")
    return r.headers.get("mcp-session-id") or sid, (json.loads(t[i:t.rfind("}") + 1]) if i >= 0 else {})


def probe_bridge(m, timeout=12, post=_bridge_post):
    """Windows 机器只有 MCP 桥时（2026-12-13 加，依据：用户 12:16 问总共能用几台，开发机、生产机一直显示「连不上」其实是没走桥）：
    machines.json 写 "bridge_url": "<桥地址前缀>"、"key_file": "<链接密钥文件>"，经桥的 run_command 跑 WIN_PROBE。密钥只在内存里拼，不打印。"""
    try:
        url = m["bridge_url"] + open(m["key_file"]).read().strip()
    except (KeyError, OSError):
        return {"ONLINE": 0}
    cmd = WIN_PS.replace("{drive}", m.get("drive", "C"))
    try:
        sid, _ = post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "machines-idle", "version": "1"}}}, None, timeout)
        post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, sid, timeout)
        _, d = post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": "run_command", "arguments": {"command": cmd, "timeout_sec": timeout}}}, sid, timeout + 5)
    except Exception:
        return {"ONLINE": 0}
    res = (d or {}).get("result") or {}
    if res.get("isError") or not res:
        return {"ONLINE": 0}
    out = parse("\n".join(c.get("text", "") for c in res.get("content", [])))
    if "CORES" not in out:
        return {"ONLINE": 0}
    out["ONLINE"] = 1
    return out
