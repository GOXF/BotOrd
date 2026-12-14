#!/usr/bin/env python3
"""任务标记：对照 GitHub 实际状态，给 projects/*.md 的待办打「可能已完成 / 久未更新」标记（只标页面，不改正本）。
缓存 gh-cache.json，1 小时内不重复请求。2026-12-12 Hark 加，用户要求「要标记」。"""
import json, os, re, time, datetime as dt, urllib.request

D = os.path.dirname(os.path.abspath(__file__))
OPS = os.environ.get('AIW_OPS', '/root/ops')
CACHE = D + '/gh-cache.json'
TTL = 3600
BJ = dt.timezone(dt.timedelta(hours=8))


def _tok():
    try: return open('/root/keys/github-pat.txt').read().strip()
    except Exception: return ''


def _repos():
    m = {}
    try:
        for l in open(OPS + '/projects.md', encoding='utf-8'):
            c = [x.strip() for x in l.split('|')]
            if len(c) > 3:
                r = re.search(r'GOXF/[\w.-]+', c[2])
                if r: m[re.split(r'[（(\s]', c[1])[0]] = r.group(0)
    except Exception: pass
    return m


class GH:
    def __init__(self):
        try: self.c = json.load(open(CACHE, encoding='utf-8'))
        except Exception: self.c = {}
        self.t = _tok(); self.dirty = False; self.calls = 0

    def get(self, path):
        x = self.c.get(path)
        if x and time.time() - x['at'] < TTL: return x['v']
        if not self.t or self.calls > 120: return x['v'] if x else None
        self.calls += 1
        try:
            q = urllib.request.Request('https://api.github.com' + path, headers={'Authorization': 'Bearer ' + self.t, 'Accept': 'application/vnd.github+json', 'User-Agent': 'goxf-infra-page'})
            v = json.load(urllib.request.urlopen(q, timeout=15))
        except urllib.error.HTTPError as err:
            v = {'_err': err.code}
        except Exception:
            return x['v'] if x else None
        if isinstance(v, list): v = [{'merged_at': p.get('merged_at')} for p in v if isinstance(p, dict)]
        elif isinstance(v, dict) and not v.get('_err'):
            v = {'state': v.get('state'), 'closed_at': v.get('closed_at'), 'pull_request': ({'merged_at': (v.get('pull_request') or {}).get('merged_at')} if v.get('pull_request') else None)}
        self.c[path] = {'at': time.time(), 'v': v}; self.dirty = True
        return v

    def save(self):
        if self.dirty:
            tmp = CACHE + '.tmp'; json.dump(self.c, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False); os.replace(tmp, CACHE)


def _d(s):
    return dt.datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(BJ)


def mark(items):
    """给每条 item 加 st（标记文字）和 stk（done/part/stale/old）。返回汇总计数。"""
    repos = _repos(); gh = GH(); today = dt.datetime.now(BJ).date()
    merged = {}

    def repo_merges(r):
        if r not in merged:
            v = gh.get('/repos/%s/pulls?state=closed&sort=updated&direction=desc&per_page=100' % r)
            merged[r] = [_d(p['merged_at']) for p in v if p.get('merged_at')] if isinstance(v, list) else None
        return merged[r]

    cnt = {'done': 0, 'part': 0, 'stale': 0, 'old': 0}
    for i in items:
        if i['proj'] in ('续费', '运维'): continue
        r = repos.get(i['proj']) or ('GOXF/' + i['proj'])
        full = i.get('full') or i['text']
        refs = list(dict.fromkeys(re.findall(r'(?<![\w/])#(\d{1,5})\b', full)))[:4]
        st = []
        for n in refs:
            v = gh.get('/repos/%s/issues/%s' % (r, n))
            if not isinstance(v, dict) or v.get('_err'): continue
            if v.get('state') == 'closed':
                if v.get('pull_request'):
                    ma = (v['pull_request'] or {}).get('merged_at')
                    st.append(('#%s 已合并 %s' % (n, _d(ma).strftime('%m-%d'))) if ma else '#%s 已关闭未合并' % n)
                else:
                    st.append('#%s 已关闭 %s' % (n, _d(v['closed_at']).strftime('%m-%d') if v.get('closed_at') else ''))
            else:
                st.append('#%s 还开着' % n)
        closed = [s for s in st if '还开着' not in s]
        if st and len(closed) == len(st):
            i['stk'] = 'done'; i['st'] = '，'.join(st) + ' → 可能已完成，去项目里核对后勾掉'
        elif closed:
            i['stk'] = 'part'; i['st'] = '，'.join(st)
        if i.get('stk'): cnt[i['stk']] += 1; continue
        if not i.get('date'): continue
        try: d0 = dt.date.fromisoformat(i['date'])
        except Exception: continue
        age = (today - d0).days
        if age < 3: continue
        ms = repo_merges(r)
        after = len([m for m in ms if m.date() > d0]) if ms else 0
        if after:
            i['stk'] = 'stale'; i['st'] = '%d 天没更新，这期间项目合并了 %d 个 PR' % (age, after)
        elif age >= 14:
            i['stk'] = 'old'; i['st'] = '%d 天没更新' % age
        if i.get('stk'): cnt[i['stk']] += 1
    gh.save()
    return cnt
