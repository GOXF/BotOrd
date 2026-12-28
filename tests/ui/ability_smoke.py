"""「这台能做什么」冒烟测试（Playwright，Python；2026-12-28，PR #26 改版）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] python3 tests/ui/ability_smoke.py <证据目录>
被测服务的中转要按 __machines/ability* 协议回包（ability / ability-edit / ability-undo），数据用合成夹具：
tests/fixtures/ability-devices.json（登记表）、ability-config.json（活清单与机器性质）、ability-survey.json（资源实测）。
机器编号与 overview-p2.json 一致（配 BOTORD_FIXTURE=p2 的全貌夹具）。不带任何真实数据。
检查：#p19 每张机器卡有 固定在跑 / 余力 / 还能接 / 已指派 / 能力备注；方案限制与性质不适合写原因；
加一条可接的活 → 发 edit、卡片就地更新、历史可撤回；隐藏建议再恢复；指派活到另一台（提示不适合仍可指派）再取消；
写备注；非法请求被拒、不同源被拒；全程无脚本错误、无 undefined/NaN。
证据：<证据目录>/ability-evidence.json（每个 __machines 请求与响应）和各步截图。退出码 0 = 全过。
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

URL = os.environ.get('BOTORD_URL', 'http://127.0.0.1:8791').rstrip('/')
PASSWORD = os.environ.get('BOTORD_PASSWORD', '')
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
        if '/__machines/' in r.url:
            try:
                body = r.json()
            except Exception:  # noqa: BLE001
                body = ''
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
        page.goto(URL + '/#p19', wait_until='domcontentloaded')
        page.wait_for_timeout(WAIT * 2)
        shot = lambda n: page.screenshot(path=os.path.join(OUT, n), full_page=True)
        card = lambda mid: page.locator(f'[data-ovid="{mid}"]')
        txt = lambda mid, tid: card(mid).locator(f'[data-testid={tid}]').inner_text()
        shot('ability-1-cards.png')

        n = page.locator('[data-testid=machine-card]').count()
        check(n == 4, f'机器卡 4 张（实际 {n}）')
        for tid in ('ab-fixed', 'ab-cap', 'ab-can', 'ab-assigned', 'ab-note'):
            k = page.locator(f'[data-testid={tid}]').count()
            check(k == n, f'每张卡都有 {tid}（{k}/{n}）')
        check('演示工作台' in txt('demo-a', 'ab-fixed'), '演示机甲：固定在跑（登记）')
        cap = txt('demo-a', 'ab-cap')
        check('可用内存 999M' in cap and '盘剩 35G' in cap and '到期 2027-12-01' in cap and '付费且稳定' in cap, f'演示机甲：余力一行（{cap[:80]}）')
        can = txt('demo-a', 'ab-can')
        check('监控探针' in can and '轻量常驻脚本' not in can.split('不适合')[0], '演示机甲：方案限制下只建议监控探针')
        card('demo-a').locator('[data-testid=ab-can] details summary').click()
        page.wait_for_timeout(200)
        check('方案：主控不再加常驻服务' in txt('demo-a', 'ab-can'), '不适合写原因（方案限制）')
        b = txt('demo-b', 'ab-can')
        check('演示自加活' in b and '轻量常驻脚本' in b and '内存偏紧' in b, f'演示机乙：自加活 + 建议 + 注意（{b[:80]}）')
        check('本月流量剩 1.8T/2.0T' in txt('demo-b', 'ab-cap'), '演示机乙：流量剩余')
        check('流量不限' in txt('demo-dev', 'ab-cap') and '编译/CI' in txt('demo-dev', 'ab-can'), '开发机：自有电脑、能接编译')

        # 加一条可接的活 → 卡片就地更新 → 历史撤回
        card('demo-a').locator('[data-testid=ab-can] button', has_text='加一条').click()
        page.wait_for_timeout(300)
        page.fill('[data-testid=ab-add-input]', '冒烟测试活')
        shot('ability-2-add.png')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        sent = [x for x in log if x['url'].endswith('/__machines/ability/edit')]
        check(bool(sent) and sent[-1]['request'] == {'id': 'demo-a', 'op': 'add', 'field': 'extra', 'value': '冒烟测试活'}, '保存发 edit（add extra）')
        check('冒烟测试活' in txt('demo-a', 'ab-can'), '卡片就地显示新加的活')
        page.locator('[data-testid=ab-history] summary').click()
        page.wait_for_timeout(200)
        hist = page.locator('[data-testid=ab-history]')
        check('演示机甲' in hist.inner_text() and '冒烟测试活' in hist.inner_text(), '历史里有这次改动')
        shot('ability-3-history.png')
        hist.locator('button', has_text='撤回').first.click()
        page.wait_for_timeout(WAIT)
        check(any(x['url'].endswith('/__machines/ability/undo') and isinstance(x['response'], dict) and x['response'].get('ok') for x in log), '撤回发 undo 且成功')
        check('冒烟测试活' not in txt('demo-a', 'ab-can'), '撤回后卡片恢复')

        # 隐藏一条建议，再恢复
        card('demo-b').locator('[data-testid=ab-can] .tag', has_text='轻量常驻脚本').locator('a').click()
        page.wait_for_timeout(WAIT)
        b = txt('demo-b', 'ab-can')
        check('已隐藏 1' in b and '轻量常驻脚本' not in b.split('不适合')[0], '隐藏建议')
        card('demo-b').locator('[data-testid=ab-can] details summary').click()
        page.wait_for_timeout(200)
        card('demo-b').locator('[data-testid=ab-can] button', has_text='恢复').click()
        page.wait_for_timeout(WAIT)
        check('已隐藏' not in txt('demo-b', 'ab-can') and '轻量常驻脚本' in txt('demo-b', 'ab-can'), '恢复建议')

        # 指派活到另一台（这台不适合也能指派，只是提示）
        page.click('button:has-text("指派活到某台")')
        page.wait_for_timeout(300)
        page.fill('[data-testid=ab-assign-job]', '编译/CI')
        page.select_option('[data-testid=ab-assign-to]', 'demo-b')
        page.wait_for_timeout(200)
        check('不适合' in page.inner_text('#ab-fit'), '指派时提示这台不适合')
        shot('ability-4-assign.png')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        check('编译/CI' in txt('demo-b', 'ab-assigned'), '演示机乙「已指派」显示')
        card('demo-b').locator('[data-testid=ab-assigned] .tag a').first.click()
        page.wait_for_timeout(WAIT)
        check('编译/CI' not in txt('demo-b', 'ab-assigned'), '取消指派')

        # 备注
        card('demo-pc').locator('[data-testid=ab-note] button').click()
        page.wait_for_timeout(300)
        page.fill('[data-testid=ab-note-input]', '冒烟备注')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        check('冒烟备注' in txt('demo-pc', 'ab-note'), '写备注')
        shot('ability-5-done.png')

        # 接口：非法请求被拒
        api = lambda path, body: page.request.post(URL + '/' + path, data=json.dumps(body, ensure_ascii=False),
                                                  headers={'Origin': URL, 'Content-Type': 'application/json'})
        g = page.request.get(URL + '/__machines/ability').json()
        check(g.get('ok') and len(g.get('machines', [])) == 4 and len(g.get('jobs', [])) == 7, 'GET __machines/ability 回 4 台与活清单')
        for path, body, what in (('__machines/ability/edit', {'id': 'demo-a', 'op': 'add', 'field': 'roles', 'value': 'x'}, '坏字段'),
                                 ('__machines/ability/edit', {'id': '../x', 'op': 'note', 'value': ''}, '坏机器编号'),
                                 ('__machines/ability/edit', {'id': 'demo-a', 'op': 'note', 'value': '两行\n文字'}, '备注换行'),
                                 ('__machines/ability/undo', {'hid': '../x'}, '坏历史编号')):
            res = api(path, body)
            log.append({'url': '/' + path, 'method': 'POST', 'request': body, 'status': res.status, 'response': res.text()[:300]})
            check(res.status >= 400, f'{what} 被拒（{res.status}）')
        res = api('__machines/ability/edit', {'id': 'demo-a', 'op': 'add', 'field': 'hide', 'value': 'nope'})
        check(res.json().get('ok') is False, '活清单里没有的建议被中转拒绝')
        res = api('__machines/ability/edit', {'id': 'demo-old', 'op': 'note', 'value': 'x'})
        check(res.json().get('ok') is False, '退役机被中转拒绝')
        res = page.request.post(URL + '/__machines/ability/edit', data='{}', headers={'Content-Type': 'application/json'})
        check(res.status == 403, f'不同源（无 Origin）被拒（{res.status}）')

        body = page.inner_text('#content')
        check('undefined' not in body and 'NaN' not in body, '页面没有 undefined / NaN')
        check(not errors, f'无脚本错误 {errors[:3]}')
        browser.close()
    with open(os.path.join(OUT, 'ability-evidence.json'), 'w', encoding='utf-8') as f:
        json.dump({'url': URL, 'fails': fails, 'errors': errors, 'requests': log}, f, ensure_ascii=False, indent=1)
    print('全过' if not fails else f'{len(fails)} 项失败')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
