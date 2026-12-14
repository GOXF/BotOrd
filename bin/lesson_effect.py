#!/usr/bin/env python3
"""教训效果回查（2026-12-05 加，依据：用户 2026-12-05 21:37 北京，借鉴 Harness² experience() 的效果判定）。
对 lessons/archive.md 里已升格（「→ 规则：」）的每条，看升格之后有没有点名同一份文件同一节的教训再出现：
  无效 —— 升格后又出现同类教训或反例（按 lessons/README「反例」流程提给用户）
  有效 —— 升格满 WINDOW 天，没有同类再现（弱证据：只说明没再踩，不证明规则起了作用）
  未观察到 —— 升格不满 WINDOW 天
  已修订 —— 命中的教训本身就是「修订了同一节」（处理时又改了这一节），从修订日期重新计时，
            修订后不满 WINDOW 天且没有新的同类（2026-12-07 加）
同一文件同一节的多次升格合成一条报（日期取最早那次，2026-12-07 加）。
「同类」是粗筛：同一文件名 + 同一节名（「」里的字，或节号/节名整段，不只取第一个词）。体检只报，结论由人看原文定。
以上为旧口径。RunNorm 用 --evidence 授权样本.json，按版本、生效时间与已观察机会统计，不以天数代替分母。
用法：python3 bin/lesson_effect.py [archive.md] [后来的教训文件…]（默认服务器 /root/ops 的 archive、LESSONS-done、LESSONS）"""
import os
import datetime, re, sys

WINDOW = 14
FILES = ('GLOBAL-RULES', 'WORKFLOW', 'onboarding', 'AGENTS', 'CI.md', 'lessons/README', 'skills.md', 'docs/')
DATE = re.compile(r'(20\d\d-\d\d-\d\d)')
QUOTE = re.compile(r'「([^」]{2,30})」')
SECNO = '一二三四五六七八九十①②③④⑤⑥⑦⑧⑨⑩0123456789第'


def targets(text):
    """「→ 规则：A；规则：B；代码：C」里取出 A、B（只认规则）。"""
    m = text.split('→', 1)
    if len(m) < 2:
        return []
    return [x.strip() for x in re.findall(r'规则：([^；;]+)', m[1])]


def key(target):
    """(文件, [节名…])：文件取说法里最先出现的那个；节名取「」里的字，没有就取文件后到括号、逗号为止的整段
    （「Hark 小节X」取 X；节号开头的取节号，如「三、安全」「③3」，单字节号「五 git show…」取节号加下一个词），去掉括号里的补充说明和「取代「旧说法」」。
    2026-12-07 改：原来只取第一个词，「GitHub 401」被截成「GitHub」，误把「GitHub 403」算同类。"""
    target = re.sub(r'取代「[^」]*」', '', target)
    pos = [(target.find(x), x) for x in FILES if x in target]
    if not pos:
        return None
    f = min(pos)[1]
    secs = QUOTE.findall(target)
    if not secs:
        rest = target.split(f, 1)[1].lstrip('.md').strip(' ·：:')
        rest = re.split(r'[（(，,；]', rest)[0].strip()
        rest = re.sub(r'^Hark\s*(小节)?', '', rest).strip()
        w = rest.split()
        if w and w[0][0] in SECNO:   # 节号开头（三、安全 / ③3 / 五）：取节号，单字节号带下一个词
            secs = [' '.join(w[:2]) if len(w[0]) < 2 else w[0]]
        else:                        # 否则取整段节名（「GitHub 401」不截成「GitHub」）
            secs = [' '.join(w)]
    return f, [s for s in secs if s]


def rules(archive_text):
    """返回 [(升格日期, 规则说法, key)]。升格日期取所在「## <日期> 处理/汇总」小节的日期，没有就取条目日期。"""
    out, sec_date = [], None
    for line in archive_text.splitlines():
        if line.startswith('## '):
            d = DATE.search(line); sec_date = d.group(1) if d else None
            continue
        if not line.startswith('- [x]') or '→ 规则' not in line:
            continue
        d = sec_date or (DATE.search(line).group(1) if DATE.search(line) else None)
        for t in targets(line):
            k = key(t)
            if d and k and k[1]:
                out.append((d, t, k))
    return out


