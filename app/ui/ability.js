// ── 这台能做什么（2026-12-28，PR #26 改版）：每张机器卡显示 固定在跑 / 余力 / 还能接的活（不适合的写原因），
// 用户可以给每台增删「可接的活」、隐藏建议、把某项活指派到某台、写备注。只改服务器机器登记表每台的 ability 键
// （读写都经 __machines/ability*，与 #24 到期推送同一条 root 中转：写前备份、写前重读、记历史、可撤回）；不迁移任何服务。
let AB=null,abBusy=false;
async function loadAbility(){if(abBusy)return;abBusy=true;try{AB=await api('__machines/ability')}catch(e){AB={ok:false,detail:e.message}}abBusy=false;render()}
const abM=id=>ovA(AB&&AB.machines).find(x=>x.id===id),abJob=id=>ovA(AB&&AB.jobs).find(j=>j.id===id);
const abQ=s=>esc(JSON.stringify(s));
const abChip=(t,cls,x,tip)=>`<span class="tag" style="margin:0 4px 4px 0;${cls}"${tip?` title="${esc(tip)}"`:''}>${t}${x?` <a href="javascript:void 0" aria-label="删" style="text-decoration:none;color:inherit" onclick="${x}">✕</a>`:''}</span>`;
const abText=id=>{const m=abM(id);if(!m)return '';const u=m.user||{};return [m.nature&&m.nature.label,...ovA(m.can).map(x=>x.name),...ovA(u.extra),...ovA(u.assigned),u.note].filter(Boolean).join(' ')};
function abKv(m){
 if(!AB)return '<small>能做什么</small><span>读取中…</span>';
 if(!AB.ok)return `<small>能做什么</small><span style="color:var(--orange)">${esc(AB.detail||'读不到。')}</span>`;
 const a=abM(m.id);if(!a)return '<small>能做什么</small><span>—</span>';
 const u=a.user||{},f=a.fixed||{},ct=a.cap_text||{},id=abQ(m.id),hid=new Set(ovA(u.hide));
 const run=ovA(f.running).concat(ovA(f.docker).map(x=>'docker:'+x));
 const fixed=(ovA(f.registered).length?ovA(f.registered).map(x=>abChip(esc(x),'')).join(''):NONE)+(run.length?`<details style="margin-top:2px"><summary><small>实测在跑 ${run.length} 个服务（${esc(f.running_src||'')}）</small></summary><small>${run.map(esc).join('、')}</small></details>`:'');
 const cap=`${esc(ct.res||'—')}<br>${esc(ct.traffic||'')} · ${esc(ct.expiry||'')}<br><small>${esc(a.nature.label||'')}：${esc(ct.stability||'')}${a.nature.plan?'<br>方案：'+esc(a.nature.plan):''} · <span style="color:var(--muted,#888)">${esc((a.capacity||{}).src||'')}</span></small>`;
 const can=ovA(a.can).filter(x=>!hid.has(x.id)).map(x=>abChip(esc(x.name)+(x.why?' <small style="color:var(--orange)">!</small>':''),'border-color:var(--lime)',`abEdit(${id},'add','hide',${abQ(x.id)})`,x.why||(abJob(x.id)||{}).note))
  .concat(ovA(u.extra).map(x=>abChip(esc(x)+' <small>自加</small>','border-color:var(--lime)',`abEdit(${id},'remove','extra',${abQ(x)})`)));
 const hidden=ovA(a.can).filter(x=>hid.has(x.id)),no=ovA(a.cannot),warn=ovA(a.can).filter(x=>x.why&&!hid.has(x.id));
 const more=(no.length||hidden.length)?`<details style="margin-top:2px"><summary><small>不适合 ${no.length}${hidden.length?` · 已隐藏 ${hidden.length}`:''}</small></summary><small>${no.map(x=>`<span data-testid="ab-cannot">· <b style="font-weight:500;color:var(--muted,#888)">${esc(x.name)}</b>：${esc(x.why)}</span>`).join('<br>')}${hidden.map(x=>`<br>· ${esc(x.name)}（已隐藏）${btn('恢复',`abEdit(${id},'remove','hide',${abQ(x.id)})`,'linky')}`).join('')}</small></details>`:'';
 const asg=ovA(u.assigned).map(x=>abChip('→ '+esc(x),'border-color:var(--orange)',`abEdit(${id},'remove','assigned',${abQ(x)})`)).join('');
 return `<small>固定在跑</small><span data-testid="ab-fixed">${fixed}</span><small>余力</small><span data-testid="ab-cap">${cap}</span>`+
  `<small>还能接</small><span data-testid="ab-can">${can.join('')||'<span style="color:var(--orange)">暂时不接新活</span>'} ${btn('＋加一条',`abAdd(${id})`,'linky')}${warn.length?`<br><small style="color:var(--orange)">注意：${warn.map(x=>esc(x.name+'：'+x.why)).join('；')}</small>`:''}${more}</span>`+
  `<small>已指派</small><span data-testid="ab-assigned">${asg||NONE} ${btn('指派活',`abAssign(${id})`,'linky')}</span>`+
  `<small>能力备注</small><span data-testid="ab-note">${u.note?esc(u.note):NONE} ${btn(u.note?'改':'写',`abNote(${id})`,'linky')}</span>`}
