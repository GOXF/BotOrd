"""W11/A14/A15/G01: injected observations only; no merge or deployment port exists."""
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.merge_review import green, review

REPO, HEAD, BASE = "example/demo", "a"*40, "b"*40
PERMIT = dict(action="merge", repo=REPO, pr=9, sha=HEAD, base="main", base_sha=BASE,
              method="squash", expires=4102444800)


def scenario(change=None, grant=None, method="squash", ticket="receipt", train=None):
    reads, seen = [], []
    tip = "c"*40
    pr_runs = f'/repos/{REPO}/actions/runs?head_sha={HEAD}&event=pull_request&per_page=100&page=1'
    def github(path):
        reads.append(path)
        if path.endswith("/pulls/9"):
            changed = change == "head-changed" and reads.count(path) > 1
            late = reads.count(pr_runs) == 2
            return dict(number=9, state="open", draft=change == "draft" or (change == "late-draft" and late),
                        mergeable=True, changed_files=2 if change in ("short-files", "duplicate-files") else 1,
                        title="修主线" if change == "exception" else "ordinary", body="用户同意带红合并：demo", user=dict(type="Bot", login="demo[bot]"),
                        head=dict(sha="f"*40 if changed else HEAD),
                        base=dict(sha=BASE, ref="main", repo=dict(full_name=REPO)))
        if "/files?" in path:
            row = dict(filename="test.txt", status="modified")
            return [row, row] if change == "duplicate-files" else [row]
        if path.endswith("/branches/train%2Fa"):
            moved = change == "moved" and reads.count(path) > 1
            return {"commit": {"sha": "e"*40 if moved else tip}}
        if path.endswith(f"/compare/{HEAD}...{tip}"):
            return {"status": "diverged" if change == "outside" else "ahead"}
        if path.endswith(f"/compare/{BASE}...{tip}"):
            return {"merge_base_commit": {"sha": BASE}}
        if path.endswith(f"/compare/{BASE}...{BASE}"):
            return {"commits": [], "total_commits": int(change == "short-batch")}
        if "/branches/" in path: return {"commit": {"sha": "c"*40 if change == "base-changed" else BASE}}
        assert "/actions/runs?head_sha=" in path
        pr = HEAD in path
        names = ["check", "owner", "oldai"] if pr else ["check"]
        if change == "missing" and pr: names.pop()
        if change == "no-base" and not pr: names.clear()
        rows = []
        for n, name in enumerate(names, 1):
            run = dict(repository=dict(full_name=REPO), name=name, path=f".github/workflows/{name}.yml", status="completed", id=n,
                       conclusion="success", run_attempt=1, run_number=5, head_sha=HEAD if pr else BASE,
                       event="pull_request" if pr else "push", head_branch="main",
                       pull_requests=[dict(number=9, head=dict(sha=HEAD), base=dict(sha=BASE))])
            if pr:
                if change == "old-sha": run["head_sha"] = "c"*40
                if change == "rebased": run["pull_requests"][0]["base"]["sha"] = "f"*40
                if change == "late-red" and reads.count(path) > 1: run["conclusion"] = "failure"
                if change == "wrong-pr": run["pull_requests"][0]["number"] = 8
                if change == "spoof": run["path"] = ".github/workflows/other.yml"
                if change == "event": run["event"] = "push"
                if change == "pending": run["status"] = "in_progress"
                if change in ("skipped", "neutral", "failure"): run["conclusion"] = change
                if change == "red-retry": run.update(run_attempt=2, conclusion="failure")
                if change in ("unknown-link", "other-base", "older-red") and n == 1:
                    extra = dict(run, id=99, run_number=4 if change == "older-red" else 6, conclusion="failure")
                    if change == "unknown-link": extra["pull_requests"] = []
                    if change == "other-base":
                        extra["pull_requests"] = [dict(number=9, head=dict(sha=HEAD), base=dict(sha="f"*40))]
                    rows.append(extra)
            elif tip in path:
                run.update(head_sha=tip, head_branch=train, conclusion="failure" if change=="batch-red" else "success")
            elif change == "base-red": run["conclusion"] = "failure"
            elif change == "unknown-branch":
                rows.append(dict(run, id=91, run_number=7, head_branch=None, conclusion="failure"))
            if change == "optional" and pr and n == 1:
                rows.append(dict(run, id=94, path=".github/workflows/optional.yml", conclusion="failure"))
            if change == "wrong-repo":
                run["repository"] = dict(full_name="O/second")
            if change == "boolean" and pr:
                run["run_attempt"] = True
            if change == "later-failure" and pr and n == 1:
                rows.append(dict(run, id=98, run_attempt=2, conclusion="failure"))
            rows.append(run)
        if change == "no-count": return {"workflow_runs": rows}
        if change == "duplicate-runs": rows.append(rows[0])
        short = change == "short-main" and not pr or change == "short-recheck" and pr and reads.count(path) > 1
        return {"workflow_runs": rows, "total_count": len(rows) + int(short)}

    def trusted(ticket):
        seen.append(ticket)
        if (change == "late-revoke" or change == "revoke-merge" and ticket == "receipt") and seen.count(ticket) == 2:
            return dict(PERMIT, revoked=True)
        if ticket == "fence-receipt" and change != "no-fence":
            return dict(PERMIT, action="isolate_deployment", method=method, base_sha="e"*40 if change == "stale-fence" else BASE)
        if ticket != "receipt": raise OSError
        return dict(PERMIT, **(grant or {}))


    def rules(repo):
        return dict(repo=repo, pull_request=["check.yml", "oldai.yml", "owner.yml"], push=["check.yml"])

    report = review(REPO, 9, method, ticket, read=github, rules=rules, receipts=trusted, train=train)
    assert report["approved"] is False and report["mode"] == "read-only"
    if not report["gaps"]:
        assert seen == ["fence-receipt", "receipt"]*2 and reads.count(pr_runs) == 2
    return report["gaps"]