def later(lines):
    out = []
    for l in lines:
        if l.startswith('- ['):
            d = DATE.search(l)
            if d:
                out.append((d.group(1), l))
    return out


def revised(line, f, secs):
    """命中的教训处理时又改了同一节（「→」之后点名同一文件同一节）→ 返回修订日期（处理日期，没有就取条目日期），否则 None。"""
    parts = line.split('→', 1)
    if len(parts) < 2 or f not in parts[1] or not any(s in parts[1] for s in secs):
        return None
    d = DATE.search(parts[1]) or DATE.search(line)
    return d.group(1) if d else None


def group(rule_list):
    """同一文件同一节的多次升格合成一条：[(最早日期, [说法…], key)]，按出现顺序。"""
    g = {}
    for d, t, (f, secs) in rule_list:
        k = (f, tuple(secs))
        if k in g:
            g[k][0] = min(g[k][0], d); g[k][1].append(t)
        else:
            g[k] = [d, [t]]
    return [(d, ts, (k[0], list(k[1]))) for k, (d, ts) in g.items()]


def judge(rule_list, lesson_list, today):
    """返回 [(结论, 升格日期, 说法, 新同类[(日期, 行)], 修订日期或 None, 合并的升格次数)]。"""
    res = []
    for d, ts, (f, secs) in group(rule_list):
        start, rev = d, None
        hits = sorted((ld, l) for ld, l in lesson_list if ld > d and f in l and any(s in l for s in secs))
        for ld, l in hits:   # 修订了同一节的命中：不算反例，从修订日重新计时
            r = revised(l, f, secs)
            if r and r >= start:
                start = rev = max(r, ld)
        bad = [(ld, l) for ld, l in hits if ld > start and not revised(l, f, secs)]
        age = (today - datetime.date.fromisoformat(start)).days
        if bad:
            v = '无效'
        elif age >= WINDOW:
            v = '有效'
        else:
            v = '已修订' if rev else '未观察到'
        res.append((v, d, ts[0], bad, rev, len(ts)))
    return res


def report(res):
    n = {v: sum(1 for r in res if r[0] == v) for v in ('有效', '无效', '已修订', '未观察到')}
    lines = ['教训效果回查：有效 %(有效)d、无效 %(无效)d、已修订 %(已修订)d、未观察到 %(未观察到)d（同类按文件+节名粗筛，同节多次升格合一）' % n]
    for v, d, t, hits, rev, k in res:
        more = '（含同节 %d 次升格）' % k if k > 1 else ''
        if v == '无效':
            lines.append('无效：%s 升格的「%s」%s之后又有 %d 条同类教训（最近 %s）→ 按反例流程提'
                         % (d, t[:40], more, len(hits), max(h[0] for h in hits)))
        elif v == '已修订':
            lines.append('已修订：%s 升格的「%s」%s于 %s 修订同一节，从修订日重新计时'
                         % (d, t[:40], more, rev))
    return lines


def main(argv):
    ops = os.environ.get('AIW_OPS', '/root/ops')
    arch = argv[0] if argv else ops + '/lessons/archive.md'
    rest = argv[1:] or [ops + '/LESSONS-done.md', ops + '/LESSONS.md']
    lessons = []
    for p in rest:
        try:
            lessons += later(open(p, encoding='utf-8').read().splitlines())
        except OSError:
            pass
    res = judge(rules(open(arch, encoding='utf-8').read()), lessons, datetime.date.today())
    return res


def evidence(path):
    """RunNorm 按已授权、脱敏的明确生效时间与机会数单列；不取服务器私密文件。"""
    import json
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from runnorm.knowledge import evaluate
    with open(path, encoding="utf-8") as f:
        batch = json.load(f)
    return [evaluate(change, batch["samples"], batch["now"]) for change in batch["changes"]]


if __name__ == '__main__':
    if sys.argv[1:2] == ["--evidence"]:
        import json
        if len(sys.argv) != 3: raise SystemExit("请指定一份授权证据")
        print(json.dumps(evidence(sys.argv[2]), ensure_ascii=False))
    else:
        print('\n'.join(report(main(sys.argv[1:]))))
