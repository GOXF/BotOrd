"""参考资料库的公共函数：读 references/items/*.md、打分搜索、生成索引、校验、体检。

bin/ref（命令行）和 bin/mcp-rules.py（MCP 工具 ref_search）共用。只读仓库文件，不联网（health 除外）。
条目格式见 references/README.md「怎么写一条」。
"""
import datetime
import os
import re
import urllib.request

ROOT = os.environ.get('AIW_ROOT') or os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ITEMS = os.path.join(ROOT, 'references', 'items')
README = os.path.join(ROOT, 'references', 'README.md')

FIELDS = ['title', 'url', 'type', 'license', 'seen', 'tags', 'status', 'snapshot']   # front matter 键（英文，方便脚本）
REQUIRED = ['title', 'url', 'type', 'seen', 'tags', 'status']                       # license、snapshot 可留空
TYPES = ['项目', '文章', '工具']
STATUSES = ['借鉴', '参考', '备用', '弃用']
SECTIONS = ['摘要', '借鉴了', '没借鉴']
SLUG = re.compile(r'^[a-z0-9][a-z0-9-]{1,60}$')
BEGIN = '<!-- 索引开始：由 bin/ref index 生成，勿手改 -->'
END = '<!-- 索引结束 -->'
TZ = datetime.timezone(datetime.timedelta(hours=8))


def today():
    return datetime.datetime.now(TZ).strftime('%Y-%m-%d')


