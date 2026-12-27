"""「全貌」页冒烟测试（Playwright，Python）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] python3 tests/ui/overview_smoke.py <截图目录>
不带真实数据：页面数据由被测服务自己提供（本机测试实例或夹具服务）。按 data-testid 定位。
检查：14 个全貌页都能打开且无脚本错误；旧 #p8/#p9 自动转到全貌；机器卡 MCP、SSH 两栏并排；搜索有结果；编辑抽屉能打开；
第二阶段新块（后台任务与推送、CI、站点、项目×机器、云账号、公钥、服务商链接、分流）都有区块，缺数据时显示「暂无」。
BOTORD_FIXTURE=empty 时（tests/fixtures/overview-empty.json）新页都要显示「暂无」；BOTORD_FIXTURE=p2 时按 tests/fixtures/overview-p2.json 与 vault-catalog.json 的合成数据再查：MCP 条目按条目名第二段挂机器卡、GitHub 对照标记 2 条、搜索能搜到新块、待办勾选/添加会发 __overview/todo。
"""
import os
import sys

from playwright.sync_api import sync_playwright

URL = os.environ.get('BOTORD_URL', 'http://127.0.0.1:8791').rstrip('/')
PASSWORD = os.environ.get('BOTORD_PASSWORD', '')
OUT = sys.argv[1] if len(sys.argv) > 1 else '.'
PAGES = {19: '机器', 20: '线路', 21: '监控', 22: '域名', 23: '账号与凭据', 24: '服务商与到期', 25: '订阅与节点',
         26: '待办', 27: '备份', 28: '定时任务', 29: '后台任务与推送', 30: '站点', 31: '项目×机器', 32: 'CI'}
BLOCKS = {29: 'push-channels', 32: 'ci-runners', 31: 'project-machines', 23: 'cloud-accounts', 24: 'provider-links',
          25: 'routing'}
FIXTURE = os.environ.get('BOTORD_FIXTURE', '')
WAIT = int(os.environ.get('BOTORD_WAIT', '1200'))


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
        for n, title in PAGES.items():
            page.goto(f'{URL}/#p{n}')
            page.wait_for_timeout(WAIT)
            if page.inner_text('h1') != title:
                fails.append(f'#p{n} 标题不是 {title}')
            if n in BLOCKS and not page.locator(f'[data-testid={BLOCKS[n]}]').count():
                fails.append(f'#p{n} 缺区块 {BLOCKS[n]}')
            if FIXTURE == 'empty' and n >= 29 and '暂无' not in page.inner_text('#content'):
                fails.append(f'#p{n} 缺数据时没有显示「暂无」')
            page.screenshot(path=os.path.join(OUT, f'p{n}.png'), full_page=True)
        for old, new in ((8, 19), (9, 21), (10, 21)):
            page.goto(f'{URL}/#p{old}')
            page.wait_for_timeout(400)
            if page.evaluate('location.hash') != f'#p{new}':
                fails.append(f'#p{old} 没有转到 #p{new}')
        for path, want in (('/overview#p20', '#p20'), ('/overview', '#p19')):
            page.goto(URL + path)
            page.wait_for_timeout(WAIT)
            if page.evaluate('location.hash') != want or page.inner_text('h1') != PAGES[int(want[2:])]:
                fails.append(f'{path} 没有停在 {want}')
        page.goto(f'{URL}/#p19')
        page.wait_for_timeout(1200)
        cards = page.locator('[data-testid=machine-card]').count()
        if not cards or page.locator('[data-testid=col-mcp]').count() != cards or \
                page.locator('[data-testid=col-ssh]').count() != cards:
            fails.append('机器卡没有 MCP / SSH 两栏')
        page.fill('[data-testid=ov-search]', '.com')
        page.wait_for_timeout(300)
        if not page.locator('[data-testid=ov-hits] button').count():
            fails.append('搜索 .com 没有结果')
        page.screenshot(path=os.path.join(OUT, 'search.png'))
        page.fill('[data-testid=ov-search]', '')
        page.locator('[data-testid=machine-card]').first.get_by_role('button', name='编辑').click()
        page.wait_for_timeout(300)
        if not page.locator('#oe-note').count():
            fails.append('编辑抽屉没打开')
        page.screenshot(path=os.path.join(OUT, 'edit.png'))
        if FIXTURE == 'p2':
            fixture_checks(page, fails)
        browser.close()
    print('cards', cards, 'errors', errors, 'fails', fails)
    sys.exit(1 if errors or fails else 0)


def fixture_checks(page, fails):
    """合成数据专用：标记、搜索、待办写回请求。"""
    page.keyboard.press('Escape')
    sent = []
    page.on('request', lambda r: sent.append(r.post_data_json) if r.url.endswith('__overview/todo') else None)
    page.goto(f'{URL}/#p19')
    page.wait_for_timeout(800)
    for q in ('demo-runner', 'ORDER-DEMO-0001', 'tool.example.org', 'SHA256:DEMO'):
        page.fill('[data-testid=ov-search]', q)
        page.wait_for_timeout(200)
        if not page.locator('[data-testid=ov-hits] button').count():
            fails.append(f'搜索 {q} 没有结果')
    page.fill('[data-testid=ov-search]', '')
    page.goto(f'{URL}/#p19')
    page.wait_for_timeout(800)
    dev = page.locator('[data-ovid=demo-dev] [data-testid=col-mcp]').inner_text()
    host = page.locator('[data-ovid=demo-a] [data-testid=col-mcp]').inner_text()
    if '经演示机甲中转' not in dev or '经演示机甲中转' in host or 'MCP/演示机甲' not in host:
        fails.append('MCP 库条目没有按条目名里的机器名挂到对应机器卡（需 BOTORD_VAULT_CATALOG=tests/fixtures/vault-catalog.json）')
    page.goto(f'{URL}/#p26')
    page.wait_for_timeout(800)
    marks = page.locator('[data-testid=gh-mark]')
    if marks.count() != 2:
        fails.append(f'GitHub 对照标记应为 2 条，实际 {marks.count()}')
    page.locator('[data-testid=todo-check]').first.check()
    page.wait_for_timeout(500)
    page.fill('[data-testid=todo-text]', '合成数据：新加一条')
    page.get_by_role('button', name='添加').click()
    page.wait_for_timeout(500)
    page.screenshot(path=os.path.join(OUT, 'todo.png'), full_page=True)
    want = [{'op': 'done', 'id': 'demo-proj:0a1b2c3d'}, {'op': 'add', 'file': 'demo-proj', 'text': '合成数据：新加一条'}]
    if sent != want:
        fails.append(f'待办写回请求不对：{sent}')


if __name__ == '__main__':
    main()
