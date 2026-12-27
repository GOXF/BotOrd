// ── 全貌并入七中心（2026-12-27）：去掉「全貌」栏，内容拆进资源/控制/任务/项目/消息中心；同一信息只在一处出现，缺数据显示「暂无」。
// 通知订阅的事件与渠道（与 Rust notifications::EVENTS / CHANNELS 同一套）。
const EV={task:'任务提醒',progress:'进度汇报',expiry:'续费到期',reflect:'自问提醒',pr:'PR 动态',ci:'CI 状态'};
const CH={default:'沿用原通道',wx:'微信机器人',ntfy:'ntfy',sct:'Server酱',off:'关闭'};
// 要读清单（__overview）的页：工作总览、任务中心、项目列表、通知订阅、发送记录，以及原全貌各页。
const OVNEED=new Set([0,1,4,11,12,19,20,21,22,23,24,25,27,28,29,30,32]);
const isPushJob=j=>!!j&&j.group==='推送';
const DUE_RE=/^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2})?$/;
const dueTxt=x=>x?esc(String(x).replace('T',' ')):NONE;

// ── 控制中心 · 工作总览：值得留意（清单 alerts）
function alertsPanel(){
 const al=ov&&ov.ok?ovA(ovInv().alerts):[];
 const inner=!ov?'<div class="empty">读取中…</div>':al.map(a=>`<div class="item" style="min-height:0"><span class="tag" style="--c:var(--orange)">留意</span><div class="grow"><b style="font-weight:400">${esc(a)}</b></div></div>`).join('');
 return `<div data-testid="alerts" style="margin-bottom:18px">${panel(`值得留意${al.length?'（'+al.length+'）':''}`,'',0,inner)}</div>`}

// ── 任务中心：各项目待办（原全貌「待办」页，可勾、可改、可加，带 GitHub 对照）
function todoBlock(){
 const head='<h3 style="margin:26px 0 10px">各项目待办</h3>';
 if(!ov)return head+pending('读取中…');
 if(!ov.ok)return head+pending(esc(ov.detail||'清单读不到。'));
 const ts=ovInv().todos;if(ts&&ts.error)return head+pending('待办读取失败：'+esc(ts.error));
 const list=ovA(ts),q=OF.todo.trim().toLowerCase(),all=list.filter(t=>(OF.done||!t.done)&&(!q||[t.file,t.section,t.text].join(' ').toLowerCase().includes(q)));
 const files=uniq(list.map(t=>t.file)),can=files.filter(f=>TODO_FILE.test(f)),marks=list.filter(t=>t.gh&&(t.gh.mark==='merged'||t.gh.mark==='stale')).length;
 const add=can.length?`<div class="row wrap" style="gap:8px;margin-top:10px"><select id="td-file" data-testid="todo-file">${can.map(f=>`<option ${f===OF.tf?'selected':''}>${esc(f)}</option>`).join('')}</select><input id="td-text" data-testid="todo-text" maxlength="300" placeholder="新待办（一行，最多 300 字）" style="flex:1;min-width:220px">${btn('添加','ovTodoAdd()','primary')}</div>`:'';
 const body=files.map(f=>{const xs=all.filter(t=>t.file===f);return xs.length?sec(`${esc(f)}（${xs.length}）`,xs.map(todoItem).join('')):''}).join('')||pending('暂无待办');
 return head+`<div data-testid="todos"><div class="panel" style="padding:14px 18px"><div class="row wrap"><input placeholder="筛选待办" value="${esc(OF.todo)}" onchange="OF.todo=this.value;render()" style="flex:1;min-width:200px"><label><input type="checkbox" ${OF.done?'checked':''} onchange="OF.done=this.checked;render()"> 显示已勾</label></div>${add}<small>来自服务器各项目私密说明里「待办」段的「- [ ]」行。勾选、改字、添加直接写回原文件（写前自动备份），清单下一轮自动跟上。共 ${list.filter(t=>!t.done).length} 条未完成${marks?`，GitHub 对照标记 ${marks} 条`:''}。</small></div>${body}</div>`}

