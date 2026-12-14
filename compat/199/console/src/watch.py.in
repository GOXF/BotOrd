#!/usr/bin/env python3
"""任务页准实时更新（Hark 2026-12-12，用户要「实时」）：每 60 秒看一次
- 本机：/root/ops/projects/*.md、ops-tasks.json、expiry.json、sites.json、daily.json 的修改时间
- GitHub：GOXF/ai-workflow 和 projects.md 里各项目仓库的分支头（git ls-remote，令牌走请求头，不进命令行）
有变化：ai-workflow 变了先跑 ops-pull.py；项目仓库变了清掉 gh-cache.json 里该仓库的缓存；然后跑 gen.py（变了才推 A1）。
页面每 30 秒看一次 index.html 的修改时间，变了自己刷新（正在编辑时只提示）。每小时的 infra-page-gen.timer 保留兜底。
状态 watch-state.json；日志 journalctl -u task-watch。回滚：systemctl disable --now task-watch"""
import base64, glob, hashlib, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
D = '/root/infra-page'; OPS = '/root/ops'; ST = D + '/watch-state.json'
sys.path.insert(0, D)
LOCAL = [OPS + '/projects/*.md', OPS + '/projects.md', D + '/ops-tasks.json', D + '/expiry.json', D + '/sites.json', D + '/daily.json']

def tok():
    return open('/root/keys/github-pat.txt').read().strip()

def env():
    e = dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='http.https://github.com/.extraheader',
             GIT_CONFIG_VALUE_0='Authorization: Basic ' + base64.b64encode(('x-access-token:' + tok()).encode()).decode())
    return e

def repos():
    try:
        import importlib, ghmark; importlib.reload(ghmark); r = set(ghmark._repos().values())
    except Exception: r = set()
    r.add('GOXF/ai-workflow'); return sorted(r)

def head(r, E):
    try:
        p = subprocess.run(['git', 'ls-remote', '--heads', 'https://github.com/%s.git' % r], capture_output=True, text=True, timeout=30, env=E)
        return r, hashlib.sha1(p.stdout.encode()).hexdigest()[:12] if p.returncode == 0 else None
    except Exception: return r, None

def local():
    m = {}
    for g in LOCAL:
        for f in glob.glob(g):
            try: m[f] = os.stat(f).st_mtime_ns
            except OSError: pass
    return hashlib.sha1(json.dumps(m, sort_keys=True).encode()).hexdigest()[:12]

def log(*a): print(time.strftime('%m-%d %H:%M:%S'), *a, flush=True)

KICK = '/run/infra-gh-kick'; POLL = 600  # 2026-12-12 改 GitHub 推送触发；轮询降为每 10 分钟兜底

def kicks():
    try: os.replace(KICK, KICK + '.work')
    except FileNotFoundError: return []
    try: rs = sorted({l.split()[0] for l in open(KICK + '.work') if l.strip()})
    finally: os.remove(KICK + '.work')
    return rs

def once(S, kicked=()):
    changed = []; first = False
    if time.time() - S.get('ghpoll', 0) >= POLL:
        E = env(); rs = repos()
        with ThreadPoolExecutor(6) as ex: hs = dict(ex.map(lambda r: head(r, E), rs))
        changed = [r for r, h in hs.items() if h and S.get('gh', {}).get(r) not in (None, h)]
        first = not S.get('gh')
        S.setdefault('gh', {}).update({r: h for r, h in hs.items() if h}); S['ghpoll'] = time.time()
    if kicked: log('GitHub 推送：', ' '.join(kicked))
    changed = sorted(set(changed) | set(kicked))
    if 'GOXF/ai-workflow' in changed:
        subprocess.run(['/usr/bin/python3', OPS + '/bin/ops-pull.py'], timeout=120)
    lo = local(); lc = S.get('local') not in (None, lo); S['local'] = lo
    other = [r for r in changed if r != 'GOXF/ai-workflow']
    if other:
        try:
            c = json.load(open(D + '/gh-cache.json', encoding='utf-8'))
            c = {k: v for k, v in c.items() if not any(k.startswith('/repos/%s/' % r) for r in other)}
            t = D + '/gh-cache.json.tmp'; json.dump(c, open(t, 'w', encoding='utf-8'), ensure_ascii=False); os.replace(t, D + '/gh-cache.json')
        except Exception: pass
    if first: log('起步，记下', len(S['gh']), '个仓库'); return
    if changed or lc:
        log('有变化：', ' '.join(changed) or '', '本机文件' if lc else '')
        p = subprocess.run(['flock', '-w', '170', '/run/infra-gen.lock', '/usr/bin/python3', D + '/gen.py'], capture_output=True, text=True, timeout=200)
        log('gen rc', p.returncode, (p.stdout + p.stderr).strip()[-200:])
        S['local'] = local()  # gen 自己会写 ops-tasks 以外的状态，不算变化

def main():
    try: S = json.load(open(ST))
    except Exception: S = {}
    nxt = 0
    while True:
        k = kicks()
        if k or time.time() >= nxt:
            nxt = time.time() + 60
            try: once(S, k)
            except Exception as err: log('出错', err)
            try:
                t = ST + '.tmp'; json.dump(S, open(t, 'w')); os.replace(t, ST)
            except Exception: pass
        time.sleep(2)

if __name__ == '__main__':
    if '--once' in sys.argv:
        S = json.load(open(ST)) if os.path.exists(ST) else {}; once(S); print(json.dumps(S, indent=1))
    else: main()
