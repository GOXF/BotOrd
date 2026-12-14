"""单机写入互斥；先落盘再请求。坏账本抛错，绝不当作空文件。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time


@contextmanager
def locked(path):
    guard = Path(str(path) + ".guard")
    if guard.is_symlink():
        raise ValueError("不接受链接锁")
    # 锁附在固定文件上，而不是会被 replace 的数据文件上。进程退出后内核自动释放。
    with guard.open("a+b") as f:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("重复字段")
    return out


def read(path):
    p = Path(path)
    if p.is_symlink():
        raise ValueError("不接受链接账本")
    try:
        data = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("账本不是对象")
    return data


def save(path, data):
    directory = Path(path).parent
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        if os.name == "posix":
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        Path(tmp).unlink(missing_ok=True)


def permits(ticket, expected, reader=None):
    try:
        # Never inherit the old host's approvals when a standalone reader is absent.
        if not callable(reader):
            return False
        item = reader(ticket)
        return (isinstance(item, dict) and type(item.get("expires")) is int
                and item.keys() <= expected.keys() | {"expires", "revoked"}
                and time.time() < item["expires"] and item.get("revoked", False) is False
                and all(type(item.get(key)) is type(value) and item[key] == value
                        for key, value in expected.items()))
    except (ValueError, OSError, TypeError):
        return False


def github(token_file, method, path, body=None):
    raise PermissionError("RunNorm 仅本地，不读取凭据或访问 GitHub")


def jitconfig(api, owner, repo, name, labels, permitted):
    """注册一次性编译机。409 = 同名编译机还在（上次注册的残留，2026-12-03 教训）：删掉同名的离线残留再试一次。"""
    def write(method, endpoint, payload=None):
        if permitted() is not True:
            raise PermissionError("注册前机器身份或许可已失效")
        return api(method, endpoint, payload)

    import urllib.error
    body = {"name": name, "runner_group_id": 1, "labels": labels, "work_folder": "_work"}
    path = f"/repos/{owner}/{repo}/actions/runners"
    try:
        return write("POST", f"{path}/generate-jitconfig", body)["encoded_jit_config"]
    except urllib.error.HTTPError as e:
        if e.code != 409: raise
        stale = [r for r in api("GET", f"{path}?per_page=100")["runners"] if r["name"] == name and r["status"] == "offline" and r.get("busy") is False]
        if len(stale) != 1: raise
        for r in stale: write("DELETE", f"{path}/{r['id']}")
        return write("POST", f"{path}/generate-jitconfig", body)["encoded_jit_config"]
