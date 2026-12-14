#!/usr/bin/env python3
"""机器全貌页生成器（Hark 2026-12-09）：template.html 里的 <!--A:名--> 换成服务器上的实时数据，变了才推到东京 A1。
用法：gen.py [--force] [--dry]   输出 /root/infra-page/out.html；推送前 A1 上留 index.auto-时间.bak.html（留最近 48 份）。"""
import urllib.parse
import os,re,sys,json,glob,html,subprocess,shlex,datetime as dt
D='/root/infra-page'; OPS='/root/ops'
BJ=dt.timezone(dt.timedelta(hours=8))
A1='ubuntu@@@IP_A1@@'; KEY='@@KEY_A1@@'
SSH=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',KEY,A1]
e=html.escape
def now(): return dt.datetime.now(BJ)
def bj(ts): return dt.datetime.fromtimestamp(ts,BJ).strftime('%Y-%m-%d %H:%M')

VAULT='https://mm.@@DOMAIN@@/#/vault?search='
def acct(x):
    a=e(x.get('acct') or '未登记')
    if x.get('vault'): return '<a class="va" href="%s%s" target="_blank" rel="noopener">%s<small>密码库：%s</small></a>'%(VAULT,urllib.parse.quote(x['vault']),a,e(x['vault']))
    if x.get('q'): return '<a class="va" href="%s%s" target="_blank" rel="noopener">%s<small class="vmiss">密码库搜「%s」· AI 看不到，可能在你个人库</small></a>'%(VAULT,urllib.parse.quote(x['q']),a,e(x['q']))
    return '%s<small class="vmiss">没登记</small>'%a
def expiry():
    ex=sorted(json.load(open(D+'/expiry.json',encoding='utf-8')),key=lambda x:x['due'] or '9999')
    r=['<table class="exp"><tr><th>项目</th><th>账号</th><th>IPv4</th><th>类型</th><th>价格</th><th>到期（北京）</th><th>剩余</th></tr>']
    for x in ex:
        r.append((('<tr data-d="%s">' if x['due'] else '<tr data-n="%s">')+'<td>%s</td><td class="acct">%s</td><td class="mono">%s</td><td>%s</td><td>%s</td><td>%s</td><td class="left"></td></tr>')%(e(x['due']),e(x['name']),acct(x),e(x.get('ip') or '—'),e(x['type']),e(x['price']),e(x['due'].replace('T',' ') or '无固定到期')+('<br><small style="color:var(--mute)">whois 自动核对 '+e(x['checked'][5:16])+'</small>' if x.get('checked') else '')))
    r=[s.replace('<td class="left"></td>','<td class="left">—</td>') if s.startswith('<tr data-n') else s for s in r]
    return ''.join(r)+'</table>',ex

QSHOW={1:1,2:2,3:1,4:1}  # 2026-12-11 用户定 1-2-1-1：一次只露 5 条
Q={1:('重要且紧急','先做'),2:('重要不紧急','排时间做'),3:('紧急不重要','交给项目 AI 顺手做'),4:('不重要不紧急','写进文档就行')}
def classify(t):
    if re.search(r'超时无进度|每次失败|一条都不触发|等用户批|修 main|生产机.*卡死',t): return 1
    if re.search(r'二开同步|fork-sync|全部失败|0/9',t): return 2
    if re.search(r'负责行|handoff/state|docs/handoff|合并顺序',t): return 3
    if re.search(r'教训|写进|写明|AGENTS|HANDOFF|README',t): return 4
    return 2
AUTO=[('renew','续费与到期',r'^续费$'),
 ('ops','运维与机器',r'^运维$'),
 ('fork','二开同步',r'二开同步|fork-sync|跟上游|上游镜像|CUSTOMIZATIONS'),
 ('ci','CI 与编译',r'ci\.yml|CI 流程|actions|Node 24|编译机|runs-on|windows-latest|buildx|hark-sync|Actions'),
 ('pr','PR 与合并',r'负责行|合并顺序|久置|超时无进度|合并授权|merge|待合并|修 main'),
 ('test','测试',r'测试|Playwright|pytest|fixture|vitest|data-testid|段错误'),
 ('dev','开发环境',r'worktree|钩子|pnpm|沙箱|cargo|rustup|开发机|旧路径|git user'),
 ('login','登录与发版',r'登录|选店|release|发版|签名|Cookie'),
 ('doc','交接与文档',r'handoff|HANDOFF|README|AGENTS|文档|教训|LESSONS')]
def autogroup(i):
    key=i['proj'] if i['proj'] in ('续费','运维') else (i['full'] or i['text'])
    for g,_,rx in AUTO:
        if re.search(rx,key): return g
    return 'other'
