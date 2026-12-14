"""W03 公开来源目录：路径保持不动；名称独立于文件名，不能用来读取任意路径。"""
from pathlib import PurePosixPath
import re

# (稳定 ID / 旧 MCP 名, 正本路径, 类型, 维护角色, 使用场景)
SOURCES = (
    ("global-rules", "GLOBAL-RULES.md", "规则", "规则", "通用规则，任何 AI 开工前先读。"),
    ("onboarding", "onboarding.md", "规则", "接入", "首次接手项目和连接通道。"),
    ("workflow", "WORKFLOW.md", "规则", "协作", "分工、认领、交接和合并流程。"),
    ("standard", "STANDARD.md", "规则", "架构", "新建项目及补齐项目结构。"),
    ("ci", "CI.md", "规则", "调度", "持续集成、编译机和检查要求。"),
    ("skills-guide", "skills.md", "规则", "技能", "技能来源、选择和使用。"),
    ("agents", "AGENTS.md", "规则", "项目", "本仓库的范围、门槛与交接。"),
    ("lessons", "lessons/README.md", "规则", "复盘", "教训收件箱的处理和升格。"),
    ("reply-template", "templates/reply.md", "模板", "协作", "进度、完工、请示的回复模板。"),
    ("opening-short", "templates/OPENING-SHORT.md", "模板", "接入", "精简接入入口。"),
    ("opening-skill", "templates/OPENING-SKILL-HEAD.md", "模板", "技能", "技能入口片段。"),
    ("opening", "templates/OPENING.md", "模板", "接入", "完整接入入口。"),
    ("bridge", "docs/bridge.md", "说明", "执行", "机器桥接入。"),
    ("ci-min", "docs/ci-min.md", "说明", "调度", "最小 CI。"),
    ("ci-sandbox", "docs/ci-sandbox.md", "说明", "调度", "隔离测试。"),
    ("diagrams", "docs/diagrams.md", "说明", "协作", "流程图说明，不替代流程。"),
    ("fork-sync", "docs/fork-sync.md", "说明", "协作", "二开同步上游。"),
    ("global-detail", "docs/global-rules-detail.md", "说明", "规则", "按需查阅规则依据。"),
    ("machine-pick", "docs/machine-pick.md", "说明", "调度", "机器选择与资源约束。"),
    ("mcp-rules", "docs/mcp-rules.md", "说明", "规则", "规则服务和旧工具。"),
    ("memory", "docs/memory.md", "说明", "复盘", "记忆分层。"),
    ("platforms", "docs/platforms.md", "说明", "接入", "平台连接方式。"),
    ("private-home", "docs/private-home.md", "说明", "执行", "私密主机角色。"),
    ("rule-walkthrough", "docs/rule-walkthrough.md", "规则", "规则", "五种身份走查。"),
    ("server-role", "docs/server-role.md", "说明", "执行", "服务器职责。"),
    ("shell-mcp", "docs/shell-mcp.md", "说明", "执行", "命令服务。"),
    ("vault", "docs/vault.md", "说明", "凭据", "凭据服务说明，不包含实际凭据。"),
)
RULES = {key: (path, use) for key, path, _, _, use in SOURCES}
BY_PATH = {path: key for key, (path, _) in RULES.items()}
LEGACY = ("global-rules", "onboarding", "workflow", "standard", "skills-guide", "lessons", "reply-template")
# 正本只出现一次。展示、节选、模板和历史文件不得成为并列来源。
REQUIREMENTS = (
    ("R.start", "global-rules", ("onboarding", "opening", "opening-short", "opening-skill")),
    ("R.workflow", "workflow", ("diagrams", "reply-template", "page.workflow", "chart.workflow")),
    ("R.ci", "ci", ("ci-min", "ci-sandbox", "machine-pick", "page.ci")),
    ("R.skills", "skills-guide", ("opening-skill",)),
    ("R.lessons", "lessons", ("history.lessons",)),
    ("R.review", "rule-walkthrough", ("agents",)),
    ("R.identity", "onboarding", ("platforms", "server-role", "bridge")),
    ("R.structure", "standard", ("agents",)),
    ("R.legacy", "global-rules", ("mcp-rules", "global-detail")),
    ("R.sync", "workflow", ("fork-sync",)),
    ("R.memory", "standard", ("memory",)),
    ("R.secrets", "global-rules", ("vault", "private-home", "shell-mcp")),
)
# 关系有方向：特定范围覆盖、入口替代、废弃后只读。不同 ID 并不表示规则内容相同。
RELATIONS = (
    ("agents", "项目覆盖", "global-rules"),
    ("opening-short", "短入口替代", "opening"),
    ("history.lessons", "废弃入口仅供追溯", "lessons"),
)


