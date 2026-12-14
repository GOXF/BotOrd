"""W13. Isolated installation and resumable, decision-only bridge. No command executor."""
from pathlib import Path
import platform
import shutil
import sys

from .engine import executable, request
from .store import digest, writing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin/ci"))
import caps

PLATFORMS = {("linux", "x64"), ("linux", "arm64"), ("windows", "x64")}


def install(directory, expected):
    source = executable()
    if source.is_symlink() or digest(source.read_bytes()) != expected:
        raise ValueError("unverified release")
    folder = Path(directory)
    folder.mkdir(mode=0o700, exist_ok=False)
    target = folder / source.name
    shutil.copyfile(source, target)
    target.chmod(0o700)
    (folder / ".runnorm-release").write_text(expected, encoding="ascii")
    verify(target, expected)
    return target


def verify(target, expected):
    marker = target.parent / ".runnorm-release"
    if (not marker.is_file() or marker.is_symlink() or marker.read_text(encoding="ascii") != expected
            or target.resolve() == executable().resolve()
            or target.is_symlink() or target.parent.is_symlink() or target.stat().st_nlink != 1
            or target.name != executable().name or digest(target.read_bytes()) != expected):
        raise ValueError("unverified installation")
    identity = request(target, "identity")
    pair = (identity["os"], caps.norm(identity["arch"]))
    if identity.get("protocol") != 1 or pair not in PLATFORMS or pair != (
            caps.local_os(), caps.norm(platform.machine())):
        raise ValueError("unsupported target")
    return pair


def eligibility(inventory, name, os_arch, labels, probe):
    row = caps.identity(inventory, name)
    if not row:
        return "disabled-or-unknown"
    if os_arch not in PLATFORMS or (caps.norm(row["os"]), caps.norm(row.get("arch"))) != os_arch:
        return "platform-mismatch"
    if not caps.self_hosted(labels) or not caps.can_run(caps.needs(labels), caps.machine_caps(row)):
        return "missing-capability"
    if probe is None or probe.get("READY") != 1:
        return "probe-failed"
    if type(probe.get("tmp_mb")) is not int or probe["tmp_mb"] <= 0:
        return "temporary-space-unknown"
    if os_arch[0] == "windows" and probe.get("BASH") not in (1, 2):
        return "bash-unavailable"
    if row["kind"] == "prod":
        import bridgerun
        if os_arch[0] != "windows" or not bridgerun.start_ok(probe, row):
            return "production-budget"
    return "eligible"


class Agent:
    def __init__(self, db, name, binary, expected, inventory, probe):
        self.db, self.name, self.target, self.expected = db, name, binary, expected
        self.inventory, self.probe = inventory, probe
        self.platform = verify(binary, expected)
        self.connected = False
        db.execute("""CREATE TABLE IF NOT EXISTS agent_offsets (
            name TEXT PRIMARY KEY, serial INTEGER, payload TEXT, state TEXT)""")
        db.execute("INSERT OR IGNORE INTO agent_offsets VALUES(?,0,NULL,'offline')", (name,))

    def status(self):
        return dict(self.db.execute("SELECT * FROM agent_offsets WHERE name=?", (self.name,)).fetchone())

    def disconnect(self):
        self.connected = False
        self.db.execute("UPDATE agent_offsets SET state='offline' WHERE name=? AND state='ready'", (self.name,))

    def check(self, labels):
        if self.status()["state"] == "drained":
            return "drained"
        if not caps.identity(self.inventory(), self.name):
            return "disabled-or-unknown"
        observed = self.probe()
        return eligibility(self.inventory(), self.name, self.platform, labels, observed)

    def resume(self, labels):
        verify(self.target, self.expected)
        with writing(self.db):
            reason = self.check(labels)
            self.connected = reason == "eligible"
            if self.connected:
                self.db.execute("UPDATE agent_offsets SET state='ready' WHERE name=?", (self.name,))
            return reason, self.status()["serial"]

    def step(self, seq, labels, facts):
        # Recheck the actual probe and inventory even after an online dashboard refresh.
        with writing(self.db):
            if (not self.connected or self.status()["state"] != "ready"
                    or self.check(labels) != "eligible"):
                raise PermissionError("agent not ready")
            prev = self.status()
            key = digest([labels, facts])
            if type(seq) is not int or seq != prev["serial"] + 1:
                if type(seq) is int and seq == prev["serial"] and key == prev["payload"]:
                    return "duplicate"
                raise ValueError("out of order")
            verify(self.target, self.expected)
            result = request(self.target, "gate", **facts)
            if not result["ok"]:
                raise PermissionError(result["reason"])
            self.db.execute("UPDATE agent_offsets SET serial=?,payload=? WHERE name=?", (seq, key, self.name))
            return "ack"

    def drain(self):
        with writing(self.db):
            self.db.execute("UPDATE agent_offsets SET state='drained' WHERE name=?", (self.name,))
        self.connected = False

    def uninstall(self):
        if self.status()["state"] != "drained":
            raise PermissionError("drain first")
        verify(self.target, self.expected)
        self.target.unlink()
        (self.target.parent / ".runnorm-release").unlink()
        if not any(self.target.parent.iterdir()):
            self.target.parent.rmdir()
