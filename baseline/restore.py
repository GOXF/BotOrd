"""Unpack only into a new local directory, using a SHA-256 obtained separately."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile


def sha(data):
    return sha256(data).hexdigest()


def members(blob):
    with ZipFile(BytesIO(blob)) as archive:
        files = {}
        seen = set()
        for info in archive.infolist():
            parts = info.filename.split("/")
            key = info.filename.casefold()
            if (key in seen or any(not re.fullmatch(r"[\w.-]+", p) or p.endswith(".") for p in parts)
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("ambiguous or invalid member")
            seen.add(key)
            files[info.filename] = archive.read(info)
    return files


def restore(source, expected, target):
    data = source.read_bytes()
    if sha(data) != expected:
        raise ValueError("not the separately verified archive")
    files = members(data)
    if "compatibility.zip" in files:
        if set(files) != {"compatibility.zip", "restore.py", "UPGRADE.md", "compatibility.sha256"}:
            raise ValueError("unexpected recovery contents")
        if sha(files["compatibility.zip"]) != files["compatibility.sha256"].decode("ascii"):
            raise ValueError("wrong compatibility archive")
        files = members(files["compatibility.zip"])
    manifest = json.loads(files.pop("MANIFEST.json"))
    if (manifest.get("format") != "runnorm-compat-v1" or not files
            or {k: sha(v) for k, v in files.items()} != manifest.get("files")):
        raise ValueError("incomplete recovery")
    target.mkdir(exist_ok=False)
    for name, data in files.items():
        out = target / name
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as handle:
            handle.write(data)
        if sha(out.read_bytes()) != manifest["files"][name]:
            raise OSError("readback failed")
    return dict(verified=len(files), revision=manifest["revision"], mode="offline", started=False)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("restore.py ARCHIVE SEPARATELY_VERIFIED_SHA256 NEW_DIRECTORY")
    print(json.dumps(restore(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))))
