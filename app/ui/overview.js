// ── 全貌：机器管理信息集中在这里（2026-12-27）。数据：__overview（root 定时写的脱敏清单副本 + 设备/探针实时），只含库条目名，不含任何钥匙。
const OVP=[19,20,25,21,22,23,24,26,27,28],OVHIDE=[8,9,10],OVMOVE={8:19,9:21,10:21};
const OF={q:'',open:'',hits:false,todo:'',done:false,tl:'',alerts:false};
let ov=null,ovPoll=null;
const ovOrd=j=>{const k=OVP.indexOf(j);return k<0?j:100+k};
async function loadOv(){try{ov=await api('__overview');render()}catch(e){toast(e.message)}}
const D=x=>(x===undefined||x===null||x===''||(Array.isArray(x)&&!x.length))?'—':esc(Array.isArray(x)?x.join('、'):x);
const ovInv=()=>(ov&&ov.inv)||{},ovDevs=()=>((ov&&ov.devices&&ov.devices.devices)||[]);
const ovDev=id=>ovDevs().find(d=>d.id===id)||{};
function ovMachines(){const m=ovInv().machines;if(Array.isArray(m)&&m.length)return m;return ovDevs().filter(d=>!d.retired).map(d=>({id:d.id,name:d.name,ips:d.ip?[d.ip]:[],provider:d.provider,kind:d.kind}))}
const isMcp=n=>/^MCP\//i.test(n)||/(^|\/)(machine-mcp|shell-mcp|mcp-bearer)$/i.test(n);
const isSsh=n=>/^SSH\//i.test(n)||/(^|\/)ssh(\/|$)/i.test(n)||/^服务器\/ssh\//.test(n);
const vNames=()=>((vault&&vault.items)||[]).map(i=>i.name).filter(Boolean);
const keyOf=m=>[m.id,m.name,...(m.aliases||[])].filter(Boolean).map(x=>String(x).toLowerCase());
function byPrefix(m,pre){return vNames().filter(n=>{const p=n.split('/');return p[0].toUpperCase()===pre&&p[1]&&keyOf(m).includes(p[1].toLowerCase())})}
const uniq=a=>[...new Set(a.filter(Boolean))];
function left2(n){if(n===null||n===undefined||n==='')return '—';n=+n;const c=n<=30?'var(--red)':'var(--muted)';return `<span style="color:${c};${n<=7?'font-weight:700':''}">${n<0?'已过期 '+(-n)+' 天':'剩 '+n+' 天'}</span>`}
function dot(ok,label){const c=ok===true?'var(--green,#3a9a4a)':ok===false?'var(--red)':'var(--muted)';return `<span style="display:inline-flex;align-items:center;gap:6px"><i style="width:8px;height:8px;border-radius:50%;background:${c};display:inline-block"></i>${esc(label)}</span>`}
function link(u,t){return u&&/^https:\/\//.test(u)?`<a href="${esc(u)}" target="_blank" rel="noopener" style="color:var(--lime)">${esc(t||u.replace(/^https:\/\//,''))} ↗</a>`:'—'}
function ovStamp(){const i=ovInv(),d=(ov&&ov.devices)||{};return `清单生成 ${D(i.generated)} · 副本 ${D(i.copied)} 北京 · 握手检查 ${d.generated?vtime(d.generated):'—'} · 探针 ${d.probe_at?vtime(d.probe_at):'—'}`}
function ovTop(){
 const i=ovInv(),al=i.alerts||[];
 return `<div class="panel" style="padding:14px 18px;margin-bottom:16px"><div class="row wrap" style="gap:10px"><input id="ovq" data-testid="ov-search" placeholder="搜机器名、别名、IP、域名、库条目名、节点…" value="${esc(OF.q)}" oninput="OF.q=this.value;OF.hits=true;render();const x=$('ovq');x.focus();x.setSelectionRange(x.value.length,x.value.length)" style="flex:1;min-width:240px">${btn(ovPoll?'刷新中…':'立即刷新','ovRefresh()','primary')}</div><div class="row wrap" style="gap:8px;margin-top:8px"><small data-testid="ov-stamp">${ovStamp()}</small>${al.length?btn(`值得留意 ${al.length}`,"OF.alerts=!OF.alerts;render()",'linky'):''}</div>${OF.alerts?`<div style="margin-top:8px;font-size:13px">${al.map(a=>'· '+esc(a)).join('<br>')}</div>`:''}${OF.q.trim()&&OF.hits?ovHits():''}${i.detail?`<p style="margin-top:8px;color:var(--orange)">${esc(i.detail)}</p>`:''}</div>`}
function ovIndex(){
 const r=[],i=ovInv();
 for(const m of ovMachines())r.push({t:'机器',p:19,id:m.id,label:m.name,text:[m.id,m.name,...(m.aliases||[]),...(m.ips||[]),...(m.domains||[]),...(m.vault_rel||[]),...(m.vault_ssh||[]),m.use,m.remark].join(' ')});
 for(const d of i.domains||[]){r.push({t:'域名',p:22,id:d.domain,label:d.domain,text:[d.domain,d.registrar,...(d.account||[])].join(' ')});for(const s of d.services||[])r.push({t:'子域名',p:22,id:d.domain,label:s.host+' → '+(s.machine||'—'),text:[s.host,s.machine,s.use].join(' ')})}
 for(const t of i.temp_domains||[])r.push({t:'临时域名',p:22,id:'temp',label:t.host+' → '+(t.machine||'—'),text:[t.host,t.ip,t.machine,t.use].join(' ')});
 for(const n of (i.subs&&i.subs.nodes)||[])r.push({t:'节点',p:25,id:'',label:n.name,text:[n.name,n.server,n.machine,n.type].join(' ')});
 for(const x of i.relays||[])r.push({t:'中转',p:20,id:'',label:`${x.from_machine||x.from_ip||'—'}:${x.from_port??'—'} → ${x.to_machine||x.to_host||'—'}:${x.to_port??'—'}`,text:Object.values(x).join(' ')});
 for(const n of vNames())r.push({t:'库条目',p:isMcp(n)||isSsh(n)?23:6,id:'',label:n,text:n});
 return r}
function ovHits(){const q=OF.q.trim().toLowerCase(),h=ovIndex().filter(x=>x.text.toLowerCase().includes(q)).slice(0,40);
 return `<div data-testid="ov-hits" style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px">${h.length?h.map(x=>`<button class="outline" style="margin:3px" onclick="ovGo(${x.p},${esc(JSON.stringify(x.id))})"><span class="tag">${x.t}</span>${esc(x.label)}</button>`).join(''):'<small>没找到</small>'}</div>`}
function ovGo(p,id){OF.open=id;OF.hits=false;jump(p);setTimeout(()=>{const e=document.querySelector(`[data-ovid="${CSS.escape(id||'')}"]`);if(e)e.scrollIntoView({block:'center'})},60)}
async function ovRefresh(){if(ovPoll)return;try{const j=await api('__overview/refresh',{});toast(j.detail||'已开始刷新');const g=ovInv().generated;let n=0;ovPoll=setInterval(async()=>{n++;try{ov=await api('__overview')}catch(e){}if(ovInv().generated!==g||n>=24){clearInterval(ovPoll);ovPoll=null;toast(ovInv().generated!==g?'清单已更新':'还没生成完，稍后再看')}render()},10000);render()}catch(e){toast(e.message)}}
function ovWrap(inner){if(!ov)return pending('读取中…');if(!ov.ok)return pending(esc(ov.detail||'全貌读不到。'));return ovTop()+inner}
function mcpCol(m,d){
 const br=m.bridges||[],vs=uniq([...((d.auto&&d.auto.vault&&d.auto.vault.mcp)||[]),...byPrefix(m,'MCP')]);
 const host=uniq([d.mcp,...br.map(b=>b.host)]);
 const ok=d.via==='MCP'?(d.state==='在线'):br.length?br.some(b=>b.ok):null;
 return `<div data-testid="col-mcp"><b>MCP</b><div class="kv"><small>桥地址</small><span>${D(host)}</span><small>库条目</small><span>${vs.length?vs.map(esc).join('<br>'):'<span style="color:var(--orange)">库里没有</span>'}</span><small>是否通</small><span>${dot(ok,d.via==='MCP'?(d.detail||d.state||'—')+(d.ms!=null?' · '+d.ms+' ms':''):br.length?br.map(b=>b.host.split('.')[0]+' '+(b.ok?'有响应':'不通')).join('；'):'没有桥')}</span></div></div>`}
function sshCol(m){
 const s=m.ssh||{},ip=(m.ips||[])[0]||'',vs=uniq([...(s.vault||[]),...(m.vault_ssh||[]),...byPrefix(m,'SSH')]);
 const addr=s.user||s.port?`${s.user||'?'}@${ip||'?'}:${s.port||22}`:'—';
 return `<div data-testid="col-ssh"><b>SSH</b><div class="kv"><small>地址</small><span>${esc(addr)}</span><small>库条目</small><span>${vs.length?vs.map(esc).join('<br>'):'—'}</span><small>连接示例</small><span>${s.cmd?`<code style="overflow-wrap:anywhere;font-size:12px">${esc(s.cmd)}</code>`:'—'}</span></div></div>`}
function machinePage(){
 const ms=ovMachines(),K=['服务器','本地电脑'];
 const card=m=>{const d=ovDev(m.id),o=OF.open===m.id,uses=d.uses||[];
  return `<div class="panel ovcard" data-ovid="${esc(m.id)}" data-testid="machine-card" style="padding:14px 18px;margin-bottom:14px;${o?'border-color:var(--lime)':''}"><div class="between"><div><h2>${esc(m.name)} <small>${esc(m.id)}${(m.aliases||[]).length?' · '+esc(m.aliases.join('、')):''}</small></h2><small>${D(m.provider)} · ${D(m.ips)} · ${D(m.sysconf)}</small></div><div class="row">${dot(m.online==='在线'?true:m.online==='掉线'?false:null,m.online||d.state||'—')}${btn('编辑',`ovEdit(${esc(JSON.stringify(m.id))})`)}</div></div>
  <div class="ovtwo">${mcpCol(m,d)}${sshCol(m)}</div>
  <div class="kv" style="margin-top:8px"><small>用途</small><span>${uses.length?uses.map(u=>{const [c,t]=usp(u);return '<b>'+esc(c)+'</b> '+esc(t)}).join('；'):D(m.use)}</span><small>备注</small><span>${D(d.note||m.remark)}</span><small>到期</small><span>${D(m.expiry||d.expiry)} ${left2(m.days_left)} · ${D(m.price||d.cost)}</span><small>服务商后台</small><span>${link(m.provider_url)}</span><small>实时</small><span>${d.probe?esc(live(d)):'—'} · ${D(m.traffic)}</span><small>节点</small><span>${D(m.nodes)}</span><small>中转</small><span>进 ${((m.relays_in||[]).length)} · 出 ${((m.relays_out||[]).length)} ${btn('看线路','jump(20)','linky')}</span><small>站点</small><span>${D(m.domains)}</span></div></div>`};
 return ovWrap(K.map(k=>{const xs=ms.filter(m=>(m.kind||'服务器')===k);return xs.length?`<h3 style="margin:6px 0 10px">${k}（${xs.length}）</h3>`+xs.map(card).join(''):''}).join('')+ovRetired())}
function ovRetired(){const r=ovInv().retired||[];return r.length?`<details class="panel" style="padding:12px 18px"><summary>已退役 / 转出（${r.length}）</summary><div style="font-size:13px;margin-top:8px">${r.map(x=>'· '+esc(x)).join('<br>')}</div></details>`:''}
function kumaFor(ip,port){const ms=(ov&&ov.devices&&ov.devices.monitors)||[];return ms.filter(k=>k.target&&(k.target===`${ip}:${port}`||(ip&&k.target.includes(ip)&&String(k.target).endsWith(':'+port))))}
function linePage(){
 const q=(OF.rl||'').trim().toLowerCase(),all=ovInv().relays||[],rs=all.filter(x=>!q||Object.values(x).join(' ').toLowerCase().includes(q)),ms=ovMachines();
 const rows=rs.map(x=>{const k=kumaFor(x.from_ip,x.from_port);return [`<span style="white-space:nowrap"><b>${D(x.from_machine)}</b><br><small>${D(x.from_ip)}</small>:${D(x.from_port)}</span>`,'→',`<span style="white-space:nowrap"><b>${D(x.to_machine)}</b><br><small>${D(x.to_host)}</small>:${D(x.to_port)}</span>`,D(x.proto),D(x.kind),D(x.service),x.active===false?dot(false,'停用'):x.active===true?dot(true,'在听'):'—',k.length?k.map(m=>dot(m.up,m.name)).join('<br>'):'<small>Kuma 没盯</small>']});
 const nodes=ms.filter(m=>(m.nodes||[]).length).map(m=>[`<b>${esc(m.name)}</b>`,D(m.nodes),`<small>${D(m.node_names)}</small>`,dot(m.online==='在线'?true:m.online==='掉线'?false:null,m.online||'—')]);
 return ovWrap(`<div class="panel"><div class="between"><h2>中转转发（谁的哪个端口 → 谁的哪个端口，${rs.length}/${all.length}）</h2><input placeholder="筛选机器、端口、服务" value="${esc(OF.rl||'')}" onchange="OF.rl=this.value;render()"></div>${table(['入口','','目标','协议','方式','服务','状态','Kuma'],rows,'清单里还没有中转数据（采集在补，字段 relays）')}</div><div class="panel" style="margin-top:16px"><div class="between"><h2>代理节点（各机监听）</h2>${btn('订阅与节点　›','jump(25)','linky')}</div>${table(['机器','协议:端口','节点名','机器状态'],nodes)}</div>`)}
function subPage(){
 const s=ovInv().subs||{},fs=s.files||[],ns=s.nodes||[];
 const dt=t=>t?new Date(t*1e3+8*36e5).toISOString().slice(0,10):'—';
 const frows=fs.map(f=>[`<b>${esc(f.file)}</b>${f.title?'<br><small>'+esc(f.title)+'</small>':''}`,D(f.nodes),f.total?`${GB(f.used)} / ${GB(f.total)}`:'—',dt(f.expire)]);
 const nrows=ns.map(n=>{const m=ovMachines().find(x=>x.name===n.machine);return [`${n.retired?'<span style="color:var(--red)">⚠ 指向已退役机器</span><br>':''}${esc(n.name)}`,D(n.type),`${esc(n.server)}:${D(n.port)}`,m?`<button class="linky" onclick="ovGo(19,${esc(JSON.stringify(m.id))})">${esc(m.name)}</button> ${dot(m.online==='在线'?true:m.online==='掉线'?false:null,m.online||'')}`:n.retired?'<span style="color:var(--red)">已退役</span>':'<small>没对上机器</small>',`<small>${D(n.files)}</small>`,(kumaFor(n.server,n.port).map(k=>dot(k.up,'Kuma')).join(' ')||'')+` ${btn('探针','jump(21)','linky')}`]});
 return ovWrap(s.error?pending('订阅读取失败：'+esc(s.error)):`<div class="panel"><div class="between"><h2>订阅文件（${fs.length}）</h2></div>${table(['订阅','节点数','用量/配额','到期'],frows)}</div><div class="panel" style="margin-top:16px"><div class="between"><h2>节点（${ns.length}，指向已退役 ${ns.filter(n=>n.retired).length}）</h2></div>${table(['节点','类型','服务器:端口','所属机器','出现在哪些订阅','状态'],nrows)}</div><p style="margin-top:8px"><small>只解析节点名、类型、地址、端口；订阅地址的私密路径、UUID、密码都不出页面。</small></p>`)}
function monPage(){
 const ds=ovDevs().filter(d=>d.probe),ms=[...((ov&&ov.devices&&ov.devices.monitors)||[])].sort((a,b)=>(a.up===b.up?0:a.up?1:-1));
 const prow=ds.map(d=>{const p=d.probe;return [`<b>${esc(d.name)}</b>`,dot(p.online,p.online?'在线':'离线'),p.online?Math.round(p.cpu||0)+'%':'—',p.online?pct(p.ram,p.ram_total):'—',p.online?pct(p.disk,p.disk_total):'—',`↑${GB(p.net_total_up)} ↓${GB(p.net_total_down)}`,p.time?vtime(p.time):'—']});
 const krow=ms.map(k=>[dot(k.up,k.up?'正常':'异常'),esc(k.name),`<small>${D(k.target)}</small>`,k.active?'':'<small>已暂停</small>',`<small>${esc(k.msg||'')}</small>`]);
 return ovWrap(`<div class="panel" style="padding:14px 18px"><div class="row wrap">${(ovInv().links||[]).map(l=>link(l.url,l.name)).join('')||'<small>链接未配置</small>'}</div><small>各自用自己的账号登录（库条目见「账号与凭据」）。</small></div><div class="panel" style="margin-top:16px"><div class="between"><h2>Komari（${ds.length} 台）</h2></div>${table(['机器','状态','CPU','内存','磁盘','累计流量','上报'],prow)}</div><div class="panel" style="margin-top:16px"><div class="between"><h2>Uptime Kuma（${ms.length} 项，异常 ${ms.filter(k=>!k.up).length}）</h2></div>${table(['状态','监测','目标','',''],krow)}</div>`)}
function domPage(){
 const i=ovInv(),ds=i.domains||[];
 const blk=d=>`<div class="panel" data-ovid="${esc(d.domain)}" style="margin-bottom:14px;${OF.open===d.domain?'border-color:var(--lime)':''}"><div class="between"><h2>${esc(d.domain)} <small>${D(d.registrar)} · 到期 ${D(d.expires)} ${left2(d.days_left)} · DNS ${D(d.dns_host)} · ${D(d.status)}</small></h2></div><small>账号条目：${D(d.account)}　NS：${D(d.ns)}${d.note?'　备注：'+esc(d.note):''}</small>${table(['子域名','机器','用途','证书到期'],(d.services||[]).map(s=>[esc(s.host),D(s.machine),D(s.use),s.cert?dot(s.cert.ok,s.cert.expires||'—'):'—']),'没有在用的子域名')}<details style="margin:6px 0 10px"><summary><small>DNS 记录 ${(d.records||[]).length} 条</small></summary>${table(['类型','名字','指向','机器','代理'],(d.records||[]).map(r=>[D(r.type),esc(r.name),esc(r.to),D(r.machine),r.proxied?'是':'否']))}</details></div>`;
 return ovWrap(ds.map(blk).join('')+`<div class="panel" data-ovid="temp"><div class="between"><h2>临时域名（sslip.io 等，${(i.temp_domains||[]).length}）</h2></div>${table(['主机名','IP','机器','用途'],(i.temp_domains||[]).map(t=>[esc(t.host),D(t.ip),D(t.machine),D(t.use)]))}</div>`)}
function credPage(){
 if(!vault)return ovWrap(pending('读取密码库目录…'));
 const ns=vNames(),ms=ovMachines(),i=ovInv();
 const seg=n=>(n.split('/')[1]||'').toLowerCase(),av=x=>{const a=ovDev(x.id).auto;return (a&&a.vault&&a.vault.mcp)||[]};
 const owner=n=>{const s=seg(n),tests=[x=>/^(MCP|SSH)\//i.test(n)&&keyOf(x).includes(s),x=>av(x).includes(n),x=>(x.bridges||[]).some(b=>b.host===s),x=>(x.ips||[]).some(ip=>s.includes(ip.replace(/\./g,'-'))),x=>(x.vault_ssh||[]).concat((x.ssh&&x.ssh.vault)||[]).includes(n),x=>(x.vault_rel||[]).includes(n)];for(const t of tests){const m=ms.find(t);if(m)return m.name}return '—'};
 const mcp=ns.filter(isMcp),ssh=ns.filter(isSsh);
 const other=uniq([...ms.flatMap(m=>m.vault_rel||[]),...(i.domains||[]).flatMap(d=>d.account||[]),...(i.providers||[]).flatMap(p=>p.vault||[])]).filter(n=>!isMcp(n)&&!isSsh(n));
 const t=(title,list)=>`<div class="panel" style="margin-top:16px"><div class="between"><h2>${title}（${list.length}）</h2>${btn('密码库　›','jump(6)','linky')}</div>${table(['库条目名','机器'],list.map(n=>[`<code style="overflow-wrap:anywhere">${esc(n)}</code>`,esc(owner(n))]))}</div>`;
 return ovWrap(t('MCP',mcp)+t('SSH',ssh)+t('其他（机器、域名、服务商相关）',other)+'<p style="margin-top:8px"><small>只列条目名；取值在服务器跑 secret &lt;条目名&gt;，或在密码库网页看。条目改名为「MCP/机器名」「SSH/机器名/用户」后自动归栏。</small></p>')}
function provPage(){
 const i=ovInv(),rows=[];
 for(const m of ovMachines())rows.push({n:m.name,k:'机器',p:m.provider,price:m.price,due:m.expiry,left:m.days_left,url:m.provider_url,id:m.id});
 for(const d of i.domains||[])rows.push({n:d.domain,k:'域名',p:d.registrar,price:'',due:d.expires,left:d.days_left,url:'',id:d.domain});
 for(const p of i.providers||[])for(const [no,s] of Object.entries(p.services||{})){const l=s.due?Math.round((Date.parse(s.due.slice(0,10)+'T00:00:00+08:00')-Date.parse(today()+'T00:00:00+08:00'))/864e5):null;rows.push({n:`${s.name||s.short} #${no}`,k:'服务商订单',p:p.provider,price:s.price!=null?'¥'+s.price+(s.auto?' · 自动续费':''):'',due:s.due,left:l,url:p.url,id:''})}
 rows.sort((a,b)=>(a.left??1e9)-(b.left??1e9));
 const prow=(i.providers||[]).map(p=>[`<b>${esc(p.provider)}</b>`,dot(p.state==='已通'?true:p.state==='需手动'?null:p.state==='已退役'?null:false,p.state||'—'),`<small>${esc(p.detail||'')}</small>`,link(p.url,'后台'),`<small>${D(p.vault)}</small>`]);
 return ovWrap(`<div class="panel"><div class="between"><h2>到期一览（${rows.length}，30 天内标红）</h2></div>${table(['名称','类型','服务商','价格','到期','剩余','后台'],rows.map(r=>[r.id?`<button class="linky" onclick="ovGo(${r.k==='域名'?22:19},${esc(JSON.stringify(r.id))})">${esc(r.n)}</button>`:esc(r.n),r.k,D(r.p),D(r.price),D(r.due),left2(r.left),link(r.url,'后台')]))}</div><div class="panel" style="margin-top:16px"><div class="between"><h2>服务商采集状态</h2></div>${table(['服务商','状态','说明','后台','库条目'],prow)}</div>`)}
function todoPage(){
 const ts=ovInv().todos;if(ts&&ts.error)return ovWrap(pending('待办读取失败：'+esc(ts.error)));
 const q=OF.todo.trim().toLowerCase(),all=(ts||[]).filter(t=>(OF.done||!t.done)&&(!q||(t.file+t.section+t.text).toLowerCase().includes(q)));
 const files=uniq(all.map(t=>t.file));
 return ovWrap(`<div class="panel" style="padding:14px 18px"><div class="row wrap"><input placeholder="筛选待办" value="${esc(OF.todo)}" onchange="OF.todo=this.value;render()" style="flex:1;min-width:200px"><label><input type="checkbox" ${OF.done?'checked':''} onchange="OF.done=this.checked;render()"> 显示已勾</label></div><small>来自服务器各项目私密说明和本次整理清单里的「- [ ]」行，只读；改在原文件改，下一轮自动跟上。共 ${(ts||[]).filter(t=>!t.done).length} 条未完成。</small></div>${files.map(f=>{const xs=all.filter(t=>t.file===f);return `<div class="panel" style="margin-top:14px"><div class="between"><h2>${esc(f)}（${xs.length}）</h2></div>${xs.map(t=>`<div class="item" style="min-height:0"><div><b style="font-weight:400">${t.done?'☑':'☐'} ${esc(t.text)}</b><small>${esc(t.section)} · 第 ${t.line} 行</small></div></div>`).join('')}</div>`}).join('')||pending('没有待办')}`)}
function timerRows(xs){return xs.map(t=>[esc(t.machine),`<b>${esc(t.unit)}</b><br><small>${esc(t.desc)}</small>`,D(t.next),D(t.last),t.result?dot(t.result==='success',t.result):'—'])}
function backupPage(){
 const ts=(ovInv().timers||[]);if(ts.error)return ovWrap(pending('读取失败'));
 const b=ts.filter(t=>t.backup);
 return ovWrap(`<div class="panel"><div class="between"><h2>备份任务（${b.length}）</h2></div>${table(['机器','任务','下次（北京）','上次（北京）','结果'],timerRows(b))}</div><p style="margin-top:8px"><small>密码库每天 16:00 北京备份到开发机（vault-backup-dev）；LLY 每晚异地备份到东京 AMD（lly-backup）。其他机器的备份清单待接入。</small></p>`)}
function timerPage(){
 const ts=(ovInv().timers||[]);if(ts.error)return ovWrap(pending('读取失败'));
 const q=OF.tl.trim().toLowerCase(),xs=ts.filter(t=>!q||(t.unit+t.desc).toLowerCase().includes(q));
 return ovWrap(`<div class="panel"><div class="between"><h2>定时任务（${xs.length}）</h2><input placeholder="筛选" value="${esc(OF.tl)}" onchange="OF.tl=this.value;render()"></div>${table(['机器','定时器','下次（北京）','上次（北京）','结果'],timerRows(xs))}</div><p style="margin-top:8px"><small>目前是新加坡 · LLY 本机的 systemd 定时器；其他机器待接入。</small></p>`)}
function ovEdit(id){
 const m=ovMachines().find(x=>x.id===id)||{},d=ovDev(id);
 drawer('编辑 · '+(m.name||id),`<div style="display:grid;gap:10px;margin-top:12px"><label>用途（一行一项，「类别｜用途」）<textarea id="oe-uses" rows="6" style="width:100%;font:inherit">${esc((d.uses||[]).join('\n'))}</textarea></label><label>备注<textarea id="oe-note" rows="3" style="width:100%;font:inherit">${esc(d.note||'')}</textarea></label><label>到期（2027-01-31）<input id="oe-expiry" value="${esc(d.expiry||'')}" style="width:100%"></label><label>服务商后台链接（https://…）<input id="oe-provider_url" value="${esc(m.provider_url||d.provider_url||'')}" style="width:100%"></label><div class="row">${btn('保存',`ovSave(${esc(JSON.stringify(id))})`,'primary')}${btn('取消','closeDrawer()')}<small>写回登记表（写前自动备份），清单下一轮自动跟上。</small></div></div>`)}
async function ovSave(id){
 const m=ovMachines().find(x=>x.id===id)||{},d=ovDev(id),ch=[];
 const uses=$('oe-uses').value.split('\n').map(x=>x.replace(/\s*\|\s*/,'｜').trim()).filter(Boolean);
 if(JSON.stringify(uses)!==JSON.stringify(d.uses||[]))ch.push(['uses',uses]);
 for(const [k,cur] of [['note',d.note||''],['expiry',d.expiry||''],['provider_url',m.provider_url||d.provider_url||'']]){const v=$('oe-'+k).value.trim();if(v!==cur)ch.push([k,v])}
 if(!ch.length){closeDrawer();return toast('没有改动')}
 try{for(const [field,value] of ch){const j=await api('__overview/edit',{id,field,value});if(!j.ok)throw Error(j.detail||'保存失败')}closeDrawer();toast('已保存 '+ch.length+' 项');ov=null;await loadOv()}catch(e){toast(e.message)}}
const ovViews={19:machinePage,20:linePage,21:monPage,22:domPage,23:credPage,24:provPage,25:subPage,26:todoPage,27:backupPage,28:timerPage};
