"""Bind #199's original page to the local desk without adding a second dashboard."""
from pathlib import Path
import re

from .console import receipt_panel
from .notifications import panel as subscriptions
from .preview import ROOT, original, pulse

SNAPSHOT = '<script id="local-data" type="application/json"></script>'


def page():
    html = pulse(original(local=True), local=True)

    def swap(old, new, count=1):
        nonlocal html
        if html.count(old) != count:
            raise ValueError("unexpected #199 anchor: " + old[:48])
        html = html.replace(old, new)

    def until(start, stop, new):
        i = html.index(start)
        swap(html[i:html.index(stop, i+len(start))], new)

    swap("从服务器重新生成整页", "重新读取本机任务")
    swap('<a class="rf lo" href="/__logout" title="退出登录">退出</a>',
         '<button class="rf lo" id="local-exit" type="button">退出</button>')
    html = re.sub(r'(<a\b[^>]*?) href="(?!#)[^"]*"', r'\1 aria-disabled="true"', html)
    swap("每件自动在跑的事在哪台、多久一次、手机收到什么。", "原有通道和分组仅供对照，本机版没有连接发送端。")
    until('<div class="rmh bad">', '\n</div>', '<div class="rmh"><b id="local-reminders"></b><a href="#home">查看日程</a></div>')
    swap('class="ag-st" id="ag-st" href="#flow"></a>', 'class="ag-st" id="ag-st" href="#flow">仅本机 · 不推送</a>')
    until('<p class="meta" style="margin-bottom:14px">共 0 条未完成', '<div class="quad">',
          '<p class="meta" style="margin-bottom:14px" id="local-count"></p>')
    swap('各项目待办，按四象限分</div><div class="c-g"><a href="#tasks">任务</a></div>',
         '本机待办，按四象限分</div><div class="c-g"><a href="#tasks">任务</a></div>'
         '<div class="pls" id="local-list"></div>')
    until('<div class="c-n">任务待办</div>', '<div class="c-p">本机待办',
          '<div class="c-n">任务待办</div><div class="c-w"><span class="m m-win">本机</span></div>'
          '<div class="c-f">按设定时间</div>')
    swap('id="tg-hint"', 'id="tg-hint" role="status" aria-live="polite"')
    swap("自动识别标签，写进运维待办", "保存到本机，可在详情里改分组")
    swap("写进运维待办", "保存到本机")
    for start in ("改的是这页的显示；正本在 ", "改的只是这页的显示；正本在 "):
        until(start, "'));", "只保存在本机。提醒时间按北京时间显示，不发送消息。")
    swap("ta.rows=3;", 'ta.rows=3;ta.maxLength=1000;ta.setAttribute("aria-label","任务内容");', 2)
    swap("var D=JSON.parse(el.textContent),S=blank(),byId={};",
         "var D=JSON.parse(el.textContent),S=RN.data.state,byId={};D.tasks=RN.data.tasks;")
    until("function blank(){return{groups:", "var QN=", "")
    swap("return S.due[t.id]||t.due||''", "return S.due[t.id]??t.due??''")
    swap("if(di.value&&di.value!==t.due)", "if(di.value!==t.due)")
    swap("delete S.edits[t.id];ta.value=t.text", "ta.value=t.text")
    swap("var PF=localStorage.getItem('tg-proj')||''", "var PF=''")
    swap("cnt={},ord=[]", "cnt=Object.create(null),ord=[]")
    swap("var AP={};D.tasks", "var AP=Object.create(null);D.tasks")
    swap("b.appendChild(bar);\nb.appendChild(E('p','ro'", "b.appendChild(bar);RN.planDetails(b,t,F,kv);\nb.appendChild(E('p','ro'")
    until("var DT='',GHR=[", "];var QN2=", "var DT='',GHR=[")
    swap("CUR=localStorage.getItem('tg-cur')||''", "CUR=localStorage.getItem('tg-cur')||ALL")
    swap("S.groups=S.groups.filter(", "S.gorder=S.gorder.filter(x=>x!==g.id);S.groups=S.groups.filter(")
    swap("S.done[t.id]=new Date(", "delete S.remind[t.id];S.done[t.id]=new Date(")
    swap("只在这页标记，记录保留", "保留记录并停止提醒")
    swap("只改这页", "保存在本机")
    swap("eb.type='button';eb.onclick=ED;", "eb.type='button';eb.disabled=!!F;eb.onclick=ED;")
    swap("sel.onchange=function(){move(t.id,", "sel.disabled=!!F;sel.onchange=function(){move(t.id,")
    swap("qs.onchange=function(){setQ(t.id,", "qs.disabled=!!F;qs.onchange=function(){setQ(t.id,")
    swap("if(!d)SET(d1,", "if(!d&&!F)SET(d1,")
    swap("if(!R.length&&!t.rdef)SET(d2,", "if(!F&&!R.length&&!t.rdef)SET(d2,")
    swap("a.href='javascript:void 0';a.onclick=ED", "a.href='#tasks';a.onclick=e=>{e.preventDefault();ED()}")
    swap("rfmt(w){return w.slice(5,10)", "rfmt(w){return w.slice(0,10)")
    swap("ri.type='datetime-local';", "ri.type='datetime-local';ri.setAttribute('aria-label','提醒时间');")
    swap("if(ri.value&&RL.indexOf(", "if(RL.length>=20){alert('每条任务最多 20 个提醒');return}if(ri.value&&RL.indexOf(")
    swap("if(v&&v!==t.text)", """if(!v){ta.focus();return}
var picked=rf.querySelector('input');if(!di.reportValidity()||!picked.reportValidity())return;
if(picked.value&&!RL.includes(picked.value)){if(RL.length>=20){alert('每条任务最多 20 个提醒');return}RL.push(picked.value)}
if(v!==t.text)""")
    swap("di.type='date';l1.appendChild(di);f.appendChild(l1);c.appendChild(f);",
         """di.type='date';l1.appendChild(di);f.appendChild(l1);
var lr=E('label','','提醒 '),ri=E('input');ri.type='datetime-local';lr.appendChild(ri);f.appendChild(lr);c.appendChild(f);""")
    until("fetch('/__tasks/add'", ".then(function(j){if(j.ok){hint('已添加", """
if(!di.reportValidity()||!ri.reportValidity()){sv.disabled=false;sv.textContent='添加';return}
RN.write('__tasks/add',{text:v,q:+qs.value,due:di.value,group:g?g.id:'',remind:ri.value})""")
    until("function save(){hint('保存中", "function move(id,g,before)", """
function save(){
  rq();hint('保存中…');
  RN.write('__tasks/state',S).then(function(j){
    hint(j.ok?'已保存到本机 '+j.saved.slice(11,19):j.msg);
    if(j.ok){
      RN.data.schedules=j.schedules;RN.redraw();RN.planChanged();
      if(DT && !EDIT && !document.querySelector('.lp-edit[data-dirty],.lp-times[data-dirty]'))detail(byId[DT]);
    }
  });
}
""")
    swap("requestAnimationFrame(function(){w.classList.add('open');document.getElementById('tkdm')",
         "requestAnimationFrame(function(){if(DT!==t.id)return;w.classList.add('open');document.getElementById('tkdm')", 2)
    # A quick return to the task must not leave the old reminder mask over the editor.
    swap("requestAnimationFrame(function(){dw.classList.add('open');",
         "requestAnimationFrame(function(){if(last!==src)return;dw.classList.add('open');")
    swap("setTimeout(function(){dw.hidden=true;},230);if(last)last.focus();",
         "var src=last;last=null;setTimeout(function(){if(!last)dw.hidden=true;},230);if(src)src.focus();")
    until("render();fetch('/__tasks/state'", "/* AI 工作流", """
applyQ();rq();render();
if(RN.data.saved)hint('已保存到本机 '+RN.data.saved);
return {render:render,refresh:function(){rq();render()},extend:function(snapshot){
  for(const t of snapshot.tasks){
    if(byId[t.id])continue;
    byId[t.id]=t;D.tasks.unshift(t);RN.data.plans[t.id]=snapshot.plans[t.id];
  }
  applyQ();rq();render();RN.redraw();RN.planChanged();
},open:function(id){
  if(!byId[id])return;QF='';PF='';CUR=ALL;EDIT='';MAN=false;DT=id;
  document.querySelectorAll('.q.sel').forEach(x=>x.classList.remove('sel'));
  render();detail(byId[id]);
}}})();
""")
    until("function load(){if(!box)return;fetch('/__ci/state'", "window.addEventListener('hashchange',show)",
          """function load(){if(box)box.textContent='未接入在线队列，排队、运行中、机器容量和最近回执均未知。'}sw(P)})();\n""")
    swap('<div class="wpane" data-p="rules">', '<div class="wpane" data-p="rules">'
         '<details class="lp"><summary>规则同步回执</summary>' + receipt_panel([]) + '</details>')
    swap('<div id="cilive" class="meta">读取中…</div>',
         '<div id="cilive" class="meta">编译队列未知</div><div class="lp" id="local-risks"></div>')
    # Keep the original agenda rows, tabs, drawer, task list, four quadrants and editor.
    until("var d=new Date(Date.now()+8*36e5),hm=", "function row(time,s,sub,cls)", "")
    until("var h='',put=false;", "document.querySelectorAll('.ag-tabs .tab').forEach(function(b)", """
RN.redraw=()=>{RN.agenda(row);RN.refreshTimes();RN.rollover()};RN.redraw();
setInterval(RN.redraw,30000);document.addEventListener('visibilitychange',RN.redraw);
""")
    until("document.getElementById('ag-up').innerHTML=U.length?", "})();", "")
    swap('<p class="ag-empty" id="ag-man"></p>', """<p class="ag-empty" id="ag-man"></p>
<details id="local-plan" class="lp"><summary id="plan-summary">今日计划</summary>
<div class="lp-tools"><label>今日可用 <input id="plan-minutes" type="number" min="0" max="1440" value="480" required> 分钟</label>
<button class="tb" id="plan-preview" type="button">重算建议</button>
<button class="tb" id="plan-capacity" type="button">保存容量</button><output id="plan-left" role="status"></output></div>
<div class="lp-tools"><label>日期 <input id="plan-day" type="date"></label>
<label>项目 <select id="plan-project"></select></label><label>负责人 <select id="plan-owner"></select></label>
<output id="plan-count"></output></div>
<p class="meta">按建议日筛选，优先显示风险。重算不保存、不派工；确认计划不改截止日和提醒。</p>
<div id="plan-rows"></div></details>""")
    until("每天 6 次推到手机", "</p>", "个人自问只保存在本机。点别处自动保存，可回看近七天，不进入项目复盘。")
    until("机器和域名合在一张表", "</p>", "本机未连接资源到期清单。任务截止日期和提醒请看「日程」。")
    swap("Oracle 东京两台没有固定到期日，排在最后，不推送到期提醒。", "")
    swap("本机未连接资源到期清单。任务截止日期和提醒请看「日程」。</p>",
         '本机未连接外部资源清单。下方仅列出逾期和未来 30 天内截止的本机任务。</p><div id="local-expiry" class="lp"></div>')
    swap('<div id="ran"></div>', """<div id="ran"></div>
<details class="lp" id="local-review"><summary>项目复盘 · 不读取个人自问</summary>
<div class="lp-tools"><label>复盘日期 <input type="date" id="review-day" required></label>
<button class="tb" type="button" id="review-load">查看记录</button></div>
<div class="lp-tools" id="review-mark"><select id="review-task" aria-label="记录任务"></select>
<select id="review-marker" aria-label="复盘标记"><option>遗漏</option><option>纠正</option><option>承诺</option><option>延期</option></select>
<button class="tb" type="button" id="review-save">记录标记</button></div>
<p class="meta">按北京时间查看当天的计划、完成变动和手动标记。不读取聊天，标完成不等于核实交付。</p>
<div id="review-rows" role="status"></div></details>""")
    swap("三天复盘", "近三天自问")
    swap("会出现在「日程」里。", "只作为个人记录，不自动建任务。")
    until("function post(u,o){return fetch(", "function strip()",
          "function post(u,o){return RN.write(u.slice(1),o)}\n")
    swap("var day=document.getElementById('rf-day').value,st=", "var answer=t.value,day=document.getElementById('rf-day').value,st=")
    swap("if(t.value.trim())L.reflect[day][t.dataset.s]={a:t.value,t:r.saved};else delete L.reflect[day][t.dataset.s];",
         "if(answer.trim())L.reflect[day][t.dataset.s]={a:answer,t:r.saved};else delete L.reflect[day][t.dataset.s];"
         "var key=RN.el('rf-day').value;days();RN.el('rf-day').value=key;an();if(t.value!==answer)return;delete t.dataset.dirty;")
    swap("b.textContent='保存';alert(r.msg||'没保存上')", "b.textContent='保存'")
    swap('<textarea data-k="', '<textarea maxlength="2000" aria-label="\'+f[1]+\'" data-k="')
    swap('<textarea rows="2" data-s="', '<textarea rows="2" maxlength="4000" aria-label="\'+E(q.q)+\'" data-s="')
    until("function an(){document.getElementById('ran')", "</script>\n<style>html{scrollbar-width", """
function an(){RN.el('ran').textContent=[0,1,2].map(i=>bj(-i)+' · '+Object.keys(L.reflect[bj(-i)]||{}).length+' 条').join('　')}
const loaded=new Set();
RN.el('rq').addEventListener('input',e=>{e.target.dataset.dirty='true'});
RN.rolloverNotes=previous=>{
  const select=RN.el('rf-day'), selected=select.value;
  if(!L.questions.length||select.options[0]?.value===bj())return;
  const editing=RN.el('rq').contains(document.activeElement)||RN.el('rq').querySelector('[data-dirty]');
  days();an();
  if(editing||selected!==previous){
    select.value=selected;
    if(!select.value&&editing){
      select.add(new Option(selected+' · 已超出七天，请先复制内容',selected));
      select.value=selected;
    }
  }
  if(!select.value)select.value=bj();
  if(!editing)rq();
};
async function load(kind){
  if(loaded.has(kind))return;
  loaded.add(kind);
  try {
    Object.assign(L,await RN.read('__life/'+kind));
    if(kind==='direction'){dir();RN.el('dir-edit').disabled=false}
    else{days();rq();an()}
  } catch {
    loaded.delete(kind);
    RN.el(kind==='direction'?'dir-strip':'rq').textContent='本机读取失败，请刷新后重试。';
  }
}
function openLife(){
  if(['#tasks','#direction'].includes(location.hash))load('direction');
  if(['#reflect','#ag-reflect'].includes(location.hash))load('reflect');
}
RN.el('dir-edit').disabled=true;
RN.el('dir-strip').textContent='今年主线 · 本月项目';
document.querySelector('[data-ag="ag-reflect"]').addEventListener('click',()=>load('reflect'));
addEventListener('hashchange',openLife);openLife();
})();""")
    if "fetch(" in html or "@@DOMAIN@@" in html:
        raise ValueError("unbound console port")
    notices = subscriptions(True).replace("fetch('/__tasks/notifications'", "fetch('__tasks/notifications'")
    notices = notices.replace("项目设置", "本机偏好").replace("结束后仅发送仍有效且获准的通知。", "本机不推送，不隐藏日程。")
    notices = notices.replace("沿用原通道会保留原发送顺序；指定渠道不可用时不转发。", "只保存偏好，不接通渠道，不发送。")
    swap("自动在跑，有动静手机会响", "原系统说明 · 本机未接入")
    swap('<div class="hstat">', '<details class="lp"><summary>通知订阅 · 仅本机</summary>' + notices + '</details><div class="hstat">')
    js = "\n".join(Path(__file__).with_name(name).read_text("utf-8") for name in ("local.js", "local_plan.js"))
    swap("</head>", """<style>:root{color-scheme:dark}a[aria-disabled]{opacity:.6;cursor:default}
@media(max-width:1000px){header .brand small{display:none}}
.tkd h3,.tkd .full,.quad li,.ar .n,.dw h3,.dw-what{overflow-wrap:anywhere}
.lp .rn-scroll{overflow:auto}.lp .rn-scroll table{white-space:nowrap}.lp .rn-scroll th,.lp .rn-scroll td{padding:8px}
#ag-expiry .exp:not(:has(td)){display:none}
#local-list:empty{display:none}.tked .rmc{margin:0;font-size:13px}.tked .rmf input{max-width:100%}
.lp{margin:16px 0;font-size:14px;line-height:1.6;overflow-wrap:anywhere}
.lp summary{cursor:pointer;color:var(--accent);width:fit-content}.lp summary:hover{text-decoration:underline}
.lp-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:12px 0}
.lp label{max-width:100%;font-size:13px;color:var(--mute)}
.lp input,.lp select,.lp .tb,#rn-notices select,#rn-notices input[type=time]{font:inherit;min-height:34px;max-width:100%;
box-sizing:border-box;padding:5px 9px;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:5px}
.lp .tb.pri{background:var(--accent);color:var(--accink);border-color:var(--accent)}
.lp input[type=number]{width:86px}.lp input[type=date]{min-width:9em}.lp select{max-width:min(100%,320px)}
.lp input[type=checkbox]{min-height:0;accent-color:var(--accent)}.lp [hidden]{display:none!important}
.lp-row{padding:15px 0;border-top:1px solid var(--line)}.lp-row a{color:var(--ink);font-weight:600}
.lp-row .meta{margin:3px 0}.lp .warn{color:#ff9887}.lp .lp-title{color:var(--accent);margin-left:12px}
.lp-edit label{display:flex;flex-wrap:wrap;align-items:center;gap:4px;width:100%}
.lp-edit input:not([type=checkbox]),.lp-edit select{flex:1;min-width:0}.lp-edit .deps{max-height:9em;overflow:auto}
.lp #rn-notices{--line:#343d40;--ink:var(--fg);--accent:#cef550;padding:14px 0}
.lp #rn-notices .nb,.lp #rn-notices .nr li{background:var(--card);color:var(--fg)}
.lp #rn-notices button{color:var(--fg);background:var(--card);border:1px solid var(--line)}
.lp #rn-notices button[type=submit]{background:var(--accent);color:var(--accink)}
@media(max-width:900px){.dd:hover .menu,.dd.open .menu{display:contents}}</style>
""" + SNAPSHOT + "<script>" + js + "</script></head>")
    return html
