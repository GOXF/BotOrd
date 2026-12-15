"""Fragments for #199, never an independent console or a source of authority."""
from datetime import datetime, timezone, timedelta
from html import escape
import json

from .store import reading
from .handoff import reviewed_tasks
from .releases import RELOAD_PENDING, load_and_verify  # Legacy import path for managed readers.


def text(value):
    return escape(str(value), quote=True)


def time_label(at):
    if at is None:
        return "无回执"
    return datetime.fromtimestamp(at, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M 北京")


def observed_at(at, now):
    """A failed or future source clock must not become the page's refresh time."""
    return at if type(at) is int and 0 < at <= now else None


def _progress(db, project):
    if db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('work','reports')").fetchone()[0] != 2:
        return {}
    rows = db.execute("""SELECT w.endpoint,w.task,w.active,coalesce(w.channel,'')<>'',
            count(CASE WHEN r.state='queued' AND w.attempt=r.attempt THEN 1 END),
            count(CASE WHEN r.state='delivered' AND w.attempt=r.attempt THEN 1 END),
            count(CASE WHEN r.state='blocked' AND w.attempt=r.attempt THEN 1 END),
            count(CASE WHEN r.state='unknown' THEN 1 END)
        FROM work w LEFT JOIN reports r ON r.project=w.project AND r.task=w.task
        WHERE w.project=? GROUP BY w.project,w.task ORDER BY w.task""", (project,))
    result = {}
    for endpoint, task, active, channel, queued, delivered, blocked, unknown in rows:
        labels = []
        if not active:
            labels.append("进度已停止")
        elif not channel:
            labels.append("无通道 · 进度未安排")
        for n, label in ((queued, "待发"), (delivered, "已送达"), (blocked, "拦截"), (unknown, "待核")):
            if n:
                labels.append(f"进度{label} {n}" + ("（含历史）" if label == "待核" else ""))
        if labels:
            result[endpoint, task] = " / ".join(labels)
    return result


def receipts(rules, project, expected):
    with reading(rules.db):
        return _receipt_rows(rules, project, expected)


def _receipt_rows(rules, project, expected):
    db = rules.db
    try:
        tip = rules.get()["seq"]
    except LookupError:
        tip = None
        unavailable = "尚未发布规则", "等待首次发布"
    except ValueError:
        tip = None
        unavailable = "发布版本未知", "核对发布记录和摘要"
    progress = _progress(db, project)
    registered = {r["name"]: r for r in db.execute("SELECT * FROM endpoints WHERE project=?", (project,))}
    denied = {r[0] for r in db.execute("SELECT name FROM denied")}
    assignments = {}
    for endpoint, task, scope in db.execute("""SELECT endpoint,task,scope FROM assignments
            WHERE project=? ORDER BY endpoint,task""", (project,)):
        assignments.setdefault(endpoint, []).append((task, scope))
    rows = []
    for name in sorted(set(expected) | registered.keys()):
        ep = registered.get(name)
        status, action = "未登记", "核对归属后登记"
        assigned = assignments.get(name, ())
        tasks = [task for task, _ in assigned]
        blocked = sum(not denied.isdisjoint(json.loads(scope)) for _, scope in assigned)
        if ep:
            if not ep["allowed"]:
                status, action = "已撤权", "停止派发，核对在途动作"
            elif blocked:
                status, action = "适用规则已停用", f"暂停受影响的 {blocked} 项任务，重新核验范围"
            elif ep["error"] == RELOAD_PENDING:
                status, action = "加载待核", "等待回执；中断后先回读实际版本"
            elif ep["error"] == "reload failed":
                status, action = "未发布到服务", "修复加载并取回执"
            elif ep["error"]:
                status, action = "验证失败", "核对实际加载摘要"
            elif tip is None:
                status, action = unavailable
            elif ep["mode"] == "chat":
                status, action = "封闭端 · 加载未知", "只核验交付"
                ok = len(reviewed_tasks(db, project, name))
                if ok:
                    action = f"按现行版本复核交付 {ok}/{len(tasks)}，不授写权"
            elif not ep["received"]:
                status, action = "已登记 · 无回执", "检查通道"
            elif ep["received"] != tip:
                status, action = "待补齐", "恢复后补扫"
            elif ep["loaded"] != tip:
                status, action = "已送达 · 加载未知", "等待加载回执"
            elif ep["verified"] != tip:
                status, action = "已加载 · 待验证", "核对摘要"
            else:
                status, action = "验证通过", "无需操作"
        rows.append(dict(project=project, endpoint=name, expected=tip,
                         received=ep["received"] if ep else None,
                         loaded=ep["loaded"] if ep else None,
                         verified=ep["verified"] if ep else None,
                         last_seen=ep["last_seen"] if ep else None,
                         tasks=tasks, reason=status, next=action,
                         progress={t: progress[name, t] for t in tasks if (name, t) in progress}))
    return rows


PULSE_META = '<meta name="theme-color" content="#0c1011">'
PULSE_STYLE = """<style id="rn-style">
header #rn-demo{flex:none;color:var(--mute);background:none;padding:0;font-size:13px}
#ag-sum{word-break:normal}
.rn-fold{margin:16px 0;min-width:0;overflow-wrap:anywhere}
.rn-fold>summary{width:fit-content}
.rn-fold summary,.rn-fold a,.rn-fold #rn-today summary{color:var(--accent);cursor:pointer}
.rn-fold summary:hover{text-decoration:underline}
.rn-fold .rn,.rn-fold #rn-notices{padding:14px 0;min-width:0;color:var(--ink)}
.rn-fold .rn-scroll{overflow:auto}.rn-fold table{white-space:nowrap;text-align:left;border-collapse:collapse}
.rn-fold td,.rn-fold th{padding:8px 12px;border-bottom:1px solid var(--line)}
.rn-fold p,.rn-fold #rn-today .rn-key,.rn-fold #rn-today dt,.rn-fold #rn-notices .nr small{color:var(--mute)}
.rn-fold #rn-today li{border-top-color:var(--line)}.rn-fold #rn-today li.flag{border-left-color:var(--amber)}
.rn-fold .warn{color:var(--red)}.rn-fold .ok{color:var(--green)}
.rn-fold :is(input,select,button){font:inherit;min-height:34px;max-width:100%;padding:5px 9px;
background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:var(--rad)}
.rn-fold button{cursor:pointer}.rn-fold #rn-notices{--line:var(--hair);--ink:var(--fg);--accent:var(--blue)}
.rn-fold #rn-notices .nb,.rn-fold #rn-notices .nr li{background:var(--card)}
.rn-fold #rn-notices button[type=submit]{color:var(--accink)}
@media(max-width:900px){nav .dd:hover .menu,nav .dd.open .menu{display:contents}}
</style>"""

STYLE = """<style id="rn-style">
.rn{margin:14px 0 20px;padding:16px 18px;border:1px solid #ccd8d5;border-radius:14px;background:#fff;
color:#1c3230;font-size:14px;line-height:1.55;min-width:0}.rn h3{margin:0 0 4px;font-size:18px;color:#124b40}
.rn p{margin:0 0 10px;color:#536862}.rn .rn-scroll{overflow-x:auto}.rn table{border-collapse:collapse;
width:100%;white-space:nowrap;text-align:left;font-variant-numeric:tabular-nums}
.rn th,.rn td{padding:9px 12px;border-bottom:1px solid #e4ecea;text-align:left;font-size:13px}
.rn th{background:#f2f7f6;color:#395752;font-weight:600}.rn td:first-child{font-weight:600}
.rn .warn{color:#924610}.rn .ok{color:#136252}.rn a{color:#075f76;text-decoration:underline}
.rn button,.rn input,.rn select{font:inherit;min-height:34px;padding:4px 8px;border:1px solid #a4bcb7;
border-radius:6px;background:white;color:#123f38}.rn button{cursor:pointer}.rn button:focus-visible,.rn a:focus-visible{outline:3px solid #087564}
@media(max-width:650px){.rn{padding:12px}.rn th,.rn td{padding:7px}}
</style>"""


def receipt_panel(rows):
    title = "项目 / 执行端", "状态", "期望", "送达", "已加载", "已验证", "任务", "最后回执", "下一步"
    cells = "".join("<th scope='col'>"+h+"</th>" for h in title)
    body = []
    for r in rows:
        versions = [("v"+str(r[k])) if r[k] is not None else "未知"
                    for k in ("expected", "received", "loaded", "verified")]
        tone = "ok" if r["reason"] == "验证通过" else "warn"
        progress = r.get("progress", {})
        tasks = [t + (" · "+progress[t] if t in progress else "") for t in r["tasks"]]
        values = [*versions, "、".join(tasks) or "—", time_label(r["last_seen"]), r["next"]]
        body.append(f'<tr><td>{text(r["project"])} / {text(r["endpoint"])}</td>'
                    f'<td class="{tone}">{text(r["reason"])}</td>'
                    + "".join(f"<td>{text(v)}</td>" for v in values) + "</tr>")
    if not body:
        body.append('<tr><td colspan="9">未接入规则账本 · 实际版本未知</td></tr>')
    return ('<article class="rn" id="rn-sync"><h3>规则同步回执</h3><p>只读 · 页面刷新不代表执行端生效。</p>'
            '<div class="rn-scroll" role="region" aria-label="逐端同步状态" tabindex="0">'
            f'<table><thead><tr>{cells}</tr></thead><tbody>{"".join(body)}</tbody></table></div></article>')


def insert(html, anchor, addition):
    if html.count(anchor) != 1:
        raise ValueError("missing or ambiguous #199 anchor")
    return html.replace(anchor, anchor + addition, 1)


def opening_panel():
    from .onboarding import opening

    try:
        files = opening()
    except (ValueError, OSError, RuntimeError):
        return '<p class="meta" role="status">开场白暂不可用，请核对本机规则和模板。日常任务仍可使用。</p>'

    def field(key, name, label, rows):
        return f"""<textarea readonly id="{key}" aria-label="{label}" rows="{rows}"
 style="display:block;width:100%;box-sizing:border-box;resize:vertical;background:transparent;color:inherit;
 font:inherit;line-height:1.6;border:1px solid var(--line);border-radius:6px;padding:10px">{text(files[name].decode().strip())}</textarea>
<button type="button" class="tb" style="margin:8px 0;min-height:38px" data-copy="{key}">复制{label}</button>
<span role="status" class="meta"></span>"""

    return f"""<style>#rn-opening{{field-sizing:content;min-height:5em}}</style>
<details class="wr-det" id="rn-intake"><summary>接手项目 · 开场白</summary>
<div style="padding:0 14px 12px"><p>复制给新对话。填「RunNorm」直接接手，留空先选项目。</p>
{field('rn-opening', 'OPENING-SHORT.md', '开场白', 4)}
<details><summary>没有技能或看不到目录？展开完整步骤</summary>
{field('rn-steps', 'init.txt', '完整步骤', 10)}</details></div></details>
<script>
document.querySelectorAll('#rn-intake button[data-copy]').forEach(button=>{{
 button.onclick=async()=>{{
  const box=document.getElementById(button.dataset.copy), notice=button.nextElementSibling;
  try{{await navigator.clipboard.writeText(box.value);notice.textContent='已复制'}}
  catch{{box.focus();box.select();notice.textContent='已选中文字，请手动复制'}}
 }};
}});
</script>"""


def reference_panel():
    from .sources import historical_library
    from .tasks import Review

    try:
        refs = historical_library()
    except Review:
        return '<p class="meta">历史目录未核验，暂不展示。请检查本机版的资料文件。</p>'
    cards = []
    for slug, row in refs.items():
        commit, path = row["version"].split(":", 1)
        cards.append(f"""<details class="rm" data-ref="{text(slug)}">
<summary><span class="rmn" style="overflow-wrap:anywhere">{text(row['title'])}</span>
<span class="rmf">{text(row['type'])} · {text(row['status'])} · {text(row['seen'])}</span></summary>
<dl><dt>标签</dt><dd>{text('、'.join(row['tags']))}</dd>
<dt>许可</dt><dd>{text(row['license'] or '原记录未填写')}</dd>
<dt>原仓版本</dt><dd>{text(commit[:7])} · {text(path)}</dd></dl></details>""")
    return f"""<h3>历史参考资料</h3>
<p class="meta">原仓 #199 的公开目录。状态和许可为当时记录，不代表现行版本。</p>
<div class="tg-bar"><input id="ref-query" type="search" class="tb" style="flex:1;min-width:0;min-height:38px;font-size:16px;cursor:text"
 aria-label="搜索历史参考资料" aria-controls="ref-list" placeholder="搜索标题、短名或标签" autocomplete="off">
<button id="ref-clear" type="button" class="tb" style="min-height:38px">清空</button>
<output id="ref-count" class="meta">共 {len(refs)} 条</output></div>
<div id="ref-list">{''.join(cards)}</div>""" + r"""
<script>(()=>{
 const input=document.getElementById('ref-query'), rows=document.querySelectorAll('#ref-list details');
 function filter(){
   const words=input.value.trim().toLowerCase().split(/\s+/);
   let count=0;
   for(const row of rows){
     const terms=[row.dataset.ref,row.querySelector('.rmn').textContent,row.querySelector('dd').textContent].join(' ').toLowerCase();
     row.hidden=!words.every(word=>terms.includes(word));
     if(!row.hidden)count++;
   }
   document.getElementById('ref-count').textContent=count?'共 '+count+' 条':'没有匹配的资料';
 }
 input.addEventListener('input',filter);
 document.getElementById('ref-clear').onclick=()=>{input.value='';filter();input.focus()};
})();</script>"""


def overlay(html, *, sync=None, today=None, shadow=None, runs=None, health=None, reflection=None, notices=None):
    pulse = PULSE_META in html.partition("</head>")[0]

    def place(anchor, label, content, after=None):
        if pulse:
            anchor = after or anchor
            content = f'<details class="rn-fold"><summary>{label}</summary>{content}</details>'
        return insert(html, anchor, content)

    if reflection is not None:
        if today is None:
            raise ValueError("project review requires today's authorized tasks")
        from .reflection import panel as review_panel
        html = place('<div class="ag-p" id="t1">', "项目复盘", review_panel(reflection, today), '<div id="ran"></div>')
        html = insert(html, '<div class="ag-p" id="ag-reflect" hidden>',
                      '<p class="meta">个人自问 · 独立保存，不自动进入项目复盘。</p>')
    live = any(value is not None for value in (today, shadow, runs, health))
    if sync is None and not live and notices is None:
        return html
    if 'id="rn-style"' in html:
        raise ValueError("already enhanced")
    # Pinned #199: a synthesized hover must not move the link between touch and click.
    narrow = ".ddb{display:none}.dd .menu{display:contents}"
    if not pulse and narrow in html.partition("</head>")[0]:
        html = html.replace(narrow, ".ddb{display:none}.dd .menu,.dd:hover .menu,.dd.open .menu{display:contents}", 1)
    if notices is not None:
        from .notifications import panel as notification_panel
        html = place("<h2>推送明细</h2>", "通知订阅", notification_panel(notices),
                     '<p class="meta">每件自动在跑的事在哪台、多久一次、手机收到什么。</p>')
    if sync is not None:
        html = place('<div class="wpane" data-p="rules">', "规则同步回执", receipt_panel(sync))
    live_tab = '<div class="wpane" data-p="live">'
    queue = '<div id="cilive" class="meta">读取中…</div>'
    if health is not None:
        from .health import panel as health_panel
        html = place(live_tab, "独立巡检", health_panel(health), queue)
    if runs is not None:
        from .execution import panel as runs_panel
        html = place(live_tab, "执行与回收", runs_panel(runs), queue)
    if shadow is not None:
        from .scheduling import panel as schedule_panel
        html = place(live_tab, "调度对照", schedule_panel(shadow), queue)
    if live:
        if html.count(LIVE) != 1 or html.count(LOAD) != 1:
            raise ValueError("missing #199 live renderer or reader")
        html = html.replace(LIVE, LIVE + FRESH, 1).replace(LOAD, LIVE_READER, 1)
    if today is not None:
        from .today import panel
        if html.count(PUSH) != 1 or html.count("!s.ok?'没在跑'") != 1:
            raise ValueError("missing #199 schedule status")
        html = html.replace(PUSH, PUSH_STATE, 1).replace("!s.ok?'没在跑'", "s.ok==null?'状态未知':!s.ok?'没在跑'", 1)
        html = place('<div class="ag-p" id="t1">', "今日计划", panel(today), '<p class="ag-empty" id="ag-man"></p>')
        task_api = "return{render:render}})();"
        drawer = "requestAnimationFrame(function(){w.classList.add('open');document.getElementById('tkdm')"
        if html.count(task_api) != 1 or html.count(drawer) != 2:
            raise ValueError("missing #199 task detail handler")
        # Both the editor and detail drawer can be closed before their next paint.
        html = html.replace(drawer, drawer.replace("{w.", "{if(DT!==t.id)return;w."))
        html = html.replace(task_api, """return{render:render,open:function(id){if(byId[id])detail(byId[id])}}})();
document.querySelectorAll('[data-rn-open]').forEach(a=>a.addEventListener('click',function(){
 setTimeout(()=>TG.open(a.dataset.rnOpen),0)}));""", 1)
    return insert(html, '<meta charset="utf-8">', PULSE_STYLE if pulse else STYLE)


PUSH = """st.className='ag-st'+(P.ok?(P.wx&&ok===bg.length?'':' warn'):' bad');
st.textContent=(P.ok?(P.wx?'推送正常':'微信不通，走 ntfy'):'手机收不到推送')+' · 后台 '+ok+'/'+bg.length+' 在跑';"""
PUSH_STATE = """var unknown=!P||!P.detail||P.detail==='读不到';
st.className='ag-st'+(unknown?' warn':P.ok?(P.wx&&ok===bg.length?'':' warn'):' bad');
st.textContent=(unknown?'推送状态未知':P.ok?(P.wx?'推送正常':'微信不通，走 ntfy'):'手机收不到推送')+
  (!bg.length?' · 后台未接入':bg.some(b=>b.state==='未知')?' · 后台状态不全':' · 后台 '+ok+'/'+bg.length+' 在跑');"""

LIVE = "function render(j){var now=Date.now()/1e3,M={};"
FRESH = r"""const jobs=new Map(),machines=new Set();
function unique(x){
 if(!x||!j.repos.includes(x.repo)||!Number.isSafeInteger(x.created)||x.created<=0||x.created>now||
    !Array.isArray(x.labels)||!x.labels.every(l=>typeof l==='string')||
    !['mem','disk','tmp'].every(k=>!(k in x)||(Number.isFinite(x[k])&&x[k]>=0&&x[k]<2**53))||
    !['queued','in_progress','waiting','pending'].includes(x.status))return false;
 const url=x.url===undefined?'':x.url;
 if(typeof url!=='string')return false;
 const m=url.match(/^https:\/\/[^?#\s]+\/job\/([0-9]{1,16})\/*(?:[?#].*)?$/);
 const id=x.id===undefined&&m?Number(m[1]):x.id,key=JSON.stringify([x.repo,id]);
 if(!Number.isSafeInteger(id)||id<=0||(url&&(!m||Number(m[1])!==id)))return false;
 const row={...x,id},prior=jobs.get(key);
 if(prior)return JSON.stringify(prior,Object.keys(prior).sort())===JSON.stringify(row,Object.keys(row).sort());
 jobs.set(key,row);return true;
}
if(!j||j.err||j.error||!Number.isSafeInteger(j.at)||j.at<=0||j.at>now||j.at<lastSeen||now-j.at>300||
 !Array.isArray(j.repos)||!j.repos.length||!j.repos.every(r=>typeof r==='string'&&r.trim())||
 !Array.isArray(j.jobs)||!j.jobs.every(unique)||!Array.isArray(j.machines)||!j.machines.length||
 !j.machines.every(m=>m&&typeof m.name==='string'&&m.name.trim()&&typeof m.ok==='boolean'&&
    !machines.has(m.name)&&machines.add(m.name))){
 const at=j&&j.at, valid=Number.isSafeInteger(at)&&at>0&&at<=now;
 unknown(valid&&now-at>300?'采集过期':'采集结果不完整',valid?at:0);
 return;}
lastSeen=j.at;
box.removeAttribute('role');
clearTimeout(expiry);
expiry=setTimeout(()=>unknown('采集过期'),300001-(Date.now()-j.at*1000));
j={...j,jobs:Array.from(jobs.values())};"""

LOAD = """function load(){if(!box)return;fetch('/__ci/state',{cache:'no-store'}).then(function(r){return r.json()}).then(render).catch(function(){box.textContent='排队实况读不到（服务器没响应），稍后自动再试'})}"""
LIVE_READER = """let pending,expiry,lastSeen=0;
function unknown(reason,at=0){
 clearTimeout(expiry);
 const stamp=Math.max(at,lastSeen);
 box.className='meta';
 box.setAttribute('role','status');
 box.textContent='实况未知 · '+reason+' · 最近采集：'+(stamp?
  new Date(stamp*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+' 北京':'无回执');
}
async function load(){
 if(!box)return;
 if(pending)pending.abort();
 const request=pending=new AbortController();
 const timer=setTimeout(()=>{
  if(pending===request){request.abort();unknown('读取超时')}
 },10000);
 try{
  const response=await fetch('/__ci/state',{cache:'no-store',signal:request.signal});
  if(!response.ok)throw Error();
  const data=await response.json();
  if(request.signal.aborted)return;
  try{render(data)}catch{unknown('工作台显示异常')}
 }catch{if(!request.signal.aborted)unknown('读取失败')}
 finally{clearTimeout(timer);if(pending===request)pending=null}
}
function resumeLive(){
 if(P!=='live'||document.hidden||location.hash!=='#workflow')return;
 if(lastSeen&&Date.now()-lastSeen*1000>300000)unknown('采集过期');
 load();
}
document.addEventListener('visibilitychange',resumeLive);
window.addEventListener('hashchange',resumeLive);
window.addEventListener('pageshow',event=>{if(event.persisted)resumeLive()});"""
