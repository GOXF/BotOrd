"""Bind #199's original page to the local desk without adding a second dashboard."""
from pathlib import Path
import re
import runpy

from .preview import original
from .store import digest

ROOT = Path(__file__).resolve().parents[1]
THEME = {
    "theme.py": "2ab712acc08d69c3a41e6813517f48cb7fcb9e2ee6dc0773df6ad0ba5b370ad4",
    "fonts/inter.woff2": "f052ee44c3728dfd23aba8a4567150bc314d23903026fbb6ad089422c2df56af",
    "fonts/space.woff2": "7d707172ce856c4ce5413ba9adb35483106a2f1ad9b4fdd285f3b1540cb4f7e4",
}
SNAPSHOT = '<script id="local-data" type="application/json"></script>'


def page():
    base = ROOT / "compat/pulse"
    for name, expected in THEME.items():
        path = base / name
        if path.resolve() != path or digest(path.read_bytes()) != expected:
            raise ValueError("changed #199 theme input")
    theme = runpy.run_path(str(base / "theme.py"))["theme"]
    theme.__globals__["INLINE"] = True
    html = theme(original(local=True))

    def swap(old, new, count=1):
        nonlocal html
        if html.count(old) != count:
            raise ValueError("unexpected #199 anchor: " + old[:48])
        html = html.replace(old, new)

    def until(start, stop, new):
        i = html.index(start)
        swap(html[i:html.index(stop, i+len(start))], new)

    swap("<title>GOXF 机器全貌</title>", "<title>RunNorm · 有序｜本机版</title>")
    swap('class="word">GOXF</span><small>机器全貌 · ops.@@DOMAIN@@', 'class="word">RunNorm</span><small>有序 · 本机版')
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
    if(j.ok)RN.redraw();
  });
}
""")
    swap("requestAnimationFrame(function(){w.classList.add('open');document.getElementById('tkdm')",
         "requestAnimationFrame(function(){if(DT!==t.id)return;w.classList.add('open');document.getElementById('tkdm')", 2)
    until("render();fetch('/__tasks/state'", "/* AI 工作流", """
applyQ();rq();render();
if(RN.data.saved)hint('已保存到本机 '+RN.data.saved);
return {render:render,open:function(id){
  if(!byId[id])return;QF='';PF='';CUR=ALL;EDIT='';MAN=false;DT=id;
  document.querySelectorAll('.q.sel').forEach(x=>x.classList.remove('sel'));
  render();detail(byId[id]);
}}})();
""")
    until("function load(){if(!box)return;fetch('/__ci/state'", "window.addEventListener('hashchange',show)",
          """function load(){if(box)box.textContent='本机版未接入编译队列。'}sw(P)})();\n""")
    # Keep the original agenda rows, tabs, drawer, task list, four quadrants and editor.
    until("var d=new Date(Date.now()+8*36e5),hm=", "function row(time,s,sub,cls)", "")
    until("var h='',put=false;", "document.querySelectorAll('.ag-tabs .tab').forEach(function(b)", """
RN.redraw=()=>RN.agenda(row);RN.redraw();
setInterval(RN.redraw,30000);document.addEventListener('visibilitychange',RN.redraw);
""")
    until("document.getElementById('ag-up').innerHTML=U.length?", "})();", "")
    until("每天 6 次推到手机", "</p>", "本机版未接入自问记录。")
    until("机器和域名合在一张表", "</p>", "本机未连接资源到期清单。任务截止日期和提醒请看「日程」。")
    swap("Oracle 东京两台没有固定到期日，排在最后，不推送到期提醒。", "")
    until("fetch('/__life/state'", "</script>\n<style>html{scrollbar-width", """
dir();document.getElementById('dir-edit').disabled=true;
document.getElementById('dir-strip').textContent='今年主线 · 本月项目（本机未接入）';
document.getElementById('rf-day').disabled=true;
document.getElementById('rq').textContent='未连接自问记录。';
})();""")
    until("function post(u,o){return fetch(", "function strip()", "")
    until("document.getElementById('dir-edit').addEventListener", "dir();document.getElementById('dir-edit').disabled", "")
    if "fetch(" in html or "@@DOMAIN@@" in html:
        raise ValueError("unbound console port")
    js = Path(__file__).with_name("local.js").read_text("utf-8")
    swap("</head>", """<style>:root{color-scheme:dark}a[aria-disabled]{opacity:.6;cursor:default}
.tkd h3,.tkd .full,.quad li,.ar .n,.dw h3,.dw-what{overflow-wrap:anywhere}
#local-list:empty{display:none}.tked .rmc{margin:0;font-size:13px}.tked .rmf input{max-width:100%}
@media(max-width:900px){.dd:hover .menu,.dd.open .menu{display:contents}}</style>
""" + SNAPSHOT + "<script>" + js + "</script></head>")
    return html
