// ── 定时（#p33，2026-12-28）：各机定时任务一览；登记过的任务可在页面改频率、撤销上次修改。
// 读写都经 __sched*（与 #24 到期推送同一条 root 中转）：中转只认登记表里的任务、只改频率，改前备份、读回实际下次运行，
// 读回不对自动回滚并标红；每次改动写审计。下次运行：systemd/计划任务为实读，cron 没有记录只能按表达式算（页面注明）。
let SC=null,scBusy=false,SCR=null;
OVNEED.add(33);ovViews[33]=schedPage;
async function loadSched(){if(scBusy)return;scBusy=true;try{SC=await api('__sched')}catch(e){SC={ok:false,detail:e.message}}scBusy=false;render()}
const SCP={interval:'每 N 分钟',hourly:'每小时',daily:'每天',weekly:'每周',custom:'自定义'};
const scRed=t=>`<span style="color:var(--red)">${t}</span>`;
const scRes=r=>!r?NONE:/^success|成功/.test(r)?dot(true,esc(r)):/^failed|失败|exit|退出码/.test(r)?dot(false,esc(r)):`<small>${esc(r)}</small>`;
function scFlash(){if(!SCR)return '';const ok=SCR.ok;return `<div class="panel" data-testid="sched-flash" style="padding:12px 18px;margin-bottom:14px;border-color:${ok?'var(--lime)':'var(--red)'}"><b style="color:${ok?'var(--lime)':'var(--red)'}">${ok?'已生效':'没有生效'}</b>　${esc(SCR.detail||'')}</div>`}
function scLastChange(t){const c=t.last_change;if(!c)return '';
 if(c.result==='rolled_back')return `<br>${scRed(`上次修改读回失败（${esc(c.at||'')}）：${esc(c.detail||'')}`)}`;
 return `<br><small>上次页面修改 ${esc(c.at||'')}${c.undo_of?'（撤销）':''}</small>`}
const scW=(html,w)=>`<div style="white-space:normal;max-width:${w}px;min-width:${Math.min(w,120)}px">${html}</div>`;
function scRow(t){
 if(t.readonly)return scRoRow(t);
 const id=esc(JSON.stringify(t.id)),ops=t.editable?`<div class="row wrap" style="gap:6px;margin-top:6px">${btn('改频率',`scEdit(${id})`)}${t.undoable?btn('撤销上次修改',`scUndoAsk(${id})`,'linky'):''}</div>`:'<br><small>只读（登记里没写怎么改）</small>';
 const freq=t.error?scRed(esc(t.error)):`<b style="font-weight:500">${esc(t.human||'—')}</b><br><small><code>${esc(t.expr||'')}</code>${t.persistent?' · 错过会补跑':''}</small>`;
 const nxt=t.error?NONE:t.next?`${esc(t.next)}<br><small>${esc(t.next_src||'')}</small>`:scRed('读不到');
 return [`<span data-testid="sched-task" data-id="${esc(t.id)}">${mlink(String(t.machine||'').replace(/（.*$/,''))}</span>`,scW(`${esc(t.what||'')}<br><small>${esc(t.kind||'')} · ${esc(t.unit||'')}</small>${scLastChange(t)}`,300),scW(freq+ops,280),scW(nxt,150),scW(`<small>上次 ${N(t.last)}</small><br>${scRes(t.result)}`,130),scW(`<small>${N(t.where)}${t.keep!==''&&t.keep!=null?' · 保留 '+esc(t.keep)+(typeof t.keep==='number'?' 天':''):''}</small>`,220)]}
// 登记了但页面不能改的（如清单内部的缓存逻辑）：灰色「只读：…，改法见说明」，点开看改法；不是报错。
function scRoRow(t){const g=s=>`<span style="color:var(--muted,#888)">${s}</span>`;
 const how=t.howto?`<details><summary><small>${esc(t.readonly_note||'只读')}</small></summary><small>${esc(t.howto)}</small></details>`:`<small>${esc(t.readonly_note||'只读')}</small>`;
 return [`<span data-testid="sched-task" data-id="${esc(t.id)}" data-readonly="1">${mlink(String(t.machine||'').replace(/（.*$/,''))}</span>`,scW(`${esc(t.what||'')}<br><small>${esc(t.kind||'')} · ${esc(t.unit||'')}</small>`,300),scW(g(`<b style="font-weight:500">${esc(t.human||'—')}</b><br><small><code>${esc(t.expr||'')}</code></small>`)+`<div data-testid="sched-ro-note" style="color:var(--muted,#888)">${how}</div>`,280),scW(g('<small>见说明</small>'),150),scW(`<small>上次 ${N(t.last)}</small>`,130),scW(`<small>${N(t.where)}</small>`,220)]}
