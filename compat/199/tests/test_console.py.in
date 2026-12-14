"""console/：仓库里不许有真 IP、域名、账号；占位符都在 vars.example.json 里；render.py 能生成、缺值时一个都不写。"""
import json, os, re, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C = os.path.join(ROOT, 'console')
BAD = re.compile(r'(?<![\d.])(?!127\.0\.0\.1)(?:\d{1,3}\.){3}\d{1,3}(?![\d.])|\d{1,3}-\d{1,3}-\d{1,3}-\d{1,3}\.sslip|fanjj|haisiku|botunion|785937070|f85937070|DESKTOP-[A-Z0-9]{5}')
ex = json.load(open(os.path.join(C, 'vars.example.json')))
used = set()
for root, dirs, fs in os.walk(C):
    for f in fs:
        if f.endswith('.woff2') or f == 'enabled': continue
        t = open(os.path.join(root, f), encoding='utf-8').read()
        hit = BAD.findall(t)
        assert not hit, (f, hit)
        used |= set(re.findall(r'@@([A-Z0-9_]+)@@', t))
assert used <= set(ex), used - set(ex)
with tempfile.TemporaryDirectory() as d:
    vp = os.path.join(d, 'v.json'); json.dump(ex, open(vp, 'w'))
    r = subprocess.run([sys.executable, os.path.join(C, 'render.py'), '--vars', vp, '--out', os.path.join(d, 'run')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    g = open(os.path.join(d, 'run', 'gen.py'), encoding='utf-8').read()
    assert '@@' not in g and 'example-' in g
    r2 = subprocess.run([sys.executable, os.path.join(C, 'render.py'), '--vars', vp, '--out', os.path.join(d, 'run')], capture_output=True, text=True)
    assert '已改 0 个' in r2.stdout, r2.stdout          # 没变不写
    json.dump({}, open(vp, 'w'))
    r3 = subprocess.run([sys.executable, os.path.join(C, 'render.py'), '--vars', vp, '--out', os.path.join(d, 'run2')], capture_output=True, text=True)
    assert r3.returncode == 2 and not os.path.exists(os.path.join(d, 'run2'))
print('test_console 通过')
