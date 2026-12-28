"""七中心冒烟测试（Playwright，Python；2026-12-27 全貌并入七中心后）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] python3 tests/ui/overview_smoke.py <截图目录>
不带真实数据：页面数据由被测服务自己提供（本机测试实例或夹具服务）。按 data-testid 定位。
检查：顶栏只有七中心 + 系统设置、没有「全貌」；原全貌各页在新中心里能打开、面包屑是新中心、无脚本错误、无 undefined/NaN；
旧 #p6/#p8/#p9/#p10/#p26/#p31 与 /overview 自动转到新位置；机器卡 MCP、SSH 两栏并排、带到期推送；
新位置的块都在（值得留意、各项目待办、项目×机器、推送类后台任务、推送通道 24 小时、密码库条目、云账号、公钥…），缺数据显示「暂无」；
顶栏全站搜索能搜到机器与站点；编辑抽屉有到期推送（due）输入框。
BOTORD_FIXTURE=empty 时新块都要显示「暂无」；BOTORD_FIXTURE=p2 时按 tests/fixtures/overview-p2.json 与 vault-catalog.json 的合成数据再查：
MCP 条目按条目名第二段挂机器卡、GitHub 对照标记 2 条、搜索能搜到新块、待办勾选/添加会发 __overview/todo、改到期推送会发 field=due。
"""
import os
import sys

from playwright.sync_api import sync_playwright

URL = os.environ.get('BOTORD_URL', 'http://127.0.0.1:8791').rstrip('/')
PASSWORD = os.environ.get('BOTORD_PASSWORD', '')
OUT = sys.argv[1] if len(sys.argv) > 1 else '.'
FIXTURE = os.environ.get('BOTORD_FIXTURE', '')
WAIT = int(os.environ.get('BOTORD_WAIT', '1500'))
NAV = ['控制中心', '任务中心', '日历日程', '项目中心', 'AI 协作中心', '资源中心', '消息中心', '系统设置']
# 页号: (标题, 所属中心, 必须出现的区块)
PAGES = {
    0: ('工作总览', '控制中心', ['alerts']),
    21: ('监控', '控制中心', []),
    29: ('后台任务', '控制中心', []),
    28: ('定时任务', '控制中心', []),
    27: ('备份', '控制中心', []),
    32: ('CI', '控制中心', ['ci-runners']),
    33: ('定时', '控制中心', ['sched-tasks']),
    1: ('任务中心', '任务中心', ['todos']),
    4: ('项目列表', '项目中心', ['project-machines']),
    19: ('机器', '资源中心', ['machine-card']),
    20: ('线路', '资源中心', []),
    25: ('订阅与节点', '资源中心', ['routing']),
    22: ('域名', '资源中心', []),
    30: ('站点', '资源中心', []),
    24: ('服务商与到期', '资源中心', ['provider-links']),
    23: ('账号与凭据', '资源中心', ['vault-list', 'cloud-accounts', 'ssh-keys']),
    11: ('通知订阅', '消息中心', ['push-jobs']),
    12: ('发送记录', '消息中心', ['push-channels']),
}
MOVED = {6: 23, 8: 19, 9: 21, 10: 21, 26: 1, 31: 4}


def go(page, path):
    page.goto(URL + path, wait_until='domcontentloaded')
    page.wait_for_timeout(WAIT)


def main():
    errors, fails = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: errors.append(str(e)))
        if PASSWORD:
            page.goto(URL + '/login')
            page.fill('input[type=password]', PASSWORD)
            page.keyboard.press('Enter')
            page.wait_for_url(lambda u: '/login' not in u)
        go(page, '/#p0')
        nav = page.locator('#nav button').all_inner_texts()
        if [n.strip() for n in nav] != NAV:
            fails.append(f'顶栏不对：{nav}')
        for n, (title, center, blocks) in PAGES.items():
            go(page, f'/#p{n}')
            if page.inner_text('h1') != title:
                fails.append(f'#p{n} 标题不是 {title}')
            crumb = page.inner_text('#content > small')
            if not crumb.startswith(center):
                fails.append(f'#p{n} 不在 {center}（面包屑 {crumb}）')
            if page.locator('#nav button.current').inner_text().strip() != center:
                fails.append(f'#p{n} 顶栏高亮不是 {center}')
            for b in blocks:
                if not page.locator(f'[data-testid={b}]').count():
                    fails.append(f'#p{n} 缺区块 {b}')
            text = page.inner_text('#content')
            for bad in ('undefined', 'NaN', '[object Object]'):
                if bad in text:
                    fails.append(f'#p{n} 出现 {bad}')
            if FIXTURE == 'empty' and blocks and n not in (0, 19) and '暂无' not in text:
                fails.append(f'#p{n} 缺数据时没有显示「暂无」')
            page.screenshot(path=os.path.join(OUT, f'p{n}.png'), full_page=True)
        for old, new in MOVED.items():
            go(page, f'/#p{old}')
            if page.evaluate('location.hash') != f'#p{new}':
                fails.append(f'#p{old} 没有转到 #p{new}')
        for path, want in (('/overview#p20', '#p20'), ('/overview', '#p19'), ('/overview#p26', '#p1')):
            go(page, path)
            if page.evaluate('location.hash') != want or page.inner_text('h1') != PAGES[int(want[2:])][0]:
                fails.append(f'{path} 没有停在 {want}')
        go(page, '/#p19')
        cards = page.locator('[data-testid=machine-card]').count()
        if FIXTURE != 'empty' and (not cards or page.locator('[data-testid=col-mcp]').count() != cards or
                                   page.locator('[data-testid=col-ssh]').count() != cards or
                                   page.locator('[data-testid=machine-due]').count() != cards):
            fails.append('机器卡没有 MCP / SSH 两栏或到期推送')
        if cards:
            page.locator('[data-testid=machine-card]').first.get_by_role('button', name='编辑').click()
            page.wait_for_timeout(300)
            if not page.locator('#oe-note').count() or not page.locator('[data-testid=edit-due]').count():
                fails.append('编辑抽屉没打开或没有到期推送输入框')
            page.screenshot(path=os.path.join(OUT, 'edit.png'))
            page.keyboard.press('Escape')
        search(page, fails, ['.com'] if FIXTURE != 'empty' else [])
        if FIXTURE == 'p2':
            fixture_checks(page, fails)
        browser.close()
    print('cards', cards, 'errors', errors, 'fails', fails)
    sys.exit(1 if errors or fails else 0)


