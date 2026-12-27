"""「全貌」页冒烟测试（Playwright，Python）。
用法：BOTORD_URL=<地址> [BOTORD_PASSWORD=<访问密码>] python3 tests/ui/overview_smoke.py <截图目录>
不带真实数据：页面数据由被测服务自己提供（本机测试实例或夹具服务）。按 data-testid 定位。
检查：10 个全貌页都能打开且无脚本错误；旧 #p8/#p9 自动转到全貌；机器卡 MCP、SSH 两栏并排；搜索有结果；编辑抽屉能打开。
"""
import os
import sys

from playwright.sync_api import sync_playwright

URL = os.environ.get('BOTORD_URL', 'http://127.0.0.1:8791').rstrip('/')
PASSWORD = os.environ.get('BOTORD_PASSWORD', '')
OUT = sys.argv[1] if len(sys.argv) > 1 else '.'
PAGES = {19: '机器', 20: '线路', 21: '监控', 22: '域名', 23: '账号与凭据', 24: '服务商与到期', 25: '订阅与节点',
         26: '待办', 27: '备份', 28: '定时任务'}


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
            page.wait_for_load_state('load')
        for n, title in PAGES.items():
            page.goto(f'{URL}/#p{n}')
            page.wait_for_timeout(1200)
            if page.inner_text('h1') != title:
                fails.append(f'#p{n} 标题不是 {title}')
            page.screenshot(path=os.path.join(OUT, f'p{n}.png'))
        for old, new in ((8, 19), (9, 21), (10, 21)):
            page.goto(f'{URL}/#p{old}')
            page.wait_for_timeout(400)
            if page.evaluate('location.hash') != f'#p{new}':
                fails.append(f'#p{old} 没有转到 #p{new}')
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
        browser.close()
    print('cards', cards, 'errors', errors, 'fails', fails)
    sys.exit(1 if errors or fails else 0)


if __name__ == '__main__':
    main()
