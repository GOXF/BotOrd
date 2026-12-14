#!/usr/bin/env python3
"""页面后端（127.0.0.1:18795）：
登录：GET/POST /__login 登录页，/__logout 退出，/__auth/check 给 Caddy forward_auth 用（认签名 Cookie，也认 Basic 头给脚本用）；
账号和 bcrypt 哈希在 /root/infra-page/auth.json（600），改 ver 可让所有已登录失效；同一 IP 15 分钟错 5 次锁 15 分钟。
POST /__refresh 跑 gen.py --force（20 秒内只跑一次）；
GET/POST /__tasks/state 读写任务分组（自定义分组、手动移动、排序），存 /root/infra-page/groups-state.json，写前留上一份 .prev。
2026-12-10 方向与自问（Dan Koe 一日协议）：GET /__life/state 读方向+近 14 天自问+最近 5 份三天分析；
POST /__life/direction 存 life/direction.json（留 .prev）；POST /__life/reflect {date,slot,a} 存 life/reflect/日期.json。"""
import json,os,subprocess,threading,time,hmac,hashlib,base64,secrets,html,urllib.parse
import bcrypt
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
D='/root/infra-page'; ST=D+'/groups-state.json'
L=threading.Lock(); W=threading.Lock(); last=[0.0]
LD=D+'/life'
DK=('anti','vision','year','month','levers','rules')
def jl(p,d):
    try: return json.load(open(p,encoding='utf-8'))
    except Exception: return d
def jw(p,o):
    os.makedirs(os.path.dirname(p),exist_ok=True)
    if os.path.exists(p): os.replace(p,p+'.prev')
    t=p+'.tmp'; json.dump(o,open(t,'w',encoding='utf-8'),ensure_ascii=False,indent=1); os.replace(t,p)
def bj(): return time.strftime('%Y-%m-%d %H:%M',time.gmtime(time.time()+8*3600))
def life():
    import glob
    rf={}
    for f in sorted(glob.glob(LD+'/reflect/*.json'))[-14:]: rf[os.path.basename(f)[:10]]=jl(f,{})
    an=[]
    for f in sorted(glob.glob(LD+'/analysis/*.md'))[-5:]: an.append({'date':os.path.basename(f)[:10],'text':open(f,encoding='utf-8').read()[:20000]})
    return {'direction':jl(LD+'/direction.json',{}),'reflect':rf,'analysis':an[::-1],'questions':jl(LD+'/questions.json',[])}
def load():
    try: return json.load(open(ST,encoding='utf-8'))
    except Exception: return {'groups':[],'assign':{},'order':{},'names':{}}

A=json.load(open(D+'/auth.json',encoding='utf-8'))
KEY=A['key'].encode(); DAYS=30; FAIL={}; BOK={}; FL=threading.Lock()
def b64(b): return base64.urlsafe_b64encode(b).decode().rstrip('=')
def mk(u):
    p=b64(json.dumps([u,int(time.time())+DAYS*86400,A.get('ver',1)]).encode())
    return p+'.'+b64(hmac.new(KEY,p.encode(),hashlib.sha256).digest())
def ok_cookie(c):
    try:
        p,sg=c.split('.',1)
        if not hmac.compare_digest(sg,b64(hmac.new(KEY,p.encode(),hashlib.sha256).digest())): return False
        u,exp,v=json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))
        return u==A['user'] and exp>time.time() and v==A.get('ver',1)
    except Exception: return False
def ok_pw(u,pw): return hmac.compare_digest(u,A['user']) and bcrypt.checkpw(pw.encode(),A['hash'].encode())
def ok_basic(h):
    if not h.startswith('Basic '): return False
    k=hashlib.sha256(h.encode()).hexdigest()
    if BOK.get(k,0)>time.time(): return True
    try: u,pw=base64.b64decode(h[6:]).decode().split(':',1)
    except Exception: return False
    if ok_pw(u,pw): BOK[k]=time.time()+600; return True
    return False
def ip(h): return (h.get('X-Forwarded-For') or '').split(',')[-1].strip() or '?'
def locked(i):
    with FL:
        t=[x for x in FAIL.get(i,[]) if x>time.time()-900]; FAIL[i]=t; return len(t)>=5
def fail(i):
    with FL: FAIL.setdefault(i,[]).append(time.time())
