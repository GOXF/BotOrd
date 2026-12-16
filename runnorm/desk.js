
function show(){var id=(location.hash||'#home').slice(1);if(id==='reflect'||id==='expiry')id='ag-'+id;if(!document.getElementById(id))id='home';var DM=id==='direction';if(DM)id='tasks';var AG=(id==='ag-reflect'||id==='ag-expiry')?id:'';if(AG){id='home';document.querySelectorAll('.ag-tabs .tab').forEach(function(x){x.classList.toggle('on',x.dataset.ag===AG)});document.querySelectorAll('.ag-p').forEach(function(p){p.hidden=p.id!==AG})}var dm=document.getElementById('direction');if(dm){dm.hidden=!DM;document.getElementById('dirm-mask').classList.toggle('open',DM)}
document.querySelectorAll('section').forEach(function(x){x.classList.toggle('on',x.id===id)});
document.querySelectorAll('nav a').forEach(function(a){a.classList.toggle('on',a.getAttribute('href')==='#'+id)});document.querySelectorAll('.dd').forEach(function(d){d.classList.remove('open');d.querySelector('.ddb').classList.toggle('on',!!d.querySelector('.menu a.on'))});
window.scrollTo(0,0);var on=document.querySelector('nav a.on');if(on)on.scrollIntoView({block:'nearest',inline:'center'})}
document.querySelectorAll('.exp tr[data-d]').forEach(function(r){var t=new Date(r.dataset.d+(r.dataset.d.length>10?':00':'T00:00:00')+'+08:00');var n=Math.ceil((t-Date.now())/864e5);r.querySelector('.left').textContent=n<0?'已过期':n+' 天';if(n<=30)r.classList.add('soon')});
var QF='';
document.querySelectorAll('.q').forEach(function(c){c.addEventListener('click',function(){var on=!c.classList.contains('sel');document.querySelectorAll('.q').forEach(function(x){x.classList.remove('sel')});if(on)c.classList.add('sel');QF=on?c.dataset.q:'';TG.render()})});
var TG=(function(){var el=document.getElementById('tasks-data');if(!el)return{render:function(){}};
var D=JSON.parse(el.textContent),S=RN.data.state,byId={};D.tasks=RN.data.tasks;D.tasks.forEach(function(t){byId[t.id]=t});
var QN={1:'重要且紧急',2:'重要不紧急',3:'紧急不重要',4:'不重要不紧急'},QS={1:1,2:2,3:1,4:1};
function applyQ(){D.tasks.forEach(function(t){if(t.qa==null)t.qa=t.q;t.q=(S.qset&&S.qset[t.id])||t.qa;t.qn=QN[t.q]})}
function rq(){document.querySelectorAll('.quad .q[data-q]').forEach(function(c){var q=+c.dataset.q,ts=D.tasks.filter(function(t){return t.q===q&&!fin(t)});var b=c.querySelector('h3 b');if(b)b.textContent=ts.length;var ul=c.querySelector('ul');if(!ul)return;ul.innerHTML='';
ts.slice(0,QS[q]).forEach(function(t){var li=E('li','',t.proj+'：'+txt(t));li.title=t.full||txt(t)+'\n拖到别的格子改象限';li.draggable=true;if(t.you)li.appendChild(E('span','you','等你定'));li.addEventListener('dragstart',function(e){e.stopPropagation();e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/x-q',t.id)});ul.appendChild(li)});
if(ts.length>QS[q]){var m=E('li','','还有 '+(ts.length-QS[q])+' 条，在下面明细里按序号排');m.style.color='var(--mute)';ul.appendChild(m)}
if(!c.dataset.dz){c.dataset.dz=1;c.addEventListener('dragover',function(e){if([].indexOf.call(e.dataTransfer.types,'text/x-q')>=0){e.preventDefault();c.classList.add('over')}});c.addEventListener('dragleave',function(e){if(!c.contains(e.relatedTarget))c.classList.remove('over')});c.addEventListener('drop',function(e){c.classList.remove('over');var id=e.dataTransfer.getData('text/x-q');if(id){e.preventDefault();setQ(id,q)}})}})}
function setQ(id,v){var t=byId[id];if(!t)return;S.qset=S.qset||{};v=+v||0;if(!v||v===t.qa)delete S.qset[id];else S.qset[id]=v;applyQ();rq();render();save();hint(v&&v!==t.qa?'已改到「'+QN[v]+'」，保存在本机':'已恢复自动（'+QN[t.qa]+'）');if(DT===id)detail(t)}
function rms(t){return(S.remind&&S.remind[t.id])||[]}
function rfmt(w){return w.slice(0,10)+" "+w.slice(11,16)}
function E(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function groups(){var gs=D.groups.map(function(g){return{id:g.id,name:S.names[g.id]||g.name,auto:1}}).concat(S.groups),o=S.gorder||[];
return gs.map(function(g,i){var k=o.indexOf(g.id);return[k<0?1e6+i:k,g]}).sort(function(a,b){return a[0]-b[0]}).map(function(x){return x[1]})}
function gid(t){var g=S.assign[t.id];if(g&&groups().some(function(x){return x.id===g}))return g;return t.auto}
function fin(t){return t.fin||(S.done&&S.done[t.id]?'页面标完成':'')}
function list(g){var ts=D.tasks.filter(function(t){return gid(t)===g&&(S.showdone||!fin(t))}),o=S.order[g]||[];return ts.sort(function(a,b){var i=o.indexOf(a.id),j=o.indexOf(b.id);if(i<0)i=1e6+D.tasks.indexOf(a);if(j<0)j=1e6+D.tasks.indexOf(b);return i-j})}
var PF='';function pf(t){return !PF||t.proj===PF}
function vis(g){return list(g).filter(function(t){return (!QF||String(t.q)===QF)&&pf(t)})}
function txt(t){return S.edits[t.id]||t.text}
function due(t){return S.due[t.id]??t.due??''}
function left(d){if(!d)return null;return Math.round((new Date(d+'T00:00:00+08:00')-new Date(new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'})+'T00:00:00+08:00'))/864e5)}
function hint(m){document.getElementById('tg-hint').textContent=m}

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
function move(id,g,before){var t=byId[id];if(g===t.auto)delete S.assign[id];else S.assign[id]=g;
Object.keys(S.order).forEach(function(k){S.order[k]=S.order[k].filter(function(x){return x!==id})});
var ids=list(g).map(function(x){return x.id}).filter(function(x){return x!==id});var k=before?ids.indexOf(before):-1;if(k<0)ids.push(id);else ids.splice(k,0,id);S.order[g]=ids;render();save()}
function ask(m,v){var n=prompt(m,v||'');if(n==null)return null;n=n.trim().slice(0,40);return n||null}
function newGroup(){var n=ask('新标签名');if(!n)return;var id='u'+Date.now().toString(36);S.groups.push({id:id,name:n});CUR=id;keep();render();save()}
function rename(g){var n=ask('标签名',g.name);if(!n)return;if(g.auto)S.names[g.id]=n;else S.groups.forEach(function(x){if(x.id===g.id)x.name=n});render();save()}
function del(g){if(!confirm('删除标签「'+g.name+'」？里面的任务回到自动识别的标签'))return;S.gorder=S.gorder.filter(x=>x!==g.id);S.groups=S.groups.filter(function(x){return x.id!==g.id});Object.keys(S.assign).forEach(function(k){if(S.assign[k]===g.id)delete S.assign[k]});delete S.order[g.id];if(CUR===g.id)CUR='';render();save()}
function shift(g,d){var ids=groups().map(function(x){return x.id}),i=ids.indexOf(g.id),j=i+d;if(j<0||j>=ids.length)return;ids.splice(i,1);ids.splice(j,0,g.id);S.gorder=ids;render();save()}
var ALL='__all',CUR=localStorage.getItem('tg-cur')||ALL,MAN=false,EDIT='',ADD=false;
function allList(){var r=[];groups().forEach(function(x){r=r.concat(list(x.id))});return r}
function addForm(g){var c=E('div','tgc tadd');var h=E('div','gh');h.appendChild(E('b','','新建任务'));h.appendChild(E('span','c',g?'放进「'+g.name+'」，保存到本机':'保存到本机，可在详情里改分组'));c.appendChild(h);
var ta=E('textarea');ta.rows=3;ta.maxLength=1000;ta.setAttribute("aria-label","任务内容");ta.placeholder='要做什么';c.appendChild(ta);var f=E('div','ef');
var l0=E('label','','象限 ');var qs=E('select');[['1','重要且紧急'],['2','重要不紧急'],['3','紧急不重要'],['4','不重要不紧急']].forEach(function(x){var o=E('option','',x[1]);o.value=x[0];if(x[0]==='2')o.selected=true;qs.appendChild(o)});l0.appendChild(qs);f.appendChild(l0);
var l1=E('label','','截止 ');var di=E('input');di.type='date';l1.appendChild(di);f.appendChild(l1);
var lr=E('label','','提醒 '),ri=E('input');ri.type='datetime-local';lr.appendChild(ri);f.appendChild(lr);c.appendChild(f);
var b=E('div','ef');var sv=E('button','tb sm pri','添加');sv.type='button';sv.onclick=function(){var v=ta.value.trim();if(!v){ta.focus();return}sv.disabled=true;sv.textContent='添加中…';

if(!di.reportValidity()||!ri.reportValidity()){sv.disabled=false;sv.textContent='添加';return}
RN.write('__tasks/add',{text:v,q:+qs.value,due:di.value,group:g?g.id:'',remind:ri.value}).then(function(j){if(j.ok){hint('已添加，刷新中…');setTimeout(function(){location.reload()},400)}else{sv.disabled=false;sv.textContent='添加';hint(j.msg||'没加上')}}).catch(function(){sv.disabled=false;sv.textContent='添加';hint('无法读取示例状态')})};
ta.addEventListener('keydown',function(e){if(e.key==='Enter'&&(e.metaKey||e.ctrlKey))sv.click()});b.appendChild(sv);var cc=E('button','tb sm','取消');cc.type='button';cc.onclick=function(){ADD=false;render()};b.appendChild(cc);c.appendChild(b);return c}function keep(){localStorage.setItem('tg-cur',CUR)}
/* 拖动：鼠标和手指都用 pointer 事件，按住左边 ⋮⋮ 拖 */
var P=null;
function pstart(e,t,r){if(e.button>0)return;e.preventDefault();var R=r.getBoundingClientRect();
P={id:t.id,row:r,ghost:r.cloneNode(true),ph:E('div','ph'),dx:e.clientX-R.left,dy:e.clientY-R.top,over:null};
P.ghost.className='tk ghost';P.ghost.style.width=R.width+'px';document.body.appendChild(P.ghost);r.classList.add('drag');r.parentNode.insertBefore(P.ph,r.nextSibling);
pmove(e);document.addEventListener('pointermove',pmove);document.addEventListener('pointerup',pend);document.addEventListener('pointercancel',pend)}
function pmove(e){if(!P)return;P.ghost.style.left=(e.clientX-P.dx)+'px';P.ghost.style.top=(e.clientY-P.dy)+'px';
var m=document.scrollingElement,MR={top:document.querySelector('header').getBoundingClientRect().bottom,bottom:innerHeight};if(e.clientY<MR.top+60)m.scrollTop-=12;else if(e.clientY>MR.bottom-60)m.scrollTop+=12;
var bar=document.querySelector('.tabs');if(bar){var BR=bar.getBoundingClientRect();if(e.clientY>BR.top&&e.clientY<BR.bottom){if(e.clientX<BR.left+40)bar.scrollLeft-=10;else if(e.clientX>BR.right-40)bar.scrollLeft+=10}}
P.ghost.style.display='none';var x=document.elementFromPoint(e.clientX,e.clientY);P.ghost.style.display='';
document.querySelectorAll('.tab.over').forEach(function(z){z.classList.remove('over')});P.over=null;if(!x)return;
var tb=x.closest('.tab[data-g]');if(tb){tb.classList.add('over');P.over=tb.dataset.g;return}
var row=x.closest('.gb .tk:not(.thd)');if(row&&row!==P.row){var R=row.getBoundingClientRect();row.parentNode.insertBefore(P.ph,e.clientY<R.top+R.height/2?row:row.nextSibling)}}
function pend(){if(!P)return;var p=P;P=null;document.removeEventListener('pointermove',pmove);document.removeEventListener('pointerup',pend);document.removeEventListener('pointercancel',pend);
p.ghost.remove();p.row.classList.remove('drag');
if(p.over){var g=groups().filter(function(x){return x.id===p.over})[0];if(p.over!==gid(byId[p.id])){move(p.id,p.over,null);hint('已移到「'+g.name+'」');return}}
var nx=p.ph.nextElementSibling,prev=p.ph.previousElementSibling;var n=nx;while(n&&(!n.classList.contains('tk')||n.classList.contains('thd')||n===p.row))n=n.nextElementSibling;p.ph.remove();
if(prev===p.row||nx===p.row){render();return}move(p.id,gid(byId[p.id]),n?n.dataset.id:null)}
/* 标签栏 */
function tabs(gs){var bar=E('div','tabs ctabs'),td=null;
(function(){var n=allList().filter(function(t){return (!QF||String(t.q)===QF)&&pf(t)}).length,tb=E('button','tab tab-all'+(CUR===ALL?' on':'')+(n?'':' zero'));tb.type='button';tb.title='所有标签的任务，不分组';tb.appendChild(E('span','nm','全部分类'));tb.appendChild(E('span','n',String(n)));tb.onclick=function(){CUR=ALL;EDIT='';keep();render()};bar.appendChild(tb)})();
gs.forEach(function(g){var n=vis(g.id).length,tb=E('button','tab'+(g.id===CUR?' on':'')+(n?'':' zero'));tb.type='button';tb.dataset.g=g.id;
tb.appendChild(E('span','nm',g.name));tb.appendChild(E('span','n',String(n)));tb.onclick=function(){CUR=g.id;EDIT='';keep();render()};
if(matchMedia('(pointer:fine)').matches){tb.draggable=true;tb.addEventListener('dragstart',function(e){td=g.id;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',g.id)});
tb.addEventListener('dragover',function(e){if(td&&td!==g.id){e.preventDefault();tb.classList.add('over')}});tb.addEventListener('dragleave',function(){tb.classList.remove('over')});
tb.addEventListener('drop',function(e){e.preventDefault();if(!td)return;var ids=groups().map(function(x){return x.id}).filter(function(x){return x!==td});ids.splice(ids.indexOf(g.id),0,td);td=null;S.gorder=ids;render();save()})}
bar.appendChild(tb)});
var TB=document.querySelector('.tg-bar'),MB=document.getElementById('tg-man');if(TB)TB.querySelectorAll('.tgx').forEach(function(x){x.remove()});function PUT(x){if(TB&&MB)TB.insertBefore(x,MB);else bar.appendChild(x)}
var nt=E('button','tb tgx'+(ADD?' pri':''),'＋ 任务');nt.type='button';nt.onclick=function(){ADD=!ADD;MAN=false;render();var x=document.querySelector('.tadd textarea');if(x)x.focus()};PUT(nt);
var add=E('button','tb tgx','＋ 标签');add.type='button';add.onclick=newGroup;PUT(add);
var sd=E('button','tb tgx'+(S.showdone?' on':''),S.showdone?'隐藏已完成':'显示已完成');sd.type='button';sd.title='已完成和已从正本移除的任务都留着，只是默认不显示';sd.onclick=function(){S.showdone=!S.showdone;render();save()};bar.appendChild(sd);
PUT(sd);if(MB)MB.classList.toggle('on',MAN);return WR(bar)}
function ptabs(){var base=(CUR===ALL?allList():list(CUR)).filter(function(t){return !QF||String(t.q)===QF}),cnt=Object.create(null),ord=[];
base.forEach(function(t){var k=t.proj||'其他';if(!(k in cnt)){cnt[k]=0;ord.push(k)}cnt[k]++});ord.sort(function(a,b){return cnt[b]-cnt[a]||a.localeCompare(b)});
var AP=Object.create(null);D.tasks.forEach(function(t){AP[t.proj||'其他']=1});if(PF)AP[PF]=1;Object.keys(AP).sort(function(a,b){return a.localeCompare(b)}).forEach(function(k){if(!(k in cnt)){cnt[k]=0;ord.push(k)}});var bar=E('div','tabs ptabs');
function B(k,lab,n){var tb=E('button','tab'+(PF===k?' on':'')+(n?'':' zero'));tb.type='button';tb.appendChild(E('span','nm',lab));tb.appendChild(E('span','n',String(n)));tb.onclick=function(){PF=k;localStorage.setItem('tg-proj',PF);EDIT='';render()};bar.appendChild(tb)}
B('','全部项目',base.length);ord.forEach(function(k){B(k,k,cnt[k])});return WR(bar)}
function WR(bar){var f=bar.firstChild,r=E('div','trest');while(f&&f.nextSibling)r.appendChild(f.nextSibling);bar.appendChild(r);return bar}
function manage(gs){var c=E('div','tgc man');var h=E('div','gh');h.appendChild(E('b','','管理标签'));h.appendChild(E('span','c','改名、删除、调顺序；自动识别的标签只能改名'));c.appendChild(h);
gs.forEach(function(g,i){var r=E('div','mrow');r.appendChild(E('span','mn',g.name));r.appendChild(E('span','c',list(g.id).length+' 条'+(g.auto?' · 自动':' · 自建')));r.appendChild(E('span','sp'));
[['↑',function(){shift(g,-1)},i===0],['↓',function(){shift(g,1)},i===gs.length-1],['改名',function(){rename(g)}],['删除',function(){del(g)},g.auto]].forEach(function(b){var x=E('button','tb sm',b[0]);x.type='button';x.onclick=b[1];if(b[2])x.disabled=true;r.appendChild(x)});c.appendChild(r)});
var f=E('div','mrow');var a=E('button','tb','＋ 新建标签');a.type='button';a.onclick=newGroup;f.appendChild(a);var d=E('button','tb','完成');d.type='button';d.onclick=function(){MAN=false;render()};f.appendChild(E('span','sp'));f.appendChild(d);c.appendChild(f);return c}
/* 一条任务 */
function row(t,gs,g,no){var F=fin(t);var r=E('div','tk'+(S.assign[t.id]?' man':'')+(F?' fin':''));r.dataset.id=t.id;
var hd=E('span','h','⋮⋮');hd.title='按住拖动：拖到别的位置调顺序，拖到上面的标签换组';hd.addEventListener('pointerdown',function(e){if(CUR===ALL){hint('「全部」里不能拖动换组；到具体标签里拖，或在右边详情的「分组」里改');return}if(SO.k){hint('现在按列排序中，先点表头 # 回到默认顺序再拖');return}pstart(e,t,r)});r.appendChild(hd);
var bd=E('div','bd');
/* 一行显示（方案 B，2026-12-12）：点一行右边出详情 */
r.classList.add('q'+t.q);r.style.cursor='pointer';var X=txt(t),ci=X.indexOf('：'),T1=X,T2='';if(ci>0&&ci<46){T1=X.slice(0,ci);T2=X.slice(ci+1)}else{var mm=X.slice(0,46).search(/[（(，,；;]/);if(mm>0){T1=X.slice(0,mm);T2=X.slice(mm).replace(/^[，,；;]/,'')}}
if(!t.fin){var ck=E('button','ck'+(S.done&&S.done[t.id]?' on':''));ck.type='button';ck.title=S.done&&S.done[t.id]?'取消完成':'标完成（保留记录并停止提醒）';ck.onclick=function(e){e.stopPropagation();doneT(t)};r.appendChild(ck)}else r.appendChild(E('span','ck on lock'));
var pj=E('span','pjt',t.proj);pj.title='项目：'+t.proj;r.appendChild(pj);
var tl=E('div','tt1');tl.appendChild(E('b','',T1));if(T2)tl.appendChild(E('span','t2',T2));tl.title=X;bd.appendChild(tl);r.appendChild(bd);
var rt=E('div','rt');if(t.you)rt.appendChild(E('span','you','等你定'));if(S.edits[t.id])rt.appendChild(E('span','ed','已改'));
var d=due(t),n=left(d);if(d)rt.appendChild(E('span','du'+(n<0?' late':n<=3?' near':''),n<0?'过 '+(-n)+' 天':n===0?'今天截止':'剩 '+n+' 天'));
var R=rms(t);if(R.length)rt.appendChild(E('span','rmi','提醒 '+R.length));
var cs=E('span','chs');if(F)cs.appendChild(E('span','chip c-done','✓ 完成'));else if(t.st){var sx=t.st.replace(/ → .*/,'').split('，')[0];cs.appendChild(E('span','chip c-'+t.stk,(t.stk==='done'?'✓ ':t.stk==='part'?'◐ ':'')+sx))}rt.appendChild(cs);
rt.appendChild(E('span','dt',String(t.added).slice(5,10)));r.appendChild(rt);
r.onclick=function(e){if(e.target.closest('.h,.ck'))return;if(EDIT&&EDIT!==t.id)EDIT='';detail(t)};return r}
/* 编辑在右边详情里（2026-12-12）*/
function editForm(t){var W=E('div','tked');W.appendChild(E('div','dq q'+t.q,'● 编辑这条'));var ta=E('textarea');ta.value=txt(t);ta.rows=3;ta.maxLength=1000;ta.setAttribute("aria-label","任务内容");W.appendChild(ta);
var f=E('div','ef');var l1=E('label','','截止 ');var di=E('input');di.type='date';di.value=due(t);l1.appendChild(di);f.appendChild(l1);
f.appendChild(E('span','ro','添加 '+t.added+'（不可改）'));W.appendChild(f);var RL=rms(t).slice();var rf=E('div','ef rmf');var rdraw=function(){rf.innerHTML='';rf.appendChild(E('span','','提醒 '));RL.sort().forEach(function(w,ix){var c=E('span','rmc',rfmt(w)+' ');var x=E('button','tb sm','×');x.type='button';x.title='删掉这个提醒';x.onclick=function(){RL.splice(ix,1);rdraw()};c.appendChild(x);rf.appendChild(c)});var ri=E('input');ri.type='datetime-local';ri.setAttribute('aria-label','提醒时间');rf.appendChild(ri);var ra=E('button','tb sm','＋ 加提醒');ra.type='button';ra.onclick=function(){if(RL.length>=20){alert('每条任务最多 20 个提醒');return}if(ri.value&&RL.indexOf(ri.value.slice(0,16))<0){RL.push(ri.value.slice(0,16));rdraw()}};rf.appendChild(ra);if(t.rdef)rf.appendChild(E('span','ro','另有默认：'+t.rdef))};rdraw();W.appendChild(rf);
var b=E('div','ef');[['保存','pri',function(){var v=ta.value.trim();if(!v){ta.focus();return}
var picked=rf.querySelector('input');if(!di.reportValidity()||!picked.reportValidity())return;
if(picked.value&&!RL.includes(picked.value)){if(RL.length>=20){alert('每条任务最多 20 个提醒');return}RL.push(picked.value)}
if(v!==t.text)S.edits[t.id]=v.slice(0,1000);else delete S.edits[t.id];
if(di.value!==t.due)S.due[t.id]=di.value;else delete S.due[t.id];S.remind=S.remind||{};if(RL.length)S.remind[t.id]=RL.slice().sort();else delete S.remind[t.id];EDIT='';render();save();detail(t)}],['取消','',function(){EDIT='';detail(t)}],
['恢复原文','',function(){ta.value=t.text}]].forEach(function(x){var k=E('button','tb sm '+x[1],x[0]);k.type='button';k.onclick=x[2];b.appendChild(k)});
if(t.full&&t.full!==t.text){var o=E('details','src');o.appendChild(E('summary','','看原始待办'));o.appendChild(E('div','',t.full));W.appendChild(o)}
W.appendChild(E('div','ro','只保存在本机。提醒时间按北京时间显示，不发送消息。'));W.appendChild(b);return W}

function doneT(t){S.done=S.done||{};if(S.done[t.id]){delete S.done[t.id];hint('已取消完成')}else{delete S.remind[t.id];S.done[t.id]=new Date(Date.now()+8*36e5).toISOString().slice(0,16).replace('T',' ');hint(S.showdone?'已标完成':'已标完成，已藏起；点「显示已完成」能看到')}render();save();if(DT===t.id)detail(t)}
/* 表头：点一下按这列排（升→降→回默认顺序），只改显示不改拖好的顺序 */
var LIM={},SO=(function(){try{return JSON.parse(localStorage.getItem('tk-sort'))||{}}catch(e){return {}}})();
var SK={proj:function(t){return (t.proj||'').toLowerCase()},task:function(t){return txt(t)},st:function(t){var d=due(t),n=d?left(d):9999;return (fin(t)?4:t.you?0:t.stk==='done'?1:t.stk==='stale'?2:3)*1e5+n},added:function(t){return String(t.added)}};
function sorted(vs){if(!SO.k||!SK[SO.k])return vs;var f=SK[SO.k];return vs.slice().sort(function(a,b){var x=f(a),y=f(b);var c=typeof x==='number'?x-y:String(x).localeCompare(String(y),'zh');return SO.d?-c:c})}
function thead(){var r=E('div','tk thd');function H(k,lab,cls){var x=E('button','th '+(cls||'')+(SO.k===k?' on':''),lab+(SO.k===k?(SO.d?' ↓':' ↑'):''));x.type='button';x.title=k?'按'+lab+'排序（再点反过来，第三次回到默认）':'回到默认顺序（拖动排好的）';x.onclick=function(e){e.stopPropagation();if(!k||(SO.k===k&&SO.d))SO={};else if(SO.k===k)SO.d=1;else SO={k:k};localStorage.setItem('tk-sort',JSON.stringify(SO));render()};return x}
r.appendChild(H('','#','c0'+(SO.k?'':' on')));r.appendChild(H('proj','项目','pjt'));var m=E('div','bd');m.appendChild(H('task','任务'));if(SO.k)m.appendChild(E('span','sohint','按列排序中，拖动换序先点 # 回默认'));r.appendChild(m);var rt=E('div','rt');var s=H('st','状态','chs');rt.appendChild(s);rt.appendChild(H('added','添加','dt'));r.appendChild(rt);return r}
var DT='';var QN2={1:'重要且紧急',2:'重要不紧急',3:'紧急不重要',4:'不重要不紧急'};
function WIDE(){return matchMedia('(min-width:1000px)').matches}
function detail(t){DT=t.id;var sp=WIDE()&&document.getElementById('tkp');var w=document.getElementById('tkd'),b=sp||document.getElementById('tkdb');b.innerHTML='';var F=fin(t),X=txt(t);if(EDIT===t.id){b.appendChild(editForm(t));document.querySelectorAll('.tk.sel').forEach(function(x){x.classList.remove('sel')});var r0=document.querySelector('.tk[data-id="'+t.id+'"]');if(r0)r0.classList.add('sel');if(!sp){w.hidden=false;requestAnimationFrame(function(){if(DT!==t.id)return;w.classList.add('open');document.getElementById('tkdm').classList.add('open')})}return}
b.appendChild(E('div','dq q'+t.q,'● '+(t.qn||QN2[t.q]||'')+(t.you?' · 等你定':'')));
var ci=X.indexOf('：'),H3=ci>0&&ci<46?X.slice(0,ci):X.length>60?X.slice(0,60)+'…':X;b.appendChild(E('h3','',H3));if(H3!==X)b.appendChild(E('p','full',ci>0&&ci<46?X.slice(ci+1):X));
if(t.full&&t.full!==X){var o=E('details','src');o.appendChild(E('summary','','看原始待办'));o.appendChild(E('div','',t.full));b.appendChild(o)}
var dl=E('dl');function kv(k,v){dl.appendChild(E('dt','',k));var dd=E('dd');if(typeof v==='string')dd.textContent=v;else dd.appendChild(v);dl.appendChild(dd);return dd}
kv('项目',t.proj);kv('添加',t.added);if(t.st)kv('GitHub',E('span','chip c-'+t.stk,(t.stk==='done'?'✓ ':t.stk==='part'?'◐ ':'')+t.st));
var d=due(t),n=left(d);function ED(){EDIT=t.id;detail(t);var a=b.querySelector('textarea');if(a)a.focus()}function SET(dd,lab){dd.className='dm';dd.appendChild(document.createTextNode(' · '));var a=E('a','lk',lab);a.href='#tasks';a.onclick=e=>{e.preventDefault();ED()};dd.appendChild(a)}
var d1=kv('截止',d?d+'（'+(n<0?'已过 '+(-n)+' 天':n===0?'今天':'剩 '+n+' 天')+'）':'未设');if(!d&&!F)SET(d1,'设一个');
var R=rms(t);var d2=kv('提醒',R.length?R.map(rfmt).join(' · '):t.rdef?t.rdef+'（默认）':'未设');if(!F&&!R.length&&!t.rdef)SET(d2,'加提醒');
var sel=E('select','gs');groups().forEach(function(x){var o=E('option','',x.name);o.value=x.id;if(x.id===gid(t))o.selected=true;sel.appendChild(o)});sel.disabled=!!F;sel.onchange=function(){move(t.id,sel.value,null);hint('已移到「'+sel.options[sel.selectedIndex].text+'」')};kv('分组',sel);
var qs=E('select','gs');[['','自动（'+QN[t.qa]+'）'],[1,QN[1]],[2,QN[2]],[3,QN[3]],[4,QN[4]]].forEach(function(x){var o=E('option','',x[1]);o.value=x[0];if(String((S.qset&&S.qset[t.id])||'')===String(x[0]))o.selected=true;qs.appendChild(o)});qs.disabled=!!F;qs.onchange=function(){setQ(t.id,qs.value)};kv('象限',qs);
if(F)kv('完成',F+' '+(t.fin_at||(S.done&&S.done[t.id])||''));b.appendChild(dl);
var bar=E('div','bar');if(!t.fin){var fb=E('button','tb'+(S.done&&S.done[t.id]?'':' pri'),S.done&&S.done[t.id]?'取消完成':t.stk==='done'?'确认完成':'标完成');fb.type='button';fb.onclick=function(){doneT(t)};bar.appendChild(fb)}
var eb=E('button','tb','编辑');eb.type='button';eb.disabled=!!F;eb.onclick=ED;bar.appendChild(eb);b.appendChild(bar);RN.planDetails(b,t,F,kv);
b.appendChild(E('p','ro','只保存在本机。提醒时间按北京时间显示，不发送消息。'));
document.querySelectorAll('.tk.sel').forEach(function(x){x.classList.remove('sel')});var rr=document.querySelector('.tk[data-id="'+t.id+'"]');if(rr)rr.classList.add('sel');if(sp)return;
w.hidden=false;requestAnimationFrame(function(){if(DT!==t.id)return;w.classList.add('open');document.getElementById('tkdm').classList.add('open')})}
function tkclose(){var w=document.getElementById('tkd');DT='';w.classList.remove('open');document.getElementById('tkdm').classList.remove('open');setTimeout(function(){if(!DT)w.hidden=true},230);document.querySelectorAll('.tk.sel').forEach(function(x){x.classList.remove('sel')})}
document.getElementById('tkdx').onclick=tkclose;matchMedia('(min-width:1000px)').addEventListener('change',function(){tkclose();render()});document.getElementById('tkdm').onclick=tkclose;document.addEventListener('keydown',function(e){if(e.key==='Escape'){if(ADD){ADD=false;render();return}if(EDIT){var t0=byId[EDIT];EDIT='';if(t0)detail(t0);return}if(DT)tkclose()}});
function render(){var box=document.getElementById('tg');var sl=box.querySelector('.ctabs'),psl=box.querySelector('.ptabs');sl=sl?sl.scrollLeft:0;psl=psl?psl.scrollLeft:0;box.innerHTML='';var all=groups(),gs=all.filter(function(g){return PF?list(g.id).some(pf):(list(g.id).length||!g.auto||g.id===CUR)});
if(PF&&CUR!==ALL&&!gs.some(function(g){return g.id===CUR}))CUR=ALL;
if(CUR!==ALL&&!gs.some(function(g){return g.id===CUR}))CUR=(gs.filter(function(g){return vis(g.id).length})[0]||gs[0]||{}).id;
if(!MAN){var pb=ptabs();box.appendChild(pb);pb.scrollLeft=psl}var bar=tabs(gs);box.appendChild(bar);bar.scrollLeft=sl;var on=bar.querySelector('.tab.on');if(on&&!sl)on.scrollIntoView({block:'nearest',inline:'nearest'});
if(MAN){box.appendChild(manage(all));return}
var IA=CUR===ALL,g=IA?{id:ALL,name:'全部',all:1}:gs.filter(function(x){return x.id===CUR})[0];if(!g)return;var oa=document.getElementById('tkadd');if(oa)oa.remove();if(ADD){var ov=E('div','tkmodal');ov.id='tkadd';ov.appendChild(addForm(IA?null:g));ov.onclick=function(e){if(e.target===ov){ADD=false;render()}};document.body.appendChild(ov)}var ts=IA?allList():list(g.id),vs=IA?ts.filter(function(t){return (!QF||String(t.q)===QF)&&pf(t)}):vis(g.id);
var c=E('div','tgc');var h=E('div','gh');h.appendChild(E('b','',g.name+(PF?' · '+PF:'')));h.appendChild(E('span','c',vs.length+(QF?' / '+ts.length:'')+' 条'));h.appendChild(E('span','sp'));
if(IA)h.appendChild(E('span','c','不分标签 · 拖动换组请到具体标签里'));else{var rn=E('button','tb sm','改名');rn.type='button';rn.onclick=function(){rename(g)};h.appendChild(rn)}if(!IA&&!g.auto){var dl=E('button','tb sm','删除');dl.type='button';dl.onclick=function(){del(g)};h.appendChild(dl)}
c.appendChild(h);var b=E('div','gb');if(vs.length)b.appendChild(thead());var ss=sorted(vs),lim=LIM[g.id]||20;ss.slice(0,lim).forEach(function(t,i){b.appendChild(row(t,all,g,i+1))});if(ss.length>lim){var mo=E('button','tkmore','再显示 '+Math.min(20,ss.length-lim)+' 条（还有 '+(ss.length-lim)+' 条）');mo.type='button';mo.onclick=function(){LIM[g.id]=lim+20;render()};b.appendChild(mo)}
if(!vs.length)b.appendChild(E('div','none',ts.length?'这一象限没有':IA?'没有任务':'空的。按住任务左边 ⋮⋮ 拖到这个标签上，或在任务右边的下拉里选它'));
if(WIDE()&&vs.length){var spl=E('div','tsplit');c.appendChild(b);spl.appendChild(c);var pn=E('aside','tkp tkd');pn.id='tkp';spl.appendChild(pn);box.appendChild(spl);var cur=vs.filter(function(x){return x.id===DT})[0]||vs[0];detail(cur);return}
c.appendChild(b);box.appendChild(c)}
var mb=document.getElementById('tg-man');if(mb)mb.onclick=function(){MAN=!MAN;render()};
document.getElementById('tg-reset').onclick=function(){if(!confirm('清掉所有手动换组和排序？自建标签保留但变空；改过的内容和截止时间保留'))return;S.assign={};S.order={};render();save()};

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
/* 项目协作：分页签 + 编译排队实况（Hark 2026-12-13） */
(function(){var tabs=document.querySelectorAll('#workflow .wtab');if(!tabs.length)return;var P=localStorage.getItem('wf-tab')||'live',box=document.getElementById('cilive'),T=null;
function sw(p){P=p;localStorage.setItem('wf-tab',p);tabs.forEach(function(b){b.classList.toggle('on',b.dataset.p===p)});document.querySelectorAll('#workflow .wpane').forEach(function(d){d.hidden=d.dataset.p!==p});if(p==='live')load()}
tabs.forEach(function(b){b.onclick=function(){sw(b.dataset.p)}});
var NEED={'self-hosted':[],'light':[]};
var NM={'github-public':'GitHub 托管（公开库）','github-private':'GitHub 托管（私有库）'};
function h(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function needs(l){var n=[];(l||[]).forEach(function(x){var v=NEED[x];if(v===undefined)v=/dev|win/.test(x)?['windows']:[x];v.forEach(function(y){if(n.indexOf(y)<0)n.push(y)})});return n}
function dur(s){if(s==null)return'-';var m=Math.max(0,Math.round(s/60));return m<60?m+' 分':Math.floor(m/60)+' 小时 '+(m%60)+' 分'}
function where(r){return NM[r]||r||'-'}
function render(j){var now=Date.now()/1e3,M=Object.create(null);(j.machines||[]).forEach(function(m){M[m.name]=m});var q=j.jobs.filter(function(x){return x.status!=='in_progress'}),r=j.jobs.filter(function(x){return x.status==='in_progress'});
var oldest=q.reduce(function(a,x){return Math.max(a,now-x.created)},0),s=[];
s.push('<div class="cl-sum"><span><b>'+r.length+'</b>个在跑</span><span class="'+(q.length?'bad':'')+'"><b>'+q.length+'</b>个排队</span>'+(q.length?'<span>最久排了 <b style="font-size:20px">'+dur(oldest)+'</b></span>':'')+'<span class="meta">更新于 '+new Date(j.at*1e3).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit'})+' 北京 · 每 2 分钟</span></div>');
if(j.err)s.push('<p class="cl-no" style="font-size:13px">'+h(j.err)+'</p>');
s.push('<p class="cl-note">机器能力和队列只按当前可核对的资料显示。没有回执时不能推定已接单。</p>');
if(q.length){s.push('<h3 class="cl-h">排队中</h3><div class="cl-wrap"><table class="cl-t"><tr><th>仓库</th><th>任务</th><th>要什么机器</th><th>排了多久</th><th>能接的机器现在</th></tr>');
q.sort(function(a,b){return a.created-b.created}).forEach(function(x){var n=needs(x.labels),c=Object.keys(M).filter(function(k){return Array.isArray(M[k].labels)&&n.every(function(y){return M[k].labels.indexOf(y)>=0})});
var cc=c.length?c.map(function(k){var m=M[k]||{};return '<span class="'+(m.ok?'cl-ok':'cl-no')+'">'+h(NM[k]||k)+'（'+h(m.why||'不明')+'）</span>'}).join('<br>'):'<span class="cl-no">机器能力未核实或要求不匹配</span>';
s.push('<tr><td>'+h(x.repo)+(x.pr?' #'+x.pr:'')+'</td><td><a aria-disabled="true" target="_blank" rel="noopener">'+h(x.job)+'</a><div class="meta">'+h(x.wf)+'</div></td><td>'+h(n.join(' · ')||'任意')+'</td><td>'+dur(now-x.created)+'</td><td>'+cc+'</td></tr>')});s.push('</table></div>')}
s.push('<h3 class="cl-h">在跑</h3>');if(!r.length)s.push('<p class="meta">没有任务在跑</p>');else{s.push('<div class="cl-wrap"><table class="cl-t"><tr><th>仓库</th><th>任务</th><th>在哪台</th><th>跑了多久</th></tr>');
r.sort(function(a,b){return a.started-b.started}).forEach(function(x){s.push('<tr><td>'+h(x.repo)+(x.pr?' #'+x.pr:'')+'</td><td><a aria-disabled="true" target="_blank" rel="noopener">'+h(x.job)+'</a><div class="meta">'+h(x.wf)+'</div></td><td>'+h(where(x.runner))+'</td><td>'+dur(now-(x.started||x.created))+'</td></tr>')});s.push('</table></div>')}
s.push('<h3 class="cl-h">各机器现在</h3><div class="cl-wrap"><table class="cl-t"><tr><th>机器</th><th>能派吗</th><th>负载 / 核</th><th>空闲内存</th><th>空闲磁盘</th><th>在跑</th></tr>');
(j.machines||[]).forEach(function(m){s.push('<tr><td>'+h(NM[m.name]||m.name)+'</td><td class="'+(m.ok?'cl-ok':'cl-no')+'">'+(m.ok?'能':'不能')+' · '+h(m.why)+'</td><td>'+(m.LOAD!=null?m.LOAD+' / '+m.CORES:'-')+'</td><td>'+(m.MEM!=null?m.MEM+' G':'-')+'</td><td>'+(m.DISK!=null?m.DISK+' G':'-')+'</td><td>'+(m.BUSY!=null?m.BUSY:'-')+'</td></tr>')});s.push('</table></div>');
box.className='';box.innerHTML=s.join('')}
function load(){if(box)box.textContent='未接入在线队列，排队、运行中、机器容量和最近回执均未知。'}sw(P)})();
window.addEventListener('hashchange',show);show();
(function(){function cl(){var eb=document.getElementById('dir-edit');if(eb&&eb.textContent==='保存'&&!confirm('方向还没保存，确定关闭？'))return;history.replaceState(null,'','#tasks');show()}
document.getElementById('dirm-x').addEventListener('click',cl);document.getElementById('dirm-mask').addEventListener('click',cl);
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!document.getElementById('direction').hidden)cl()})})();
document.querySelectorAll('.ddb').forEach(function(b){b.addEventListener('click',function(ev){ev.stopPropagation();var d=b.parentNode,o=!d.classList.contains('open');document.querySelectorAll('.dd').forEach(function(x){x.classList.remove('open')});if(o)d.classList.add('open')})});
document.addEventListener('click',function(){document.querySelectorAll('.dd.open').forEach(function(x){x.classList.remove('open')})});
