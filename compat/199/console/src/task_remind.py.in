#!/usr/bin/env python3
# 任务提醒推送（2026-12-12 用户要求：每条任务可设多个提醒时间，到点手机响）。
# 每 5 分钟跑：读 groups-state.json 的 remind {任务id: ["YYYY-MM-DDTHH:MM", ...]}（北京时间）和 tasks.json（gen.py 每次生成写），
# 到点且没推过的合成一条，走东京 AMD 统一推送（微信→ntfy→Server酱）。已推记在 task-remind-sent.json。--dry 只打印。
# 续费的「到期前 7/3/1/0 天」默认提醒由 expiry_remind.py 推，这里只推用户自己加的。
import json, os, sys, subprocess, datetime as dt, shlex
D = '/root/infra-page'; SENT = D + '/task-remind-sent.json'
AMD = 'ubuntu@@@IP_AMD@@'; KEY = '@@KEY_AMD@@'
dry = '--dry' in sys.argv
now = dt.datetime.utcnow() + dt.timedelta(hours=8)
try: st = json.load(open(D + '/groups-state.json', encoding='utf-8'))
except Exception: st = {}
try: tasks = {t['id']: t for t in json.load(open(D + '/tasks.json', encoding='utf-8'))}
except Exception: tasks = {}
sent = json.load(open(SENT)) if os.path.exists(SENT) else {}
hits = []
for tid, lst in (st.get('remind') or {}).items():
    for w in lst if isinstance(lst, list) else [lst]:
        try: t = dt.datetime.fromisoformat(w)
        except Exception: continue
        k = tid + '|' + w
        if t <= now and k not in sent and now - t < dt.timedelta(days=2):
            hits.append((t, tid, k))
if not hits: print('nothing'); sys.exit(0)
hits.sort()
L = ['### ⏰ 任务提醒', '']
for t, tid, _ in hits:
    x = tasks.get(tid, {})
    txt = (st.get('edits') or {}).get(tid) or x.get('text') or '（这条任务已从列表消失）'
    L.append('- %s%s' % ('**%s**：' % x['proj'] if x.get('proj') else '', txt[:200]))
L += ['', '在 ops.@@DOMAIN@@ 任务页改提醒时间或勾掉。', '', '---', '🕒 北京 %s · 任务提醒 · 慈云' % now.strftime('%m-%d %H:%M')]
text = '\n'.join(L)
if dry: print(text); sys.exit(0)
py = 'import sys;sys.path.insert(0,"/home/ubuntu/notify");from notify import push;print(push(sys.stdin.read(),"task"))'
r = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-i', KEY, AMD, 'python3 -c ' + shlex.quote(py)],
                   input=text, capture_output=True, text=True, timeout=200)
ch = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''
print('channel', ch, r.stderr[-200:])
if ch in ('wx', 'ntfy', 'sct', 'outbox'):
    for _, _, k in hits: sent[k] = now.strftime('%Y-%m-%d %H:%M')
    tmp = SENT + '.tmp'; json.dump(sent, open(tmp, 'w'), ensure_ascii=False); os.replace(tmp, SENT)
