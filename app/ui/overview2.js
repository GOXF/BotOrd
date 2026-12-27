// ── 全貌第二阶段（2026-12-27）：后台任务与推送、CI、站点、项目×机器、云账号、公钥、分流、工单链接、按机器分组的定时与备份、可编辑待办。
// 数据仍是 __overview 的脱敏清单副本（只有库条目名）；缺块、缺字段一律显示「暂无」，不报错。
const NONE='<small style="color:var(--muted)">暂无</small>';
const ovA=x=>Array.isArray(x)?x:[];
const ovO=x=>x&&typeof x==='object'&&!Array.isArray(x)?x:{};
const N=x=>(x===undefined||x===null||x===''||(Array.isArray(x)&&!x.length))?NONE:esc(Array.isArray(x)?x.join('、'):x);
const T=(h,rows)=>table(h,rows,'暂无');
const sec=(title,inner,extra='',tid='')=>`<div class="panel" style="margin-top:16px"${tid?` data-testid="${tid}"`:''}><div class="between"><h2>${title}</h2>${extra}</div>${inner}</div>`;
const code=x=>x?`<code style="overflow-wrap:anywhere">${esc(x)}</code>`:NONE;
const asOf=x=>x?`<small>截至 ${esc(x)} 北京</small>`:'';
const anchor=(id,html)=>`<span data-ovid="${esc(id)}">${html}</span>`;
const stDot=s=>s?dot(s==='active'?true:s==='failed'?false:null,{active:'运行中',inactive:'未启用',failed:'失败'}[s]||s):NONE;
const ynDot=(ok,label)=>dot(ok===true?true:ok===false?false:null,label);
const pctTxt=x=>x===null||x===undefined||x===''?NONE:esc(Math.round(+x))+'%';
// 按分组顺序排；不在顺序里的分组排在后面，没有分组的归「其他」。
function grouped(xs,key,order){const g={};for(const x of xs){const k=x[key]||'其他';(g[k]=g[k]||[]).push(x)}return [...order.filter(k=>g[k]),...Object.keys(g).filter(k=>!order.includes(k))].map(k=>[k,g[k]])}
// 机器名可点：对得上清单里的机器就跳到机器卡。
function mlink(name){if(!name)return NONE;const m=ovMachines().find(x=>x.id===name||x.name===name||(x.aliases||[]).includes(name));return m?`<button class="linky" onclick="ovGo(19,${esc(JSON.stringify(m.id))})">${esc(m.name)}</button>`:esc(name)}
const mlinks=xs=>ovA(xs).length?ovA(xs).map(mlink).join('、'):NONE;

// 机器扩展字段：清单 machines[] 优先，没有时看 machine_extra（路 C 登记）。
function mxv(m){const e=ovO(ovO(ovInv().machine_extra)[m.id]),v={};for(const k of ['bandwidth','traffic_quota','reset_day','order_id','roles'])v[k]=m[k]??e[k]??null;return v}
function mxKv(m){const v=mxv(m),rd=v.reset_day;
 return `<small>带宽 / 流量</small><span data-testid="machine-extra">${N(v.bandwidth)} · 配额 ${N(v.traffic_quota)} · 重置 ${rd===null||rd===''?NONE:/^\d+$/.test(String(rd))?'每月 '+esc(rd)+' 日':esc(rd)}</span><small>订单号</small><span>${N(v.order_id)}</span><small>角色</small><span>${ovA(v.roles).length?ovA(v.roles).map(r=>`<span class="tag">${esc(r)}</span>`).join(' '):NONE}</span>`}

// ── 后台任务与推送（#p29）
function pushBlock(){const p=ovO(ovInv().push_channels),its=ovA(p.items);
 const chain=ovA(p.chain).length?ovA(p.chain).map(esc).join(' → '):NONE;
 const rows=its.map(c=>[`<b>${esc(c.name)}</b>`,N(c.ok_24h),c.fail_24h?`<span style="color:var(--red);font-weight:700">${esc(c.fail_24h)}</span>`:N(c.fail_24h),N(c.last_ok),N(c.last_fail)]);
 return sec(`推送通道（近 24 小时）`,`<p style="margin:4px 0 8px"><small>链路：</small>${chain}${p.note?`<br><small>${esc(p.note)}</small>`:''}</p>`+T(['通道','成功','失败','最近成功（北京）','最近失败（北京）'],rows),asOf(p.as_of),'push-channels')}
