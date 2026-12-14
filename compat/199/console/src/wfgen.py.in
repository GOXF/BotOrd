"""AI 工作流页的「做事规则」「CI 与机器」两块：每次 gen.py 跑时从 /root/ops/WORKFLOW.md、CI.md 原文生成，
文档改了页面就跟着变，不再手抄（Hark 2026-12-13，用户要「所有内容都做进来、区分好」）。只用标准库。"""
import html, re
E=lambda s: html.escape(s, quote=True)
CIRC='①②③④⑤⑥⑦⑧⑨'
def soft(s):
    """把（…2026-12-xx…依据…）这类日期、依据、取代的括注调成灰色小字，正文保留。"""
    out=[];i=0;buf=''
    pairs={'（':'）','(':')'}
    while i<len(s):
        c=s[i]
        if c in pairs:
            d=0;j=i;op=c;cl=pairs[c]
            while j<len(s):
                if s[j] in '（(': d+=1
                elif s[j] in '）)': d-=1
                if d==0: break
                j+=1
            seg=s[i:j+1]
            if re.search(r'20\d\d-\d\d|依据|取代|用户 ?\d|教训',seg):
                out.append(E(buf));buf='';out.append('<span class="wm">%s</span>'%E(seg))
            else: buf+=seg
            i=j+1;continue
        buf+=c;i+=1
    out.append(E(buf))
    t=''.join(out)
    t=re.sub(r'「([^」]{1,40})」',lambda m:'「<b>%s</b>」'%m.group(1),t)
    return t
def li(text,subs=()):
    m=re.match(r'^(.{2,30}?)([：:]|（|，)',text)
    head=''
    if m and m.group(2) in '：:': head='<b class="wh">%s</b>：'%E(m.group(1)); text=text[m.end():]
    s='<li>%s%s'%(head,soft(text))
    if subs: s+='<ul>'+''.join('<li>%s</li>'%soft(x) for x in subs)+'</ul>'
    return s+'</li>'
def workflow(path='/root/ops/WORKFLOW.md'):
    L=open(path,encoding='utf-8').read().splitlines()
    secs=[];cur=None
    for raw in L[2:]:
        line=raw.rstrip()
        if not line.strip(): continue
        if line[0] in CIRC or line.startswith('## ') or line.strip()=='贯穿始终的五条':
            cur={'title':line.lstrip('# ').strip(),'items':[]};secs.append(cur);continue
        if cur is None: continue
        s=line.strip()
        m=re.match(r'^(\d+[a-z]?)\.\s*(.*)',s)
        if m: cur['items'].append([m.group(1),m.group(2),[]]);continue
        if s[0] in '•-' and line.startswith((' ','\t')) and cur['items']:
            cur['items'][-1][2].append(s[1:].strip());continue
        if s[0] in '•-': cur['items'].append(['',s[1:].strip(),[]]);continue
        if cur['items']: cur['items'][-1][1]+=s
    who={'①':'你说一句，AI 搭好','②':'你只做两件事，其余 AI 自己做','③':'AI 做，你只在开工前拍板','④':'你说「合并」，其余自动','⑤':'AI 和服务器定时做'}
    out=['<div class="wr-grid">']
    for sct in secs:
        t=sct['title'];k=t[0]
        sub=who.get(k,'')
        cls='wr-card'+(' wr-wide' if t.startswith(('分工','规则只在')) else '')
        out.append('<div class="%s"><h3>%s</h3>%s<ol class="wr-ol">%s</ol></div>'%(cls,E(t),'<div class="wr-who">%s</div>'%E(sub) if sub else '',
            ''.join(('<li><span class="wn">%s</span>'%E(n) if n else '<li>')+li(x,subs)[4:] for n,x,subs in sct['items'])))
    out.append('</div>')
    return ''.join(out)
def ci(path='/root/ops/CI.md'):
    L=open(path,encoding='utf-8').read().splitlines()
    secs=[];cur=None
    for raw in L[1:]:
        line=raw.rstrip()
        if not line.strip(): continue
        s=line.strip()
        if s[0] not in '•-' and not line.startswith((' ','\t')) and (line.startswith('## ') or (len(s)<90 and '：' not in s.split('（')[0])):
            cur={'title':s.lstrip('# '),'items':[]};secs.append(cur);continue
        if cur is None: continue
        if s[0] in '•-' and not line.startswith((' ','\t')): cur['items'].append([s[1:].strip(),[]])
        elif s[0] in '•-' and cur['items']: cur['items'][-1][1].append(s[1:].strip())
        elif cur['items']: cur['items'][-1][0]+=s
        else: cur['items'].append([s,[]])
    out=[]
    for i,sct in enumerate(secs):
        out.append('<details class="wr-det"%s><summary>%s<span class="c">%d 条</span></summary><ul>%s</ul></details>'%(' open' if i<2 else '',soft(sct['title']),len(sct['items']),''.join(li(x,subs) for x,subs in sct['items'])))
    return ''.join(out)
if __name__=='__main__':
    import sys
    print(len(workflow(*sys.argv[1:2])),len(ci()))