function abBar(){
 const st=!AB?'读取中…':AB.ok?`能做什么：读于 ${esc(AB.read_at||'')}；余力来自资源实测（见每卡注明的时间），改动只记在登记表、不迁移服务`:esc(AB.detail||'');
 return `<div class="row wrap" style="gap:8px;margin-bottom:12px"><small data-testid="ab-stamp">${st}</small><span class="grow"></span>${btn('指派活到某台','abAssign()','linky')}${btn(abBusy?'读取中…':'重读能做什么','loadAbility()','linky')}</div>`}
async function abPost(path,body,ok){try{const j=await api(path,body);if(!j.ok)throw Error(j.detail||'保存失败');AB=j;closeDrawer();toast(j.changed===false?(j.detail||'没有改动'):ok)}catch(e){toast(e.message)}render()}
function abEdit(id,op,field,value){const lab={extra:'已删这条',hide:op==='add'?'已隐藏（可在「不适合」里恢复）':'已恢复',assigned:op==='add'?'已指派':'已取消指派'}[field];abPost('__machines/ability/edit',{id,op,field,value},lab)}
function abAdd(id){const m=abM(id)||{};
 drawer('加一条可接的活 · '+(m.name||id),`<div style="display:grid;gap:10px;margin-top:12px"><label>这台还能干什么（1–40 字）<input id="ab-v" data-testid="ab-add-input" maxlength="40" style="width:100%" placeholder="如：夜间批量转码"></label><div class="row">${btn('保存',`abSaveText(${abQ(id)},'extra')`,'primary')}${btn('取消','closeDrawer()')}<small>写回机器登记表（写前自动备份），可撤回；不会去机器上装任何东西。</small></div></div>`)}
function abSaveText(id,field){const v=$('ab-v').value.trim();if(!v||[...v].length>40)return toast('1–40 字');abPost('__machines/ability/edit',{id,op:'add',field,value:v},field==='extra'?'已加':'已指派')}
function abAssign(id){
 if(!AB||!AB.ok)return toast((AB&&AB.detail)||'还没读到');
 const ms=ovA(AB.machines),opts=ms.map(m=>`<option value="${esc(m.id)}" ${m.id===id?'selected':''}>${esc(m.name)}</option>`).join('');
 const jobs=ovA(AB.jobs).map(j=>`<option value="${esc(j.name)}">`).join('');
 drawer('指派活到某台',`<div style="display:grid;gap:10px;margin-top:12px"><label>活（从清单选或自己写，1–40 字）<input id="ab-job" data-testid="ab-assign-job" list="ab-jobs" maxlength="40" style="width:100%"><datalist id="ab-jobs">${jobs}</datalist></label><label>放到哪台<select id="ab-to" data-testid="ab-assign-to" style="width:100%" onchange="abFit()">${opts}</select></label><small id="ab-fit"></small><div class="row">${btn('指派','abAssignSave()','primary')}${btn('取消','closeDrawer()')}<small>只记在这台的「已指派」里当计划，不会迁移或安装服务。</small></div></div>`);
 $('ab-job').oninput=abFit;abFit()}
function abFit(){const m=abM($('ab-to').value),n=$('ab-job').value.trim(),e=$('ab-fit');if(!m||!e)return;
 const c=ovA(m.can).find(x=>x.name===n),x=ovA(m.cannot).find(x=>x.name===n);
 e.innerHTML=x?`<span style="color:var(--orange)">这台不适合：${esc(x.why)}（仍可指派）</span>`:c?`<span style="color:var(--lime)">这台能接${c.why?'；注意 '+esc(c.why):''}</span>`:''}
function abAssignSave(){const id=$('ab-to').value,v=$('ab-job').value.trim();if(!v||[...v].length>40)return toast('活要 1–40 字');abPost('__machines/ability/edit',{id,op:'add',field:'assigned',value:v},'已指派')}
function abNote(id){const m=abM(id)||{},u=m.user||{};
 drawer('能力备注 · '+(m.name||id),`<div style="display:grid;gap:10px;margin-top:12px"><label>一行，≤300 字（留空 = 删掉）<input id="ab-note-v" data-testid="ab-note-input" maxlength="300" value="${esc(u.note||'')}" style="width:100%"></label><div class="row">${btn('保存',`abPost('__machines/ability/edit',{id:${abQ(id)},op:'note',value:$('ab-note-v').value.trim()},'已保存备注')`,'primary')}${btn('取消','closeDrawer()')}</div></div>`)}
function abSum(e){const v=e.field==='hide'?((abJob(e.value)||{}).name||e.value):e.value;const f={extra:'可接的活',hide:'隐藏建议',assigned:'指派',note:'备注'}[e.field]||e.field;
 return e.op==='undo'?`撤回：${f} ${v??''}`:e.op==='note'?`备注 → ${v||'（清空）'}`:`${e.op==='add'?'加':'删'}${f}：${v}`}
function abHistory(){
 if(!AB||!AB.ok)return '';const h=ovA(AB.history),name=id=>((abM(id)||{}).name||id);
 const rows=h.map(x=>[esc(x.at||'—'),esc(name(x.id)),`<small>${esc(abSum(x))}</small>${x.undo_of?' <span class="tag">撤回</span>':''}`,`<small>${esc(x.backup||'')}</small>`,x.undoable?btn('撤回',`abPost('__machines/ability/undo',{hid:${abQ(x.hid)}},'已撤回')`,'linky'):(x.undone?'<small>已撤回</small>':'')]);
 return `<details class="panel" data-testid="ab-history" style="padding:12px 18px;margin-bottom:14px"><summary>「能做什么」改动历史（最近 ${h.length} 条）</summary>${table(['时间（北京）','机器','改动','备份',''],rows,'还没有改动')}</details>`}