function jobsPage(){
 const q=(OF.jb||'').trim().toLowerCase(),all=ovA(ovInv().jobs),xs=all.filter(j=>!q||Object.values(j).join(' ').toLowerCase().includes(q));
 const row=j=>[anchor('job:'+(j.id||j.name||''),`<b>${esc(j.name||j.id||'—')}</b>`)+`<br><small>${[j.desc,j.unit,j.script].filter(Boolean).map(esc).join(' · ')}</small>`,mlink(j.machine),N(j.schedule),N(j.pushes),stDot(j.state)+(j.result?`<br><small>${esc(j.result)}</small>`:''),`<small>上次 ${N(j.last)}<br>下次 ${N(j.next)}</small>`,code(j.toggle)];
 const blocks=grouped(xs,'group',['推送','盯市场','监控','备份','其他']).map(([g,js])=>sec(`${esc(g)}（${js.length}）`,T(['任务','机器','时间表','手机收到什么','状态','上次 / 下次（北京）','开关方式'],js.map(row)))).join('');
 return ovWrap(pushBlock()+`<div class="panel" style="margin-top:16px;padding:14px 18px"><div class="between"><h2>后台任务（${xs.length}/${all.length}）</h2><input placeholder="筛选任务、机器、推送内容" value="${esc(OF.jb||'')}" onchange="OF.jb=this.value;render()"></div>${all.length?'':`<div class="empty">暂无</div>`}</div>`+blocks)}

// ── CI 编译机（#p32）
function ciPage(){const c=ovO(ovInv().ci),rs=ovA(c.runners);
 const rows=rs.map(r=>[`<b>${esc(r.name)}</b>`,mlink(r.machine),ovA(r.labels).map(l=>`<span class="tag">${esc(l)}</span>`).join(' ')||NONE,ynDot(r.online,r.online===true?'在线':r.online===false?'离线':'—'),r.busy===true?'<b style="color:var(--orange)">忙</b>':r.busy===false?'闲':NONE,N(r.load),pctTxt(r.mem_pct),pctTxt(r.disk_pct),N(r.queue)+(r.why?`<br><small>${esc(r.why)}</small>`:'')]);
 const sc=ovO(c.sched),sum=[c.queued!=null?`排队 ${esc(c.queued)}`:'',c.running!=null?`在跑 ${esc(c.running)}`:'',sc.heavy_running!=null?`重任务在跑 ${esc(sc.heavy_running)} / 等 ${esc(sc.heavy_waiting??0)}`:'',ovA(sc.dev_offline).length?`离线 ${ovA(sc.dev_offline).map(esc).join('、')}`:''].filter(Boolean).join(' · ');
 return ovWrap(sec(`编译机（${rs.length}，在线 ${rs.filter(r=>r.online).length}，忙 ${rs.filter(r=>r.busy).length}）`,T(['编译机','机器','标签','在线','忙闲','负载','内存','磁盘','排队'],rows),asOf(c.as_of),'ci-runners')+`<p style="margin-top:8px"><small>${sum?sum+'。':''}${c.note?esc(c.note)+'。':''}按标签谁空谁接；忙的机器新任务会排到别的编译机。</small></p>`)}

