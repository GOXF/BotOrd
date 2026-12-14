"""W09: limit to the caller's authorized projects. Never persist a generated plan."""
from datetime import date, timedelta
from urllib.parse import urlsplit
import re

from .console import observed_at, text, time_label
from .legacy import legacy_row
from .store import reading
from .tasks import FINAL

STATES = {"future": "已安排", "due": "待入队", "unarranged": "未安排", "queued": "已排队",
          "delivered": "已送达", "unknown": "结果未知", "reconcile": "待对账", "stopped": "已停止",
          "missed": "已错过", "cancelled": "已取消", "paused": "已暂停", "blocked": "已拦截",
          "recorded": "旧端已登记 · 送达未知"}


def evidence_link(url):
    try:
        s = urlsplit(url)
        return bool(s.scheme == "https" and s.hostname == "github.com" and not s.username and
                    not s.password and not s.query and not s.fragment and s.port is None and
                    not any(c.isspace() or c == "\\" for c in url))
    except (TypeError, ValueError):
        return False


def _snapshot(book, reminders, projects, now):
    db = book.db
    if reminders.db is not db:
        raise ValueError("task and reminder views require one ledger")
    items, upcoming = [], {}
    with reading(db):
        for project in set(projects):
            tasks = book.all(project)
            items.extend(tasks)
            for r, current in reminders.project_views(project, tasks, now):
                upcoming.setdefault((project, r["task"]), []).append(dict(
                    name=r["name"], state=current["state"], at=current["at"], zone=r["zone"],
                    period=r["period"], channel=current["channel"] or "无通道",
                    last=current["last"], deferred=current["deferred"]))
    return items, upcoming


def draft(book, reminders, projects, day, capacity, facts, now, *, ordering=None):
    when = date.fromisoformat(day)
    if type(capacity) is not int or capacity < 0:
        raise ValueError("capacity in minutes required")
    facts = facts if isinstance(facts, dict) else {}
    items, upcoming = _snapshot(book, reminders, projects, now)
    states = {(x["project"], x["id"]): x["state"]["phase"] for x in items}
    rows = []
    for item in items:
        a = item["attrs"]
        p, tid = item["project"], item["id"]
        fact = facts.get((p, tid))
        if not isinstance(fact, dict):
            fact = {}
        at = observed_at(fact.get("at"), now)
        stale = (at is None or now-at > 300 or fact.get("error") or fact.get("err") or not item["visible"]
                 or any(not isinstance(fact.get(k, ""), str) for k in
                        ("waiting", "next", "progress", "link", "resource", "check", "receipt")))
        if stale:
            # Keep the source timestamp and manual plan, not an obsolete receipt or next action.
            fact = {}
        block = str(a.get("blocked") or fact.get("waiting") or "")
        if any(states.get((p, dep)) != "done" for dep in a.get("depends", [])):
            block = "依赖未完成"
        final = item["state"]["phase"] in FINAL
        due = a.get("due", "")
        original = a.get("plan") or day
        carry = original < day and not final
        urgent = bool(due and due <= day) or bool(a.get("commitment"))
        if stale and not final:
            block = "数据未知 · 先核对来源"
        confirm = a.get("confirmed", False)
        manual = bool(a.get("plan") and (confirm or a.get("deferral")))
        date_choice = original if final or original >= day else day
        risk = (not final and bool(stale or block or fact.get("needs_me") or (due and due < day)))
        view = legacy_row(item)
        rows.append(dict(id=tid, legacy=view["id"], project=p, title=view["text"], rev=item["rev"],
                         aliases=[s[7:] for s in item["sources"] if s.startswith("legacy:")],
                         owner=a.get("owner") or item["state"]["holder"] or "待认领",
                         order=(ordering or {}).get((p, tid), a.get("order", 0)), group=view["grp"], q=view["q"], due=due,
                         original_due=item["original_due"], plan=date_choice, prior=original, carry=carry,
                         commitment=a.get("commitment", ""), confirmed=confirm, manual=manual,
                         minutes=a.get("minutes", 0), priority=a.get("priority", 4), urgent=urgent,
                         block=block, risk=risk, final=final, phase=item["state"]["phase"],
                         at=at, stale=bool(stale), evidence=a.get("evidence", ""),
                         reason=a.get("deferral", ""), next=a.get("next") or fact.get("next", "核对任务"),
                         progress=fact.get("progress", "未知"), link=fact.get("link", ""),
                         resource=fact.get("resource", "未知"), check=fact.get("check", "未知"),
                         pr=fact.get("pr", "未知" if stale else "未关联"), receipt=fact.get("receipt", "未知"), reminders=upcoming.get((p, tid), [])))
    rows.sort(key=lambda r: (r["final"], not r["risk"], not r["urgent"], r["priority"], r["order"],
                             r["due"] or "9999", r["project"], r["id"]))
    left = capacity - sum(r["minutes"] for r in rows if r["manual"] and not r["final"] and r["prior"] == day)
    for r in rows:
        r["suggest"] = r["plan"]
        if not r["final"] and r["plan"] == day and (not r["manual"] or r["carry"]):
            if r["block"] or r["minutes"] > left:
                r["suggest"] = (when + timedelta(days=1)).isoformat()
                r["reason"] = r["reason"] or r["block"] or "容量不足"
            else:
                left -= r["minutes"]
        r["deviation"] = (r["confirmed"] and not r["final"] and r["prior"] < day)
    return dict(day=day, capacity=capacity, left=left, rows=rows)