def short(t):
    s=re.sub(r'^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?( 北京)?\s*','',t)
    if '· ' in s[:40] : s=s.split('· ',1)[1]
    s=re.sub(r'^(（[^）]*）|转来|体检转来|北京)\s*[：:·]?\s*','',s)
    s=re.sub(r'^(转来（[^）]*）)\s*[：:·]?\s*','',s)
    for _ in range(2): s=re.sub(r'^(\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?( 北京)?|（[^）]*）|Hark/\w+)\s*[：:·]?\s*','',s)
    return s.strip()
def tasks(ex):
    items=[]
    for f in sorted(glob.glob(OPS+'/projects/*.md')):
        p=os.path.basename(f)[:-3]
        for l in open(f,encoding='utf-8'):
            m=re.match(r'\s*- \[( |x|X)\] (.*)',l)
            if not m: continue
            t=m.group(2).strip(); d=re.match(r'(\d{4}-\d{2}-\d{2})',t)
            items.append(dict(q=classify(t),proj=p,text=short(t),full=t,date=d.group(1) if d else '',you=bool(re.search(r'用户定|等用户|列给用户',t)),**({'fin':'正本已勾'} if m.group(1)!=' ' else {})))
    today=now().date()
    for x in ex:
        if not x.get('due'): continue
        due=dt.datetime.fromisoformat(x['due'][:16]).date(); n=(due-today).days
        if n<=30: items.append(dict(q=1 if n<=3 else 2,proj='续费',text='%s %s 到期'%(x['name'],x['due'][:10]),full='',date='',you=True,due=x['due'][:10],rdef='到期前 %s 天 10:00 自动推送'%('30/7/1/0' if x.get('type')=='域名' else '7/3/1/0')))
    for o in json.load(open(D+'/ops-tasks.json',encoding='utf-8')):
        items.append(dict(q=o['q'],proj='运维',text=o['text'],full='',date='',you=o.get('you',False),top=o.get('top',False),**({'due':o['due']} if o.get('due') else {})))
    import hashlib
    try: seen=json.load(open(D+'/seen.json',encoding='utf-8'))
    except Exception: seen={}
    stamp=now().strftime('%Y-%m-%d %H:%M'); new=0
    for i in items:
        i['id']=hashlib.sha1((i['proj']+'|'+(i['full'] or i['text'])).encode()).hexdigest()[:10]
        i['grp']=autogroup(i)
        if i['id'] not in seen:
            m=re.match(r'(\d{4}-\d{2}-\d{2})( \d{2}:\d{2})?',i['full'] or '')
            seen[i['id']]=(m.group(1)+(m.group(2) or '')) if m else stamp; new+=1
        i['added']=seen[i['id']]
    # 留底：出现过的任务都记进 tasks-history.json，正本里没了也不丢
    try: hist=json.load(open(D+'/tasks-history.json',encoding='utf-8'))
    except Exception: hist={}
    cur={i['id'] for i in items}
    for i in items:
        h=hist.setdefault(i['id'],dict(first=i['added']))
        h.update(proj=i['proj'],text=i['text'],full=i['full'],q=i['q'],grp=i['grp'],last=stamp,fin=i.get('fin',''))
        if i.get('fin') and not h.get('fin_at'): h['fin_at']=stamp
        if not i.get('fin'): h.pop('fin_at',None)
        h.pop('gone',None)
    for k,h in hist.items():
        if k in cur: continue
        h.setdefault('gone',stamp)
        items.append(dict(id=k,q=h.get('q',4),proj=h.get('proj',''),text=h.get('text',''),full=h.get('full',''),date='',you=False,grp=h.get('grp','other'),added=h.get('first',''),fin='已从%s移除'%('项目' if h.get('proj') not in ('续费','运维') else h.get('proj')),fin_at=h['gone']))
    for i in items:
        if i.get('fin')=='正本已勾': i['fin_at']=hist.get(i['id'],{}).get('fin_at','')
    try:
        _S=json.load(open(D+'/groups-state.json',encoding='utf-8'))
    except Exception: _S={}
    _s=_S.get('done',{}) or {}; _qs=_S.get('qset',{}) or {}  # 2026-12-13 页面手动设象限，优先于自动
    for i in items:
        i['qa']=i['q']
        if _qs.get(i['id']) in (1,2,3,4): i['q']=_qs[i['id']]; i['qman']=True
    for i in items:
        if not i.get('fin') and i['id'] in _s: i['fin']='页面标完成'; i['fin_at']=_s[i['id']]
    if '--dry' not in sys.argv:
        tmp=D+'/tasks-history.json.tmp'; json.dump(hist,open(tmp,'w',encoding='utf-8'),ensure_ascii=False,indent=0); os.replace(tmp,D+'/tasks-history.json')
    ALL=items; items=[i for i in items if not i.get('fin')]
    if new and '--dry' not in sys.argv:
        tmp=D+'/seen.json.tmp'; json.dump(seen,open(tmp,'w',encoding='utf-8'),ensure_ascii=False,indent=0); os.replace(tmp,D+'/seen.json')
    try:
        sys.path.insert(0,D); import ghmark; MK=ghmark.mark(items)
    except Exception as err: MK=None
    items.sort(key=lambda i:(i['q'],not i.get('top'),not i['you'],i['proj'],i['date']))
    TASKS[:]=items
    out=['<p class="meta" style="margin-bottom:14px">共 %d 条未完成（已完成和已移除的都留着，点「显示已完成」看）。从各项目 /root/ops/projects/&lt;项目&gt;.md 的待办（正本，在那里勾掉）、快到期和运维待定自动汇总；象限按关键词初分，点象限只看那一格。%s</p><div class="quad">'%(len(items),('<br>对照 GitHub：<b>%d</b> 条关联的 PR/议题已合并或关闭，可能已完成；%d 条部分完成；%d 条之后项目有新合并但这里没更新；%d 条超过 14 天没动。标记在每条下面，只是提醒，正本要在项目里勾掉。'%(MK['done'],MK['part'],MK['stale'],MK['old'])) if MK else '')]
    for q in (1,2,3,4):
        g=[i for i in items if i['q']==q]
        lis=''.join('<li title="%s">%s%s</li>'%(e(i['full'] or i['text']),e(i['proj']+'：'+i['text']),'<span class="you">等你定</span>' if i['you'] else '') for i in g[:QSHOW[q]])
        more='<li style="color:var(--mute)">还有 %d 条，在下面明细里按序号排</li>'%(len(g)-QSHOW[q]) if len(g)>QSHOW[q] else ''
        out.append('<div class="q q%d" data-q="%d"><h3>%s<b>%d</b></h3><div class="sub">%s</div><ul>%s%s</ul></div>'%(q,q,Q[q][0],len(g),Q[q][1],lis,more))
    out.append('</div><div class="tg-bar"><h3>明细 · 按标签</h3><span class="meta" id="tg-hint">点标签切换；任务拖到标签上换组，标签可拖动排序</span><span style="flex:1"></span><button class="tb" id="tg-man">管理标签</button><button class="tb" id="tg-reset" title="清掉手动换组和排序，全部按自动识别（编辑过的内容和截止时间保留）">恢复自动分组</button></div><div id="tg"></div>')
    data=dict(groups=[dict(id=g,name=n) for g,n,_ in AUTO]+[dict(id='other',name='其他')],
              tasks=[dict(id=i['id'],q=i['q'],qa=i.get('qa',i['q']),qm=bool(i.get('qman')),qn=Q[i['q']][0],proj=i['proj'],text=i['text'],full=i['full'] or i['text'],date=i['date'],you=i['you'],auto=i['grp'],added=i['added'],due=i.get('due',''),st=i.get('st',''),stk=i.get('stk',''),rdef=i.get('rdef',''),fin=i.get('fin',''),fin_at=i.get('fin_at','')) for i in items+[x for x in ALL if x.get('fin')]])
    try:
        if '--dry' not in sys.argv:
            _tmp=D+'/tasks.json.tmp'; json.dump([dict(id=i['id'],proj=i['proj'],text=i['text']) for i in items],open(_tmp,'w',encoding='utf-8'),ensure_ascii=False); os.replace(_tmp,D+'/tasks.json')
    except Exception: pass
    out.append('<script id="tasks-data" type="application/json">%s</script>'%json.dumps(data,ensure_ascii=False).replace('</','<\\/'))
    return ''.join(out)

