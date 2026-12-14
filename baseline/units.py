"""W22: verify #199 launch contracts against an isolated render. Never call systemctl."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory

from inventory import CONSOLE, snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runnorm.acceptance import TEMPLATES
from runnorm.http import adapt_refresh
from runnorm.store import digest

TARGETS = {"ci-state": "cistat", "expiry-remind": "expiry_remind", "expiry-whois": "expiry_whois",
           "infra-page-gen": "gen", "infra-page-refresh": "refresh", "reflect-push": "reflect_push",
           "task-remind": "task_remind", "task-watch": "watch"}
TIMES = {"ci-state": ["*:0/2"], "expiry-remind": ["*-*-* 10:00:00 Asia/Shanghai"],
         "expiry-whois": ["*-*-* 09:30:00 Asia/Shanghai"], "infra-page-gen": ["*-*-* *:07:00"],
         "reflect-push": [f"*-*-* {t}:00 Asia/Shanghai" for t in ("11:00", "13:30", "15:15", "17:00", "19:30", "21:00")],
         "task-remind": ["*:0/5"]}
LOCK = "/run/infra-gen.lock"


def properties(code, key):
    return [l.partition("=")[2] for l in code.splitlines() if l.startswith(key+"=")]


def audit():
    if not __debug__:
        raise ValueError("assertions required")
    with TemporaryDirectory() as temp, snapshot(CONSOLE) as z:
        root = Path(temp)
        for name in z.namelist():
            if name.startswith("console/"):
                z.extract(name, root)
        source, dest = root / "console", root / "rendered"
        names = sorted(p.name for p in (source / "systemd").iterdir())
        assert set(names) == ({n+".timer" for n in TIMES} | {n+".service" for n in TARGETS} | {"infra-tunnel.service"})
        renderer = runpy.run_path(str(source / "render.py"))
        example = source / "vars.example.json"
        values = json.loads(example.read_bytes())
        directory = dest / "systemd"
        directory.mkdir(parents=True)
        for name in names:
            (directory / name).write_bytes(("prior:"+name).encode())
        with redirect_stdout(StringIO()):
            assert renderer["main"](["--vars", str(example), "--out", str(dest)]) == 0
        units = []
        for name in names:
            unit = directory / name
            template = (source / "systemd" / name).read_text(encoding="utf-8")
            rendered = unit.read_bytes()
            code = rendered.decode()
            assert code == renderer["render"](template, values) and not renderer["TOK"].search(code)
            row = dict(name=name, source=sha256(template.encode()).hexdigest(), rendered=sha256(rendered).hexdigest(),
                       loaded=None, active=None, last_trigger=None)
            base = unit.stem
            if unit.suffix == ".timer":
                assert properties(code, "OnCalendar") == TIMES[base]
                assert properties(code, "Unit") in ([], [base+".service"])
                persistent = base not in ("ci-state", "reflect-push")
                assert properties(code, "Persistent") == (["true"] if persistent else [])
                row.update(calendar=TIMES[base], persistent=persistent, target=base+".service")
            else:
                command, = properties(code, "ExecStart")
                if base == "infra-tunnel":
                    assert command.startswith("/usr/bin/ssh -N ") and "@@IP_A1@@" in template and "@@KEY_A1@@" in template
                    row.update(target="ssh (not executed)")
                else:
                    script = TARGETS[base]+".py"
                    prefix = f"/usr/bin/flock -w 170 {LOCK} " if base == "infra-page-gen" else ""
                    assert command == prefix+"/usr/bin/python3 /root/infra-page/"+script
                    assert (dest / script).is_file()
                    row.update(target=script)
            backup, = (dest / "bak").glob(f"*/systemd/{name}")
            shutil.copy2(backup, unit)
            assert unit.read_bytes() == ("prior:"+name).encode()
            units.append(row)
        assert digest({u["name"]: u["source"] for u in units}) == TEMPLATES
        for name in ("watch.py", "todo_close.py"):
            assert f"'flock', '-w', '170', '{LOCK}'" in (dest / name).read_text(encoding="utf-8")
        raw = (dest / "refresh.py").read_text(encoding="utf-8")
        patched = adapt_refresh(raw)
        assert LOCK not in raw and patched.count(LOCK) == 2
        compile(patched, "refresh.py", "exec")
        return dict(revision=CONSOLE, units=units, restored=len(units), original_unlocked_force_calls=2,
                    adapted_unlocked_force_calls=0, private_extensions=None, downstream=None, installed=False)


if __name__ == "__main__":
    print(json.dumps(audit(), sort_keys=True))
