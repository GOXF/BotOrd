"""Read only the verified public #199 compatibility inputs; never run Git or fetch a revision."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

CONSOLE = "758939ca01371352e909cb831f6454374388dd7b"
PIN = "9356b99447483f62688459a6991459bc3e39a4de53b7b427858a5bbcba28ba37"
FIXTURES = Path(__file__).resolve().parents[1] / "compat" / "199"


def snapshot(commit):
    if commit != CONSOLE:
        raise ValueError("only the pinned console is available")
    files = {}
    for source in FIXTURES.rglob("*.in"):
        if source.resolve() != source or not source.is_file():
            raise ValueError("invalid compatibility input")
        name = source.relative_to(FIXTURES).as_posix()[:-3]
        files[name] = source.read_bytes()
    hashes = {name: sha256(raw).hexdigest() for name, raw in files.items()}
    if sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != PIN:
        raise ValueError("missing or changed #199 inputs")
    # Existing replay callers use ZipFile.read/extract; only verified bytes enter this in-memory view.
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for name in sorted(files):
            archive.writestr(name, files[name])
    return ZipFile(buf)
