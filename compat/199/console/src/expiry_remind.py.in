#!/usr/bin/env python3
# 快到期推送（2026-12-10 用户要求「快到期要有提醒，不提醒等于白费」）。
# 每天北京 10:00 读 /root/infra-page/expiry.json；机器提前 7/3/1/0 天、域名提前 30/7/1/0 天各推一次，
# 过期后连推 3 天。走东京 AMD 统一推送（微信→ntfy→Server酱）。--dry 只打印不推。
import json, os, sys, subprocess, datetime as dt, shlex
D = '/root/infra-page'; ST = D + '/expiry-remind-state.json'
AMD = 'ubuntu@@@IP_AMD@@'; KEY = '@@KEY_AMD@@'
dry = '--dry' in sys.argv
now = dt.datetime.utcnow() + dt.timedelta(hours=8); today = now.date()
items = json.load(open(D + '/expiry.json', encoding='utf-8'))
st = json.load(open(ST)) if os.path.exists(ST) else {}
hits = []
for it in items:
    if not it.get('due'): continue
    due_s = it['due']; due = dt.date.fromisoformat(due_s[:10]); left = (due - today).days
    dom = it.get('type') == '域名'
    stages = (30, 7, 1, 0) if dom else (7, 3, 1, 0)
    if left in stages or -3 <= left < 0:
        key = '%s|%s|%d' % (it['name'], due_s, left)
        if key in st: continue
        hits.append((left, it, key))
if not hits:
    print('nothing'); sys.exit(0)
hits.sort(key=lambda x: x[0])
L = ['### ⏰ 快到期提醒', '']
for left, it, _ in hits:
    when = it['due'].replace('T', ' ')
    tag = '已过期 %d 天' % -left if left < 0 else ('今天到期' if left == 0 else '还剩 %d 天' % left)
    L.append('- **%s**（%s）%s：%s 到期%s%s' % (it['name'], it.get('type', ''), tag, when,
             '，' + it['price'] if it.get('price') else '', '，IP ' + it['ip'] if it.get('ip') else ''))
L += ['', '续费后改 /root/infra-page/expiry.json（或告诉 Hark），这条就不再推。', '', '---', '🕒 北京 %s · 快到期 · 慈云' % now.strftime('%m-%d %H:%M')]
text = '\n'.join(L)
if dry:
    print(text); sys.exit(0)
py = 'import sys;sys.path.insert(0,"/home/ubuntu/notify");from notify import push;print(push(sys.stdin.read(),"expiry"))'
r = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-i', KEY, AMD, 'python3 -c ' + shlex.quote(py)],
                   input=text, capture_output=True, text=True, timeout=200)
ch = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''
print('channel', ch, r.stderr[-200:])
if ch in ('wx', 'ntfy', 'sct'):
    for _, _, k in hits: st[k] = now.strftime('%Y-%m-%d %H:%M')
    json.dump(st, open(ST, 'w'), ensure_ascii=False, indent=1)
else:
    sys.exit(1)
