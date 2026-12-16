
(function(){
var F=[['anti','反愿景','赌注','一旦放弃，我会沦为什么下场？一句话，读起来要戳痛自己。'],['vision','愿景','通关条件','现阶段“赢了”是什么样的生活？允许边走边改。'],
['year','今年主线','主线任务','一年后发生哪件具体的事，能证明旧循环真断了？'],['month','本月项目','Boss 战','一个月后要到什么状态才保得住主线？这 30 天学什么、做什么？'],
['levers','每日杠杆','日常任务','明天能直接排进日程的 2 到 3 个关键动作，一行一个。只作为个人记录，不自动建任务。'],['rules','约束','游戏规则','为了守住愿景，绝对不拿什么去换？']];
var L={direction:{},reflect:{},analysis:[],questions:[]},ED=false;
function E(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function bj(o){var d=new Date(Date.now()+8*36e5+(o||0)*864e5);return d.toISOString().slice(0,10)}
function post(u,o){return RN.write(u.slice(1),o)}
function strip(){var d=L.direction,el=document.getElementById('dir-strip');if(!el)return;
if(!d.year&&!d.month){el.className='dir-strip empty-s';el.textContent='还没定今年主线和本月项目，点这里写';return}
el.className='dir-strip';el.innerHTML='<div><span>今年主线</span><b>'+E(d.year||'未写')+'</b></div><div><span>本月项目</span><b>'+E(d.month||'未写')+'</b></div>'}
function dir(){var d=L.direction,h='';F.forEach(function(f){var v=d[f[0]]||'';h+='<div class="dr'+(f[0]==='year'||f[0]==='month'?' big':'')+'"><div class="dk">'+f[1]+'<small>'+f[2]+'</small></div>'+
(ED?'<div><textarea maxlength="2000" aria-label="'+f[1]+'" data-k="'+f[0]+'" rows="'+(f[0]==='levers'?3:2)+'">'+E(v)+'</textarea></div>':'<div class="dv'+(v?'':' nil')+'">'+(v?E(v):'还没写')+'</div>')+'<div class="dq">'+f[3]+'</div></div>'});
document.getElementById('dir').innerHTML=h;document.getElementById('dir-edit').textContent=ED?'保存':'编辑';
document.getElementById('dir-saved').textContent=d.saved?'改于 '+d.saved:'';strip()}
document.getElementById('dir-edit').addEventListener('click',function(){var b=this;if(!ED){ED=true;dir();var t=document.querySelector('#dir textarea');if(t)t.focus();return}
var o={};document.querySelectorAll('#dir textarea').forEach(function(t){o[t.dataset.k]=t.value.trim()});b.disabled=true;b.textContent='保存中';
post('/__life/direction',o).then(function(r){b.disabled=false;if(r.ok){o.saved=r.saved;L.direction=o;ED=false;dir()}else{b.textContent='保存'}}).catch(function(){b.disabled=false;b.textContent='保存';alert('没保存上，可能登录过期了，刷新页面再试')})});
function rq(){var day=document.getElementById('rf-day').value||bj(),A=L.reflect[day]||{},today=day===bj(),d=new Date(Date.now()+8*36e5),hm=('0'+d.getUTCHours()).slice(-2)+':'+('0'+d.getUTCMinutes()).slice(-2),h='';
L.questions.forEach(function(q){var a=A[q.slot],later=today&&q.slot>hm&&!a;
h+='<div class="rq'+(a?' ans':'')+(later?' later':'')+'"><div class="rt">'+q.slot+'<small>'+(a?'已答':later?'还没到':'没答')+'</small></div><div><div class="rqq">'+E(q.q)+'</div><textarea rows="2" maxlength="4000" aria-label="'+E(q.q)+'" data-s="'+q.slot+'" placeholder="写一两句">'+E(a?a.a:'')+'</textarea><div class="rs">'+(a?'存于 '+E(a.t):'')+'</div></div></div>'});
document.getElementById('rq').innerHTML=h||'<p class="meta">读不到题目</p>'}
document.getElementById('rq').addEventListener('change',function(ev){var t=ev.target;if(t.tagName!=='TEXTAREA')return;var answer=t.value,day=document.getElementById('rf-day').value,st=t.parentNode.querySelector('.rs');st.textContent='保存中…';
post('/__life/reflect',{date:day,slot:t.dataset.s,a:t.value}).then(function(r){if(r.ok){L.reflect[day]=L.reflect[day]||{};if(answer.trim())L.reflect[day][t.dataset.s]={a:answer,t:r.saved};else delete L.reflect[day][t.dataset.s];var key=RN.el('rf-day').value;days();RN.el('rf-day').value=key;an();if(t.value!==answer)return;delete t.dataset.dirty;st.textContent='存于 '+r.saved;var w=t.closest('.rq');w.classList.toggle('ans',!!t.value.trim());w.querySelector('.rt small').textContent=t.value.trim()?'已答':'没答'}else st.textContent='没保存上：'+(r.msg||'')}).catch(function(){st.textContent='没保存上，可能登录过期了，刷新页面再试'})});
function days(){var s=document.getElementById('rf-day'),h='';for(var i=0;i<7;i++){var k=bj(-i),n=(L.reflect[k]?Object.keys(L.reflect[k]).length:0);h+='<option value="'+k+'">'+(i===0?'今天':i===1?'昨天':k.slice(5).replace('-','/'))+' · '+n+'/'+L.questions.length+'</option>'}s.innerHTML=h}
document.getElementById('rf-day').addEventListener('change',rq);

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
})();