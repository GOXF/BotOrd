"""所有编译任务谁空谁接：任务「需要什么」、机器「能给什么」（2026-12-13 加，计划 docs/plans/any-free-machine.md）。
依据：用户 2026-12-13 14:29 北京「我要求的是所有任务都只有（谁空谁接），不止 linux 或者 windows。其他的也是这个规则。
他们的区分无非就是什么机器能跑他们」；14:32「按推荐，批了」（含开发机任务按 Windows 算）。
能力不另登记（2026-12-13 15:17 北京用户纠正「机器为什么要登记能力？不应该登记系统以及他的配置这些吗？实际哪些能跑AI不都能判断出来？」，
取代同日「设定 caps + 私密配置 caps」）：机器能给什么从机器清单（/root/ops/machines.json，格式 templates/machines.example.json）推出，
清单缺失、禁用或身份不唯一时不派发；内存、负载够不够仍由调度按容量实时判断（dispatch.room_for_heavy、桥 80% 门槛）。

任务需求 needs(标签)：
- 忽略 self-hosted、goxf-any、light、ci-pick（调度用的标记，不是需求）；
- linux / windows / macos / x64 / arm64 原样当需求（大小写归一，aarch64→arm64、x86_64/amd64→x64）；
- 老写法的机器标签按映射转需求：goxf-server→{linux, x64}、goxf-a1→{linux}、goxf-win→{windows}，私密配置 dev_runners
  登记的开发机标签→{windows}；私密配置 "label_needs": {"<标签>": [...]} 可覆盖或新增（只为老写法）；
- 其他不认识的标签原样当需求（docker、rust-xwin 这类工具），清单条目可选 "tools" 列了才接，没人有就排队并提醒。
机器能力 = 清单条目的 os + arch + labels + tools（本机条目按 labels 含本机标签找）。can_run(需求, 能力) = 需求 ⊆ 能力。"""
import calendar, json, os, platform, time

IGNORE = {"self-hosted", "goxf-any", "light", "ci-pick"}
POOL = "goxf-any"            # 新写法的公共池标记：runs-on: [self-hosted, goxf-any, linux]
ALIAS = {"aarch64": "arm64", "x86_64": "x64", "amd64": "x64", "darwin": "macos"}
# goxf-server 保守按「必须 x86」算（老写法里写 goxf-server 多半为了 x86）；用户拍板后可改成只 linux（PR #165「未确定」）
DEFAULT_LABEL_NEEDS = {"goxf-server": ["linux", "x64"], "goxf-a1": ["linux"], "goxf-win": ["windows"]}
BUILD_KINDS = {"ci", "server", "dev", "local", "prod"}   # 清单里能当编译机的种类（sandbox、github 不算）


def norm(label):
    n = str(label).strip().lower()
    return ALIAS.get(n, n)


def _set(v):
    return {norm(x) for x in ([v] if isinstance(v, str) else (v or [])) if str(x).strip()}


def dev_labels(cfg):
    """私密配置 dev_runners 里登记的开发机标签（{"<仓库>": {"label": ..}} 或 {"<仓库>": "<标签>"}）。"""
    out = []
    for v in ((cfg or {}).get("dev_runners") or {}).values():
        lab = v.get("label") if isinstance(v, dict) else v
        if lab: out.append(norm(lab))
    return out


def label_map(cfg=None):
    """机器标签 -> 需求集合。顺序：默认 < 开发机标签（windows）< 私密配置 label_needs。"""
    cfg = cfg or {}
    m = {norm(k): _set(v) for k, v in DEFAULT_LABEL_NEEDS.items()}
    for lab in dev_labels(cfg): m[lab] = {"windows"}
    for k, v in (cfg.get("label_needs") or {}).items(): m[norm(k)] = _set(v)
    return m


def needs(labels, cfg=None, lmap=None):
    lmap = label_map(cfg) if lmap is None else lmap
    out = set()
    for l in labels or []:
        n = norm(l)
        if n in IGNORE: continue
        out |= lmap.get(n, {n})
    return out


def can_run(need, have):
    return bool(have) and set(need) <= set(have)


def self_hosted(labels):
    return any(norm(l) == "self-hosted" for l in labels or [])


# ---- 机器清单 ----
def load_machines(path):
    """读机器清单（列表）；读不到、格式不对返回 None（不派发）。"""
    try:
        with open(path) as f: data = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, list) or not all(isinstance(m, dict) for m in data):
        return None
    for m in data:
        for field in ("labels", "tools"):
            raw = m.get(field, [])
            if not (isinstance(raw, str) or isinstance(raw, list) and all(isinstance(x, str) for x in raw)):
                return None
    return data


def enabled(m):
    return (bool(m) and m.get("can_run", True) is True and m.get("enabled", True) is True
            and m.get("disabled", False) is False)


def identity(machines, name):
    if not isinstance(name, str) or not name.strip():
        return None
    found = [m for m in machines or [] if norm(m.get("name", "")) == norm(name)]
    if len(found) != 1 or not enabled(found[0]):
        return None
    m = found[0]
    if (isinstance(m.get("name"), str) and isinstance(m.get("kind"), str)
            and m["kind"] in BUILD_KINDS and isinstance(m.get("os"), str) and m["os"].strip()):
        return m


def find_self(machines, label):
    if not label:
        return None
    found = [m for m in machines or [] if norm(label) in _set(m.get("labels"))]
    if len(found) == 1:
        return identity(machines, found[0].get("name"))


def machine_caps(m, arch=None):
    """一条清单条目能给什么：os + arch（Windows 没写按 x64）+ labels + tools。arch 参数 = 条目没写时的本机实测值。"""
    os_ = norm(m.get("os") or "")
    a = norm(m.get("arch") or arch or ("x64" if os_ == "windows" else ""))
    return {x for x in (os_, a) if x} | _set(m.get("labels")) | _set(m.get("tools"))


def local_os(system=None):
    return norm(system or platform.system())


def own_caps(s, machines=None, system=None):
    me = find_self(machines, s.get("label"))
    return machine_caps(me, s.get("arch")) if me else set()


def apply_capacity(s, me):
    """清单本机条目写了 mem_per_heavy / mem_reserve（G）就用它，设定里的 mem_per_heavy_gb / mem_reserve_gb 只作默认。"""
    for k, sk in (("mem_per_heavy", "mem_per_heavy_gb"), ("mem_reserve", "mem_reserve_gb")):
        if me and me.get(k) is not None:
            try: s[sk] = float(me[k])
            except (TypeError, ValueError): pass
    return s


def bridge_caps(name, cfg=None, machines=None):
    m = identity(machines, name)
    if not m or m["kind"] not in ("prod", "dev") or norm(m["os"]) != "windows":
        return set()
    return machine_caps(m)


def pool_caps(s, cfg=None, bridges=None, machines=None, system=None):
    """标签能映射需求，不能凭标签或默认能力凭空补出一台可用机器。"""
    return [machine_caps(m) for m in machines or []
            if identity(machines, m.get("name")) is m]


def anyone(need, pool):
    return any(can_run(need, c) for c in pool)


def age(created_at, now=None):
    """排队了多少秒（GitHub 的 created_at，UTC）。"""
    try: t = calendar.timegm(time.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError): return 0
    return (time.time() if now is None else now) - t


def claimable(labels, mine, lmap, waited, delay):
    """非本机标签的任务本机该不该接：自托管、需求 ⊆ 本机能力、排队超过 delay 秒。"""
    return self_hosted(labels) and can_run(needs(labels, lmap=lmap), mine) and waited > delay
