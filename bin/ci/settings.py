"""调度程序的机器设定（2026-12-08 加，计划见 docs/plans/a1-runner.md）：让同一份 dispatch.py 跑在多台编译机上。
来源优先级：环境变量 GOXF_CI_<键大写> > 设定文件（环境变量 GOXF_CI_SETTINGS 指的 JSON，没有就不读）> 默认值。
默认值 = 主服务器原来写死的值，主服务器不设任何东西时行为不变。
max_heavy / max_total 可写 "auto"：按本机当前核数算（重任务 = 核数-1，至少 1；总数 = 重任务 + 2），升配后重启服务即生效。
按容量派（2026-12-13 加，依据：用户 2026-12-13 12:19 北京「谁能用谁先用…能并发，一切以快速完成为基础」）：mem_per_heavy_gb > 0 时，
每开一个重任务前再看本机此刻的可用内存和负载（有余量才开），max_heavy 只当上限，所以可以放心写 auto。
role：primary（主服务器：做溢出层、卡住检查、取消重跑、转公开）/ secondary（只接活，别的都不碰，
免得两台同时对一个运行 cancel+rerun、同时转公开）。
谁空谁接（2026-12-13 加，计划 docs/plans/any-free-machine.md，用户 2026-12-13 14:32 北京「按推荐，批了」）：
本机能给什么不在设定里登记（15:17 北京用户纠正「机器为什么要登记能力？……实际哪些能跑AI不都能判断出来？」）：
machines = 机器清单路径（默认 $AIW_MACHINES 或 $AIW_OPS/machines.json），caps.py 按本机标签找条目推出系统、架构、工具，
读不到按本机实测；清单条目写了 mem_per_heavy / mem_reserve 时优先于下面的 mem_per_heavy_gb / mem_reserve_gb；
claim_delay = 别台标签 / 公共池的任务排队超过这么多秒本机才接（风险低的先出手，docs/machine-pick.md 第 4 条；主服务器 60，A1 写 0）。"""
import json, os, platform

OPS = os.environ.get("AIW_OPS")
DEFAULTS = {
    "label": "goxf-server",              # 本机认领的标签
    "max_total": 3,                      # 同时最多几个任务
    "max_heavy": 1,                      # 没标 light 的任务一次最多几个
    "config": "/data/ci/config.json",    # 私密配置（dev_runners、overflow、forbid）
    "token_file": "/root/keys/github-pat.txt",
    "name_prefix": "server",             # 一次性编译机名字前缀
    "role": "primary",
    "peer_labels": "goxf-server,goxf-a1",  # 各编译机的标签：别台的任务排队不算「调度看不见」
    "arch": "auto",                      # x64 / arm64；auto 按本机
    "alerts": os.path.join(OPS, "ALERTS.md") if OPS else "/root/ops/ALERTS.md",     # 提醒写哪
    "runner_env": {},                    # 追加进编译机 .env 的变量（东京放工具链路径），只能写在设定文件里
    "mem_per_heavy_gb": 0,               # 按内存派（2026-12-13 加）：再开一个重任务要求本机可用内存 ≥ 这么多 G + 预留；0 = 不看内存
    "mem_reserve_gb": 1,                 # 给本机服务留的内存（G），按内存派时才用
    "machines": os.environ.get("AIW_MACHINES", os.path.join(OPS, "machines.json") if OPS else "/root/ops/machines.json"),  # 机器清单（只读）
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