def confirm(book, row, actor, now, date_value, revision, event, reason):
    """Only the host's internal task adapter can apply an explicit confirmation."""
    item = book.get(row["project"], row["id"])
    if (type(revision) is not int or revision != row["rev"] or not isinstance(date_value, str) or not date_value
            or not isinstance(reason, str) or (date_value != (item["attrs"].get("plan") or row["prior"]) and not reason.strip())):
        raise ValueError("confirm the displayed revision and explain a new date")
    return book.apply(row["project"], row["id"], event, revision, "edit", actor, item["state"]["generation"],
                      now, changes={"plan": date_value, "confirmed": True, "deferral": reason})


def detail(r):
    url = r["link"]
    link = f'<a href="{text(url)}" target="_blank" rel="noreferrer">查看作业</a>' if evidence_link(url) else ""
    facts = [("责任人", r["owner"]), ("等待", r["block"] or "无"), ("凭证", r["evidence"] or "暂无"),
             ("最近进展", r["progress"]),
             ("采集", time_label(r["at"])), ("检查", "未知" if r["stale"] else r["check"]),
             ("资源", "未知" if r["stale"] else r["resource"]), ("PR", r["pr"]),
             ("执行回执", r["receipt"]),
             ("承诺", r["commitment"] or "无"), ("原期限", r["original_due"] or "未设"),
             ("延期原因", r["reason"] or "无"), ("下一步", r["next"])]
    desc = "".join(f"<div><dt>{k}</dt><dd>{text(v)}</dd></div>" for k, v in facts)
    return (f'<details><summary>查看证据</summary><dl>{desc}</dl>'
            f'<a href="#tasks" data-rn-open="{text(r["legacy"])}">任务明细</a> · <a href="#workflow">工作流</a> {link}</details>')


def reminder_label(x):
    period = {"once": "一次性", "daily": "每天", "weekly": "每周"}[x["period"]]
    parts = [STATES[x["state"]], period, text(x["zone"]), text(x["channel"])]
    if x["state"] in ("future", "due"):
        parts.append(("稍后提醒" if x["deferred"] else "下次触发") + " " + time_label(x["at"]))
    elif x["state"] in ("queued", "unknown", "missed", "blocked"):
        parts.append("时段 " + time_label(x["at"]))
    if x["last"]:
        parts.append(f'上次送达：{time_label(x["last"]["at"])} 的提醒 · 回执摘要 {text(x["last"]["proof"])}')
    return " / ".join(parts)