def changelog():
    hs=[l[3:].strip() for l in open(OPS+'/CHANGELOG-private.md',encoding='utf-8') if l.startswith('## ')]
    return '<div class="note"><ul>'+''.join('<li>%s</li>'%e(x) for x in hs[::-1][:18])+'</ul></div>'

def wf_last():
    o=subprocess.run(['git','-C',OPS,'log','-1','--format=%ct%x09%s'],capture_output=True,text=True).stdout.strip()
    ts,s=o.split('\t',1); m=re.search(r'\(#(\d+)\)\s*$',s)
    return '%s 北京%s'%(bj(int(ts)),'，到 #'+m.group(1) if m else '')

def logtime(path,unit=None):
    if not os.path.exists(path): return '没找到日志'
    s=bj(os.path.getmtime(path))
    if unit:
        r=subprocess.run(['systemctl','show',unit,'-p','Result','--value'],capture_output=True,text=True).stdout.strip()
        if r and r!='success': s+=' <b style="color:#b91c1c">失败</b>'
    return s

AMD='ubuntu@@@IP_AMD@@'; AMDKEY='@@KEY_AMD@@'
RSTAT=r"""
import json,subprocess,datetime as dt,os,sys
units=json.loads(sys.stdin.read()); r={}
for u in units:
    p=['ActiveState','UnitFileState','LastTriggerUSec','NextElapseUSecRealtime','ActiveEnterTimestamp']
    o=subprocess.run(['systemctl','show',u,'-p',','.join(p)],capture_output=True,text=True).stdout
    r[u]=dict(l.split('=',1) for l in o.strip().splitlines() if '=' in l)
now=dt.datetime.utcnow()+dt.timedelta(hours=8); c={'wx_ok':0,'wx_fail':0,'nt_ok':0,'nt_fail':0,'sct_ok':0,'sct_fail':0}; last={}
for l in open(os.path.expanduser('~/notify/notify.log'),errors='replace'):
    try: t=dt.datetime.strptime(str(now.year)+'-'+l[1:15],'%Y-%m-%d %H:%M:%S')
    except Exception: continue
    k=None
    if ' wx fail' in l or 'wx retry' in l and ' fail' in l: k='wx_fail'
    elif ' wx ok' in l or 'wx retry' in l and ' ok' in l: k='wx_ok'
    elif ' ntfy ok' in l or 'wxalert' in l and l.rstrip().endswith('ok'): k='nt_ok'
    elif ' ntfy fail' in l: k='nt_fail'
    elif 'serverchan ok' in l: k='sct_ok'
    elif 'serverchan fail' in l: k='sct_fail'
    if k:
        last[k]=t.strftime('%m-%d %H:%M')
        if (now-t).total_seconds()<86400: c[k]+=1
try: ob=sum(1 for _ in open(os.path.expanduser('~/a1grab/outbox.jsonl')))
except Exception: ob=0
print(json.dumps({'units':r,'cnt':c,'last':last,'outbox':ob},ensure_ascii=False))
"""
def rstat(units):
    try:
        o=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15','-i',AMDKEY,AMD,'python3 -c '+shlex.quote(RSTAT)],input=json.dumps(units),capture_output=True,text=True,timeout=60).stdout
        return json.loads(o)
    except Exception: return None
