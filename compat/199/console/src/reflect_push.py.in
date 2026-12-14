#!/usr/bin/env python3
# 自问提醒（2026-12-10 用户要求：Dan Koe 一日协议的 6 个自问推到手机，回答记在 ops.@@DOMAIN@@ #reflect）。
# reflect-push.timer 北京 11:00/13:30/15:15/17:00/19:30/21:00 触发，按当前北京时间挑最近的一题。
# 直推慈云自建 ntfy（带 Click 链接，点开就到回答页）；ntfy 失败再走东京 AMD 统一推送（微信→ntfy→Server酱）。
# 用法：reflect_push.py [--slot 11:00] [--dry] | --analysis 文件.md（三天分析推送，标题「三天复盘」）
import json, sys, os, subprocess, shlex, datetime as dt, urllib.request, urllib.parse
D = '/root/infra-page'; LD = D + '/life'; LOG = LD + '/push.log'
AMD = 'ubuntu@@@IP_AMD@@'; KEY = '@@KEY_AMD@@'
URL = 'https://ops.@@DOMAIN@@/#reflect'
now = dt.datetime.utcnow() + dt.timedelta(hours=8)
a = sys.argv[1:]; dry = '--dry' in a
def log(m):
    os.makedirs(LD, exist_ok=True); open(LOG, 'a').write('%s %s\n' % (now.strftime('%Y-%m-%d %H:%M'), m))
def ntfy(text, title, tags):
    c = dict(l.strip().split('=', 1) for l in open('/root/keys/ntfy.env') if '=' in l)
    qs = urllib.parse.urlencode({'title': title, 'click': URL, 'tags': tags, 'markdown': 'yes', 'actions': 'view, 去回答, ' + URL})
    r = urllib.request.Request('http://127.0.0.1:2586/' + c['NTFY_TOPIC'] + '?' + qs, data=text.encode('utf-8'),
                               headers={'Authorization': 'Bearer ' + c['NTFY_TOKEN']}, method='POST')
    with urllib.request.urlopen(r, timeout=20) as x: return x.status == 200
def unified(text):
    py = 'import sys;sys.path.insert(0,"/home/ubuntu/notify");from notify import push;print(push(sys.stdin.read(),"reflect"))'
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-i', KEY, AMD, 'python3 -c ' + shlex.quote(py)],
                       input=text, capture_output=True, text=True, timeout=200)
    return (r.stdout.strip().splitlines() or [''])[-1]
if '--analysis' in a:
    f = a[a.index('--analysis') + 1]; body = open(f, encoding='utf-8').read()
    text = body[:3500] + ('\n\n…全文在页面「自问」里' if len(body) > 3500 else ''); title = '三天复盘'; tags = 'mag'; what = 'analysis ' + os.path.basename(f)
else:
    Q = json.load(open(LD + '/questions.json', encoding='utf-8'))
    if '--slot' in a: q = next(x for x in Q if x['slot'] == a[a.index('--slot') + 1])
    else:
        m = now.hour * 60 + now.minute
        q = min(Q, key=lambda x: abs(int(x['slot'][:2]) * 60 + int(x['slot'][3:]) - m))
    i = Q.index(q) + 1
    text = '**%s**\n\n停一下，写一两句就行。点这条去回答。' % q['q']
    title = '自问 %d/%d · %s' % (i, len(Q), q['slot']); tags = 'thought_balloon'; what = 'slot ' + q['slot']
if dry: print(title); print(text); sys.exit(0)
try:
    ok = ntfy(text, title, tags); log('%s ntfy %s' % (what, 'ok' if ok else 'fail'))
    if ok: sys.exit(0)
except Exception as e: log('%s ntfy fail %s' % (what, str(e)[:120]))
ch = unified('### ' + title + '\n\n' + text + '\n\n回答：' + URL)
log('%s unified %s' % (what, ch or 'fail'))
sys.exit(0 if ch in ('wx', 'ntfy', 'sct') else 1)