def panel(view):
    rows = view["rows"]
    def options(key):
        return "".join(f'<option>{text(v)}</option>' for v in sorted({r[key] for r in rows}))
    cards = []
    for r in rows:
        label = ({"done": "已完成", "cancelled": "已取消"}.get(r["phase"]) or r["block"]
                 or ("确认计划未完成" if r["deviation"] else "已确认" if r["confirmed"] else "建议"))
        reminders = "<br>".join(reminder_label(x) for x in r["reminders"])
        status = "已确认" if r["confirmed"] and r["prior"] == r["suggest"] else "建议 · 待确认"
        prior = f'原确认日 {text(r["prior"])} · ' if r["confirmed"] else ""
        adjustment = "" if r["final"] else (
            f'{prior}<label>计划日期 <input type="date" required value="{text(r["suggest"])}"></label>'
            f'<button type="button" data-adjust>调整草稿</button><output aria-live="polite">{status}</output>')
        cards.append(f'''<li data-project="{text(r["project"])}" data-owner="{text(r["owner"])}"
             data-draft="{text(r["suggest"])}" data-minutes="{0 if r["final"] else r["minutes"]}"
             data-date="{text(r["plan"])}" data-task="{text(r["id"])}" class="{"flag" if r["risk"] else ""}">
            <div class="rn-key">{text(r["project"])} · {text(r["owner"])} · P{r["priority"]} · {r["minutes"]} 分钟</div>
            <strong>{text(r["title"])}</strong> <b class="{"warn" if r["risk"] else "ok"}">{text(label)}</b>
            <div>原期限 {text(r["original_due"] or "未设")} · {"昨日未完 · " if r["carry"] else ""}提醒：{reminders or "未启用"}</div>
            {adjustment}{detail(r)}</li>''')
    balance = ("草稿余量 " if view["left"] >= 0 else "超出 ") + str(abs(view["left"])) + " 分钟"
    return f'''<article class="rn" id="rn-today" data-day="{text(view["day"])}" data-capacity="{view["capacity"]}">
      <h3>今日计划</h3><p>今日可用 {view["capacity"]} 分钟 · <output data-balance>{balance}</output>
      · 只调整本页草稿，不派工、不改原期限。</p><div role="status" data-notice></div>
      <div class="rn-filter"><label>日期 <input data-filter="date" type="date" value="{text(view["day"])}"></label>
      <label>项目 <select data-filter="project"><option value="">全部</option>{options("project")}</select></label>
      <label>负责人 <select data-filter="owner"><option value="">全部</option>{options("owner")}</select></label>
      <output aria-live="polite"></output></div>
      <ul>{"".join(cards)}</ul><p class="rn-empty" hidden>没有匹配的任务；未连接的来源不计入完成数。</p></article>
      <style>#rn-today ul{{list-style:none;padding:0;margin:0}}#rn-today li{{border-top:1px solid #dbe4e2;
      padding:14px 12px;line-height:1.8;overflow-wrap:anywhere}}#rn-today li.flag{{border-left:3px solid #bd692c}}
      #rn-today strong{{font-size:17px;margin-right:8px}}#rn-today summary{{cursor:pointer;color:#075f76}}
      #rn-today .rn-key,#rn-today dt{{color:#536862;font-size:13px}}#rn-today dl{{display:grid;gap:10px;
      grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}}#rn-today dd{{margin:0}}
      #rn-today .rn-filter{{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-bottom:14px}}
      #rn-today button{{margin:5px 8px}}#rn-today [hidden]{{display:none!important}}</style>
      <script>(()=>{{const el=document.getElementById("rn-today"), filters=[...el.querySelectorAll("[data-filter]")];
      const notice=el.querySelector("[data-notice]"),balance=el.querySelector("[data-balance]");
      function refresh(){{let n=0,left=Number(el.dataset.capacity);
      for(const card of el.querySelectorAll("li[data-task]")){{
        if(card.dataset.draft===el.dataset.day)left-=Number(card.dataset.minutes);
        card.hidden=!filters.every(f=>!f.value||card.dataset[f.dataset.filter]===f.value);if(!card.hidden)n++}}
      balance.textContent=(left<0?"超出 ":"草稿余量 ")+Math.abs(left)+" 分钟";
      balance.className=left<0?"warn":"";
      el.querySelector(".rn-filter output").textContent=n+" 项";el.querySelector(".rn-empty").hidden=n!==0}}
      for(const f of filters)f.onchange=()=>{{notice.textContent="";refresh()}};refresh();
      for(const b of el.querySelectorAll("[data-adjust]")){{
        const li=b.closest("li"),input=li.querySelector("input"),status=li.querySelector("output");
        input.oninput=()=>{{status.textContent="尚未调整";notice.textContent=""}};
        b.onclick=()=>{{if(!input.reportValidity())return;
          li.dataset.date=li.dataset.draft=input.value;status.textContent="草稿 "+input.value+" · 待确认";
          refresh();notice.textContent=li.querySelector("strong").textContent+"："+status.textContent;
          if(li.hidden)filters[0].focus()}}
      }}}})()</script>'''