def _t(s):
    if not s or s in ('n/a','0'): return '—'
    m=re.search(r'(\d{4}-\d\d-\d\d \d\d:\d\d)',s)
    if not m: return e(s)
    x=dt.datetime.strptime(m.group(1),'%Y-%m-%d %H:%M')
    if 'UTC' in s: x=x+dt.timedelta(hours=8)
    return x.strftime('%m-%d %H:%M')
def reminders():
    PD.clear()
    R=json.load(open(D+'/reminders.json',encoding='utf-8'))
    S=rstat([i['unit'] for i in R['items'] if not i.get('host')]) or {}
    U=S.get('units',{})
    for i in R['items']:
        if i.get('host')=='慈云':
            o=subprocess.run(['systemctl','show',i['unit'],'-p','ActiveState,LastTriggerUSec,NextElapseUSecRealtime'],capture_output=True,text=True).stdout
            U[i['unit']]=dict(l.split('=',1) for l in o.strip().splitlines() if '=' in l); c=S.get('cnt'); L=S.get('last',{})
    RU.clear(); RU.update(U); RS['cnt']=c if 'c' in dir() else None
    if c:
        bad=c['wx_ok']==0 and c['nt_ok']==0 and c['sct_ok']==0 and (c['wx_fail'] or c['sct_fail'] or c['nt_fail'])
        wxbad=c['wx_fail']>0 and c['wx_ok']==0
        tt='⚠ 手机现在收不到推送' if bad else ('推送能收到，但微信不通（走 ntfy）' if wxbad else '推送通道正常')
        h=('<div class="rmh%s"><b>%s</b><span>近 24 小时：微信成功 %d、失败 %d；ntfy 成功 %d、失败 %d；Server酱 成功 %d、失败 %d；待发箱 %d 条。最近一次成功：微信 %s，ntfy %s。</span></div>'
           %(' bad' if (bad or wxbad) else '',tt,c['wx_ok'],c['wx_fail'],c['nt_ok'],c['nt_fail'],c['sct_ok'],c['sct_fail'],S.get('outbox',0),L.get('wx_ok','—'),L.get('nt_ok','—')))
    else: h='<div class="rmh bad"><b>读不到东京 AMD 的推送状态</b><span>这次生成没连上，下个小时再试。</span></div>'
    out=['<p class="meta">机器：%s。%s</p>'%(e(R['machine']),e(R['chain']))]
    rows={}
    def put(key,html): rows.setdefault(key,[]).append(html)
    cats=[]
    for i in R['items']:
        if i['cat'] not in cats: cats.append(i['cat'])
    for ct in cats:
        out.append('<h3 class="rmc">%s</h3>'%e(ct))
        for i in [x for x in R['items'] if x['cat']==ct]:
            u=U.get(i['unit'],{}); a=u.get('ActiveState','')
            tm=i['unit'].endswith('.timer')
            on=(a=='active') if tm or i['kind']!='一次性' else a=='active'
            st='<span class="tag t-busy">在跑</span>' if on else ('<span class="tag t-idle">%s</span>'%e(a or '未知'))
            lastrun=_t(u.get('LastTriggerUSec')) if tm else _t(u.get('ActiveEnterTimestamp'))
            nxt=_t(u.get('NextElapseUSecRealtime')) if tm else '常驻'
            one=['<details class="rm"><summary><span class="rmn">%s</span>%s<span class="rmf">%s</span></summary><dl>'%(e(i['name']),st,e(i['freq']))]
            where=(('慈云 香港 · @@IP_CIYUN@@') if i.get('host')=='慈云' else R['machine'])
            facts=(('什么时候推',e(i['when'])),('多久一次',e(i['freq'])),('跑在哪',e(where)+'<br><code>'+e(i['unit'])+'</code>（'+e(i['kind'])+'）'),('上次运行',lastrun if tm else '启动于 '+lastrun),('下次运行',nxt),('怎么开关',e(i['ctl'])),('脚本','<code>'+e(i['script'])+'</code>'))
            for k,v in facts:
                if k=='多久一次': continue
                one.append('<dt>%s</dt><dd>%s</dd>'%(k,v))
            one.append('</dl></details>')
            pid='p%d'%len(PD)
            PD.append('<template id="%s"><h3>%s</h3><p class="dw-st %s">%s</p><p class="dw-what">%s</p><dl>%s</dl></template>'%(pid,e(i['name']),'on' if on else 'off','在跑' if on else e(a or '状态未知'),e(i['what']),''.join('<dt>%s</dt><dd>%s</dd>'%(k,v) for k,v in facts)))
            nx=('下次 '+nxt) if tm and nxt and nxt!='—' else ('常驻' if not tm else '')
            line='<button type="button" class="pl" data-p="%s"><i class="pd %s"></i><span class="pn">%s</span><span class="pf">%s</span><span class="px">%s</span></button>'%(pid,'on' if on else 'off',e(i['name']),e(i['freq']),e(nx))
            out.extend(one); put(RMROW.get(i['unit'],RMROW.get(i['cat'],'push')),line)
    out.append('<h3 class="rmc">别的机器</h3>')
    for x in R['elsewhere']:
        one='<details class="rm"><summary><span class="rmn">%s</span><span class="rmf">%s</span></summary><dl><dt>情况</dt><dd>%s</dd></dl></details>'%(e(x['name']),e(x['where']),e(x['detail']))
        out.append(one)
        pid='p%d'%len(PD); warn='无' in x['detail'] and '通知方式' in x['detail']
        PD.append('<template id="%s"><h3>%s</h3><p class="dw-st %s">%s</p><p class="dw-what">%s</p><dl><dt>在哪</dt><dd>%s</dd></dl></template>'%(pid,e(x['name']),'off' if warn else 'on','没接通知，不会推' if warn else '在跑',e(x['detail']),e(x['where'])))
        put('push' if 'ntfy' in x['name'] else 'machine','<button type="button" class="pl" data-p="%s"><i class="pd %s"></i><span class="pn">%s</span><span class="pf">%s</span><span class="px"></span></button>'%(pid,'off' if warn else 'on',e(x['name']),'没接通知' if warn else '慈云'))
    out.append('<p class="meta" style="margin-top:12px">已停用：%s。其余机器（慈云、东京 A1、干杯云 5 台）扫过，没有微信或 Server酱 推送任务（2026-12-10 16:20 北京）。</p>'%e(R['stopped']))
    STOPPED[0]=e(R['stopped'])
    blk={}
    for k in RMKEYS:
        L=rows.get(k,[])
        blk['rm_'+k]='<div class="pls">%s</div>'%''.join(L) if L else ''
    blk['rm_drawer']=''.join(PD)
    blk['rm_stopped']=STOPPED[0]
    return h,''.join(out),blk

