"""W11: inspect an isolated, read-only fixture. No HTTP client, write port or release approval."""
import re
import time
from urllib.parse import quote

from .actions import guardstate
from .store import digest
from .releases import catalog as rulecatalog
import owner


def green(gh, repo, sha, event, target, base_sha=None, *, policy):
    required = policy.get(event)
    if (not isinstance(required, list) or not required or
            any(not isinstance(p, str) or not re.fullmatch(r'[\w.-]+\.ya?ml', p) for p in required)):
        return ['没有受信的必跑工作流清单']
    if len(set(required)) != len(required):
        return ['必跑工作流清单重复']
    if not re.fullmatch('[a-f0-9]{40}', sha or ''):
        return ['目标提交无效']
    paths = {'.github/workflows/' + name for name in required}
    latest, seen, total = {}, set(), None
    for page in range(1, 11):
        url = f'/repos/{repo}/actions/runs?head_sha={sha}&event={event}&per_page=100&page={page}'
        data = gh(url)
        if not isinstance(data, dict): return ['工作流响应无效']
        count, runs = data.get('total_count'), data.get('workflow_runs')
        # 按事件和提交查询最多返回 1000 项；碰到截断线时不以旧记录判绿。
        if (type(count) is not int or not 0 <= count < 1000 or total not in (None, count)
                or not isinstance(runs, list) or len(runs) != min(100, count - len(seen))):
            return ['工作流清单不完整或总数变化']
        total = count
        for run in runs:
            if not isinstance(run, dict) or run.get('head_sha') != sha or run.get('event') != event:
                return ['运行与目标提交或事件不匹配']
            path = run.get('path')
            if (not isinstance(path, str) or not path or any(type(run.get(k)) is not int or run[k] < 1
                    for k in ('run_number', 'run_attempt', 'id')) or run['id'] in seen):
                return ['工作流身份或代次不明、记录重复']
            seen.add(run['id'])
            if (run.get('repository') or {}).get('full_name') != repo:
                return ['运行所属仓库不匹配']
            if path not in paths:
                continue
            if event == 'pull_request':
                links = run.get('pull_requests')
                if not isinstance(links, list) or not links or any(
                        not isinstance(p, dict) or type(p.get('number')) is not int for p in links):
                    return ['工作流缺少 PR 关联']
                if not any(p['number'] == int(target) for p in links):
                    continue
            elif not run.get('head_branch'):
                return ['推送的目标分支不明']
            elif run['head_branch'] != target:
                continue
            order = run['run_number'], run['run_attempt'], run['id']
            if path not in latest or order > latest[path][0]:
                latest[path] = (order, run)
        if len(seen) == total:
            break
    missing = paths - latest.keys()
    why = [f'{target} 缺必跑流程 {p}' for p in sorted(missing)]
    for path, (_, run) in latest.items():
        # 先选同一 PR 的最新一代，再核对基线；不能过滤掉新一代后回退到旧绿灯。
        if event == 'pull_request' and not any(
                p['number'] == int(target) and (p.get('head') or {}).get('sha') == sha
                and base_sha and (p.get('base') or {}).get('sha') == base_sha for p in run['pull_requests']):
            why.append(f'{target} 的 {path} 未绑定本次头提交和基线')
        if run.get('status') != 'completed' or run.get('conclusion') != 'success':
            why.append(f'{target} 的 {path} 未成功')
    return why


def contains(gh, repo, train_sha, sha):
    if not re.fullmatch('[a-f0-9]{40}', sha):
        return False
    st = gh('/repos/%s/compare/%s...%s' % (repo, sha, train_sha))['status']
    return st in ('ahead', 'identical')


def check_train(gh, repo, pr, train, policy):
    why, base, target = [], pr['base']['ref'], pr['base']['sha']
    branch = f'/repos/{repo}/branches/' + quote(train, safe='')
    tsha = gh(branch)['commit']['sha']
    if not re.fullmatch('[a-f0-9]{40}', tsha):
        return ['打包提交无效']
    why += green(gh, repo, tsha, 'push', train, policy=policy)
    if not contains(gh, repo, tsha, pr['head']['sha']): why.append('本 PR 的头提交不在打包 %s 里（打包后又推了新提交？重打包）' % train)
    cmp = gh(f'/repos/{repo}/compare/{target}...{tsha}')
    mb = cmp['merge_base_commit']['sha']   # 打包开跑时的主线
    if not re.fullmatch('[a-f0-9]{40}', mb):
        return ['打包基线无效']
    why += ['主线：' + w for w in green(gh, repo, mb, 'push', base, policy=policy)]
    diff = gh(f'/repos/{repo}/compare/{mb}...{target}')
    commits, total = diff.get('commits'), diff.get('total_commits')
    if (not isinstance(commits, list) or type(total) is not int or len(commits) != total
            or any(not re.fullmatch('[a-f0-9]{40}', c['sha']) for c in commits)
            or len({c['sha'] for c in commits}) != total or (commits[-1]['sha'] if commits else mb) != target):
        return why + ['打包后的主线提交清单不完整或目标不符']
    for c in commits:
        prs = gh(f"/repos/{repo}/commits/{c['sha']}/pulls?per_page=100")
        # shortcut: 满页不能证明关联已读完；确有大批次需求再分页核对。
        if not prs or len(prs) >= 100 or not all(contains(gh, repo, tsha, p['head']['sha']) for p in prs):
            why.append('主线提交 %s 在本批以外或关联不完整：重打包' % c['sha'][:7])
    if gh(branch)['commit']['sha'] != tsha:
        why.append('打包分支在检查中变化')
    return why