def _source_fields(items, joined, history, state, groups):
    # #199 removes an override on save if it equals the base. Never bake it into that base.
    original = {i["id"]: i for i in items}
    for item in joined:
        if "rn_aliases" not in item:
            continue
        key = item["id"]
        item["added"] = history.get(key, {}).get("first") or item["added"]
        raw = next((original[k] for k in item["rn_aliases"] if k in original), None)
        if raw:
            for name, field in (("edits", "text"), ("assign", "grp"), ("qset", "q"), ("due", "due")):
                if key in (state.get(name) or {}):
                    item[field] = raw.get(field, "")
    custom = {g["id"] for g in (state.get("groups") or [])}
    active = {item["grp"] for item in joined} - custom
    groups[:] = [g for g in groups if g[2] != r"(?!)" or g[0] in active]
    return joined


def adapt_generator(code):
    """Insert only after #199 has assigned original IDs and before history is generated."""
    anchor = "    cur={i['id'] for i in items}"
    controls = """    try:
        _S=json.load(open(D+'/groups-state.json',encoding='utf-8'))
    except Exception: _S={}
"""
    stats = "; c=S.get('cnt'); L=S.get('last',{})"
    units = "    U=S.get('units',{})"
    active = "ok=x.get('ActiveState','')=='active'"
    if any(code.count(s) != 1 for s in (anchor, controls, stats, units, active)) or "runnorm_items(" in code:
        raise ValueError("unrecognized or already extended task generator")
    # #199 assigns counters only inside the local-unit loop, which may be empty.
    code = code.replace(stats, "").replace(units, units + stats)
    code = code.replace(active, active + " if x.get('ActiveState') else None")
    prepare = """    from runnorm.today import _source_fields
    items=_source_fields(items,runnorm_items(items,stamp),hist,_S,AUTO)
"""
    return code.replace(controls, "").replace(anchor, controls + prepare + anchor +
                        "\n    cur.update(k for i in items for k in i.get('rn_aliases',()))")


def join_items(items, view, stamp, groups):
    # Do not use the title as a join key. A collision needs an operator, not a guess.
    result = {item["id"]: item.copy() for item in items}
    if len(result) != len(items):
        raise ValueError("ambiguous original id")
    ids = set()
    known = {g[0] for g in groups} | {"other"}
    for row in view["rows"]:
        key = row["legacy"]
        aliases = {key, *row["aliases"]}
        if aliases & ids or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", k) for k in aliases):
            raise ValueError("ambiguous task id")
        ids.update(aliases)
        hits = aliases & result.keys()
        if len(hits) > 1:
            raise ValueError("several current rows for one stable task")
        position = hits.pop() if hits else key
        target = result.get(position)
        if target and target["proj"] != row["project"]:
            raise ValueError("project mismatch")
        group = row["group"]
        if group not in known:
            known.add(group)
            groups.append((group, group, r"(?!)"))
        if not target:
            target = dict(full=row["title"], proj=row["project"], date="", you=False, added=stamp)
        target.update(id=key, text=row["title"], q=row["q"], grp=group, due=row["due"], rn_aliases=sorted(aliases))
        if row["final"] and not target.get("fin"):
            target["fin"] = "已完成" if row["phase"] == "done" else "已取消"
        result[position] = target
    return list(result.values())