# 提醒明细 → 工作流程哪一行（先按 unit，再按分类，都没对上进「推送本身」）
PD=[];STOPPED=['']
RMKEYS=['stock','ip','forum','expiry','machine','push']
RMROW={'补货与抢机':'stock','线路与 IP':'ip','论坛':'forum','续费到期':'expiry','机器异常':'machine','推送通道':'push','wxwatch.timer':'push'}

HOSTN={'cy':'<span class="m m-cy">慈云</span>','amd':'<span class="m m-amd">东京 AMD</span>','a1':'<span class="m m-a1">东京 A1</span>','win':'<span class="m m-win">Windows</span>','gb':'<span class="m m-gb">干杯云</span>','':'—'}
def _code(u):
    try: return subprocess.run(['curl','-s','-o','/dev/null','-m','6','-w','%{http_code}',u],capture_output=True,text=True,timeout=10).stdout.strip() or '000'
    except Exception: return '000'
def sites():
    import concurrent.futures as cf
    S=json.load(open(D+'/sites.json',encoding='utf-8'))
    with cf.ThreadPoolExecutor(12) as ex: codes=list(ex.map(_code,[s['url'] for s in S]))
    out=[];groups=[]
    for s in S:
        if s['g'] not in groups: groups.append(s['g'])
    for gname in groups:
        out.append('<h3 class="rmc">%s</h3><div class="tbl"><table><tr><th>网址</th><th>干什么</th><th>在哪台</th><th>登录（密码库条目）</th><th>状态</th></tr>'%e(gname))
        for s,c in zip(S,codes):
            if s['g']!=gname: continue
            ok=c!='000' and int(c)<500
            stt='<span class="st-ok">能打开</span>' if ok else '<span class="st-bad">打不开</span>'
            if c in ('401','403'): stt='<span class="st-ok">要登录</span>'
            name=s['url'].replace('https://','')
            al=('<div class="meta" style="margin:2px 0 0">%s</div>'%e(s['alias'])) if s.get('alias') else ''
            kit=('<div class="meta" style="margin:4px 0 0">配套：%s</div>'%' · '.join('<a href="%s" target="_blank" rel="noopener">%s</a>'%(e(k['url']),e(k['name'])) for k in s['kit'])) if s.get('kit') else ''
            how=('<details style="margin-top:4px"><summary class="meta" style="cursor:pointer">怎么用</summary><ol style="margin:6px 0 0 18px;padding:0;font-size:13px;line-height:1.6">%s</ol></details>'%''.join('<li>%s</li>'%e(x) for x in s['how'])) if s.get('how') else ''
            how+=''.join('<details style="margin-top:4px"><summary class="meta" style="cursor:pointer">%s</summary><ol style="margin:6px 0 0 18px;padding:0;font-size:13px;line-height:1.6">%s</ol></details>'%(e(g['title']),''.join('<li>%s</li>'%e(i) for i in g['items'])) for g in s.get('steps',[]))
            out.append('<tr><td><a href="%s" target="_blank" rel="noopener"><b>%s</b></a>%s</td><td>%s%s%s</td><td>%s</td><td style="font-size:13px">%s</td><td>%s</td></tr>'%(e(s['url']),e(name),al,e(s['what']),kit,how,HOSTN.get(s['host'],'—'),e(s['login']) or '不用',stt))
        out.append('</table></div>')
    return ''.join(out)

