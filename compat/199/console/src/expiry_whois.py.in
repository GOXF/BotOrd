#!/usr/bin/env python3
# 每天核对 expiry.json 里域名的到期日（whois），变了就改表并推送一次。2026-12-12 用户同意。
# --dry 只打印不写不推。
import json, re, subprocess, sys, os, shlex, datetime as dt
D = '/root/infra-page'; F = D + '/expiry.json'
AMD = 'ubuntu@@@IP_AMD@@'; KEY = '@@KEY_AMD@@'
BJ = dt.timezone(dt.timedelta(hours=8))
dry = '--dry' in sys.argv
now = dt.datetime.now(BJ)

def whois(dom):
    out = subprocess.run(['whois', dom], capture_output=True, text=True, timeout=40).stdout
    m = re.search(r'Registry Expiry Date:\s*(\S+)', out)
    if m:  # UTC，如 2027-05-27T06:16:13Z
        t = dt.datetime.fromisoformat(m.group(1).replace('Z', '+00:00')).astimezone(BJ)
        return t.strftime('%Y-%m-%dT%H:%M')
    m = re.search(r'Expiration Time:\s*(\d{4}-\d\d-\d\d \d\d:\d\d)', out)  # CNNIC，北京时间
    if m:
        return m.group(1).replace(' ', 'T')
    return None

ex = json.load(open(F, encoding='utf-8'))
changed = []
for x in ex:
    if x.get('type') != '域名':
        continue
    try:
        d = whois(x['name'])
    except Exception as er:
        d = None
    if not d:
        x['check_err'] = now.strftime('%Y-%m-%d %H:%M')
        print('fail', x['name']); continue
    x.pop('check_err', None)
    x['auto'] = 'whois'; x['checked'] = now.strftime('%Y-%m-%d %H:%M')
    if d != x.get('due'):
        changed.append((x['name'], x.get('due'), d)); x['due'] = d
    print(x['name'], d)

if dry:
    print('changed', changed); sys.exit(0)
tmp = F + '.tmp'
json.dump(ex, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
os.replace(tmp, F)
if changed:
    L = ['域名到期日已自动更新（whois 核对）', '']
    L += ['%s：%s → %s' % (n, (o or '无').replace('T', ' '), d.replace('T', ' ')) for n, o, d in changed]
    L += ['', '多半是续费已生效。', '', '---', '🕒 北京 %s · 域名核对 · 慈云' % now.strftime('%m-%d %H:%M')]
    py = 'import sys;sys.path.insert(0,"/home/ubuntu/notify");from notify import push;print(push(sys.stdin.read(),"expiry"))'
    subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-i', KEY, AMD, 'python3 -c ' + shlex.quote(py)],
                   input='\n'.join(L), capture_output=True, text=True, timeout=200)