def parse(text):
    """拆 front matter（简单 key: value，tags 用 [a, b]）和正文各节。返回 (meta, sections, body)。"""
    meta, body = {}, text
    if text.startswith('---\n'):
        end = text.find('\n---', 4)
        if end > 0:
            for line in text[4:end].splitlines():
                if ':' not in line or line.lstrip().startswith('#'):
                    continue
                k, v = line.split(':', 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
                    v = v[1:-1]
                if k.strip() == 'tags':
                    v = [t.strip().strip('"\'') for t in v.strip('[]').split(',') if t.strip()]
                meta[k.strip()] = v
            body = text[end + 4:].lstrip('\n')
    sections, cur = {}, None
    for line in body.splitlines():
        m = re.match(r'^##\s+(.+?)\s*$', line)
        if m:
            cur = m.group(1); sections[cur] = []
        elif cur:
            sections[cur].append(line)
    return meta, {k: '\n'.join(v).strip() for k, v in sections.items()}, body


def load(items_dir=None):
    """读全部条目，按短名排序。每条：slug、meta 各键、sections、body、file。"""
    d = items_dir or ITEMS
    out = []
    if not os.path.isdir(d):
        return out
    for f in sorted(os.listdir(d)):
        if not f.endswith('.md'):
            continue
        with open(os.path.join(d, f), encoding='utf-8') as fh:
            text = fh.read()
        meta, secs, body = parse(text)
        it = {k: meta.get(k, [] if k == 'tags' else '') for k in FIELDS}
        it.update(slug=f[:-3], sections=secs, body=body, file='references/items/' + f, extra=sorted(set(meta) - set(FIELDS)))
        out.append(it)
    return out


def summary(it):
    """三行摘要并成一行。"""
    return '；'.join(l.strip('-• ').strip() for l in it['sections'].get('摘要', '').splitlines() if l.strip())


def score(it, words):
    """每个词：标题 5 分、标签 4、短名 3、摘要 3、正文 1（不分大小写，子串匹配）；有词完全没中则 0 分。"""
    title, slug = it['title'].lower(), it['slug'].lower()
    tags = ' '.join(it['tags']).lower()
    summ, body = summary(it).lower(), it['body'].lower()
    total = 0
    for w in words:
        s = 5 * (w in title) + 4 * (w in tags) + 3 * (w in slug) + 3 * (w in summ) + (w in body)
        if not s:
            return 0
        total += s + min(body.count(w), 5) * 0.1
    return total


def search(query='', tag='', limit=10, items=None):
    """按关键词打分排序，可按标签过滤（标签精确匹配，不分大小写）。没关键词时按看的日期倒序。"""
    items = load() if items is None else items
    words = [w for w in query.lower().split() if w]
    tag = (tag or '').strip().lower()
    hits = []
    for it in items:
        if tag and tag not in [t.lower() for t in it['tags']]:
            continue
        s = score(it, words) if words else 1
        if s:
            hits.append((s, it))
    hits.sort(key=lambda x: x[1]['slug'])
    hits.sort(key=lambda x: x[1]['seen'], reverse=True)
    hits.sort(key=lambda x: -x[0])   # 稳定排序：分数高在前，同分看的日期新在前，再按短名
    return [dict(public(it), score=round(s, 1)) for s, it in hits[:max(1, min(int(limit or 10), 50))]]


def public(it):
    """对外字段（MCP、--json 用）：都来自仓库公开文件。"""
    d = {k: it[k] for k in FIELDS}
    d.update(slug=it['slug'], file=it['file'], summary=summary(it))
    return d


def render_index(items):
    rows = ['| 短名 | 标题 | 类型 | 状态 | 标签 | 看的日期 |', '|---|---|---|---|---|---|']
    for it in sorted(items, key=lambda x: (STATUSES.index(x['status']) if x['status'] in STATUSES else 9, x['slug'])):
        title = it['title'].replace('|', '\\|')
        rows.append('| [%s](items/%s.md) | [%s](%s) | %s | %s | %s | %s |' % (
            it['slug'], it['slug'], title, it['url'], it['type'], it['status'], '、'.join(it['tags']), it['seen']))
    return '%s\n共 %d 条。\n\n%s\n%s' % (BEGIN, len(items), '\n'.join(rows), END)


def write_index(items=None, readme=None):
    path = readme or README
    text = open(path, encoding='utf-8').read()
    new = render_index(load() if items is None else items)
    if BEGIN in text and END in text:
        text = text[:text.index(BEGIN)] + new + text[text.index(END) + len(END):]
    else:
        text = text.rstrip('\n') + '\n\n' + new + '\n'
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def check(items=None, readme=None):
    """返回问题列表（空 = 通过）：必填字段、取值、短名、正文三节、索引与文件一致。"""
    items = load() if items is None else items
    probs = []
    for it in items:
        p = it['file']
        if not SLUG.match(it['slug']):
            probs.append('%s：短名只能小写字母、数字、连字符（2–61 个字符）' % p)
        for k in REQUIRED:
            if not it[k]:
                probs.append('%s：缺 %s' % (p, k))
        if it['type'] and it['type'] not in TYPES:
            probs.append('%s：type 只能是 %s' % (p, '/'.join(TYPES)))
        if it['status'] and it['status'] not in STATUSES:
            probs.append('%s：status 只能是 %s' % (p, '/'.join(STATUSES)))
        if it['seen'] and not re.match(r'^\d{4}-\d{2}(-\d{2})?$', it['seen']):
            probs.append('%s：seen 写 YYYY-MM-DD（或 YYYY-MM）' % p)
        if it['url'] and not it['url'].startswith(('http://', 'https://')):
            probs.append('%s：url 要以 http(s):// 开头' % p)
        if it['snapshot'] and not it['snapshot'].startswith(('http://', 'https://', 'server:')):
            probs.append('%s：snapshot 要以 http(s):// 或 server: 开头' % p)
        if it['extra']:
            probs.append('%s：不认识的字段 %s' % (p, ', '.join(it['extra'])))
        for s in SECTIONS:
            if not it['sections'].get(s):
                probs.append('%s：正文缺「## %s」或内容为空' % (p, s))
        n = len([l for l in it['sections'].get('摘要', '').splitlines() if l.strip()])
        if n > 3:
            probs.append('%s：摘要最多三行（现在 %d 行）' % (p, n))
    try:
        text = open(readme or README, encoding='utf-8').read()
    except OSError:
        text = ''
    if BEGIN not in text or END not in text:
        probs.append('references/README.md：没有索引标记，跑 ref index')
    elif text[text.index(BEGIN):text.index(END) + len(END)] != render_index(items):
        probs.append('references/README.md：索引和 items/ 不一致，跑 ref index 后提交')
    return probs


OPS = os.environ.get('AIW_OPS', '/root/ops')


def ops_guard(cwd=None, root=None, ops=OPS):
    """ref new 防呆（2026-12-07 加）：当前目录或目标仓库根在服务器方法克隆 /root/ops 里就拒绝，
    返回提示文字；不在就返回 ''。/root/ops 由 cron 拉 main，直接在那里建条目会变成「未提交的改动」。"""
    private = os.path.normcase(os.path.realpath(ops))
    def under(p):
        p = os.path.normcase(os.path.realpath(p))
        return p == private or p.startswith(private.rstrip(os.sep) + os.sep)
    cwd = os.getcwd() if cwd is None else cwd
    root = ROOT if root is None else root
    if under(cwd) or under(root):
        return ('不在 %s 里建参考条目（那是服务器的方法克隆，只跟仓库 main）。'
                '在自己的克隆或 worktree 里跑：cd <克隆> && python3 bin/ref new …（或 AIW_ROOT=<克隆> ref new …），'
                '再 ref index、ref check，走 PR。' % ops)
    return ''


def template(slug, title='', url='', typ='项目', tags=''):
    tag_list = ', '.join(t.strip() for t in re.split(r'[,，、]', tags) if t.strip())
    return ('---\ntitle: %s\nurl: %s\ntype: %s\nlicense: \nseen: %s\ntags: [%s]\nstatus: 参考\nsnapshot: \n---\n\n'
            '## 摘要\n- 是什么（一行）\n- 解决什么问题（一行）\n- 我们为什么看它（一行）\n\n'
            '## 借鉴了\n- 借鉴点 →（落在哪个文件 / PR）；只看了没用上写「暂无」\n\n'
            '## 没借鉴\n- 没借鉴的点：原因\n') % (title or slug, url, typ, today(), tag_list)


def snapshot_url(url, timeout=8):
    """问 archive.org 有没有快照；有就返回快照链接，没有或超时返回空串（不阻塞）。"""
    import json
    import urllib.parse
    try:
        q = 'https://archive.org/wayback/available?url=' + urllib.parse.quote(url, safe='')
        with urllib.request.urlopen(q, timeout=timeout) as r:
            snap = json.load(r).get('archived_snapshots', {}).get('closest') or {}
        return snap.get('url', '').replace('http://', 'https://', 1) if snap.get('available') else ''
    except Exception:
        return ''


def link_ok(url, timeout=5):
    """HEAD 不行再 GET；2xx/3xx 算通，401/403/429 也算通（网站拦机器人，不算失效）。返回 (通不通, 说明)。"""
    for method in ('HEAD', 'GET'):
        req = urllib.request.Request(url, method=method, headers={'User-Agent': 'Mozilla/5.0 (aiw ref health)'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return True, str(r.status)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                return True, str(e.code)
            if method == 'GET' or e.code not in (405, 400, 404):
                return False, 'HTTP %d' % e.code
        except Exception as e:
            if method == 'GET':
                return False, type(e).__name__
    return False, '?'


def health(items=None, max_links=20, timeout=5, budget=40):
    """体检：返回警告列表。快照缺失全报；链接每次只查 max_links 条（按短名排，每周轮换起点，几周查遍），总耗时不超过 budget 秒。"""
    import time
    items = load() if items is None else items
    warns = []
    nosnap = [it['slug'] for it in items if not it['snapshot']]
    ops = os.environ.get('AIW_OPS', '/root/ops')
    if os.path.isdir(ops):   # 在服务器上才查 server: 快照文件在不在
        lost = [it['slug'] for it in items if it['snapshot'].startswith('server:')
                and not os.path.isfile(os.path.join(ops, it['snapshot'][len('server:'):]))]
        if lost:
            warns.append('参考资料 server: 快照文件不在：%s' % '、'.join(lost))
    if nosnap:
        warns.append('参考资料 %d 条没有快照链接：%s' % (len(nosnap), '、'.join(nosnap[:8]) + ('…' if len(nosnap) > 8 else '')))
    deadline = time.time() + budget
    checked = 0
    ring = sorted(items, key=lambda x: x['slug'])
    start = (datetime.date.today().isocalendar()[1] * max_links) % len(ring) if ring else 0
    for it in (ring[start:] + ring[:start])[:max_links]:
        if time.time() + timeout > deadline:
            warns.append('参考资料链接检查到时限，只查了 %d 条' % checked)
            break
        good, why = link_ok(it['url'], timeout)
        checked += 1
        if not good:
            warns.append('参考资料链接可能失效：%s（%s）%s' % (it['slug'], why, '，有快照 ' + it['snapshot'] if it['snapshot'] else ''))
    return warns