# ===== 桌面数据（2026-12-10）：网页和以后的桌面端读同一份 board.json =====
TASKS=[]; RU={}; RS={}
def _dtv(s):
    if not s or s in ('n/a','0'): return None
    m=re.search(r'(\d{4}-\d\d-\d\d \d\d:\d\d)',s)
    if not m: return None
    x=dt.datetime.strptime(m.group(1),'%Y-%m-%d %H:%M')
    if 'UTC' in s: x=x+dt.timedelta(hours=8)
    return x
# 每天到点的自动事（unit, 时间文字, 排序用时刻, 标题）
SCHED=[('stockwatch.service','09:00','09:00','补货日汇总推送','auto'),
       ('nsdaily@8.timer','09:00 起随机','09:01','出机帖留档 + 新帖（8号线）','auto'),
       ('nsdaily@6.timer','09:00 起随机','09:02','出机帖留档 + 新帖（6号线）','auto'),
       ('nsign.timer','09:00–22:00','09:03','NodeSeek 签到','window'),
       ('expiry-remind.timer','10:00','10:00','快到期提醒（机器 + 域名）','auto')]
LIB=[('vault','密码库','Vaultwarden 和条目说明'),('kb','知识库','东京 AMD 上的笔记库'),('materials','资料库','收集来的资料'),
     ('files','文件库',''),('repos','代码仓库','GitHub 上的项目'),('backups','备份','每晚备份和最近一次'),('hotspots','热点','收集的热点')]
