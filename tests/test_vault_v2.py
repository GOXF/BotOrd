"""W12: mock vault + pinned #199 renderer. No system vault, shell or live files."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runnorm.demo import sample_rules
from runnorm.preview import CONSOLE, snapshot
from runnorm.releases import package
from runnorm.store import digest, encode, open_store
from runnorm.vault import Vault


class Fake:
    writable = True
    broken = False
    wrong = False
    writes = 0

    def __init__(self):
        self.rows = []
        self.attachment = secrets.token_bytes(40)

    def sync(self, force=False):
        assert force
        if self.broken:
            raise OSError(self.attachment.hex())

    def items(self):
        return deepcopy(self.rows)

    def target_collection(self):
        return ("org", "scope") if self.writable else None

    def jlist(self, what):
        assert what == "folders"
        return [dict(name="p", id="folder")]

    def create(self, kind, row):
        assert kind == "item"
        self.writes += 1
        self.rows.append(dict(row, id="id-1", revisionDate="r1",
                              attachments=[dict(id="a", fileName="fake.bin")]))
        return self.items()[0]

    def get_item(self, key):
        assert key == "id-1"
        row = self.items()[0]
        if self.wrong:
            row["login"]["password"] = "incorrect"
        return row

    def edit_item(self, key, row):
        assert key == "id-1"
        self.writes += 1
        row["passwordHistory"] = [dict(password=self.rows[0]["login"]["password"])]
        self.rows[0] = dict(row, revisionDate="r2")

    def get_attachment(self, key, attachment, output):
        assert (key, attachment) == ("id-1", "a")
        Path(output).write_bytes(self.attachment)


def render(tmp):
    with snapshot(CONSOLE) as z:
        for path in z.namelist():
            if path.startswith("console/") or path == "tests/test_console.py":
                z.extract(path, tmp)
    log = bytearray()

    def run(code, *args):
        proc = subprocess.run([sys.executable, "-B", *map(str, args)], cwd=tmp, capture_output=True,
                              env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"), timeout=120)
        assert proc.returncode == code, (proc.returncode, proc.stderr[-600:])
        log.extend(proc.stdout + proc.stderr)
        return proc.stdout.decode()

    assert "test_console 通过" in run(0, "tests/test_console.py")
    conf = tmp / "vars.json"
    runtime = tmp / "runtime"
    runtime.mkdir()
    user = ["auth.json", "ops-tasks.json", "daily.json", "life/user.json", "out.html"]
    for name in user:
        dest = runtime / name
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(b"keep")
    old = runtime / "gen.py"
    old.write_bytes(b"original")
    args = ("console/render.py", "--vars", conf, "--out", runtime)
    inventory = lambda: {str(p): (p.read_bytes(), p.stat().st_mtime_ns)
                         for p in runtime.rglob("*") if p.is_file()}
    before = inventory()
    conf.write_bytes(b"{}")
    run(2, *args)
    assert before == inventory()
    conf.write_bytes((tmp / "console/vars.example.json").read_bytes())
    run(0, *args, "--dry-run")
    assert before == inventory() and not (runtime / "bak").exists()
    run(0, *args)
    assert old.read_bytes() != b"original"
    assert [p.read_bytes() for p in (runtime / "bak").glob("*/gen.py")] == [b"original"]
    after = inventory()
    assert "已改 0 个" in run(0, *args) and inventory() == after
    assert all((runtime / p).read_bytes() == b"keep" for p in user)
    return bytes(log) + b"".join(data for data, _ in after.values())


def exercise(tmp, path, db):
    bw, now = Fake(), [100]
    roles = {"c": "catalog", "w": "write", "r": "rotate", "g": "grant", "x": "receive", "y": "receive"}
    allowed = lambda a, p, op: p == "p" and roles.get(a) == op
    clock = lambda: now[0]
    service = Vault(db, bw, allowed, clock)
    call = lambda a, **kw: service.call(a, "p", roles[a], **kw)
    secret = secrets.token_urlsafe(32)
    name = "p/demo.invalid/test"
    entry = dict(site="demo.invalid", account="test", value=secret)
    grant = dict(name=name, recipient="x")
    codes = set()

    def expect(code, actor, **args):
        current, value = call(actor, **args)
        assert current == code, (actor, current, code)
        codes.add(current)
        return value

    for actor, op in roles.items():
        assert service.call(actor, "other", op)[0] == 5
        for other in set(roles.values()) - {op}:
            assert service.call(actor, "p", other)[0] == 5
    expect(1, "w", **dict(entry, value=""))
    expect(2, "g", **grant)
    bw.writable = False
    expect(5, "w", **entry)
    bw.writable = True
    bw.broken = True
    expect(7, "c")
    bw.broken = False
    original = bw.jlist
    def revoke_on_lookup(what):
        roles.pop("w")
        return original(what)
    bw.jlist = revoke_on_lookup
    expect(5, "w", **entry)
    roles["w"] = "write"
    bw.jlist = original
    assert not bw.writes
    expect(0, "w", **entry)
    expect(4, "w", **entry)
    assert bw.writes == 1
    bw.rows.append(bw.items()[0])
    expect(3, "g", **grant)
    bw.rows.pop()
    catalog = expect(0, "c")
    expect(8, "c", expected="old")
    assert expect(0, "c", expected=digest(catalog)) == catalog
    items = bw.items
    def revoke_recipient():
        roles.pop("x")
        return items()
    bw.items = revoke_recipient
    expect(5, "g", **grant)
    assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
    roles["x"] = "receive"
    bw.items = items
    token = expect(0, "g", **grant)
    request = dict(name=name, issuer="g", token=token)
    expect(2, "y", **request)
    roles.pop("g")
    expect(5, "x", **request)
    roles["g"] = "grant"
    now[0] += 300
    expect(2, "x", **request)
    request["token"] = expect(0, "g", **grant, attachment="fake.bin")
    expect(2, "x", **request)
    request["attachment"] = "fake.bin"

    download = bw.get_attachment
    def replace_during_download(*args):
        download(*args)
        bw.rows[0]["revisionDate"] = "changed"
    bw.get_attachment = replace_during_download
    assert expect(2, "x", **request) is None
    assert db.execute("SELECT count(*) FROM deliveries WHERE spent IS NOT NULL").fetchone()[0] == 0
    bw.get_attachment = download
    request["token"] = expect(0, "g", **grant, attachment="fake.bin")
    catalog = expect(0, "c")

    def redeem(_):
        local = open_store(path)
        try:
            return Vault(local, bw, allowed, clock).call("x", "p", "receive", **request)
        finally:
            local.close()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(redeem, range(2)))
    assert results.count((0, bw.attachment)) == results.count((2, None)) == 1
    request.pop("attachment")
    request["token"] = expect(0, "g", **grant)
    assert expect(0, "x", **request) == secret.encode()
    expect(2, "x", **request)
    request["token"] = expect(0, "g", **grant)
    expect(0, "r", name=name, revision=catalog[0][-1])
    expect(8, "r", name=name, revision=catalog[0][-1])
    expect(2, "x", **request)
    assert bw.writes == 2 and bw.rows[0]["passwordHistory"][0]["password"] == secret
    rotated = bw.rows[0]["login"]["password"]
    bw.rows.clear()
    bw.wrong = True
    expect(6, "w", **entry)
    assert codes == set(range(9))
    artifacts = (path.read_bytes() + encode(catalog).encode() + render(tmp)
                 + encode(package(sample_rules(tmp / "rules"), 1)).encode())
    private = [secret.encode(), rotated.encode(), token.encode(), request["token"].encode(),
               bw.attachment, bw.attachment.hex().encode()]
    return artifacts, private


if __name__ == "__main__":
    stream = io.StringIO()
    with TemporaryDirectory() as td, redirect_stdout(stream), redirect_stderr(stream):
        path = Path(td) / "delivery.db"
        with closing(open_store(path)) as db:
            output, needles = exercise(Path(td), path, db)
    assert all(needle not in output + stream.getvalue().encode() for needle in needles)
    print("W12: 0..8; single redemption; rotation + revocation; #199 dry run / backup / repeat; no canaries")
