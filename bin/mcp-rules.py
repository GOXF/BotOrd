#!/usr/bin/env python3
"""只读 MCP 服务：把本仓库的工作流规则发布给 AI 工具，默认现读仓库；受管端只读已送达版本。

两种读法，内容相同：
  1. Skills 扩展（skills/list、skills/get、resources/read）：Claude、Claude Code 等自动发现、按需加载。
  2. 普通工具 list_rules / get_rule / fingerprint：给不支持 Skills 扩展的工具（如 Hark 的 mcpcall）。
另有只读工具 ref_search：搜参考资料库 references/items/（仓库公开内容，见 bin/reflib.py）。

只发下面 RULES 里列的公开文件；不提供写入、执行命令的工具。
依赖：fastmcp>=4.2（pip install "fastmcp>=4.2,<5"）。

用法：
  python3 bin/mcp-rules.py                        本地 stdio（Claude Code：claude mcp add aiw -- python3 <仓库>/bin/mcp-rules.py）
  python3 bin/mcp-rules.py --http 127.0.0.1 8765   HTTP（/mcp）；设环境变量 AIW_MCP_TOKEN 则要求 Bearer 令牌
  python3 bin/mcp-rules.py --check                 自检：列出各规则与指纹后退出
环境变量 AIW_ROOT 指定仓库目录，默认本脚本上一级。
"""
import hashlib
import os
import sys