const SC_HEAD=['机器','做什么','当前频率（北京）','下次运行（北京）','上次结果','落地位置'];
const scRo=r=>[scW(`${esc(r.what||'')}<br><small>${esc(r.unit||'')}${r.stale?' · <span style="color:var(--orange)">采集过期</span>':''}</small>`,420),scW(`${esc(r.human||r.schedule||'—')}${r.human&&r.schedule&&r.human!==r.schedule?`<br><small>${esc(r.schedule)}</small>`:''}`,300),N(r.next),N(r.last),scRes(r.result)];
function schedPage(){
 if(!SC&&!scBusy)setTimeout(loadSched);
 if(!SC)return pending('读取中…');
 if(!SC.ok)return pending(esc(SC.detail||'定时读不到。'));
 const q=(OF.sc||'').trim().toLowerCase(),hit=x=>!q||Object.values(x).join(' ').toLowerCase().includes(q);
 const ts=ovA(SC.tasks).filter(hit),ro=ovA(SC.readonly).filter(hit),hs=ovA(SC.history);
 const top=`<div class="row wrap" style="gap:10px;margin-bottom:14px"><small data-testid="sched-stamp">实读于 ${esc(SC.read_at||'')}</small>${btn(scBusy?'读取中…':'重新读取','SCR=null;loadSched()','linky')}<input placeholder="筛选机器、任务、单元" value="${esc(OF.sc||'')}" onchange="OF.sc=this.value;render()" style="flex:1;min-width:200px"></div>`;
 const reg=sec(`登记的任务（${ts.length}）`,`<p style="margin:4px 0 8px"><small>只有登记表里的任务能改，且只改频率；改前自动备份，改完读回实际下次运行，读回不对自动回滚并标红。</small></p>`+T(SC_HEAD,ts.map(scRow)),'','sched-tasks');
 const ros=grouped(ro,'machine',[]).map(([m,ys])=>`<h3 style="margin:14px 0 8px">${mlink(m)}（${ys.length}）</h3>`+T(['做什么','频率（北京）','下次（北京）','上次（北京）','结果'],ys.map(scRo))).join('')||'<div class="empty">暂无</div>';
 const roBlock=sec(`采集与其他定时（${ro.length}，只读）`,`<p style="margin:4px 0 8px"><small>来自 ${esc(SC.readonly_src||'资产清单')}（各机定时器每 10 分钟经 MCP/SSH 实读一次）。要在这里改，先把它登进定时登记表。</small></p>`+ros,'','sched-readonly');
 const hist=sec(`修改记录（${hs.length}）`,T(['时间（北京）','任务','谁','旧 → 新','结果'],hs.map(h=>[esc(h.at||''),esc(h.id||'')+(h.undo_of?' <small>撤销</small>':''),`<small>${esc(h.who||'')}</small>`,`<small>${esc((h.old||{}).human||(h.old||{}).expr||'—')} → ${esc((h.new||{}).human||(h.new||{}).expr||'—')}</small>`,h.result==='ok'?dot(true,'已生效'):scRed('已回滚')+(h.detail?`<br><small>${esc(h.detail)}</small>`:'')])),'','sched-history');
 return top+scFlash()+reg+roBlock+hist}
