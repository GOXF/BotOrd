#!/usr/bin/env python3
"""合并后自动勾待办（Hark 2026-12-12，用户 15:39 北京「合并。可以，谢谢」同意；规则见 WORKFLOW.md「待办收尾」，PR ai-workflow#152）。
refresh.py 的 /__gh/hook 验签通过、事件 pull_request 时，把原始 payload 存成临时文件，后台起本脚本：python3 todo_close.py <payload文件>（读完即删）。
只处理 action=closed 且 merged=true：读 PR 正文所有「关闭待办：<关键词>」行（行首，可带 - 或 *；代码块里的不算），
在 projects/<项目>.md 的「- [ ]」行里做包含匹配（项目名按 ghmark._repos() 反查仓库，查不到用仓库短名）：
- 恰好一行 → 先备份该 md（带时间戳），改成「- [x]」，行尾加「（YYYY-MM-DD 北京 · PR #号 合并）」，CHANGELOG-private.md 记一行；
- 零行或多行 → 不改，走东京 AMD 统一推送（同 expiry_remind.py）提醒人工勾，列出关键词和候选行数。
有改动就 flock /run/infra-gen.lock 跑 gen.py（同 watch.py）。
环境变量（测试用）：TODO_PROJECTS 项目目录、TODO_BAK 备份目录、TODO_CHANGELOG 记录文件、TODO_NOTIFY=dry 只打印不推、TODO_GEN=0 不跑 gen。
日志 /var/log/todo-close.log。回滚：见 CHANGELOG-private.md 2026-12-12 本功能那一行。"""
import datetime as dt, json, os, re, shlex, subprocess, sys

D = '/root/infra-page'
PROJ = os.environ.get('TODO_PROJECTS', '/root/ops/projects')
BAK = os.environ.get('TODO_BAK', D + '/bak/todo-close')
CLOG = os.environ.get('TODO_CHANGELOG', '/root/ops/CHANGELOG-private.md')
DRY = os.environ.get('TODO_NOTIFY') == 'dry'
GEN = os.environ.get('TODO_GEN', '1') != '0'
AMD = 'ubuntu@@@IP_AMD@@'; KEY = '@@KEY_AMD@@'
KW = re.compile(r'^\s*(?:[-*]\s+)?关闭待办\s*[：:]\s*(.+?)\s*$')
OPEN = re.compile(r'^(\s*[-*]\s+)\[ \](.*)$')


def bj(ts=None):
    if ts:
        try: return dt.datetime.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S') + dt.timedelta(hours=8)
        except ValueError: pass
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)


def log(*a): print(bj().strftime('%m-%d %H:%M:%S'), *a, flush=True)


def keywords(body):
    out, fence = [], False
    for l in (body or '').splitlines():
        if l.strip().startswith('```'): fence = not fence; continue
        m = None if fence else KW.match(l)
        if m:
            k = m.group(1).strip().strip('`「」"“”').strip()
            if k and k not in out: out.append(k)
    return out


def md_path(repo_full):
    short = repo_full.split('/')[-1]
    names = []
    try:
        sys.path.insert(0, D); import ghmark
        names = [p for p, r in ghmark._repos().items() if r.lower() == repo_full.lower()]
    except Exception: pass
    for n in names + [short]:
        p = os.path.join(PROJ, n + '.md')
        if os.path.isfile(p): return p
    for f in os.listdir(PROJ) if os.path.isdir(PROJ) else []:
        if f.lower() == short.lower() + '.md': return os.path.join(PROJ, f)
    return None


def push(text):
    if DRY: print('[dry 推送]\n' + text); return 'dry'
    py = 'import sys;sys.path.insert(0,"/home/ubuntu/notify");from notify import push;print(push(sys.stdin.read(),"todo"))'
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-i', KEY, AMD, 'python3 -c ' + shlex.quote(py)],
                       input=text, capture_output=True, text=True, timeout=200)
    ch = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''
    log('推送 channel', ch or '失败', r.stderr[-200:].strip()); return ch


def run(pl):
    pr = pl.get('pull_request') or {}
    if pl.get('action') != 'closed' or not pr.get('merged'): return log('跳过：不是合并')
    repo = (pl.get('repository') or {}).get('full_name', ''); num = pr.get('number') or pl.get('number')
    kws = keywords(pr.get('body'))
    if not kws: return log('%s#%s 合并，正文没有「关闭待办：」' % (repo, num))
    when = bj(pr.get('merged_at')); day = when.strftime('%Y-%m-%d')
    md = md_path(repo); lines = open(md, encoding='utf-8').read().split('\n') if md else []
    cand = [i for i, l in enumerate(lines) if OPEN.match(l)]
    done, bad = {}, []
    for k in kws:
        hit = [i for i in cand if k in lines[i]]
        if len(hit) == 1: done.setdefault(hit[0], []).append(k)
        else: bad.append((k, len(hit)))
    if done:
        os.makedirs(BAK, exist_ok=True)
        bak = os.path.join(BAK, '%s.%s' % (os.path.basename(md), when.strftime('%Y%m%d-%H%M%S')))
        with open(md, 'rb') as s, open(bak, 'wb') as t: t.write(s.read())
        tag = '（%s 北京 · PR #%s 合并）' % (day, num)
        for i in done:
            m = OPEN.match(lines[i]); lines[i] = m.group(1) + '[x]' + m.group(2).rstrip() + tag
        tmp = md + '.tmp-todo'; open(tmp, 'w', encoding='utf-8').write('\n'.join(lines)); os.replace(tmp, md)
        with open(CLOG, 'a', encoding='utf-8') as f:
            f.write('- %s 北京 · 自动勾待办 · %s PR #%s 合并 · %s 勾 %d 行（关键词：%s）；备份 %s；回滚 cp -p %s %s\n' % (
                bj().strftime('%Y-%m-%d %H:%M'), repo, num, md, len(done), '、'.join(k for v in done.values() for k in v), bak, bak, md))
        log('%s#%s 勾了 %d 行，备份 %s' % (repo, num, len(done), bak))
    if bad:
        L = ['### ☑ 待办要人工勾', '', '%s PR #%s 已合并，下面的「关闭待办：」没法自动勾：' % (repo, num), '']
        if not md: L.append('- 找不到项目文件 projects/%s.md' % repo.split('/')[-1])
        for k, n in bad: L.append('- 「%s」：%s' % (k[:80], '匹配到 %d 行未勾待办，不确定是哪行' % n if n else '没匹配到未勾待办'))
        L += ['', '请到 %s 手动勾，或告诉 Hark。' % (md or PROJ), '', '---', '🕒 北京 %s · 待办收尾 · 慈云' % bj().strftime('%m-%d %H:%M')]
        push('\n'.join(L))
    if done and GEN:
        p = subprocess.run(['flock', '-w', '170', '/run/infra-gen.lock', '/usr/bin/python3', D + '/gen.py'], capture_output=True, text=True, timeout=200)
        log('gen rc', p.returncode)


if __name__ == '__main__':
    f = sys.argv[1]
    try: pl = json.load(open(f, encoding='utf-8'))
    finally:
        try: os.remove(f)
        except OSError: pass
    try: run(pl)
    except Exception as e: log('出错', type(e).__name__, str(e)[:200])