// ── 站点（#p30）
function siteDot(s,up){if(!s&&typeof up!=='boolean')return NONE;const t=String(s||(up?'通':'不通'));return dot(typeof up==='boolean'?up:/^(ok|up|正常|通|2\d\d)/i.test(t)?true:/(fail|down|异常|超时|不通|[45]\d\d)/i.test(t)?false:null,t)}
function sitesPage(){
 const q=(OF.st||'').trim().toLowerCase(),all=ovA(ovInv().sites),xs=all.filter(s=>!q||Object.values(s).join(' ').toLowerCase().includes(q));
 const row=s=>[anchor('site:'+(s.url||''),/^https:\/\//.test(s.url||'')?link(s.url):N(s.url)),N(s.use),mlink(s.machine),code(s.vault),N(s.howto),siteDot(s.status,s.up)+(s.checked?`<br><small>${esc(s.checked)}</small>`:'')];
 return ovWrap(`<div class="panel" style="padding:14px 18px"><div class="between"><h2>站点（${xs.length}/${all.length}）</h2><input placeholder="筛选网址、用途、机器、库条目" value="${esc(OF.st||'')}" onchange="OF.st=this.value;render()"></div><small>登录用「库条目」里的账号（在服务器跑 secret &lt;条目名&gt; 取，或在密码库网页看）；页面只列条目名。</small>${all.length?'':'<div class="empty">暂无</div>'}</div>`+grouped(xs,'group',['每天用','工具','给AI和程序用','没在用']).map(([g,ss])=>sec(`${esc(g)}（${ss.length}）`,T(['站点','用途','机器','库条目','怎么用','状态'],ss.map(row)))).join(''))}

// ── 项目 × 机器（#p31）
function pmPage(){const xs=ovA(ovInv().project_machines);
 return ovWrap(sec(`项目 × 机器（${xs.length}）`,T(['项目','仓库','开发机','生产机','编译机','备注'],xs.map(p=>[anchor('pm:'+(p.project||''),`<b>${esc(p.project||'—')}</b>`),N(p.repo),mlink(p.dev),mlink(p.prod),Array.isArray(p.build)?mlinks(p.build):mlink(p.build),N(p.note)])),'','project-machines'))}

// ── 并入现有页：账号与凭据（云账号、公钥）、服务商（控制台/工单）、订阅与节点（分流）
function credExtra(){const i=ovInv(),cs=ovA(i.cloud_accounts),ks=ovA(i.ssh_keys);
 return sec(`云账号（${cs.length}）`,T(['服务商','账号','库条目','区域','套餐','到期','额度','额度到期','备注'],cs.map(c=>[`<b>${esc(c.provider||'—')}</b>`,N(c.account),code(c.vault),N(c.region),N(c.plan),N(c.expiry),N(c.credit),N(c.credit_expiry),N(c.note)])),'','cloud-accounts')
 +sec(`SSH 公钥 ↔ 机器（${ks.length}）`,T(['公钥','类型','指纹','用在哪些机器','库条目'],ks.map(k=>[`<b>${esc(k.name||'—')}</b>`,N(k.type),k.fingerprint?`<code style="overflow-wrap:anywhere;font-size:12px">${esc(k.fingerprint)}</code>`:NONE,mlinks(k.machines),code(k.vault)])),'','ssh-keys')+'<p style="margin-top:8px"><small>每台机器只放一把 SSH 公钥、一个 MCP；私钥只在密码库条目里。</small></p>'}
function provLinks(){const ls=ovA(ovInv().provider_links);
 return sec(`控制台与工单（${ls.length}）`,T(['服务商','控制台','工单','文档','库条目'],ls.map(l=>[`<b>${esc(l.provider||'—')}</b>`,l.console?link(l.console,'控制台'):NONE,l.ticket?link(l.ticket,'提工单'):NONE,l.docs?link(l.docs,'文档'):NONE,code(l.vault)])),'','provider-links')}
function routingBlock(){const r=ovO(ovInv().routing),rules=ovA(r.rules),subs=ovA(r.subs);
 return sec('分流',`<p style="margin:4px 0 8px"><small>调度：</small>${N(r.schedule_note)}</p><h3 style="margin:8px 0">规则（${rules.length}）</h3>${T(['规则','匹配','去向','备注'],rules.map(x=>[`<b>${esc(x.name||'—')}</b>`,N(x.match),N(x.target),N(x.note)]))}<h3 style="margin:12px 0 8px">订阅（${subs.length}）</h3>${T(['订阅','节点','配额','备注'],subs.map(x=>[`<b>${esc(x.name||'—')}</b>`,N(x.nodes),N(x.quota),N(x.note)]))}`,'','routing')}

// ── 定时任务与备份：按机器分组（#p28 / #p27）
function byMachine(xs,render1){return grouped(xs,'machine',[]).map(([m,ys])=>sec(`${m==='其他'?'未标机器':mlink(m)}（${ys.length}）`,render1(ys))).join('')||pending('暂无')}
const timerRow=t=>[`<b>${esc(t.unit||'—')}</b>${t.backup?' <span class="tag">备份</span>':''}${t.stale?' <span class="tag" style="color:var(--orange)">采集过期</span>':''}<br><small>${esc(t.desc||'')}</small>`,N(t.next),N(t.last),t.result?dot(t.result==='success',t.result):NONE];
function timerPage(){
 const ts=ovInv().timers;if(ts&&ts.error)return ovWrap(pending('读取失败：'+esc(ts.error)));
 const all=ovA(ts),q=OF.tl.trim().toLowerCase(),xs=all.filter(t=>!q||[t.unit,t.desc,t.machine].join(' ').toLowerCase().includes(q));
 return ovWrap(`<div class="panel" style="padding:14px 18px"><div class="between"><h2>定时任务（${xs.length}/${all.length}，${uniq(all.map(t=>t.machine)).length} 台机器）</h2><input placeholder="筛选定时器、说明、机器" value="${esc(OF.tl)}" onchange="OF.tl=this.value;render()"></div><small>各机 systemd 定时器（经 MCP / SSH 采集）。</small></div>`+byMachine(xs,ys=>T(['定时器','下次（北京）','上次（北京）','结果'],ys.map(timerRow))))}
function backupPage(){
 const i=ovInv(),bs=ovA(i.backups),tb=ovA(i.timers).filter(t=>t.backup);
 const row=b=>[`<b>${esc(b.what||'—')}</b>`,N(b.freq),N(b.dest),N(b.last),b.ok===true||b.ok===false?dot(b.ok,b.ok?'成功':'失败'):NONE,N(b.detail)];
 return ovWrap(`<div class="panel" style="padding:14px 18px"><h2>备份（${bs.length} 项，备份类定时器 ${tb.length} 个）</h2><small>按机器分组：备份什么、多久一次、备份到哪里、上次结果。</small></div>`+(bs.length?byMachine(bs,ys=>T(['备份什么','频率','去哪','上次（北京）','结果','说明'],ys.map(row))):sec('备份清单','<div class="empty">暂无</div>'))+(tb.length?`<h3 style="margin:18px 0 0">备份类定时器</h3>`+byMachine(tb,ys=>T(['定时器','下次（北京）','上次（北京）','结果'],ys.map(timerRow))):''))}

// ── 待办（#p26）：增、勾、取消勾、改文字；GitHub 对照标记
const TODO_FILE=/^[A-Za-z0-9_-]{1,64}$/;
function ghMark(g){g=ovO(g);if(g.mark!=='merged'&&g.mark!=='stale')return '';
 const lab=g.mark==='merged'?'PR 已合并，可勾掉':'PR 久未动',c=g.mark==='merged'?'var(--green,#3a9a4a)':'var(--orange)';
 const pr=g.url&&/^https:\/\//.test(g.url)?`<a href="${esc(g.url)}" target="_blank" rel="noopener" style="color:var(--lime)">${g.pr?'#'+esc(g.pr):'PR'} ↗</a>`:g.pr?'#'+esc(g.pr):'';
 return ` <span class="tag" data-testid="gh-mark" data-mark="${g.mark}" style="color:${c}" title="${esc(g.note||'')}">${lab}</span> ${pr}`}
function todoItem(t){const ed=!!t.id&&t.editable!==false,idj=esc(JSON.stringify(t.id||''));
 const box=ed?`<input type="checkbox" aria-label="勾掉" data-testid="todo-check" ${t.done?'checked':''} onchange="ovTodo({op:this.checked?'done':'undone',id:${idj}})">`:(t.done?'☑':'☐');
 return `<div class="item" style="min-height:0" data-testid="todo-item"><div style="display:flex;gap:10px;align-items:flex-start;flex:1">${box}<div><b style="font-weight:400;${t.done?'text-decoration:line-through;color:var(--muted)':''}">${esc(t.text)}</b><small>${esc(t.section||'')}${t.line?' · 第 '+esc(t.line)+' 行':''}${ed?'':' · 只读'}${ghMark(t.gh)}</small></div></div>${ed?btn('改',`ovTodoEdit(${idj})`,'linky'):''}</div>`}
function todoPage(){
 const ts=ovInv().todos;if(ts&&ts.error)return ovWrap(pending('待办读取失败：'+esc(ts.error)));
 const list=ovA(ts),q=OF.todo.trim().toLowerCase(),all=list.filter(t=>(OF.done||!t.done)&&(!q||[t.file,t.section,t.text].join(' ').toLowerCase().includes(q)));
 const files=uniq(list.map(t=>t.file)),can=files.filter(f=>TODO_FILE.test(f)),marks=list.filter(t=>t.gh&&(t.gh.mark==='merged'||t.gh.mark==='stale')).length;
 const add=can.length?`<div class="row wrap" style="gap:8px;margin-top:10px"><select id="td-file" data-testid="todo-file">${can.map(f=>`<option ${f===OF.tf?'selected':''}>${esc(f)}</option>`).join('')}</select><input id="td-text" data-testid="todo-text" maxlength="300" placeholder="新待办（一行，最多 300 字）" style="flex:1;min-width:220px">${btn('添加','ovTodoAdd()','primary')}</div>`:'';
 return ovWrap(`<div class="panel" style="padding:14px 18px"><div class="row wrap"><input placeholder="筛选待办" value="${esc(OF.todo)}" onchange="OF.todo=this.value;render()" style="flex:1;min-width:200px"><label><input type="checkbox" ${OF.done?'checked':''} onchange="OF.done=this.checked;render()"> 显示已勾</label></div>${add}<small>来自服务器各项目私密说明里「待办」段的「- [ ]」行。勾选、改字、添加直接写回原文件（写前自动备份），清单下一轮自动跟上。共 ${list.filter(t=>!t.done).length} 条未完成${marks?`，GitHub 对照标记 ${marks} 条`:''}。</small></div>${files.map(f=>{const xs=all.filter(t=>t.file===f);return xs.length?sec(`${esc(f)}（${xs.length}）`,xs.map(todoItem).join('')):''}).join('')||pending('暂无待办')}`)}
// 和 Rust valid_todo 同一套形状：一行、非空、≤300 字。
function todoText(s){s=String(s||'').trim();if(!s)throw Error('先写下待办内容');if(/[\r\n]/.test(s))throw Error('只能写一行');if([...s].length>300)throw Error('最多 300 字');return s}
async function ovTodo(body){
 try{const j=await api('__overview/todo',body);const ts=ovInv().todos;
  if(Array.isArray(ts)){const k=ts.findIndex(t=>t.id&&t.id===body.id);
   const got=j.todo&&Object.fromEntries(Object.entries(j.todo).filter(([,v])=>v!==null&&v!==''));
   if(got&&k>=0)ts[k]=Object.assign({},ts[k],got);else if(got&&body.op==='add')ts.push(got);
   else if(k>=0){if(body.op==='done'||body.op==='undone')ts[k].done=body.op==='done';if(body.op==='edit')ts[k].text=body.text}}
  toast({add:'已添加',done:'已勾掉',undone:'已取消勾',edit:'已改好'}[body.op]+(body.op==='add'&&!j.todo?'，清单下一轮显示':''));return true}
 catch(e){toast(e.message);return false}
 finally{render()}}
async function ovTodoAdd(){try{const file=$('td-file').value,text=todoText($('td-text').value);if(!TODO_FILE.test(file))throw Error('这个项目不能添加');OF.tf=file;if(await ovTodo({op:'add',file,text}))$('td-text')&&($('td-text').value='')}catch(e){toast(e.message)}}
function ovTodoEdit(id){const t=ovA(ovInv().todos).find(x=>x.id===id);if(!t)return;
 drawer('改待办 · '+(t.file||''),`<div style="display:grid;gap:10px;margin-top:12px"><label>内容（一行，最多 300 字）<input id="td-edit" maxlength="300" value="${esc(t.text)}" style="width:100%"></label><div class="row">${btn('保存',`ovTodoSave(${esc(JSON.stringify(id))})`,'primary')}${btn('取消','closeDrawer()')}<small>写回原文件（写前自动备份）。</small></div></div>`)}
async function ovTodoSave(id){try{const t=ovA(ovInv().todos).find(x=>x.id===id)||{},text=todoText($('td-edit').value);if(text===t.text){closeDrawer();return toast('没有改动')}if(await ovTodo({op:'edit',id,text}))closeDrawer()}catch(e){toast(e.message)}}

// ── 全站搜索：新块也进索引
function ovIndex2(r){const i=ovInv(),J=(...a)=>a.flat().filter(x=>x!==null&&x!==undefined).join(' ');
 for(const j of ovA(i.jobs))r.push({t:'后台任务',p:29,id:'job:'+(j.id||j.name||''),label:(j.name||j.id||'')+(j.machine?' · '+j.machine:''),text:J(j.id,j.name,j.machine,j.group,j.pushes,j.unit,j.script,j.toggle)});
 for(const c of ovA(ovO(i.push_channels).items))r.push({t:'推送通道',p:29,id:'',label:c.name,text:J(c.name)});
 for(const c of ovA(ovO(i.ci).runners))r.push({t:'编译机',p:32,id:'',label:c.name,text:J(c.name,c.machine,ovA(c.labels))});
 for(const s of ovA(i.sites))r.push({t:'站点',p:30,id:'site:'+(s.url||''),label:s.url,text:J(s.url,s.group,s.use,s.machine,s.vault,s.howto)});
 for(const p of ovA(i.project_machines))r.push({t:'项目',p:31,id:'pm:'+(p.project||''),label:p.project,text:J(p.project,p.repo,p.dev,p.prod,p.build,p.note)});
 for(const c of ovA(i.cloud_accounts))r.push({t:'云账号',p:23,id:'',label:J(c.provider,c.account),text:J(c.provider,c.account,c.vault,c.region,c.plan,c.note)});
 for(const k of ovA(i.ssh_keys))r.push({t:'公钥',p:23,id:'',label:k.name,text:J(k.name,k.type,k.fingerprint,ovA(k.machines),k.vault)});
 for(const x of ovA(ovO(i.routing).rules))r.push({t:'分流规则',p:25,id:'',label:x.name,text:J(x.name,x.match,x.target,x.note)});
 for(const x of ovA(ovO(i.routing).subs))r.push({t:'分流订阅',p:25,id:'',label:x.name,text:J(x.name,x.note)});
 for(const l of ovA(i.provider_links))r.push({t:'服务商链接',p:24,id:'',label:l.provider,text:J(l.provider,l.console,l.ticket,l.docs,l.vault)});
 for(const b of ovA(i.backups))r.push({t:'备份',p:27,id:'',label:J(b.what,b.machine?'· '+b.machine:''),text:J(b.what,b.machine,b.dest,b.detail)});
 for(const t of ovA(i.timers))r.push({t:'定时任务',p:28,id:'',label:J(t.unit,t.machine?'· '+t.machine:''),text:J(t.unit,t.desc,t.machine)});
 for(const t of ovA(i.todos))r.push({t:'待办',p:26,id:'',label:String(t.text||'').slice(0,60),text:J(t.file,t.section,t.text)});
 return r}

