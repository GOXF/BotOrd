"""定时页冒烟测试（Playwright，Python；2026-12-28，PR #27）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] [BOTORD_SCHED_PVSTATE=<假机器状态文件>] python3 tests/ui/sched_smoke.py <证据目录>
被测服务的中转要按 __sched* 协议回包（sched / sched-set / sched-undo），数据用合成夹具：
tests/fixtures/sched-registry.json（登记表）、sched-inventory.json（清单）、sched-world.json（假机器的 timer 与 cron 初始状态）。
不带任何真实数据。BOTORD_SCHED_PVSTATE 给了时，会把假机器设成「下一次写入后读回失败」来验自动回滚与标红。
检查：#p33 在控制中心；登记任务 3 条可改、1 条只读；频率是北京时间人话、下次运行有来源说明；只读区去重、去系统定时器、
含清单内部采集；改频率（每天 HH:MM）→ 发 __sched/set、行内就地更新、出现「撤销上次修改」；撤销 → 恢复；
cron 任务改每周；读回失败 → 标红「没有生效」、行内写「已自动回滚」；非法请求被拒；全程无脚本错误、无 undefined/NaN。
证据：<证据目录>/sched-evidence.json（每个 __sched 请求与响应）和各步截图。退出码 0 = 全过。
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

URL = os.environ.get('BOTORD_URL', 'http://127.0.0.1:8791').rstrip('/')
PASSWORD = os.environ.get('BOTORD_PASSWORD', '')
PVSTATE = os.environ.get('BOTORD_SCHED_PVSTATE', '')
OUT = sys.argv[1] if len(sys.argv) > 1 else '.'
WAIT = int(os.environ.get('BOTORD_WAIT', '1500'))


def main():
    os.makedirs(OUT, exist_ok=True)
    errors, fails, log = [], [], []

    def check(ok, what):
        print(('通过 ' if ok else '失败 ') + what)
        if not ok:
            fails.append(what)

    def on_response(r):
        if '/__sched' in r.url:
            try:
                body = r.json()
            except Exception:  # noqa: BLE001  非 JSON 或页面已关
                try:
                    body = r.text()[:500]
                except Exception:  # noqa: BLE001
                    body = None
            log.append({'url': r.url.replace(URL, ''), 'method': r.request.method,
                        'request': r.request.post_data_json if r.request.method == 'POST' else None,
                        'status': r.status, 'response': body})

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('response', on_response)
        if PASSWORD:
            page.goto(URL + '/login', wait_until='domcontentloaded')
            page.fill('input[type=password]', PASSWORD)
            page.keyboard.press('Enter')
            page.wait_for_url(lambda u: '/login' not in u)
        page.goto(URL + '/#p33', wait_until='domcontentloaded')
        page.wait_for_timeout(WAIT * 2)
        shot = lambda n: page.screenshot(path=os.path.join(OUT, n), full_page=True)  # noqa: E731
        row = lambda tid: page.locator(f'[data-testid=sched-task][data-id="{tid}"]').locator('xpath=ancestor::tr')  # noqa: E731
        shot('sched-1-list.png')

        crumb = page.locator('#content > small').first.inner_text()
        check('控制中心' in crumb and '定时' in crumb, f'面包屑在控制中心（{crumb}）')
        page.click('#nav [data-center="0"]')
        check(page.locator('#dropdown button', has_text='定时').count() >= 1, '控制中心菜单里有「定时」')
        page.keyboard.press('Escape')
        page.click('#nav [data-center="0"]')
        n = page.locator('[data-testid=sched-task]').count()
        check(n == 4, f'登记任务 4 条（实际 {n}）')
        a = row('demo-nightly-backup').inner_text()
        check('每天 05:40 北京' in a and '实读 systemd' in a and '改频率' in a, f'systemd 任务：人话频率、下次实读、可改（{a[:120]}）')
        c = row('demo-cron-backup').inner_text()
        check('每天 05:10 北京' in c and '按表达式算' in c, f'cron 任务：人话频率、注明下次是推算（{c[:120]}）')
        b = row('demo-pull').inner_text()
        check('每 10 分钟' in b, f'单调 timer：每 10 分钟（{b[:80]}）')
        r = row('demo-remote').inner_text()
        check('只读' in r and '改频率' not in r, '没写 ctl 的远端任务只读')
        ro_row = page.locator('[data-testid=sched-task][data-id=demo-remote][data-readonly="1"]').count()
        check(ro_row == 1 and page.locator('[data-testid=sched-ro-note]').count() >= 1 and '登记里没写怎么连' not in r, '只读条目灰色「只读：…，改法见说明」，不显示红字报错')
        ro = page.locator('[data-testid=sched-readonly]').inner_text()
        check('资产清单生成' in ro and '每天 09:30 北京' in ro and '服务商网页采集' in ro, '只读区：清单定时 + 内部采集、UTC 换成北京')
        check('重复（登记过' not in ro and 'apt-daily' not in ro, '只读区去掉登记过的与系统定时器')

        row('demo-nightly-backup').get_by_role('button', name='改频率').click()
        page.select_option('[data-testid=sc-preset]', 'daily')
        page.fill('[data-testid=sc-time]', '04:30')
        shot('sched-2-edit.png')
        page.get_by_role('button', name='保存').click()
        page.wait_for_timeout(WAIT)
        a = row('demo-nightly-backup').inner_text()
        check('每天 04:30 北京' in a and '撤销上次修改' in a, f'改成每天 04:30：行内更新、可撤销（{a[:120]}）')
        check('已生效' in page.locator('[data-testid=sched-flash]').inner_text(), '顶部提示已生效')
        last = [x for x in log if x['url'].endswith('/__sched/set')][-1:]
        check(bool(last) and last[0]['request'] == {'id': 'demo-nightly-backup', 'freq': {'preset': 'daily', 'time': '04:30'}},
              f'发出的请求只有 id + freq（{last and last[0]["request"]}）')
        hist = page.locator('[data-testid=sched-history]').inner_text()
        check('demo-nightly-backup' in hist and '每天 05:40 北京 → 每天 04:30 北京' in hist, '修改记录有旧值 → 新值')
        shot('sched-3-saved.png')

        row('demo-nightly-backup').get_by_role('button', name='撤销上次修改').click()
        page.locator('#modal').get_by_role('button', name='撤销', exact=True).click()
        page.wait_for_timeout(WAIT)
        a = row('demo-nightly-backup').inner_text()
        check('每天 05:40 北京' in a and '撤销上次修改' not in a, f'撤销后恢复 05:40、不能再撤（{a[:120]}）')

        row('demo-cron-backup').get_by_role('button', name='改频率').click()
        page.select_option('[data-testid=sc-preset]', 'weekly')
        page.check('[data-testid=sc-day-1]')
        page.check('[data-testid=sc-day-5]')
        page.fill('[data-testid=sc-time]', '06:00')
        page.get_by_role('button', name='保存').click()
        page.wait_for_timeout(WAIT)
        c = row('demo-cron-backup').inner_text()
        check('每周一、五 06:00 北京' in c and '22 * * 0,4' in c, f'cron 改每周一、五 06:00（UTC 跨日换算）（{c[:140]}）')

        if PVSTATE:
            with open(PVSTATE) as f:
                w = json.load(f)
            w['break_writes'] = 1
            with open(PVSTATE, 'w') as f:
                json.dump(w, f)
            row('demo-pull').get_by_role('button', name='改频率').click()
            page.select_option('[data-testid=sc-preset]', 'interval')
            page.fill('[data-testid=sc-min]', '15')
            page.get_by_role('button', name='保存').click()
            page.wait_for_timeout(WAIT)
            fl = page.locator('[data-testid=sched-flash]').inner_text()
            b = row('demo-pull').inner_text()
            check('没有生效' in fl and '已自动回滚' in fl, f'读回失败：顶部标红、已自动回滚（{fl[:120]}）')
            check('每 10 分钟' in b and '读回失败' in b, f'行内标红、频率仍是原值（{b[:140]}）')
            shot('sched-4-rollback.png')

        res = page.evaluate("""async()=>{const o=(b)=>fetch('__sched/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).then(r=>r.status);
          return [await o({id:'demo-pull',freq:{preset:'custom',expr:'* * * * *; rm -rf /'}}),await o({id:'demo-pull',freq:{preset:'daily',time:'05:00'},unit:'x.timer'}),
                  await o({id:'../x',freq:{preset:'daily',time:'05:00'}}),await fetch('__sched/undo',{method:'POST',headers:{'Content-Type':'application/json'},body:'{"id":"demo-pull","hid":"x"}'}).then(r=>r.status)]}""")
        check(all(s >= 400 for s in res), f'非法请求被拒（{res}）')
        body = page.locator('#content').inner_text()
        check('undefined' not in body and 'NaN' not in body, '无 undefined/NaN')
        shot('sched-5-final.png')
        browser.close()

    check(not errors, f'无脚本错误（{errors[:3]}）')
    with open(os.path.join(OUT, 'sched-evidence.json'), 'w') as f:
        json.dump(log, f, ensure_ascii=False, indent=1)
    print('全部通过' if not fails else '失败 %d 项：%s' % (len(fails), '；'.join(fails)))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
