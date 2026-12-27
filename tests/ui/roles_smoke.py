"""机器定位冒烟测试（Playwright，Python；2026-12-28）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] python3 tests/ui/roles_smoke.py <证据目录>
被测服务的中转要按 __machines/* 协议回包（roles / role / role-undo / role-catalog），数据用 tests/fixtures/roles-devices.json
这份合成登记表（机器编号与 overview-p2.json 一致，所以要配 BOTORD_FIXTURE=p2 的全貌夹具）。不带任何真实数据。
检查：#p19 每张机器卡有 定位 / 负责什么 / 现在→目标；按定位分组（角色表顺序 + 未定位）与按地区切换；
点「定位」改并写回（发 __machines/role，卡片就地更新）；历史里能撤回（发 __machines/undo，卡片恢复）；
角色表能加角色、删在用角色被拒；非法请求被拒；全程无脚本错误、无 undefined/NaN。
证据：<证据目录>/roles-evidence.json（每个 __machines 请求与响应）和各步截图。退出码 0 = 全过。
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
            except Exception:
                body = r.text()[:500]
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
        heads = lambda: page.locator('[data-testid=machine-group]').all_inner_texts()
        shot('roles-1-by-role.png')

        n = page.locator('[data-testid=machine-card]').count()
        check(n == 4, f'机器卡 4 张（实际 {n}）')
        for tid in ('machine-role', 'machine-duties', 'machine-nowtarget'):
            k = page.locator(f'[data-testid={tid}]').count()
            check(k == n, f'每张卡都有 {tid}（{k}/{n}）')
        check('主控' in card('demo-a').inner_text() and '工作台' in card('demo-a').inner_text(), '演示机甲：定位主控、负责项标签')
        b = card('demo-b').locator('[data-testid=machine-nowtarget]').inner_text()
        check('现在' in b and '负担重' in b and '目标' in b and '减负' in b, f'演示机乙：现在/目标两个都显示（{b}）')
        check('未定位' in card('demo-pc').inner_text(), '演示电脑：未定位')
        h = heads()
        check(any(x.startswith('服务器 · 主控（1）') for x in h) and any(x.startswith('电脑（1）') for x in h)
              and any(x.startswith('未定位（1）') for x in h), f'按定位分组（{h}）')
        check(not any('待退役' in x for x in h), '没有机器的角色不出分组')

        page.click('[data-testid=group-region]')
        page.wait_for_timeout(300)
        h = heads()
        check(any(x.startswith('示例城甲（1）') for x in h) and any(x.startswith('电脑（2）') for x in h), f'按地区分组（{h}）')
        shot('roles-2-by-region.png')
        page.click('[data-testid=group-role]')
        page.wait_for_timeout(300)

        # 改定位：演示电脑 → 电脑，带一句话和两项负责项
        card('demo-pc').locator('[data-testid=machine-role]').click()
        page.wait_for_timeout(300)
        page.select_option('[data-testid=rl-role]', 'pc')
        page.fill('[data-testid=rl-line]', '演示生产机')
        page.fill('[data-testid=rl-duties]', '生产、备份落点')
        page.fill('[data-testid=rl-now]', '演示现在')
        page.fill('[data-testid=rl-target]', '演示目标')
        shot('roles-3-edit.png')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        sent = [x for x in log if x['url'].endswith('/__machines/role')]
        check(bool(sent) and sent[-1]['request'] == {'id': 'demo-pc', 'position': {
            'role': 'pc', 'line': '演示生产机', 'duties': ['生产', '备份落点'], 'now': '演示现在', 'target': '演示目标'}},
            '保存发 __machines/role（整份定位）')
        t = card('demo-pc').inner_text()
        check('演示生产机' in t and '备份落点' in t and '演示目标' in t, '卡片就地更新')
        check(any(x.startswith('电脑（2）') for x in heads()), '改后分组跟着变')
        shot('roles-4-saved.png')

        # 历史与撤回
        page.locator('[data-testid=role-history] summary').click()
        page.wait_for_timeout(200)
        hist = page.locator('[data-testid=role-history]')
        check('演示电脑' in hist.inner_text() and '演示生产机' in hist.inner_text(), '历史里有这次改动')
        shot('roles-5-history.png')
        hist.locator('button', has_text='撤回').first.click()
        page.wait_for_timeout(WAIT)
        check(any(x['url'].endswith('/__machines/undo') and x['response'].get('ok') for x in log), '撤回发 __machines/undo 且成功')
        check('未定位' in card('demo-pc').inner_text(), '撤回后卡片恢复未定位')
        page.locator('[data-testid=role-history] summary').click()  # 撤回后整页重画，历史又是收起的
        page.wait_for_timeout(200)
        check('已撤回' in page.locator('[data-testid=role-history]').inner_text(), '原条目标「已撤回」')
        shot('roles-6-undone.png')

        # 角色表：加一个角色；删在用角色被拒
        page.click('button:has-text("角色表")')
        page.wait_for_timeout(300)
        cat = page.input_value('[data-testid=rl-cat]')
        page.fill('[data-testid=rl-cat]', cat + '\nbackup | 备份 | 服务器 | 合成')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        r = [x for x in log if x['url'].endswith('/__machines/catalog')]
        check(bool(r) and r[-1]['response'].get('ok') and any(c['id'] == 'backup' for c in r[-1]['response']['catalog']), '角色表加「备份」')
        page.click('button:has-text("角色表")')
        page.wait_for_timeout(300)
        page.fill('[data-testid=rl-cat]', 'pc | 电脑 | 电脑 |')
        page.click('#modal button.primary')
        page.wait_for_timeout(WAIT)
        r = [x for x in log if x['url'].endswith('/__machines/catalog')]
        check(r[-1]['response'].get('ok') is False and '不能删' in str(r[-1]['response'].get('detail')), '删在用角色被拒')
        shot('roles-7-catalog-refused.png')
        page.keyboard.press('Escape')

        # 接口：软件直接调（同一会话），非法请求被拒
        api = lambda path, body: page.request.post(URL + '/' + path, data=json.dumps(body, ensure_ascii=False),
                                                  headers={'Origin': URL, 'Content-Type': 'application/json'})
        g = page.request.get(URL + '/__machines/roles').json()
        check(g.get('ok') and len(g.get('catalog', [])) == 6 and 'demo-a' in g.get('positions', {}), 'GET __machines/roles 回角色表与定位')
        for path, body, what in (('__machines/role', {'id': 'demo-a', 'position': {'ip': '192.0.2.1'}}, '定位多余字段'),
                                 ('__machines/role', {'id': '../x', 'position': {}}, '坏机器编号'),
                                 ('__machines/undo', {'hid': '../x'}, '坏历史编号'),
                                 ('__machines/catalog', {'catalog': [{'id': 'a', 'name': '甲', 'group': '手机'}]}, '坏大类')):
            res = api(path, body)
            log.append({'url': '/' + path, 'method': 'POST', 'request': body, 'status': res.status, 'response': res.text()[:300]})
            check(res.status >= 400, f'{what} 被拒（{res.status}）')
        res = api('__machines/role', {'id': 'demo-a', 'position': {'role': 'nope'}})
        check(res.json().get('ok') is False, '角色表里没有的角色被中转拒绝')
        res = page.request.post(URL + '/__machines/role', data='{}', headers={'Content-Type': 'application/json'})
        check(res.status == 403, f'不同源（无 Origin）被拒（{res.status}）')

        body = page.inner_text('#content')
        check('undefined' not in body and 'NaN' not in body, '页面没有 undefined / NaN')
        check(not errors, f'无脚本错误 {errors[:3]}')
        browser.close()
    with open(os.path.join(OUT, 'roles-evidence.json'), 'w', encoding='utf-8') as f:
        json.dump({'url': URL, 'fails': fails, 'errors': errors, 'requests': log}, f, ensure_ascii=False, indent=1)
    print('全过' if not fails else f'{len(fails)} 项失败')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
