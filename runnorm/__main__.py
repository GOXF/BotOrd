"""Private desktop or local replay. No production path or credentials are accepted."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .demo import replay
from .store import encode


def main():
    if sys.argv[1:2] == ["init"]:
        from .onboarding import cli
        return cli("init", sys.argv[2:])
    parser = argparse.ArgumentParser(description="init：本机接入；local：本机保存；demo / preview / trial：独立演练")
    parser.add_argument("command", choices=["local", "demo", "preview", "trial"], metavar="{init,local,demo,preview,trial}")
    parser.add_argument("output", type=Path, nargs="?", help="preview / trial：仓库外不存在的 .html 文件")
    args = parser.parse_args()
    dest = args.output
    if (args.command in ("preview", "trial")) != bool(dest):
        parser.error("用法：local、demo 或 preview / trial 新文件.html")
    if args.command == "local":
        from .local import run
        return run()
    if dest:
        if dest.is_symlink() or dest.exists() or dest.suffix.lower() != ".html":
            parser.error("只写新的 HTML，不覆盖已有文件")
        dest = dest.resolve()
        if Path(__file__).resolve().parents[1] in dest.parents or not dest.parent.is_dir():
            parser.error("请选择仓库外已存在的目录")
    if not __debug__:
        parser.error("验收不可关闭断言")
    if dest:
        from .store import digest
        if args.command == "trial":
            from .trial import render
        else:
            from .preview import synthetic as render
        report, page = render()
        body = page.encode()
        with dest.open("xb") as out:
            out.write(body)
        if dest.read_bytes() != body:
            raise OSError("预览文件回读不一致")
        report.update(preview=str(dest), sha256=digest(body))
    else:
        with TemporaryDirectory() as tmp:
            report = replay(Path(tmp) / "joint.db")
    print(encode(report))


if __name__ == "__main__":
    main()