// ── 项目中心：项目 × 机器（开发 / 生产 / 编译在哪台）并进项目列表
const pmAll=()=>ovA(ovInv().project_machines);
function pmFor(name){const n=String(name||'').toLowerCase();return pmAll().find(p=>String(p.project||'').toLowerCase()===n||String(p.repo||'').toLowerCase().split('/').pop()===n)}
function pmCell(p,fallback){
 if(!p)return fallback;
 const b=Array.isArray(p.build)?mlinks(p.build):mlink(p.build);
 return `<small data-testid="pm-cell">开发 ${mlink(p.dev)}<br>生产 ${mlink(p.prod)}<br>编译 ${b}${p.note?'<br><span style="color:var(--muted)">'+esc(p.note)+'</span>':''}</small>`}

// ── 消息中心：通知订阅里的推送类后台任务；发送记录里的推送通道 24 小时成败
function jobRow(j){return [anchor('job:'+(j.id||j.name||''),`<b>${esc(j.name||j.id||'—')}</b>`)+`<br><small>${[j.desc,j.unit,j.script].filter(Boolean).map(esc).join(' · ')}</small>`,mlink(j.machine),N(j.schedule),N(j.pushes),stDot(j.state)+(j.result?`<br><small>${esc(j.result)}</small>`:''),`<small>上次 ${N(j.last)}<br>下次 ${N(j.next)}</small>`,code(j.toggle)]}
const JOB_HEAD=['任务','机器','时间表','手机收到什么','状态','上次 / 下次（北京）','开关方式'];
function pushJobsBlock(){
 if(!ov)return sec('推送类后台任务',pending('读取中…'),'','push-jobs');
 const xs=ovA(ovInv().jobs).filter(isPushJob);
 return sec(`推送类后台任务（${xs.length}）`,'<p style="margin:4px 0 8px"><small>定时推到手机的任务（其余后台任务在 控制中心 › 后台任务）。</small></p>'+T(JOB_HEAD,xs.map(jobRow)),'','push-jobs')}
function pushBlock(){
 if(!ov)return sec('推送通道（近 24 小时）',pending('读取中…'),'','push-channels');
 const p=ovO(ovInv().push_channels),its=ovA(p.items);
 const chain=ovA(p.chain).length?ovA(p.chain).map(esc).join(' → '):NONE;
 const rows=its.map(c=>[`<b>${esc(c.name)}</b>`,N(c.ok_24h),c.fail_24h?`<span style="color:var(--red);font-weight:700">${esc(c.fail_24h)}</span>`:N(c.fail_24h),N(c.last_ok),N(c.last_fail)]);
 return sec(`推送通道（近 24 小时）`,`<p style="margin:4px 0 8px"><small>链路：</small>${chain}${p.note?`<br><small>${esc(p.note)}</small>`:''}</p>`+T(['通道','成功','失败','最近成功（北京）','最近失败（北京）'],rows),asOf(p.as_of),'push-channels')}
function todayStats(){if(!nst)return sec('今天的发送',pending('读取中…（要连东京 AMD，约 5 秒）'));if(!nst.today)return sec('今天的发送',NONE);return `<div class="panel" style="margin-top:16px;padding:0 21px 8px">${nstats()}</div>`}
const statsLink=()=>`<p style="margin-top:14px"><small>各通道今天的发送统计、近 24 小时成败都在 </small>${btn('消息中心 › 发送记录　›','jump(12)','linky')}</p>`;

