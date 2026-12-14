"""独立版只用显式提供的合成配置；不沿用原机器、令牌、提醒文件或私有目录。"""
import json, os, platform

DEFAULTS = {
    "label": "goxf-server",              # 本机认领的标签
    "max_total": 3,                      # 同时最多几个任务
    "max_heavy": 1,                      # 没标 light 的任务一次最多几个
    "config": "",
    "name_prefix": "server",             # 一次性编译机名字前缀
    "role": "primary",
    "peer_labels": "goxf-server,goxf-a1",  # 各编译机的标签：别台的任务排队不算「调度看不见」
    "arch": "auto",                      # x64 / arm64；auto 按本机
    "alerts": "",
    "runner_env": {},                    # 追加进编译机 .env 的变量（东京放工具链路径），只能写在设定文件里
    "mem_per_heavy_gb": 0,               # 按内存派（2026-12-13 加）：再开一个重任务要求本机可用内存 ≥ 这么多 G + 预留；0 = 不看内存
    "mem_reserve_gb": 1,                 # 给本机服务留的内存（G），按内存派时才用
    "machines": "",
    "claim_delay": 60,                   # 非本机标签的任务排队超过这么多秒才接（2026-12-13 加）
}


def cpu_count():
    try: return len(os.sched_getaffinity(0))
    except (AttributeError, OSError): return os.cpu_count() or 1


def machine_arch(m=None):
    m = (m or platform.machine()).lower()
    return "arm64" if m in ("aarch64", "arm64") else "x64"


def load(env=None, cpus=None, machine=None):
    env = os.environ if env is None else env
    file = {}
    path = env.get("GOXF_CI_SETTINGS")
    if path and os.path.exists(path):
        with open(path) as f: file = json.load(f)
    s = {k: env.get("GOXF_CI_" + k.upper(), file.get(k, d)) for k, d in DEFAULTS.items()}
    s["runner_env"] = dict(file.get("runner_env", {}))
    n = cpus or cpu_count()
    heavy = max(1, n - 1) if str(s["max_heavy"]) == "auto" else int(s["max_heavy"])
    s["max_heavy"] = heavy
    s["max_total"] = heavy + 2 if str(s["max_total"]) == "auto" else int(s["max_total"])
    s["mem_per_heavy_gb"] = float(s["mem_per_heavy_gb"] or 0)
    s["mem_reserve_gb"] = float(s["mem_reserve_gb"] or 0)
    s["arch"] = machine_arch(machine) if s["arch"] == "auto" else s["arch"]
    s["claim_delay"] = float(s["claim_delay"] or 0)
    if s["role"] not in ("primary", "secondary"): raise ValueError("role 只能是 primary 或 secondary")
    peers = s["peer_labels"]
    peers = peers.split(",") if isinstance(peers, str) else list(peers)
    s["peer_labels"] = {p.strip() for p in peers if p.strip() and p.strip() != s["label"]}
    return s
