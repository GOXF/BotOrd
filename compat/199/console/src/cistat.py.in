#!/usr/bin/env python3
"""编译排队实况（Hark 2026-12-13，用户要「卡在哪一眼看到」）。
每 2 分钟由 ci-state.timer 跑：查 GOXF 近 48 小时推送过的仓库里排队/在跑的 Actions 任务，
加 machines-idle --json 与调度 status.json，写 /root/infra-page/ci-state.json；页面经 /__ci/state 读。
令牌只在本进程内读 /root/keys/github-pat.txt，不打印。剩余额度 <800 次就跳过 GitHub 查询。"""
import calendar, json, os, subprocess, time, urllib.request
D='/root/infra-page'; OUT=D+'/ci-state.json'
TOK=open('/root/keys/github-pat.txt').read().strip()
def gh(p):
    r=urllib.request.Request('https://api.github.com'+p,headers={'Authorization':'Bearer '+TOK,'Accept':'application/vnd.github+json','User-Agent':'goxf-cistat'})
    with urllib.request.urlopen(r,timeout=20) as f:
        return json.load(f), int(f.headers.get('X-RateLimit-Remaining') or 0)
def ts(s):
    if not s: return None
    return calendar.timegm(time.strptime(s,"%Y-%m-%dT%H:%M:%SZ"))
now=int(time.time()); st={'at':now,'jobs':[],'err':''}
try:
    st['machines']=json.loads(subprocess.run(['python3','/root/ops/bin/machines-idle.py','--json'],capture_output=True,text=True,timeout=60).stdout or '[]')
except Exception as e: st['machines']=[]; st['err']+='机器状态读不到：%s；'%type(e).__name__
try: st['sched']=json.load(open('/data/ci/status.json'))
except Exception: st['sched']={}
try:
    repos,rem=gh('/user/repos?per_page=100&affiliation=owner&sort=pushed')
    repos=[r for r in repos if r['full_name'].startswith('GOXF/') and ts(r['pushed_at']) and now-ts(r['pushed_at'])<48*3600]
    for r in repos:
        if rem<800: st['err']+='GitHub 查询额度剩 %d，本轮跳过；'%rem; break
        for s in ('queued','in_progress'):
            runs,rem=gh('/repos/%s/actions/runs?status=%s&per_page=20'%(r['full_name'],s))
            for run in runs.get('workflow_runs',[]):
                js,rem=gh('/repos/%s/actions/runs/%d/jobs?per_page=50'%(r['full_name'],run['id']))
                pr=(run.get('pull_requests') or [{}])[0].get('number')
                for j in js.get('jobs',[]):
                    if j['status'] not in ('queued','in_progress','waiting','pending'): continue
                    st['jobs'].append(dict(repo=r['name'],private=r['private'],wf=run.get('name',''),job=j['name'],status=j['status'],
                        labels=j.get('labels',[]),runner=j.get('runner_name') or '',created=ts(j.get('created_at')),started=ts(j.get('started_at')) if j['status']=='in_progress' else None,
                        url=j.get('html_url',''),pr=pr,branch=run.get('head_branch',''),title=(run.get('display_title') or '')[:80],event=run.get('event','')))
    st['rate']=rem; st['repos']=[r['name'] for r in repos]
except Exception as e: st['err']+='GitHub 查询失败：%s；'%type(e).__name__
tmp=OUT+'.tmp'; json.dump(st,open(tmp,'w'),ensure_ascii=False); os.replace(tmp,OUT)