def board():
    today=now().date(); R=json.load(open(D+'/reminders.json',encoding='utf-8')); byu={i['unit']:i for i in R['items']}
    sch=[]; up=[]
    for u,tt,k,title,kd in SCHED:
        x=RU.get(u,{}); last=_dtv(x.get('LastTriggerUSec')); nxt=_dtv(x.get('NextElapseUSecRealtime'))
        done=bool(last and last.date()==today) if u.endswith('.timer') else None
        at=(last.strftime('%H:%M') if done else (nxt.strftime('%H:%M') if nxt and nxt.date()==today else ''))
        sch.append(dict(id=u,time=tt,sort=k,title=title,kind=kd,done=done,at=at,ok=x.get('ActiveState','')=='active'))
    for i in R['items']:
        if i['kind']=='一次性':
            m=re.match(r'(\d{4}-\d\d-\d\d) (\d\d:\d\d)',i['freq'])
            if m and m.group(1)>today.isoformat(): up.append(dict(id=i['unit'],date=m.group(1),time=m.group(2),title=i['name'],kind='once'))
            if m and m.group(1)==today.isoformat(): sch.append(dict(id=i['unit'],time=m.group(2),sort=m.group(2),title=i['name'],kind='once',done=None,at='',ok=True))
    try: man=json.load(open(D+'/daily.json',encoding='utf-8'))
    except Exception: man=[]
    for m in man: sch.append(dict(id='d:'+m['title'],time=m.get('time',''),sort=m.get('time','99'),title=m['title'],kind=m.get('kind','manual'),done=None,at='',ok=True))
    # 方向与自问（2026-12-10）：每日杠杆进日程当「我做」，6 个自问当「叫我」，答了算做完
    LDIR=D+'/life'
    def _jl(p,d):
        try: return json.load(open(p,encoding='utf-8'))
        except Exception: return d
    dr=_jl(LDIR+'/direction.json',{}); QS=_jl(LDIR+'/questions.json',[]); ans=_jl(LDIR+'/reflect/%s.json'%today.isoformat(),{})
    for j,lv in enumerate([x.strip(' -•\t') for x in str(dr.get('levers','')).splitlines() if x.strip()][:3]):
        sch.append(dict(id='lever:%d'%j,time='今天',sort='08:%02d'%j,title=lv,kind='manual',done=None,at='',ok=True,href='#direction'))
    for q in QS:
        sch.append(dict(id='reflect:'+q['slot'],time=q['slot'],sort=q['slot'],title='自问：'+q['q'],kind='remind',done=(q['slot'] in ans) or None,at='',ok=True,href='#reflect'))
    sch.sort(key=lambda s:s['sort'])
    direction={k:dr.get(k,'') for k in ('anti','vision','year','month','levers','rules','saved')}
    tasks=[dict(id=i['id'],q=i['q'],qn=Q[i['q']][0],title=i['text'],proj=i['proj'],you=i['you'],due=i.get('due','')) for i in TASKS]
    bg=[]
    for i in R['items']:
        if i['kind']=='一次性' or i['unit'] in [s[0] for s in SCHED if s[0]!='stockwatch.service']: continue
        x=RU.get(i['unit'],{}); a=x.get('ActiveState','')
        trig=i['kind']=='随推送触发'
        bg.append(dict(id=i['unit'],title=i['name'],freq='随推送触发' if trig else i['freq'],cat=i['cat'],ok=trig or a=='active',state=a or '未知'))
    for x in R['elsewhere']:
        warn='通知方式' in x['detail'] and '无' in x['detail']
        bg.append(dict(id=x['name'],title=x['name'],freq='慈云',cat='别处',ok=not warn,state='没接通知' if warn else 'active'))
    c=RS.get('cnt')
    push=dict(ok=bool(c and (c['wx_ok'] or c['nt_ok'] or c['sct_ok'])),wx=bool(c and c['wx_ok']),detail=('微信 %d/%d，ntfy %d/%d，Server酱 %d/%d（成功/失败，近 24 小时）'%(c['wx_ok'],c['wx_fail'],c['nt_ok'],c['nt_fail'],c['sct_ok'],c['sct_fail'])) if c else '读不到')
    lib=[dict(id=k,title=t,desc=d,href='#'+k if k!='files' else '',ready=k not in ('files','hotspots')) for k,t,d in LIB]
    return dict(version=1,generated=now().strftime('%Y-%m-%d %H:%M'),tz='Asia/Shanghai',schedule=sch,upcoming=sorted(up,key=lambda x:(x['date'],x['time'])),tasks=tasks,background=bg,push=push,library=lib,manual_count=len(man)+len([1 for x in sch if x['id'].startswith('lever:')]),direction=direction,reflect=dict(today=today.isoformat(),answered=len(ans),total=len(QS)))

