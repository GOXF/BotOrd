#!/usr/bin/env python3
"""隐私检查：python3 bin/privacy-check.py [目录]。发现 IP、令牌、私钥等就列出并以 1 退出。
允许：127.0.0.1、0.0.0.0、文档示例网段 192.0.2.x / 198.51.100.x / 203.0.113.x、尖括号占位符。"""
import os, re, sys
root = sys.argv[1] if len(sys.argv) > 1 else '.'
PATS = {
    'IP 地址': re.compile(r'\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)(?:\d{1,3}\.){3}\d{1,3}\b'),
    'GitHub 令牌': re.compile(r'\b(ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}'),
    '私钥': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    'API 密钥': re.compile(r'\b(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b'),
    'Windows 用户目录': re.compile(r'C:\\Users\\[^\\<\s]+', re.I),
}
bad = 0
for d, dirs, files in os.walk(root):
    dirs[:] = [x for x in dirs if x not in ('.git', 'node_modules')]
    for f in files:
        p = os.path.join(d, f)
        if p.endswith('privacy-check.py'): continue
        try: text = open(p, encoding='utf-8').read()
        except (UnicodeDecodeError, OSError): continue
        for n, line in enumerate(text.splitlines(), 1):
            for name, pat in PATS.items():
                if pat.search(line):
                    print('✖ %s:%d 疑似%s：%s' % (p, n, name, line.strip()[:80])); bad += 1
print('隐私检查：%s' % ('发现 %d 处，请改成尖括号占位符' % bad if bad else '通过'))
sys.exit(1 if bad else 0)
