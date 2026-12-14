#!/usr/bin/env python3
"""PR 正文「负责」行检查（2026-12-06 加，依据：用户 2026-12-06 12:23 北京）。
合格：「负责：<工具>/<登录账号> · 预计 <YYYY-MM-DD HH:MM> 北京」；「负责：待认领」「负责：待项目接手」也算（不需预计）。
不合格：缺这一行、只写工具名、账号写组织名 GOXF、账号写会话名（含中文、空格）、没写预计或预计不是绝对日期+北京。
机器人（dependabot 等）的 PR 豁免。
三处共用：GitHub 工作流 owner（本仓库 PR）、merge-check（GOXF 各仓库合并前）、goxf-eta 盯 PR（bin/ci/prwatch.py）。
命令行：PR_BODY、PR_AUTHOR、PR_AUTHOR_TYPE 从环境变量读，合格退出码 0，否则 1。"""
import calendar, os, re, sys

ORGS = {"goxf"}                      # 组织名不是登录账号
PENDING = ("待认领", "待项目接手")
LINE = re.compile(r"^[\s>*_\-`#]*负责[*_`]*\s*[：:]\s*(.*)$")
ACCOUNT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@-]{1,63}$")
CJK = re.compile(r"[\u3000-\u9fff\uff00-\uffef]")
WHEN = re.compile(r"(?:(\d{4})-)?(\d{1,2})-(\d{1,2})[ T]+(\d{1,2}):(\d{2})")
FORMAT = "「负责：<工具>/<登录账号> · 预计 <YYYY-MM-DD HH:MM> 北京」"


def is_bot(login, typ=""):
    login = (login or "").lower()
    return typ == "Bot" or login.endswith("[bot]") or login in ("dependabot", "app/dependabot", "github-actions")


def find(body):
    for raw in (body or "").splitlines():
        m = LINE.match(raw)
        if m: return m.group(1).replace("**", "").replace("`", "").strip()
    return None


def parse_eta(text, year):
    """「预计」后面第一个日期时间（北京）→ UTC 秒；没写日期、没写北京返回 None。"""
    i = text.find("预计")
    if i < 0: return None
    rest = text[i:]
    m = WHEN.search(rest)
    if not m or "北京" not in rest: return None
    y, mo, d, h, mi = m.groups()
    try:
        return calendar.timegm((int(y or year), int(mo), int(d), int(h), int(mi), 0)) - 8 * 3600
    except (ValueError, OverflowError):
        return None


def check(body, year=2026):
    """→ (合格?, 说明, 信息)。信息：kind=pending|owner，tool、account、eta（UTC 秒）。"""
    s = find(body)
    if s is None:
        return False, "正文没有「负责」行，写 " + FORMAT + "；没人做写「负责：待认领」", {}
    if s.startswith(PENDING):
        return True, "负责：" + s[:20], {"kind": "pending"}
    who = re.split(r"\s*[·•]\s*|\s+预计|[，,（(]", s, maxsplit=1)[0].strip()
    if "/" not in who:
        return False, "「负责」只写了「%s」，要写 %s" % (who[:20], FORMAT), {}
    tool, acc = [x.strip() for x in who.split("/", 1)]
    acc = acc.split()[0] if acc.split() else ""
    if not tool or CJK.search(tool) or len(tool) > 30:
        return False, "工具名「%s」不对（写 Hark、Claude Code、Codex 这类工具名，会话名不写这里）" % tool[:20], {}
    if not ACCOUNT.match(acc) or CJK.search(acc) or acc.lower() in ORGS or acc.lower() == tool.lower():
        why = "是组织名不是登录账号" if acc.lower() in ORGS else "不像登录账号（会话名、任务名不算）"
        return False, "账号「%s」%s，要写 %s" % (acc[:30], why, FORMAT), {}
    eta = parse_eta(s, year)
    if eta is None:
        return False, "没写预计时间或格式不对，要写 %s（绝对日期 + 北京）" % FORMAT, {}
    return True, "负责：%s/%s" % (tool, acc), {"kind": "owner", "tool": tool, "account": acc, "eta": eta}


if __name__ == "__main__":
    if is_bot(os.environ.get("PR_AUTHOR"), os.environ.get("PR_AUTHOR_TYPE", "")):
        print("✔ 机器人 PR，豁免「负责」行检查"); sys.exit(0)
    import time
    ok, msg, _ = check(os.environ.get("PR_BODY", ""), time.gmtime(time.time() + 8 * 3600).tm_year)
    print(("✔ " if ok else "✖ ") + msg + ("" if ok else "（改完 PR 正文这个检查会自动重跑；规则见 GLOBAL-RULES 乙·五·6）"))
    sys.exit(0 if ok else 1)