def build():
    t=open(D+'/template.html',encoding='utf-8').read()
    ex_html,ex=expiry()
    rm_h,rm_list,rm_blk=reminders()
    v=dict(sites=sites(),rm_health=rm_h,when=now().strftime('%Y-%m-%d %H:%M 北京'),expiry=ex_html,tasks=tasks(ex),changelog=changelog(),wf_last=e(wf_last()),
      bk_selfhost=logtime('/var/log/selfhost-backup.log'),bk_vw=logtime('/var/log/vaultwarden-backup.log'),
      bk_ciyun=logtime('/var/log/ciyun-backup.log','ciyun-backup.service'),bk_oci=logtime('/var/log/oci-backup.log','oci-backup.service'),
      bk_kb=logtime('/var/log/kb-backup.log'),**rm_blk)
    try:
        sys.path.insert(0,D); import flowgen; v['wfflow']=flowgen.block()
    except Exception as err: v['wfflow']='<div class="wfc2-stale">流程图读取失败：%s</div>'%e(str(err)[:120])
    try:
        import wfgen; v['wfrules']=wfgen.workflow(); v['wfci']=wfgen.ci()
    except Exception as err: v['wfrules']=v['wfci']='<div class="wfc2-stale">读取规则原文失败：%s</div>'%e(str(err)[:120])
    try:
        _S=json.load(open(os.path.join(D,'sites.json'),encoding='utf-8')); _L=_S if isinstance(_S,list) else _S.get('sites',[])
        _n=[x for x in _L if 'ntfy' in x.get('url','') and x.get('kit')][0]
        _k=''.join('<a href="%s" target="_blank" rel="noopener">%s</a>'%(e(k['url']),e(k['name'])) for k in _n['kit'])
        _h=''.join('<li>%s</li>'%e(x) for x in _n.get('how',[]))
        _st=''.join('<h4 style="margin:14px 0 2px;font-size:15px">%s</h4><ol>%s</ol>'%(e(g['title']),''.join('<li>%s</li>'%e(i) for i in g['items'])) for g in _n.get('steps',[]))
        v['rm_recv']='<div class="rcv"><h3>手机、电脑怎么收推送</h3><p class="meta">推送先走微信机器人，失败了走 ntfy。装好 ntfy 就不会漏。账号密码在密码库：%s</p><div class="kits">%s</div>%s<h4 style="margin:14px 0 2px;font-size:15px">其他说明</h4><ol>%s</ol></div>'%(e(_n.get('login','')),_k,_st,_h)
    except Exception as err: v['rm_recv']=''
    B=board(); json.dump(B,open(D+'/board.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
    v['board']='<script id="board-data" type="application/json">%s</script>'%json.dumps(B,ensure_ascii=False).replace('</','<\\/')
    for k,x in v.items():
        try: t=t.replace('<!--A:%s-->'%k,x)
        except Exception as err: t=t.replace('<!--A:%s-->'%k,'（读取失败）')
    left=re.findall(r'<!--A:\w+-->',t)
    if left: raise SystemExit('有占位没填：%s'%left)
    return t

def themed(t):
    # 全球雷达（pulse）深色主题：theme/enabled 存在才套；删掉它即回到原样（2026-12-12 用户同意）
    p=D+'/theme'
    if not os.path.exists(p+'/enabled'): return t
    try:
        sys.path.insert(0,p); import theme as TH; TH.INLINE=True; return TH.theme(t)
    except Exception as err:
        print('主题失败，按原样输出：',err); return t

def main():
    force='--force' in sys.argv; dry='--dry' in sys.argv
    t=themed(build()); open(D+'/out.html','w',encoding='utf-8').write(t)
    body=lambda s:re.sub(r'<div class="when">.*?</div>','',s)
    last=D+'/last-pushed.html'
    if not force and os.path.exists(last) and body(open(last,encoding='utf-8').read())==body(t):
        print('没变化，不推送'); return
    if dry: print('dry：已生成 out.html'); return
    ts=now().strftime('%Y%m%d-%H%M%S')
    subprocess.run(SSH+['cd /home/ubuntu/infra-page && cp index.html index.auto-%s.bak.html && ls -1t index.auto-*.bak.html | tail -n +49 | xargs -r rm -f'%ts],check=True,timeout=60)
    subprocess.run(['scp','-q','-o','BatchMode=yes','-i',KEY,D+'/out.html',A1+':/home/ubuntu/infra-page/index.html.new'],check=True,timeout=60)
    subprocess.run(['scp','-q','-o','BatchMode=yes','-i',KEY,D+'/board.json',A1+':/home/ubuntu/infra-page/board.json'],check=True,timeout=60)
    subprocess.run(SSH+['mv /home/ubuntu/infra-page/index.html.new /home/ubuntu/infra-page/index.html'],check=True,timeout=60)
    open(last,'w',encoding='utf-8').write(t); print('已推送，备份 index.auto-%s.bak.html'%ts)
if __name__=='__main__': main()