ROOT = os.environ.get('AIW_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 技能名（小写、连字符）: (仓库内文件, 什么时候用)
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import rulecatalog
import rulefp

RULES = rulecatalog.RULES


def published():
    if not os.environ.get("AIW_RULE_ENDPOINT"):
        return None
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from runnorm.pull import published as snapshot
    return snapshot()


def _read(rel, snapshot=None):
    if snapshot is not None:
        return snapshot["entries"][rulecatalog.BY_PATH[rel]]["text"].encode()
    return rulefp.source(ROOT, rel).read_bytes()


def fp(data):
    """指纹：sha256 前 12 位，与 sha256sum <文件> | cut -c1-12 一致。"""
    return hashlib.sha256(data).hexdigest()[:12]


def available(snapshot=None):
    if snapshot is not None:
        return {k: RULES[k] for k in snapshot["entries"]}
    out = {}
    for key, row in RULES.items():
        try:
            rulefp.source(ROOT, row[0])
        except (OSError, ValueError, RuntimeError):
            continue
        out[key] = row
    return out


def read_rule(name):
    name = rulecatalog.BY_PATH.get(name, name)
    snapshot = published()
    if name not in available(snapshot):
        raise ValueError('未登记、不可用或受限的规则')
    rel = RULES[name][0]
    data = _read(rel, snapshot)
    return {'name': name, 'file': rel, 'fingerprint': fp(data), 'text': data.decode('utf-8')}


def skill_names(snapshot):
    visible = available(snapshot)
    names = sorted(set(rulecatalog.LEGACY) & visible.keys())
    # Never supplement a managed or alternate rule tree with content from this checkout.
    if (snapshot is None and not os.environ.get("AIW_RULE_ENDPOINT") and not os.environ.get("AIW_ROOT")
            and visible.keys() == RULES.keys()):
        names.append("aiw-init")
    return names


def skill_files(name, snapshot=None):
    if name == "aiw-init":
        if name not in skill_names(snapshot):
            raise ValueError("本机接入技能不可用")
        sys.path.insert(0, ROOT)
        from runnorm.onboarding import opening
        return {"SKILL.md": opening()["skills/aiw-init/SKILL.md"]}
    rel, desc = RULES[name]
    body = _read(rel, snapshot)
    head = ('---\nname: %s\ndescription: %s\n---\n\n' % (name, desc)).encode()
    note = ('<!-- 来源：%s，指纹 %s -->\n\n' % (rel, fp(body))).encode()
    return {'SKILL.md': head + note + body}


# 接上 MCP 时，不少平台会把 instructions 和工具描述自动放进 AI 上下文，相当于开会话的提醒（近似钩子）。
START_HINT = ('RunNorm 工作流规则，只读，受管端以已送达版本为准。本机接入使用 aiw-init，不连接旧服务。'
              '每个新对话开工第一件事：调 fingerprint，和你存的规则副本指纹比；'
              '没有副本或指纹不同时，调 get_rule 重读变化的规则，先核对定制差异；接入只读，不自动覆盖副本；'
              '同一对话里开 PR 前、合并前各再比一次。选型或借鉴新东西前先调 ref_search。')


def build():
    from fastmcp import FastMCP, Skill
    from fastmcp.skills.provider import SkillCatalogProvider

    class RuleSkills(SkillCatalogProvider):
        async def load_skills(self):
            snapshot = published()
            return [Skill.from_files(skill_files(n, snapshot)) for n in skill_names(snapshot)]

    auth = None
    token = os.environ.get('AIW_MCP_TOKEN')
    if token:
        from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
        auth = StaticTokenVerifier(tokens={token: {'client_id': 'aiw', 'sub': 'aiw', 'scopes': []}})

    mcp = FastMCP('ai-workflow 规则', auth=auth, providers=[RuleSkills([])],
                  instructions=START_HINT)

    @mcp.tool
    def list_rules() -> list[dict]:
        """列出所有规则：名字、仓库文件、指纹、什么时候用。"""
        snapshot = published()
        return [{'name': n, 'file': rel, 'fingerprint': fp(_read(rel, snapshot)), 'use': d}
                for n, (rel, d) in sorted(available(snapshot).items())]

    @mcp.tool
    def get_rule(name: str) -> dict:
        """按名字取规则全文（如 global-rules），附指纹。没有副本或 fingerprint 显示过期时调，先审差异，不自动覆盖副本。"""
        return read_rule(name)

    @mcp.tool
    def fingerprint() -> dict:
        """各规则当前指纹，用来核对本地副本是否过期。每个新对话开工先调这个；与副本不同就 get_rule 重取。
        total 按原算法计算；默认核对仓库，受管端只核已送达的可读正文。变了而 get_rule 取不到的那份，请用户或有服务器通道的 AI 转述。"""
        snapshot = published()
        if snapshot:
            rows = snapshot["entries"]
            result = {k: v["sha256"][:12] for k, v in rows.items()}
            # Catalog order is the legacy order. Only glob members used native separators.
            pairs = [(p if p in rulefp.RULE_FILES else os.path.normpath(p), result[name])
                     for p, name in rulecatalog.BY_PATH.items() if name in rows]
            if len(pairs) != len(rows):
                raise ValueError("legacy path mapping incomplete")
            return dict(result, total=rulefp.total(pairs), applicable=snapshot["applicable"], seq=snapshot["seq"])
        version = rulefp.applicable(ROOT)
        d = {n: fp(_read(rel)) for n, (rel, _) in sorted(available().items())}
        d['total'] = rulefp.total(rulefp.each(ROOT))
        if rulefp.applicable(ROOT) != version:
            raise ValueError("规则在读取过程中变化，请重试")
        d['applicable'] = version
        return d

    @mcp.tool
    def ref_search(query: str = '', tag: str = '', limit: int = 10) -> list[dict]:
        """搜参考资料库（看过的项目、文章、工具）：关键词按标题/标签/摘要/正文打分排序，tag 按标签过滤，limit 最多 50。
        开工前（尤其选型、借鉴新东西前）先搜一次。只返回仓库公开文件 references/items/ 的内容；全文看返回的 file。"""
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import reflib
        reflib.ITEMS = os.path.join(ROOT, 'references', 'items')
        return reflib.search(query, tag, limit)

    return mcp


def main(a):
    if '--check' in a:
        import sqlite3
        try:
            snapshot = published()
        except (OSError, ValueError, sqlite3.Error):
            print('无法读取已送达版本', file=sys.stderr)
            return 1
        visible = available(snapshot)
        if snapshot is not None and not visible:
            print('没有可读规则', file=sys.stderr)
            return 1
        for n, (rel, _) in sorted(visible.items()):
            print('%-15s %-20s %s' % (n, rel, fp(_read(rel, snapshot))))
        missing = sorted(set(RULES) - visible.keys()) if snapshot is None else []
        if missing:
            print('缺文件：', ', '.join(missing)); return 1
        try:
            print('applicable', snapshot['applicable'] if snapshot is not None else rulefp.applicable(ROOT))
        except (OSError, ValueError, RuntimeError):
            print('规则目录或正文不完整，请核对登记路径、链接和 UTF-8 内容', file=sys.stderr)
            return 1
        return 0
    mcp = build()
    if '--http' in a:
        i = a.index('--http')
        host = a[i + 1] if len(a) > i + 1 else '127.0.0.1'
        port = int(a[i + 2]) if len(a) > i + 2 else 8765
        mcp.run(transport='http', host=host, port=port)
    else:
        mcp.run()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
