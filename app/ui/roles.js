// ── 机器定位（2026-12-28）：角色表与每台机器的定位 / 负责项 / 现在→目标。正本在服务器机器登记表，
// 读写都经 __machines/*（与 #24 到期推送同一条 root 中转，写前备份、记历史、可撤回）；以后的软件调同一套接口。
let RL=null,rlBusy=false;
async function loadRoles(){if(rlBusy)return;rlBusy=true;try{RL=await api('__machines/roles')}catch(e){RL={ok:false,detail:e.message}}rlBusy=false;render()}
const rlCat=()=>ovA(RL&&RL.catalog),rlPos=id=>ovO(ovO(RL&&RL.positions)[id]);
const rlRole=r=>rlCat().find(c=>c.id===r),rlLabel=c=>c.group===c.name?c.name:c.group+' · '+c.name;
const rlText=id=>{const p=rlPos(id),r=rlRole(p.role);return [r&&r.name,p.line,...ovA(p.duties),p.now,p.target].filter(Boolean).join(' ')};
const rlTag=t=>`<span class="tag" style="margin:0 4px 2px 0">${esc(t)}</span>`;
// 卡片上的三项：定位（角色 + 一句话）、负责什么（标签）、现在/目标（目标与现在不同时两个都显示）。
function roleKv(m){
 if(!RL)return '<small>定位</small><span>读取中…</span>';
 if(!RL.ok)return `<small>定位</small><span style="color:var(--orange)">${esc(RL.detail||'定位读不到。')}</span>`;
 const p=rlPos(m.id),r=rlRole(p.role),go=`rlEdit(${esc(JSON.stringify(m.id))})`;
 const role=p.role?`<b>${esc(r?rlLabel(r):p.role+'（角色表里没有）')}</b>${p.line?' '+esc(p.line):''}`:'<span style="color:var(--orange)">未定位</span>';
 const nt=p.target&&p.target!==p.now?`现在 ${N(p.now)} → 目标 <b>${esc(p.target)}</b>`:N(p.now);
 return `<small>定位</small><span data-testid="machine-role" role="button" tabindex="0" style="cursor:pointer" onclick="${go}" onkeydown="if(event.key==='Enter')${go}">${role} <small style="color:var(--lime)">改</small></span><small>负责什么</small><span data-testid="machine-duties">${ovA(p.duties).length?ovA(p.duties).map(rlTag).join(''):NONE}</span><small>现在/目标</small><span data-testid="machine-nowtarget">${nt}</span>`}
// 分组：按定位（角色表顺序，最后「未定位」）或按地区（登记表的 location 第一段，电脑归「电脑」）。
function rlRegion(m){const d=ovDev(m.id),r=ovA(RL&&RL.machines).find(x=>x.id===m.id)||{};if((m.kind||d.kind||r.kind)==='本地电脑')return '电脑';return String(r.location||d.location||'').split(/\s+/)[0]||'未登记地区'}
function mGroups(ms){
 if(OF.mg==='region'){const ks=uniq(ms.map(rlRegion));return ks.map(k=>[k,ms.filter(m=>rlRegion(m)===k)])}
 if(!RL||!RL.ok){const K=['服务器','本地电脑'];return K.map(k=>[k,ms.filter(m=>(m.kind||'服务器')===k)])}
 const out=rlCat().map(c=>[rlLabel(c),ms.filter(m=>rlPos(m.id).role===c.id)]);
 out.push(['未定位',ms.filter(m=>!rlRole(rlPos(m.id).role))]);return out}
function mGroupBar(){const b=(k,t)=>`<button class="${(OF.mg||'role')===k?'primary':'outline'}" data-testid="group-${k}" onclick="OF.mg='${k}';render()">${t}</button>`;
 return `<div class="row wrap" style="gap:8px;margin-bottom:12px"><small>分组</small>${b('role','按定位')}${b('region','按地区')}<span class="grow"></span>${btn('角色表','rlCatEdit()','linky')}</div>`}