def impacts(path):
    """同时供旧端提示、走查和对照器使用。保留外部项目旧入口。"""
    path = path.replace("\\", "/").removeprefix("./")
    name = PurePosixPath(path).name
    member = path in BY_PATH or path in {"bin/rulecatalog.py", "bin/rulefp.py", "bin/mcp-rules.py"}
    old = member or path.startswith(("templates/", "docs/"))
    walk = (member or name in {"GLOBAL-RULES.md", "onboarding.md", "WORKFLOW.md", "STANDARD.md",
                              "CI.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules",
                              "copilot-instructions.md", "skills.md"}
            or path.startswith(("templates/OPENING", "templates/reply.md", "skills/",
                                ".cursor/rules/", ".claude/")))
    return old, walk


PERSONAS = (('有服务器 MCP', ('MCP',)), ('能 SSH', ('SSH 直连', '能 SSH')), ('SSH 被代理堵', ('代理',)),
            ('只有浏览器', ('浏览器',)), ('只能聊天', ('聊天',)))


def review(files, body):
    """只列出旧端指向和走查缺项，不因正文自述豁免。"""
    files = {path.replace("\\", "/").removeprefix("./") for path in files}
    missing = []
    if any(impacts(path)[0] for path in files) and "GLOBAL-RULES.md" not in files:
        missing.append("GLOBAL-RULES.md")
    if any(impacts(path)[1] for path in files):
        section = re.search(r"^#{2,3}[ \t]+走查[^\n]*\n(.*?)(?=^#{1,3}\s|\Z)", body or "", re.M | re.S)
        lines = section.group(1).splitlines() if section else []
        for name, keys in PERSONAS:
            for line in lines:
                parts = re.split(r"[:：]", line, maxsplit=1)
                if len(parts) == 2 and parts[1].strip() and any(k in parts[0] for k in keys):
                    lines.remove(line)
                    break
            else:
                missing.append(name)
    return missing


def validate(sources=SOURCES, requirements=REQUIREMENTS, relations=RELATIONS):
    paths = set()
    keys = set()
    for key, path, kind, owner, use in sources:
        p = PurePosixPath(path)
        if (not key or key in keys or path.casefold() in paths or not p.parts or p.is_absolute() or ".." in p.parts
                or "\\" in path or ":" in path or str(p) != path or not all((kind, owner, use))):
            raise ValueError("来源缺失、重名或路径无效：" + key)
        paths.add(path.casefold())
        keys.add(key)
    views = {"history.lessons", "page.workflow", "page.ci", "chart.workflow"}
    if views & keys or not set(LEGACY) <= keys:
        raise ValueError("视图不能是正本；旧名必须保留")
    graph = {key: set() for key in keys | views}
    covered = set()
    for key, source, refs in requirements:
        if (not key or key in covered or not isinstance(source, str)
                or source not in keys or set(refs) - graph.keys()):
            raise ValueError("要求没有唯一正本或存在悬空引用：" + key)
        covered.add(key)
        for ref in refs:
            graph[ref].add(source)
    for child, action, parent in relations:
        if not action or child not in graph or parent not in graph:
            raise ValueError("未知关系")
        graph[child].add(parent)
    seen = set()
    def visit(key, chain):
        if key in chain:
            raise ValueError("覆盖或替代关系成环：" + key)
        if key not in seen:
            for parent in graph[key]:
                visit(parent, chain | {key})
            seen.add(key)
    for key in graph:
        visit(key, set())
