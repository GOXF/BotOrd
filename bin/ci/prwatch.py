#!/usr/bin/env python3
"""goxf-eta 顺带盯 PR（2026-12-06 加，依据：用户 2026-12-06 12:23 北京）：每 10 分钟用一次 GraphQL 列 GOXF 所有仓库的打开 PR。
1. 「负责」行不合格（bin/ci/owner.py）且 6 小时内有动静（开 PR、改正文、推提交）的非机器人 PR：PR 下写一条「负责行不合格」。
2. 草稿 PR 有负责人（工具/账号，不含待认领），过了预计时间，或 45 分钟没更新：PR 下写一条「超时无进度」，并追加到 ALERTS.md。
「更新」= 开 PR、改正文（lastEditedAt，「进度与交接」写在正文里）、最新提交的时间三者取最晚；评论不算（goxf-eta 自己也写评论）。
同一 PR 同一状态只写一次（状态存 eta-state.json 的 watch）；预计改了或有了新更新，再超时才再写。
测试：ETA_ONLY=<仓库> 只碰那几个仓库；ETA_ALERTS=<文件> 把提醒写到别处；--report 只打印全部判定，不写评论不写提醒。"""
import datetime, os, time
import owner

WATCH_EVERY = 600
STALE = 45 * 60
ACTIVE = 6 * 3600
ALERTS = os.environ.get("ETA_ALERTS", os.path.join(os.environ.get("AIW_OPS", "/root/ops"), "ALERTS.md"))
MARK = "<!-- goxf-watch -->"
Q = """query($o:String!){repositoryOwner(login:$o){repositories(first:100,orderBy:{field:PUSHED_AT,direction:DESC}){nodes{
name isArchived pullRequests(states:OPEN,first:50){nodes{number isDraft body url createdAt lastEditedAt
author{login __typename} commits(last:1){nodes{commit{committedDate}}}}}}}}}"""


def bj(t, date=False):
    return time.strftime("%Y-%m-%d %H:%M" if date else "%m-%d %H:%M", time.gmtime(t + 8 * 3600))


def dur(sec):
    """分钟数太大不好读（首轮 botark 写了「已过 3784 分钟」）：超过 2 小时写小时，超过 2 天写天。"""
    m = round(sec / 60)
    return f"{m} 分钟" if m < 120 else f"{round(m / 60)} 小时" if m < 2880 else f"{round(m / 1440)} 天"


def last_update(pr, ts):
    c = pr["commits"]["nodes"]
    return max(ts(x) for x in (pr["createdAt"], pr.get("lastEditedAt"), c[0]["commit"]["committedDate"] if c else None) if x)


def judge(pr, now, ts):
    """→ (状态键, 评论正文, 提醒行) 或 None（没事）。状态键相同就不重复写。"""
    a = pr.get("author") or {}
    if owner.is_bot(a.get("login"), a.get("__typename") == "Bot" and "Bot" or ""): return None
    year = time.gmtime(now + 8 * 3600).tm_year
    ok, msg, info = owner.check(pr["body"], year)
    upd = last_update(pr, ts)
    if not ok:
        if now - upd > ACTIVE: return "idle", None, None   # 没动静的旧 PR 不写，也不清状态（免得再动一下又重复写）
        return ("owner:" + msg, f"{MARK}\n⚠ **负责行不合格**：{msg}。\n\n"
                "负责的 AI：改 PR 正文那一行即可（GLOBAL-RULES 乙·五·6）。本评论由服务器 goxf-eta 自动写，同一状态只写一次。\n", None)
    if not pr["isDraft"] or info.get("kind") != "owner": return None
    eta, who = info["eta"], f"{info['tool']}/{info['account']}"
    late, stale = now > eta, now - upd > STALE
    if not (late or stale): return None
    why = []
    if late: why.append(f"预计 {bj(eta)}（北京）已过 {dur(now - eta)}")
    if stale: why.append(f"最后更新 {bj(upd)}（北京），{dur(now - upd)}没动静")
    why = "；".join(why)
    text = (f"{MARK}\n⏰ **超时无进度**：负责 {who}，{why}。\n\n"
            "负责的 AI：在自己对话里给用户一行进度（做完什么、下一步、新预计，北京），同时更新本 PR「进度与交接」和「负责」行的预计；"
            "做不下去就写清交接停下。本评论由服务器 goxf-eta 自动写，已同时记进提醒；状态不变不再写。\n")
    return (f"late:{eta}" if late else f"stale:{upd}"), text, f"超时无进度：{pr['url']} 负责 {who}，{why}"


def alert(msg):
    t = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    with open(ALERTS, "a") as f: f.write(f"- {t} 北京 · {msg}\n")


def prs(gql, org, only):
    for r in gql(Q, {"o": org})["data"]["repositoryOwner"]["repositories"]["nodes"]:
        if r["isArchived"] or (only and r["name"] not in only): continue
        for p in r["pullRequests"]["nodes"]: yield r["name"], p


def step(st, now, gql, api, log, org, ts, report=False):
    only = [x for x in os.environ.get("ETA_ONLY", "").split(",") if x]
    w = st.setdefault("watch", {})
    seen = set()
    for repo, p in prs(gql, org, only):
        key = f"{repo}#{p['number']}"
        seen.add(key)
        j = judge(p, now, ts)
        if report:
            ok, msg, _ = owner.check(p["body"], time.gmtime(now + 8 * 3600).tm_year)
            a = (p.get("author") or {}).get("login", "")
            print(key, "草稿" if p["isDraft"] else "待审", a, "合格" if ok else "不合格", msg[:60], "|", j[0][:40] if j else "-")
            continue
        if not j: w.pop(key, None); continue
        state, text, line = j
        if text is None: continue
        if w.get(key) == state: continue
        api("POST", f"/repos/{org}/{repo}/issues/{p['number']}/comments", {"body": text})
        if line: alert(line)
        w[key] = state
        log("盯 PR", key, state.split(":")[0])
    if not report and not only:
        for k in [k for k in w if k not in seen]: w.pop(k)   # 已关闭的 PR