def search(page, fails, queries):
    """顶栏放大镜打开全站搜索；每个词都要有结果。"""
    page.locator('[data-testid=site-search]').click()
    page.wait_for_timeout(600)
    if not page.locator('[data-testid=ov-search]').count():
        fails.append('全站搜索没打开')
        return
    for q in queries:
        page.fill('[data-testid=ov-search]', q)
        page.wait_for_timeout(300)
        if not page.locator('[data-testid=ov-hits] button').count():
            fails.append(f'搜索 {q} 没有结果')
    page.screenshot(path=os.path.join(OUT, 'search.png'))
    page.fill('[data-testid=ov-search]', '')
    page.keyboard.press('Escape')


def fixture_checks(page, fails):
    """合成数据专用：搜索、标记、待办写回请求、到期推送写回请求、去重。"""
    sent = []
    page.on('request', lambda r: sent.append(r.post_data_json)
            if r.url.endswith('__overview/todo') or r.url.endswith('__overview/edit') else None)
    go(page, '/#p0')
    search(page, fails, ['演示机甲', 'app.example.com', 'tool.example.org', 'demo-runner', 'ORDER-DEMO-0001',
                         'SHA256:DEMO', 'DemoProj', '演示早报推送'])
    page.locator('[data-testid=site-search]').click()
    page.wait_for_timeout(300)
    page.fill('[data-testid=ov-search]', 'tool.example.org')
    page.wait_for_timeout(300)
    page.locator('[data-testid=ov-hits] button').first.click()
    page.wait_for_timeout(WAIT)
    if page.evaluate('location.hash') != '#p30':
        fails.append('点搜索结果没有跳到站点页')
    go(page, '/#p19')
    dev = page.locator('[data-ovid=demo-dev] [data-testid=col-mcp]').inner_text()
    host = page.locator('[data-ovid=demo-a] [data-testid=col-mcp]').inner_text()
    if '经演示机甲中转' not in dev or '经演示机甲中转' in host or 'MCP/演示机甲' not in host:
        fails.append('MCP 库条目没有按条目名里的机器名挂到对应机器卡（需 BOTORD_VAULT_CATALOG=tests/fixtures/vault-catalog.json）')
    if '2027-01-20 18:00' not in page.locator('[data-ovid=demo-a] [data-testid=machine-due]').inner_text():
        fails.append('机器卡没有显示到期推送 2027-01-20 18:00')
    page.locator('[data-ovid=demo-a]').get_by_role('button', name='编辑').click()
    page.wait_for_timeout(300)
    page.fill('[data-testid=edit-due]', '2027-02-01')
    page.get_by_role('button', name='保存').click()
    page.wait_for_timeout(800)
    go(page, '/#p4')
    if 'DemoProj' not in page.inner_text('[data-testid=project-machines]') or not page.locator('[data-testid=pm-cell]').count():
        fails.append('项目列表里没有项目×机器')
    go(page, '/#p11')
    if '演示早报推送' not in page.inner_text('[data-testid=push-jobs]'):
        fails.append('通知订阅里没有推送类后台任务')
    go(page, '/#p29')
    if '演示早报推送' in page.inner_text('#content') or '演示盯盘' not in page.inner_text('#content'):
        fails.append('后台任务页没有去掉推送类（应只在通知订阅出现）')
    go(page, '/#p23')
    if page.inner_text('#content').count('MCP/演示机甲') != 1:
        fails.append('账号与凭据页同一库条目出现不止一次')
    go(page, '/#p1')
    marks = page.locator('[data-testid=gh-mark]')
    if marks.count() != 2:
        fails.append(f'GitHub 对照标记应为 2 条，实际 {marks.count()}')
    page.locator('[data-testid=todo-check]').first.check()
    page.wait_for_timeout(500)
    page.fill('[data-testid=todo-text]', '合成数据：新加一条')
    page.locator('[data-testid=todos]').get_by_role('button', name='添加').click()
    page.wait_for_timeout(500)
    page.screenshot(path=os.path.join(OUT, 'todo.png'), full_page=True)
    want = [{'id': 'demo-a', 'field': 'due', 'value': '2027-02-01'},
            {'op': 'done', 'id': 'demo-proj:0a1b2c3d'}, {'op': 'add', 'file': 'demo-proj', 'text': '合成数据：新加一条'}]
    if sent != want:
        fails.append(f'写回请求不对：{sent}')


if __name__ == '__main__':
    main()