def exercise():
    for phrase in ("好", "合并 #9", "不要合并", "已授权合并", "用户同意带红合并：demo", "../token", ""):
        assert scenario(ticket=phrase) == ["subject"]
    for key, value in (("repo", "O/other"), ("pr", 10), ("action", "deploy"), ("method", "merge"),
                       ("base", "dev"), ("base_sha", "d"*40), ("sha", "a"*39+"f"), ("expires", 1),
                       ("revoked", True), ("condition", "later"), ("approved", False), ("allow_red", True)):
        assert scenario(grant={key: value}) == ["merge-receipt"], key
    assert scenario("revoke-merge") == ["merge-receipt"]
    for case in ("no-fence", "stale-fence", "late-revoke"):
        assert scenario(case) == ["deployment-fence"], case
    for case in ("rebased", "late-red", "old-sha", "wrong-pr", "event", "draft", "missing", "no-base",
                 "base-red", "red-retry", "pending", "skipped", "neutral", "failure", "spoof", "head-changed",
                 "base-changed", "late-draft", "short-files", "duplicate-files", "no-count", "short-main",
                 "short-recheck", "duplicate-runs", "unknown-link", "other-base", "unknown-branch",
                 "wrong-repo", "boolean", "later-failure"):
        assert scenario(case), case
    assert not scenario() and not scenario("older-red") and not scenario("optional")
    assert not scenario(method="merge", grant={"method":"merge"})
    assert scenario(method="rebase") == ["subject"]
    assert not scenario(train="train/a")
    for bad in ("exception", "batch-red", "base-red", "failure", "outside", "moved", "short-batch"):
        assert scenario(bad, train="train/a"), bad


def pagination(count, change=None):
    def read(key):
        page = int(key.split("&page=")[1])
        start = (page-1)*100
        rows = [dict(repository=dict(full_name=REPO), id=i, run_number=i, run_attempt=1, head_sha=BASE,
                     event="push", head_branch="main", path=".github/workflows/check.yml",
                     status="completed", conclusion="success") for i in range(start+1, min(start+100,count)+1)]
        if page == 2:
            if change == "duplicate": rows[0]["id"] = 1
            if change == "short": rows.pop()
            if change == "red": rows[0]["conclusion"] = "failure"
        return dict(total_count=count+int(change == "drift" and page == 2), workflow_runs=rows)

    return green(read, REPO, BASE, "push", "main", policy={"push":["check.yml"]})


if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("offline only")):
        exercise()
        for count in (1, 100, 101, 999):
            assert not pagination(count)
        for change in ("duplicate", "short", "red", "drift"):
            assert pagination(101, change)
        assert pagination(1000)
    print("W11/A14/A15/G01: separate permits, latest PR + base checks, revocation, no merge or deploy port")