def safe(n): return n if n.startswith('/') and not n.startswith('//') and not n.startswith('/__login') else '/'
PAGE=open(D+'/login.html',encoding='utf-8').read()
class H(BaseHTTPRequestHandler):
    def _j(self,c,o):
        b=json.dumps(o,ensure_ascii=False).encode(); self.send_response(c)
        self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def cookie(self):
        for part in (self.headers.get('Cookie') or '').split(';'):
            k,_,v=part.strip().partition('=')
            if k=='ops_s': return v
        return ''
    def authed(self): return ok_cookie(self.cookie()) or ok_basic(self.headers.get('Authorization') or '')
    def page(self,err='',nxt='/',code=200):
        b=PAGE.replace('{{ERR}}',html.escape(err)).replace('{{ERRCLS}}','show' if err else '').replace('{{NEXT}}',html.escape(nxt)).replace('{{USER}}',html.escape(A['user'])).encode()
        self.send_response(code); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def go(self,loc,cookie=None):
        self.send_response(302); self.send_header('Location',loc); self.send_header('Cache-Control','no-store')
        if cookie is not None: self.send_header('Set-Cookie','ops_s=%s; Path=/; Max-Age=%d; HttpOnly; Secure; SameSite=Lax'%(cookie,DAYS*86400 if cookie else 0))
        self.send_header('Content-Length','0'); self.end_headers()
    def do_GET(self):
        u=urllib.parse.urlsplit(self.path)
        if u.path=='/__auth/check':
            if self.authed(): self.send_response(200); self.send_header('Content-Length','0'); self.end_headers(); return
            f=self.headers.get('X-Forwarded-Uri') or '/'
            if f.startswith('/__'): return self._j(401,{'ok':False,'msg':'登录已过期，请刷新页面重新登录'})
            return self.go('/__login?next='+urllib.parse.quote(safe(f)))
        if u.path=='/__login':
            n=safe(urllib.parse.parse_qs(u.query).get('next',['/'])[0])
            if ok_cookie(self.cookie()): return self.go(n)
            return self.page('',n)
        if u.path=='/__logout': return self.go('/__login',cookie='')
        if self.path=='/__tasks/state': return self._j(200,load())
        if self.path=='/__life/state': return self._j(200,life())
        if self.path=='/__ci/state':
            try: return self._j(200,json.load(open(D+'/ci-state.json')))
            except Exception: return self._j(503,{'jobs':[],'machines':[],'at':0,'err':'还没有排队数据'})
        self._j(404,{'ok':False})
    def do_POST(self):
        if self.path=='/__gh/hook':  # 2026-12-12 GitHub 推送触发：验签后记下仓库，watch.py 2 秒内接手
            n=int(self.headers.get('Content-Length') or 0)
            if n<=0 or n>5000000: return self._j(413,{'ok':False})
            b=self.rfile.read(n)
            try: sec=open('/root/keys/gh-webhook-secret').read().strip().encode()
            except Exception: return self._j(503,{'ok':False})
            sig='sha256='+hmac.new(sec,b,hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig,self.headers.get('X-Hub-Signature-256','')): return self._j(401,{'ok':False})
            ev=self.headers.get('X-GitHub-Event','')
            if ev=='ping': return self._j(200,{'ok':True,'msg':'pong'})
            if ev=='pull_request':  # 2026-12-12 合并后自动勾待办（todo_close.py 后台跑，不挡响应）
                try:
                    import tempfile; fd,tp=tempfile.mkstemp(prefix='todo-close-',suffix='.json',dir='/run'); os.write(fd,b); os.close(fd)
                    with open('/var/log/todo-close.log','a') as lf:
                        pp=subprocess.Popen(['/usr/bin/python3',D+'/todo_close.py',tp],stdin=subprocess.DEVNULL,stdout=lf,stderr=subprocess.STDOUT,start_new_session=True)
                    threading.Thread(target=pp.wait,daemon=True).start()
                except Exception: pass
            try: r=json.loads(b).get('repository',{}).get('full_name','')
            except Exception: r=''
            if r:
                with open('/run/infra-gh-kick','a') as f: f.write(r+' '+ev+'\n')
            return self._j(200,{'ok':True})
        if self.path=='/__login':
            n=int(self.headers.get('Content-Length') or 0)
            q=urllib.parse.parse_qs(self.rfile.read(min(n,4000)).decode('utf-8','replace')) if n>0 else {}
            g=lambda k:(q.get(k) or [''])[0]; nxt=safe(g('next') or '/'); i=ip(self.headers)
            if locked(i): return self.page('输错太多次，15 分钟后再试',nxt,429)
            if ok_pw(g('user').strip(),g('pass')): FAIL.pop(i,None); return self.go(nxt,cookie=mk(A['user']))
            fail(i); return self.page('账号或密码不对',nxt,401)
        if self.path=='/__logout': return self.go('/__login',cookie='')
        if self.path=='/__tasks/state':
            n=int(self.headers.get('Content-Length') or 0)
            if n<=0 or n>300000: return self._j(413,{'ok':False,'msg':'太大'})
            try:
                o=json.loads(self.rfile.read(n))
                assert isinstance(o,dict)
                st={'groups':[{'id':str(g['id'])[:40],'name':str(g['name'])[:40]} for g in o.get('groups',[])][:100],
                    'assign':{str(k)[:20]:str(v)[:40] for k,v in o.get('assign',{}).items()},
                    'order':{str(k)[:40]:[str(x)[:20] for x in v][:500] for k,v in o.get('order',{}).items()},
                    'names':{str(k)[:40]:str(v)[:40] for k,v in o.get('names',{}).items()},
                    'gorder':[str(x)[:40] for x in o.get('gorder',[])][:200],
                    'edits':{str(k)[:20]:str(v)[:1000] for k,v in list(o.get('edits',{}).items())[:500] if str(v).strip()},
                    'due':{str(k)[:20]:str(v)[:10] for k,v in list(o.get('due',{}).items())[:500] if __import__('re').fullmatch(r'\d{4}-\d{2}-\d{2}',str(v))},
                    'remind':{str(k)[:20]:[str(x)[:16] for x in (v if isinstance(v,list) else [v]) if __import__('re').fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}',str(x)[:16])][:20] for k,v in list(o.get('remind',{}).items())[:500] if v},
                    'done':{str(k)[:20]:str(v)[:16] for k,v in list(o.get('done',{}).items())[:2000] if v},
                    'showdone':bool(o.get('showdone')),
                    'qset':{str(k)[:20]:int(v) for k,v in list((o.get('qset') or {}).items())[:2000] if v in (1,2,3,4)},
                    'saved':time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(time.time()+8*3600))}
            except Exception: return self._j(400,{'ok':False,'msg':'格式不对'})
            with W:
                if os.path.exists(ST): os.replace(ST,ST+'.prev')
                tmp=ST+'.tmp'; json.dump(st,open(tmp,'w',encoding='utf-8'),ensure_ascii=False); os.replace(tmp,ST)
            return self._j(200,{'ok':True,'saved':st['saved']})
        if self.path in ('/__life/direction','/__life/reflect'):
            n=int(self.headers.get('Content-Length') or 0)
            if n<=0 or n>60000: return self._j(413,{'ok':False,'msg':'太大'})
            try:
                o=json.loads(self.rfile.read(n)); assert isinstance(o,dict)
                if self.path=='/__life/direction':
                    d={k:str(o.get(k,''))[:2000] for k in DK}; d['saved']=bj()
                    with W: jw(LD+'/direction.json',d)
                    return self._j(200,{'ok':True,'saved':d['saved']})
                day=str(o['date']); slot=str(o['slot'])[:20]; a=str(o.get('a',''))[:4000]
                assert __import__('re').fullmatch(r'\d{4}-\d{2}-\d{2}',day)
                p=LD+'/reflect/'+day+'.json'
                with W:
                    r=jl(p,{})
                    if a.strip(): r[slot]={'a':a,'t':bj()}
                    else: r.pop(slot,None)
                    jw(p,r)
                return self._j(200,{'ok':True,'saved':bj()})
            except Exception: return self._j(400,{'ok':False,'msg':'格式不对'})
        if self.path=='/__tasks/add':  # 2026-12-11 页面「＋ 任务」，写进 ops-tasks.json 再生成
            n=int(self.headers.get('Content-Length') or 0)
            if n<=0 or n>20000: return self._j(413,{'ok':False,'msg':'太大'})
            import re as _re
            try:
                o=json.loads(self.rfile.read(n)); assert isinstance(o,dict)
                text=' '.join(str(o.get('text','')).split())[:500]; q=int(o.get('q',2)); assert text and q in (1,2,3,4)
                due=str(o.get('due',''))[:10]; due=due if _re.fullmatch(r'\d{4}-\d{2}-\d{2}',due) else ''
                grp=str(o.get('group',''))[:40]
            except Exception: return self._j(400,{'ok':False,'msg':'格式不对'})
            tid=hashlib.sha1(('运维|'+text).encode()).hexdigest()[:10]
            with W:
                P=D+'/ops-tasks.json'; ts=jl(P,[])
                if any(x.get('text')==text for x in ts): return self._j(200,{'ok':False,'msg':'已有同样的任务'})
                it={'q':q,'text':text,'you':True,'by':'页面 '+bj()}
                if due: it['due']=due
                ts.append(it); jw(P,ts)
                if grp:
                    st=load(); st.setdefault('assign',{})[tid]=grp
                    if os.path.exists(ST): os.replace(ST,ST+'.prev')
                    tmp=ST+'.tmp'; json.dump(st,open(tmp,'w',encoding='utf-8'),ensure_ascii=False); os.replace(tmp,ST)
            with L:
                try: rc=subprocess.run(['/usr/bin/python3',D+'/gen.py','--force'],capture_output=True,text=True,timeout=150).returncode; last[0]=time.time()
                except Exception: rc=1
            return self._j(200,{'ok':rc==0,'id':tid,'msg':'已添加' if rc==0 else '已存，页面生成失败'})
        if self.path!='/__refresh': return self._j(404,{'ok':False})
        if not L.acquire(blocking=False): return self._j(200,{'ok':False,'msg':'正在更新'})
        try:
            if time.time()-last[0]<20: return self._j(200,{'ok':True,'msg':'刚更新过'})
            r=subprocess.run(['/usr/bin/python3',D+'/gen.py','--force'],capture_output=True,text=True,timeout=150)
            last[0]=time.time()
            self._j(200,{'ok':r.returncode==0,'msg':'已更新' if r.returncode==0 else '生成失败'})
        except Exception: self._j(200,{'ok':False,'msg':'生成失败'})
        finally: L.release()
    def log_message(self,*a): pass
ThreadingHTTPServer(('127.0.0.1',int(os.environ.get('INFRA_REFRESH_PORT','18795'))),H).serve_forever()  # 端口可改仅供测试