// ── 资源中心 · 账号与凭据：原「密码库」目录与原「账号与凭据」合成一页（每个条目只出现一次，按归类筛选，带所属机器）
const VCAT={mcp:'MCP',ssh:'SSH',rel:'机器·域名·服务商',other:'其他'};
function vRel(){const i=ovInv();return new Set([...ovMachines().flatMap(m=>m.vault_rel||[]),...ovA(i.domains).flatMap(d=>d.account||[]),...ovA(i.providers).flatMap(p=>p.vault||[])])}
function vcat(n,rel){return isMcp(n)?'mcp':isSsh(n)?'ssh':rel.has(n)?'rel':'other'}
function vOwner(n){const ms=ovMachines(),s=(n.split('/')[1]||'').toLowerCase(),av=x=>{const a=ovDev(x.id).auto;return (a&&a.vault&&a.vault.mcp)||[]};
 const tests=[x=>(x.vault_mcp||[]).includes(n),x=>/^(MCP|SSH)\//i.test(n)&&segHit(x,n.split('/')[1]),x=>av(x).includes(n),x=>(x.bridges||[]).some(b=>b.host===s),x=>(x.ips||[]).some(ip=>s.includes(ip.replace(/\./g,'-'))),x=>(x.vault_ssh||[]).concat((x.ssh&&x.ssh.vault)||[]).includes(n),x=>(x.vault_rel||[]).includes(n)];
 for(const t of tests){const m=ms.find(t);if(m)return m}return null}
function credPage(){
 if(!vault)return ovWrap(pending('读取密码库目录…')+credExtra());
 if(!vault.ok)return ovWrap(pending(esc(vault.detail||'密码库目录读不到。'))+credExtra());
 const all=vault.items||[],q=VF.q.trim().toLowerCase(),rel=vRel();
 const uq=k=>[...new Set(all.map(i=>i[k]).filter(Boolean))].sort();
 const hit=all.filter(i=>(!VF.col||i.collection===VF.col)&&(!VF.fold||i.folder===VF.fold)&&(!VF.cat||vcat(i.name,rel)===VF.cat)&&(!q||[i.name,i.folder,i.collection,i.uri,i.user,i.notes,(i.files||[]).join(' ')].join(' ').toLowerCase().includes(q)));
 const per=20,np=Math.max(1,Math.ceil(hit.length/per)),p=Math.min(VF.page,np-1),rows=hit.slice(p*per,p*per+per);
 const cnt=k=>v=>all.filter(i=>i[k]===v).length;
 const sel=(k,label,opts,c,lab=x=>x)=>`<select onchange="vset('${k}',this.value)"><option value="">${label}（全部 ${all.length}）</option>${opts.map(o=>`<option value="${esc(o)}" ${VF[k]===o?'selected':''}>${esc(lab(o))}（${c(o)}）</option>`).join('')}</select>`;
 const link=/^https:\/\/[^\s"'<>]+$/.test(vault.server||'')?`<a href="${esc(vault.server)}" target="_blank" rel="noopener">${esc(vault.server)}</a>`:'密码库网页';
 const tag=c=>`<span style="display:inline-block;padding:1px 7px;border-radius:9px;font-size:12px;background:${c==='AI 可读'?'rgba(80,160,255,.18)':'rgba(120,200,80,.18)'}">${esc(c)}</span>`;
 const own=n=>{const m=vOwner(n);return m?`<button class="linky" onclick="event.stopPropagation();ovGo(19,${esc(JSON.stringify(m.id))})">${esc(m.name)}</button>`:'—'};
 const detail=i=>`<tr><td colspan="7" style="background:var(--soft,rgba(127,127,127,.06))"><div style="display:grid;grid-template-columns:110px 1fr;gap:6px 14px;padding:6px 2px;font-size:13px">
<b>集合</b><span>${tag(i.collection)}　文件夹 ${esc(i.folder)}　类型 ${esc(i.type)}</span>
<b>用户名</b><span>${esc(i.user||'—')}</span>
<b>密码 / TOTP</b><span>${i.password?'有密码':'无密码'}　${i.totp?'有 TOTP':'无 TOTP'}　（值不在这里显示）</span>
<b>网址</b><span>${(i.uris||[]).map(esc).join('<br>')||'—'}</span>
${(i.fields||[]).length?`<b>自定义字段</b><span>${i.fields.map(esc).join('、')}</span>`:''}
${(i.files||[]).length?`<b>附件</b><span>${i.files.map(esc).join('、')}</span>`:''}
<b>建立 / 更新</b><span>${vtime(i.created)}　/　${vtime(i.updated)}</span>
<b>备注</b><span style="white-space:pre-wrap;word-break:break-word">${esc(i.notes||'—')}</span>
<b>取值</b><span><code>secret ${esc(i.name)}</code></span></div></td></tr>`;
 const body=rows.map(i=>{const o=VF.open===i.name;return `<tr style="cursor:pointer" onclick="vset('open',${esc(JSON.stringify(o?'':i.name))})"><td data-label="条目名"><b>${o?'▾':'▸'} ${esc(i.name)}</b></td><td data-label="归类"><small>${VCAT[vcat(i.name,rel)]}</small></td><td data-label="机器">${own(i.name)}</td><td data-label="集合">${tag(i.collection)}</td><td data-label="用户名">${esc(i.user||'—')}</td><td data-label="说明">${esc(vsum(i).slice(0,60))}</td><td data-label="更新">${vtime(i.updated)}</td></tr>`+(o?detail(i):'')}).join('');
 const pb=(l,to,off)=>`<button class="outline" ${off?'disabled':`onclick="vset('page',${to})"`}>${l}</button>`;
 const pager=`<div class="row" style="margin-top:12px;gap:8px;align-items:center">${pb('上一页',p-1,p===0)}<span>第 ${p+1} / ${np} 页 · 共 ${hit.length} 条</span>${pb('下一页',p+1,p>=np-1)}</div>`;
 const cats=Object.keys(VCAT),ccnt=c=>all.filter(i=>vcat(i.name,rel)===c).length;
 return ovWrap(`<div class="panel" style="padding:14px 18px" data-testid="vault-list"><h2>密码库条目（${all.length}）</h2><p style="margin-top:6px">${link} 的目录，生成于 ${vault.generated?vtime(vault.generated)+' 北京':'—'}（每 15 分钟刷新）。不显示密码、TOTP 和私钥；备注里出现的库内值已替换为「［已隐藏］」。点一条展开详情；取值在服务器跑 secret &lt;条目名&gt;。条目改名为「MCP/机器名」「SSH/机器名/用户」后自动归类并挂到机器。</p>
<div class="row" style="margin:12px 0;gap:8px;flex-wrap:wrap"><input id="vq" placeholder="搜索名字、网址、用户名、备注" value="${esc(VF.q)}" oninput="vset('q',this.value)" style="flex:1;min-width:220px;max-width:380px">${sel('cat','归类',cats,ccnt,c=>VCAT[c])}${sel('col','集合',uq('collection'),cnt('collection'))}${sel('fold','文件夹',uq('folder'),cnt('folder'))}</div>
<div class="sheet"><table><thead><tr><th>条目名</th><th>归类</th><th>机器</th><th>集合</th><th>用户名</th><th>说明</th><th>更新</th></tr></thead><tbody>${body}</tbody></table>${rows.length?'':`<div class="empty">${q||VF.col||VF.fold||VF.cat?'没有匹配的条目':'密码库是空的'}</div>`}</div>${pager}</div>`+credExtra())}

// ── 全站搜索：顶栏放大镜（Ctrl+K 或 /），一处搜机器、IP、域名、站点、库条目、任务、待办…
function openSearch(){
 drawer('全站搜索',`<input id="ovq" data-testid="ov-search" placeholder="搜机器名、别名、IP、域名、站点、库条目、节点、任务、待办…" value="${esc(OF.q)}" oninput="OF.q=this.value;searchHits()" style="width:100%"><div id="ovhits"></div>`);
 if(!ov)loadOv();if(!vault)loadVault();searchHits();setTimeout(()=>{const x=$('ovq');if(x){x.focus();x.setSelectionRange(x.value.length,x.value.length)}},30)}
function searchHits(){const el=$('ovhits');if(!el)return;el.innerHTML=OF.q.trim()?ovHits():`<p><small>${ov?'输入关键词开始搜索。':'读取清单中…'}</small></p>`}
