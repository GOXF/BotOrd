#!/usr/bin/env python3
"""规则总指纹：audit.py --fp 与规则服务 fingerprint 共用（2026-12-13 加）。
总指纹 = 下列文件「路径 指纹」逐行拼起来再取 sha256 前 12 位；任何一份规则或文档变了，总指纹就变。"""
import glob, hashlib, os

import sys
import json
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rulecatalog as catalog

RULE_FILES = [p for p in catalog.BY_PATH if not p.startswith(("docs/", "templates/OPENING"))]
GLOBS = ('templates/OPENING*.md', 'docs/*.md')   # docs/plans/ 是计划，不算规则


def fp_file(path):
    try:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return '缺失'


def rule_files(root):
    fs = [f for f in RULE_FILES if os.path.isfile(os.path.join(root, f))]
    for pat in GLOBS:
        fs += sorted(os.path.relpath(f, root) for f in glob.glob(os.path.join(glob.escape(os.fspath(root)), pat)))
    return fs


def each(root):
    # 旧接口沿用原路径和顺序，但不跟随越界链接或读取未登记内容。
    return [(f, fp_file(source(root, f.replace("\\", "/")))) for f in rule_files(root)]


def total(pairs):
    return hashlib.sha256(''.join('%s %s\n' % x for x in pairs).encode()).hexdigest()[:12]


def source(root, rel):
    """只允许目录中逐项登记的公开文件，禁止链接和越界。"""
    if rel not in catalog.BY_PATH:
        raise ValueError("未登记的规则路径")
    base = Path(root).resolve()
    path = base / rel
    if path.resolve() != path or not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("规则缺失或含链接：" + rel)
    return path


def applicable(root):
    """新版适用性另算，不改变 each/total 及旧平台分隔符。"""
    catalog.validate()
    actual = {p.replace("\\", "/") for p in rule_files(root)}
    if actual != catalog.BY_PATH.keys():
        raise ValueError("指纹与目录不一致：" + ", ".join(sorted(actual ^ catalog.BY_PATH.keys())))
    records = [json.dumps([catalog.REQUIREMENTS, catalog.RELATIONS], sort_keys=True) + "\n"]
    for key, (path, _) in sorted(catalog.RULES.items()):
        data = source(root, path).read_bytes()
        if not data.decode("utf-8-sig").strip():
            raise ValueError("规则正文为空：" + path)
        digest = hashlib.sha256(data).hexdigest()
        records.append(f"{key} {path} {catalog.impacts(path)} {digest}\n")
    return hashlib.sha256("".join(records).encode()).hexdigest()
