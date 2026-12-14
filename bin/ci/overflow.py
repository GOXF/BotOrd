"""W02：不再创建公开窗口；只核验并收回历史 state.json 中的公开仓库。"""
import os
import sys
import re
import time

import guardstate

PATS = {   # 与 bin/privacy-check.py 一致，外加服务器私密配置里的 forbid（服务器地址、域名等）
    'IP 地址': r'\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)(?:\d{1,3}\.){3}\d{1,3}\b',
    'GitHub 令牌': r'\b(ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}',
    '私钥': r'-----BEGIN [A-Z ]*PRIVATE KEY-----',
    'API 密钥': r'\b(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b',
}


def scan(text, forbid, where):
    pats = dict(PATS, **{'私密词': '|'.join(re.escape(w) for w in forbid)} if forbid else {})
    out = []
    for name, p in pats.items():
        m = re.search(p, text)
        if m: out.append('%s 有疑似%s（%s…）' % (where, name, m.group(0)[:6]))
    return out


def precheck(*args, **kwargs):
    """旧入口只返回停止原因，绝不再清理日志、产物或仓库。"""
    return ["自动公开已停用"]


class Overflow:
    def __init__(self, api, owner, alert, cfg, workdir, token_file, now=time.time, check=precheck):
        self.api, self.owner, self.alert, self.now = api, owner, alert, now
        self.file = os.path.join(workdir, "state.json")
        self.state = self.load().get("state", {})

    def load(self):
        data = guardstate.read(self.file)
        if (os.path.lexists(self.file) and "state" not in data) or not all(isinstance(data.get(k, {}), dict) for k in ("state", "cool")):
            raise ValueError("无法核对溢出账本，需人工核验")
        return data

    def public(self):
        return set(self.state)

    def consider(self, repo, waiting):
        return False  # 兼容旧调用；不接受任何新转公开请求。

    def restore(self, repo, record, ledger):
        if (not re.fullmatch(r"[\w.-]+", repo, re.ASCII) or repo in (".", "..")
                or not isinstance(record, dict) or type(record.get("since")) not in (float, int)
                or not 0 <= record["since"] <= self.now() or not isinstance(record.get("runs"), list)):
            raise ValueError("无效恢复记录")
        full = f"{self.owner}/{repo}"
        path = "/repos/" + full

        def inspect(expected):
            info = self.api("GET", path)
            rid, private = info.get("id"), info.get("private")
            if (info.get("full_name") != full or type(rid) is not int or rid <= 0
                    or (expected is not None and rid != expected) or type(private) is not bool
                    or info.get("visibility", "private" if private else "public") != ("private" if private else "public")):
                raise ValueError("仓库身份或可见性无法确认")
            return rid, private

        if "repo_id" in record and type(record["repo_id"]) is not int:
            raise ValueError("仓库 ID 无效")
        rid, private = inspect(record.get("repo_id"))
        if not private:
            if "repo_id" not in record:
                record["repo_id"] = rid
                guardstate.save(self.file, ledger)  # 旧记录补入只读核到的仓库 ID 后才能修改
            # 只重试可见性已复核仍为公开的历史项，先记意图；超出预算只读回和告警。
            retries = record.get("restore_attempts", 0)
            last = record.get("restore_at", 0)
            if (type(retries) is not int or not 0 <= retries < 3 or type(last) not in (int, float)
                    or (retries and not self.now() - last >= 60)):
                return False
            record.update(restore_attempts=retries + 1, restore_at=self.now())
            guardstate.save(self.file, ledger)
            try:
                self.api("PATCH", path, {"visibility": "private"})
            except Exception:
                pass
            _, private = inspect(rid)
        return private

    def tick(self):
        if not os.path.exists(os.path.dirname(self.file)):
            return not self.state
        with guardstate.locked(self.file):
            data = self.load()
            state = data.get("state", {})
            if self.state and "state" not in data:
                raise ValueError("恢复记录丢失，需人工核验")
            self.state = state
            for repo, entry in list(state.items()):
                try:
                    verified = self.restore(repo, entry, data)
                except Exception:
                    verified = False
                if not verified:
                    self.alert(f"{repo} 未核实私有，保留恢复记录，请人工核验")
                    continue
                del state[repo]
                data.setdefault("cool", {})[repo] = self.now()
                guardstate.save(self.file, data)
                self.alert(f"{repo} 已读回确认私有")
        return not self.state


def recover(api, alert, workdir, owner="GOXF"):
    """独立巡检只读既有账本，不依赖调度循环、运行查询或溢出配置。"""
    if not os.path.isfile(os.path.join(workdir, "state.json")):
        alert("没有历史账本，无法确认是否仍有公开记录；人工核验")
        return False
    return Overflow(api, owner, alert, {}, workdir, None).tick()


if __name__ == "__main__":
    if sys.argv[1:] != ["--recover-private"]:
        raise SystemExit("仅支持 --recover-private")
    import settings
    cfg = settings.load()
    if cfg["role"] != "primary":
        raise SystemExit("仅主调度可恢复")
    request = lambda *args: guardstate.github(cfg["token_file"], *args)
    raise SystemExit(0 if recover(request, print, "/data/ci/overflow") else 1)