function rlEdit(id){
 if(!RL||!RL.ok)return toast((RL&&RL.detail)||'定位还没读到');
 const m=ovMachines().find(x=>x.id===id)||{},p=rlPos(id);
 const opts=['<option value="">未定位</option>',...rlCat().map(c=>`<option value="${esc(c.id)}" ${c.id===p.role?'selected':''}>${esc(rlLabel(c))}</option>`)].join('');
 drawer('定位 · '+(m.name||id),`<div style="display:grid;gap:10px;margin-top:12px"><label>角色<select id="rl-role" data-testid="rl-role" style="width:100%">${opts}</select></label><label>一句话（≤120 字）<input id="rl-line" data-testid="rl-line" maxlength="120" value="${esc(p.line||'')}" style="width:100%"></label><label>负责什么（一行一项或用「、」分开，每项 ≤40 字，最多 20 项）<textarea id="rl-duties" data-testid="rl-duties" rows="4" style="width:100%;font:inherit">${esc(ovA(p.duties).join('\n'))}</textarea></label><label>现在（≤200 字）<input id="rl-now" data-testid="rl-now" maxlength="200" value="${esc(p.now||'')}" style="width:100%"></label><label>目标（迁移未完成时填；和现在一样或留空 = 只显示现在）<input id="rl-target" data-testid="rl-target" maxlength="200" value="${esc(p.target||'')}" style="width:100%"></label><div class="row">${btn('保存',`rlSave(${esc(JSON.stringify(id))})`,'primary')}${btn('取消','closeDrawer()')}<small>写回机器登记表（写前自动备份），记一条历史，可撤回。</small></div></div>`)}
async function rlSave(id){
 const v=k=>$('rl-'+k).value.trim(),duties=uniq($('rl-duties').value.split(/[\n、]/).map(x=>x.trim()));
 if(duties.length>20||duties.some(x=>[...x].length>40))return toast('负责项最多 20 项，每项 ≤40 字');
 const position={role:v('role'),line:v('line'),duties,now:v('now'),target:v('target')};
 if(JSON.stringify(position)===JSON.stringify({role:'',line:'',duties:[],now:'',target:''})&&!Object.keys(rlPos(id)).length){closeDrawer();return toast('没有改动')}
 await rlPost('__machines/role',{id,position},'已保存定位')}
async function rlPost(path,body,ok){try{const j=await api(path,body);if(!j.ok)throw Error(j.detail||'保存失败');RL=j;closeDrawer();toast(ok)}catch(e){toast(e.message)}render()}
function rlUndo(hid){rlPost('__machines/undo',{hid},'已撤回')}
function rlCatEdit(){
 if(!RL||!RL.ok)return toast((RL&&RL.detail)||'角色表还没读到');
 const txt=rlCat().map(c=>[c.id,c.name,c.group,c.note||''].join(' | ')).join('\n');
 drawer('角色表',`<div style="display:grid;gap:10px;margin-top:12px"><small>一行一个角色：编号 | 名称 | 大类（电脑 或 服务器）| 说明（可空）。编号用小写字母、数字和 -；顺序就是按定位分组的顺序。还有机器在用的角色不能删。</small><textarea id="rl-cat" data-testid="rl-cat" rows="12" style="width:100%;font:inherit">${esc(txt)}</textarea><div class="row">${btn('保存','rlCatSave()','primary')}${btn('取消','closeDrawer()')}</div></div>`)}
function rlCatSave(){
 const catalog=[];
 for(const ln of $('rl-cat').value.split('\n').map(x=>x.trim()).filter(Boolean)){const [id,name,group,note]=ln.split(/\s*[|｜]\s*/);
  if(!/^[a-z0-9][a-z0-9-]{0,31}$/.test(id||'')||!name||!['电脑','服务器'].includes(group))return toast('这一行不对：'+ln);catalog.push({id,name,group,note:note||''})}
 rlPost('__machines/catalog',{catalog},'角色表已保存')}
// 历史：新的在上；能撤回的（没撤回过、当前值仍是那次改后的值）给按钮。
function rlSum(x){if(!x||typeof x!=='object')return '—';if(Array.isArray(x))return x.length+' 个角色';const r=rlRole(x.role);return [r?r.name:x.role||'未定位',x.line,ovA(x.duties).join('、'),x.target&&x.target!==x.now?'现在 '+(x.now||'—')+' → '+x.target:x.now].filter(Boolean).join(' · ')}
function rlHistory(){
 if(!RL||!RL.ok)return '';const h=ovA(RL.history);
 const name=id=>id==='*'?'角色表':((ovMachines().find(m=>m.id===id)||{}).name||id);
 const rows=h.map(x=>[esc(x.at||'—'),esc(name(x.id)),`<small>${esc(rlSum(x.before))}</small>`,`<small>${esc(rlSum(x.after))}</small>${x.undo_of?' <span class="tag">撤回</span>':''}`,x.undoable?btn('撤回',`rlUndo(${esc(JSON.stringify(x.hid))})`,'linky'):(x.undone?'<small>已撤回</small>':'')]);
 return `<details class="panel" data-testid="role-history" style="padding:12px 18px;margin-bottom:14px"><summary>定位改动历史（最近 ${h.length} 条）</summary>${table(['时间（北京）','机器','改前','改后',''],rows,'还没有改动')}</details>`}