def changed_paths(gh, repo, num, count):
    if type(count) is not int or not 0 <= count <= 3000:
        return None
    names, paths = set(), []
    for offset in range(0, max(count, 1), 100):
        rows = gh(f'/repos/{repo}/pulls/{num}/files?per_page=100&page={offset//100+1}')
        if not isinstance(rows, list) or len(rows) != min(100, count-offset):
            return None
        for row in rows:
            if not isinstance(row, dict) or row.get('status') not in (
                    'added', 'removed', 'modified', 'renamed', 'copied', 'changed', 'unchanged'):
                return None
            name = row.get('filename')
            if not isinstance(name, str) or not name or name in names:
                return None
            names.add(name)
            paths.append(name)
            if row['status'] == 'renamed' or 'previous_filename' in row:
                old = row.get('previous_filename')
                if not isinstance(old, str) or not old:
                    return None
                paths.append(old)
    return paths


def snapshot(pr):
    base, user = pr['base'], pr.get('user') or {}
    return (pr['head']['sha'], base['sha'], base['ref'], base['repo']['full_name'],
            user.get('type'), user.get('login'), pr.get('number'), pr.get('state'), pr.get('draft'),
            pr.get('mergeable'), pr.get('title'), pr.get('body'), pr.get('changed_files'))


def _check(gh, repo, num, pr, policy, train):
    path = f'/repos/{repo}/pulls/{num}'
    base = pr['base']
    if (type(pr.get('number')) is not int or pr['number'] != num
            or (base.get('repo') or {}).get('full_name') != repo):
        return ['仓库或 PR 不匹配']
    initial = snapshot(pr)
    why = []
    if pr.get('state') != 'open': why.append('PR 不是打开状态')
    if pr.get('draft') is not False: why.append('还是草稿或状态不明')
    if pr.get('mergeable') is not True: why.append('有冲突或可合并状态未知')
    u = pr.get('user') or {}
    if not owner.is_bot(u.get('login'), u.get('type', '')):
        ok, msg, _ = owner.check(pr.get('body'), time.gmtime(time.time() + 8 * 3600).tm_year)
        if not ok: why.append('「负责」行不合格：' + msg)
    files = changed_paths(gh, repo, num, pr.get('changed_files'))
    if files is None:
        return why + ['PR 文件清单不完整、重复或超过可核验上限']
    if rulecatalog.review(files, pr.get('body')):
        why.append('旧端指向或五种身份走查不完整')
    why += green(gh, repo, pr['head']['sha'], 'pull_request', num, base.get('sha'), policy=policy)
    why += ['目标分支：' + w for w in green(gh, repo, base.get('sha'), 'push', base['ref'], policy=policy)]
    # 只用于禁止打包，不授予带红合并权。
    fixmain = '修主线' in pr['title'] or any(l.strip().startswith('修主线') for l in (pr.get('body') or '').splitlines())
    if train and not why:
        if fixmain: why.append('修主线的 PR 单独合，不进打包')
        else: why += check_train(gh, repo, pr, train, policy)
    branch = f'/repos/{repo}/branches/' + quote(base['ref'], safe='')
    if gh(branch)['commit']['sha'] != base['sha']:
        why.append('目标分支已变化，须按当前基线重查')
    if not why and snapshot(gh(path)) != initial:
        why.append('检查期间 PR 已变化')
    return why


def review(repo, number, method, ticket, *, read, rules, receipts, train=None):
    """Replay the old preflight twice. The reader takes a lookup key only, never a method or payload."""
    result = dict(approved=False, mode="read-only", gaps=[])
    if (not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_-]+/[\w.-]+", repo, re.ASCII)
            or repo.split("/")[1] in (".", "..") or type(number) is not int or number < 1
            or method not in ("merge", "squash") or not callable(receipts) or not receipts
            or not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,94}", ticket)
            or train is not None and (not isinstance(train, str) or not train.strip())):
        result["gaps"].append("subject")
        return result
    path = f"/repos/{repo}/pulls/{number}"
    try:
        prior = None
        for _ in range(2):
            pr, policy = read(path), rules(repo)
            base = pr["base"]
            if (not isinstance(base["ref"], str) or not base["ref"].strip()
                    or not all(re.fullmatch("[a-f0-9]{40}", ref["sha"]) for ref in (base, pr["head"]))
                    or not isinstance(policy, dict) or policy.get("repo") != repo):
                raise ValueError("subject")
            expected = dict(action="merge", repo=repo, pr=number, sha=pr["head"]["sha"],
                            base=base["ref"], base_sha=base["sha"], method=method)
            signature = digest([snapshot(pr), policy])
            if prior is not None and prior != signature:
                result["gaps"].append("changed")
                break
            prior = signature
            if _check(read, repo, number, pr, policy, train):
                result["gaps"].append("checks")
                break
            fence = dict(expected, action="isolate_deployment")
            if not guardstate.permits("fence-"+ticket, fence, receipts):
                result["gaps"].append("deployment-fence")
                break
            if not guardstate.permits(ticket, expected, receipts):
                result["gaps"].append("merge-receipt")
                break
        if not result["gaps"] and digest([snapshot(read(path)), rules(repo)]) != prior:
            result["gaps"].append("changed")
    except (ValueError, LookupError, AttributeError, OSError, TypeError, RecursionError):
        result["gaps"].append("unverified")
    return result
