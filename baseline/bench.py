"""#199 同一批合成分钟输入：先逐分钟比对，再测首次响应和常驻样例命中。"""
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import subprocess
import sys
from textwrap import indent
from time import perf_counter_ns

from inventory import CONSOLE, snapshot

HERE = Path(__file__).resolve().parent

COLD, WARM, NOW = 30, 3000, 3450


def reference():
    # 只取旧脚本选择命中的原文，不带文件、推送或网络代码；空结果也回一行。
    with snapshot(CONSOLE) as archive:
        source = archive.read("console/src/task_remind.py").decode()
    select = source[source.index("hits = []\n"):source.index("if not hits:")]
    assert "\nhits.sort()\n" in source
    program = """
import datetime as dt
import sys
base = dt.datetime(2026, 1, 1)
st, sent, labels = {"remind": {}}, {}, {}
for row in sys.argv[1].splitlines()[1:]:
    tid, minute, flag = row.split()
    w = (base + dt.timedelta(minutes=int(minute))).isoformat(timespec="minutes")
    st["remind"].setdefault(tid, []).append(w)
    key = tid + "|" + w
    labels[key] = tid + "@" + minute
    if flag == "1":
        sent[key] = True
for line in sys.stdin:
    now = base + dt.timedelta(minutes=int(line))
""" + indent(select, "    ") + """
    hits.sort()
    print(",".join(labels[key] for _, _, key in hits), flush=True)
"""
    return [sys.executable, "-I", "-B", "-c", program, (HERE / "reminders.tsv").read_text(encoding="utf-8")]


def rust():
    target = HERE.parent / "target"
    cargo = ["cargo", "build", "--offline", "--locked", "--release", "--bin", "runnorm-baseline",
             "--target-dir", str(target)]
    subprocess.run(cargo, cwd=HERE.parent, check=True)
    binary = "runnorm-baseline.exe" if os.name == "nt" else "runnorm-baseline"
    return [target / "release" / binary, "--stream"]


def peak_kib(process):
    if os.name == "nt":
        import ctypes as c

        class Counters(c.Structure):
            _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32),
                        ("peak", c.c_size_t), ("rest", c.c_size_t * 7)]

        info = Counters()
        info.cb = c.sizeof(info)
        handle = c.c_void_p(int(process._handle))
        if not c.windll.psapi.GetProcessMemoryInfo(handle, c.byref(info), info.cb):
            raise c.WinError()
        return info.peak // 1024
    status = Path(f"/proc/{process.pid}/status").read_text()
    return int(status.split("VmHWM:")[1].split()[0])


def run(command, clocks):
    elapsed, replies = [], []
    start = perf_counter_ns()
    with subprocess.Popen(command, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        for clock in clocks:
            child.stdin.write(f"{clock}\n".encode())
            child.stdin.flush()
            line = child.stdout.readline()
            end = perf_counter_ns()
            if not line.endswith(b"\n"):
                raise RuntimeError("子进程未返回完整一行")
            elapsed.append(end - start)
            replies.append(line.rstrip(b"\r\n"))
            start = perf_counter_ns()
        memory = peak_kib(child)
        child.stdin.close()
        if child.wait(timeout=10):
            raise RuntimeError("子进程异常退出")
    return replies, elapsed, memory


def stats(times, peak):
    times.sort()
    n = len(times)
    return dict(n=n, p50_us=times[ceil(n * .50) - 1] / 1000, p95_us=times[ceil(n * .95) - 1] / 1000,
                queries_per_sec=round(n * 1e9 / sum(times), 1), peak_kib=peak)


def measure(command, expected):
    cold, peaks = [], []
    for _ in range(COLD):
        answers, times, peak = run(command, [NOW])
        assert answers == [expected]
        cold.extend(times)
        peaks.append(peak)
    answers, times, peak = run(command, [NOW] * (WARM + 1))
    assert answers == [expected] * (WARM + 1)
    return dict(cold=stats(cold, max(peaks)), warm=stats(times[1:], peak))


def main():
    if not __debug__ or not (os.name == "nt" or sys.platform == "linux"):
        raise SystemExit("请用 Windows 或 Linux 上的 CPython，不加 -O")
    old, new = reference(), rust()
    fixtures = (HERE / "reminders.tsv").read_bytes()
    minutes = [int(r.split()[1]) for r in fixtures.splitlines()[1:]]
    clocks = range(min(minutes) - 1, max(minutes) + 48 * 60 + 1)
    expected = run(old, clocks)[0]
    actual = run(new, clocks)[0]
    for clock, a, b in zip(clocks, expected, actual, strict=True):
        assert a == b, (clock, a, b)
    hit = expected[clocks.index(NOW)]
    assert hit == b"inside@571,twice@3449,done@3450,same@3450,twice@3450"
    with snapshot(CONSOLE) as archive:
        legacy = archive.read("console/src/task_remind.py").decode()
    lines = dict(python_legacy_selector=len(legacy[legacy.index("hits = []"):legacy.index("if not hits:")].splitlines()),
                 python_replay=len(old[4].splitlines()),
                 rust_replay=len((HERE / "main.rs").read_text("utf8").split("#[cfg(test)]")[0].splitlines()))
    print(json.dumps(dict(scope="selection only; not end-to-end", physical_lines=lines,
                          fixture_sha256=sha256(fixtures).hexdigest(), matched=len(clocks),
                          first=clocks.start, last=clocks.stop - 1, clock=NOW,
                          python=measure(old, hit), rust=measure(new, hit)), indent=2))


if __name__ == "__main__":
    main()
