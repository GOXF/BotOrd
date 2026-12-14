#!/usr/bin/env python3
"""认领：claim.py <仓库|-> "关键词" --who <持有人> [--eta <北京时间>] [--task <任务>]
查看：claim.py --list（不含代次凭据）
续期/释放：claim.py --renew 或 --release <占位文件名> --who <持有人> --task <任务> --generation <认领回执>
旧式无代次占位只读，人工核实后迁移。退出码 0 成功，1 冲突或证据不足，2 参数错。"""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))
import guardstate


def amend(locks, args):
    name = args.release or args.renew
    if not re.fullmatch(r"[\w-]+\.txt", name) or not all((args.who, args.task, args.generation)):
        return 1
    path = locks / name
    entry = guardstate.read(path)
    proof = hashlib.sha256(args.generation.encode()).hexdigest()
    if (entry.get("task") != args.task or entry.get("who") != args.who
            or not hmac.compare_digest(proof, entry.get("generation", ""))):
        return 1
    if args.release:
        path.unlink()
    else:
        os.utime(path)
    print("已释放" if args.release else "已续期", name)
    return 0


def claim(locks, args):
    repo = args.repo
    words = args.words.lower().split()
    if (not words or not args.who.strip() or (repo != "-" and
            (not re.fullmatch(r"[\w][\w-]*/[\w.-]+", repo) or repo.split("/")[-1] in (".", "..")))):
        return 2
    slug = re.sub(r"[^\w-]+", "-", ("local" if repo == "-" else repo.replace("/", "_")) + "__" + "-".join(words))[:80]
    task = args.task or slug
    path = locks / (slug + ".txt")
    for other in locks.glob("*.txt"):
        if other.is_symlink():
            return 1
        text = other.read_text(encoding="utf-8")
        try:
            entry = json.loads(text)
        except ValueError:
            entry = {}
        if (path == other or entry.get("task") == task
                or any(w in (other.name + text).lower() for w in words)):
            print("✖ 可能重复认领：", other.name)
            return 1
    if repo != "-":
        import urllib.request
        token = Path("/root/keys/github-pat.txt").read_text().strip()
        url = f"https://api.github.com/repos/{repo}/pulls?state=open&per_page=100"
        page = 1
        while True:
            req = urllib.request.Request(f"{url}&page={page}", headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(req, timeout=20) as r:
                prs = json.load(r)
            for p in prs:
                text = " ".join((p["title"], p.get("body") or "", p["head"]["ref"])).lower()
                if any(w in text for w in words):
                    print("✖ 可能重复认领：PR", p["number"])
                    return 1
            if len(prs) < 100:
                break
            page += 1
    generation = secrets.token_hex(16)
    record = dict(task=task, who=args.who, eta=args.eta, at=int(time.time()),
                  generation=hashlib.sha256(generation.encode()).hexdigest())
    # 独占创建，避免和旧进程争用时覆盖已有占位。
    with path.open("x", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False)
    print("✔ 已占位", path.name, "--task", task, "--generation", generation)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    op = parser.add_mutually_exclusive_group()
    op.add_argument("--list", action="store_true")
    op.add_argument("--renew")
    op.add_argument("--release")
    for flag in ("who", "task", "generation", "eta"):
        parser.add_argument("--" + flag, default="")
    parser.add_argument("repo", nargs="?")
    parser.add_argument("words", nargs="?")
    args = parser.parse_args()
    locks = Path(os.environ.get("OPS") or os.environ.get("AIW_OPS", "/root/ops")) / "locks"
    if locks.is_symlink():
        return 1
    locks.mkdir(parents=True, exist_ok=True)
    with guardstate.locked(locks / ".claim"):
        if args.list:
            for p in sorted(locks.glob("*.txt")):
                if not p.is_symlink():
                    expired = time.time() - p.stat().st_mtime > 3600
                    print(p.name, p.read_text(encoding="utf-8").strip(), "已过期" if expired else "")
            return 0
        if args.renew or args.release:
            return amend(locks, args)
        if not args.repo or not args.words:
            parser.print_help()
            return 2
        return claim(locks, args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("✖ 占位或查询结果无法核验；保留原状态，人工检查", file=sys.stderr)
        sys.exit(1)
