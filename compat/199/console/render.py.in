#!/usr/bin/env python3
"""控制台（ops 页面）生成：把 console/src、console/systemd 里的 @@名字@@ 换成服务器私密文件里的真值，写到运行目录。
仓库公开，IP、域名、账号、机器名、钥匙路径只放服务器（GLOBAL-RULES：仓库公开时只放通用内容）。
用法：python3 console/render.py [--vars 私密值.json] [--out 运行目录] [--dry-run]
  默认 --vars $CONSOLE_VARS 或 /root/infra-page/console.vars.json，--out /root/infra-page。
  只写代码和模板；运行目录里的数据（*.json、life/、bak/、auth.json、out.html）不碰。
  内容变了才写，旧文件先备份到 <运行目录>/bak/render-时间/。systemd 单元生成到 <运行目录>/systemd/，不自动装。
退出码：0 成功；2 有占位符在私密文件里没有值（一个都不写）。"""
import argparse, json, os, re, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
TOK = re.compile(r'@@([A-Z0-9_]+)@@')
BIN = ('.woff2',)


def files():
    for sub, dst in (('src', ''), ('systemd', 'systemd')):
        base = os.path.join(HERE, sub)
        for root, dirs, fs in os.walk(base):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for f in sorted(fs):
                p = os.path.join(root, f)
                yield p, os.path.join(dst, os.path.relpath(p, base))


def render(text, v):
    return TOK.sub(lambda m: v[m.group(1)], text)


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument('--vars', default=os.environ.get('CONSOLE_VARS', '/root/infra-page/console.vars.json'))
    a.add_argument('--out', default='/root/infra-page')
    a.add_argument('--dry-run', action='store_true')
    o = a.parse_args(argv)
    v = json.load(open(o.vars, encoding='utf-8'))
    plan, missing = [], set()
    for src, rel in files():
        if src.endswith(BIN) or os.path.basename(src) == 'enabled':
            data = open(src, 'rb').read()
        else:
            t = open(src, encoding='utf-8').read()
            missing |= {k for k in TOK.findall(t) if k not in v}
            data = render(t, v).encode('utf-8') if not missing else b''
        plan.append((rel, data, src))
    if missing:
        print('私密文件缺这些值，一个都没写：' + '、'.join(sorted(missing)), file=sys.stderr)
        return 2
    bak = os.path.join(o.out, 'bak', 'render-' + time.strftime('%Y%m%d-%H%M%S'))
    changed = []
    for rel, data, src in plan:
        dst = os.path.join(o.out, rel)
        if os.path.exists(dst) and open(dst, 'rb').read() == data:
            continue
        changed.append(rel)
        if o.dry_run:
            continue
        if os.path.exists(dst):
            os.makedirs(os.path.dirname(os.path.join(bak, rel)), exist_ok=True)
            shutil.copy2(dst, os.path.join(bak, rel))
        os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
        tmp = dst + '.render-tmp'
        open(tmp, 'wb').write(data)
        shutil.copymode(src, tmp)
        os.replace(tmp, dst)
    print(('（试跑）会改 ' if o.dry_run else '已改 ') + str(len(changed)) + ' 个：' + ('、'.join(changed) or '无'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