function scEdit(id){
 const t=ovA(SC&&SC.tasks).find(x=>x.id===id);if(!t)return toast('没有这个任务');
 const cron=/cron/.test(t.kind||''),days=[1,2,3,4,5,6,7].map(d=>`<label style="margin-right:8px"><input type="checkbox" data-testid="sc-day-${d}" value="${d}" class="sc-day"> 周${'一二三四五六日'[d-1]}</label>`).join('');
 const g=(p,html)=>`<div class="sc-g" data-p="${p}" hidden>${html}</div>`;
 drawer('改频率 · '+(t.what||id).slice(0,40),`<div style="display:grid;gap:10px;margin-top:12px"><small>现在：${esc(t.human||'—')}（<code>${esc(t.expr||'')}</code>）；下次 ${esc(t.next||'—')} 北京</small>
 <label>方式<select id="sc-preset" data-testid="sc-preset" onchange="scShow()" style="width:100%">${Object.entries(SCP).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>
 ${g('interval',`<label>每几分钟（1–1440）<input id="sc-min" data-testid="sc-min" type="number" min="1" max="1440" value="10" style="width:100%"></label>`)}
 ${g('hourly',`<label>每小时第几分（0–59）<input id="sc-minute" data-testid="sc-minute" type="number" min="0" max="59" value="0" style="width:100%"></label>`)}
 ${g('daily weekly',`<label>时刻（北京）<input id="sc-time" data-testid="sc-time" type="time" value="05:00" style="width:100%"></label>`)}
 ${g('weekly',`<div>${days}</div>`)}
 ${g('custom',`<label>表达式（${cron?'cron 五个字段，机器本地时区（服务器多为 UTC）':'systemd OnCalendar，例 *-*-* 04:00:00 Asia/Shanghai'}）<input id="sc-expr" data-testid="sc-expr" maxlength="100" style="width:100%"></label>`)}
 ${t.persistent?'<small style="color:var(--orange)">这个定时错过会补跑：改到比上次运行更早的时刻，可能马上补跑一次。</small>':''}
 <div class="row">${btn('保存',`scSave(${esc(JSON.stringify(id))})`,'primary')}${btn('取消','closeDrawer()')}<small>改前自动备份；读回不对自动回滚。</small></div></div>`);
 scShow()}
function scShow(){const p=$('sc-preset').value;document.querySelectorAll('.sc-g').forEach(e=>e.hidden=!e.dataset.p.split(' ').includes(p))}
function scFreq(){
 const p=$('sc-preset').value,time=$('sc-time').value;
 if(p==='interval'){const n=+$('sc-min').value;if(!Number.isInteger(n)||n<1||n>1440)throw Error('间隔要 1–1440 分钟');return {preset:p,minutes:n}}
 if(p==='hourly'){const n=+$('sc-minute').value;if(!Number.isInteger(n)||n<0||n>59)throw Error('分钟要 0–59');return {preset:p,minute:n}}
 if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(time)&&p!=='custom')throw Error('时刻要 HH:MM');
 if(p==='daily')return {preset:p,time};
 if(p==='weekly'){const days=[...document.querySelectorAll('.sc-day:checked')].map(e=>+e.value);if(!days.length)throw Error('每周至少选一天');return {preset:p,days,time}}
 const expr=$('sc-expr').value.trim();if(!/^[A-Za-z0-9 *,\/:.~+_-]{1,100}$/.test(expr))throw Error('表达式只能用字母、数字、空格和 * , / : . ~ + _ -');return {preset:p,expr}}
async function scPost(path,body){try{const j=await api(path,body);SC=j;SCR=j.result||null;closeDrawer();toast((SCR&&SCR.detail)||'已保存')}catch(e){toast(e.message)}render()}
function scSave(id){let freq;try{freq=scFreq()}catch(e){return toast(e.message)}scPost('__sched/set',{id,freq})}
function scUndoAsk(id){const t=ovA(SC&&SC.tasks).find(x=>x.id===id)||{},c=t.last_change||{};
 drawer('撤销上次修改',`<div style="display:grid;gap:10px;margin-top:12px"><p>${esc(t.what||id)}：恢复为 <b>${esc((c.old||{}).human||(c.old||{}).expr||'修改前')}</b>（${esc(c.at||'')} 那次修改之前）。</p><div class="row">${btn('撤销',`scPost('__sched/undo',{id:${esc(JSON.stringify(id))}})`,'primary')}${btn('取消','closeDrawer()')}</div></div>`)}
