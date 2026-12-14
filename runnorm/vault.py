"""W12: trusted local port only. Never resolve credentials from rendered output."""
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

from .store import digest, writing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin/vault"))
import secret_write as writer
import vaultlib as V


class Vault:
    def __init__(self, db, bw, allowed, clock):
        self.db, self.bw, self.allowed, self.clock = db, bw, allowed, clock
        db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
            token TEXT PRIMARY KEY, binding TEXT, expires INTEGER, spent INTEGER)""")

    def _check(self, actor, project, purpose):
        if not actor or not project or "/" in project or self.allowed(actor, project, purpose) is not True:
            raise V.VaultError("not authorized", V.EXIT_NOPLACE)

    def _items(self, project):
        self.bw.sync(force=True)
        target = self.bw.target_collection()
        if not target:
            raise V.VaultError("not available", V.EXIT_NOPLACE)
        return [row for row in self.bw.items()
                if row.get("organizationId") == target[0] and target[1] in (row.get("collectionIds") or [])
                and (V.parse_name(row.get("name")) or (None,))[0] == project]

    @staticmethod
    def _match(items, name):
        rows = [i for i in items if i["name"] == name]
        if not rows:
            raise V.VaultError("missing", V.EXIT_NOTFOUND)
        if len(rows) != 1:
            raise V.VaultError("not unique", V.EXIT_AMBIGUOUS)
        if not rows[0].get("revisionDate"):
            raise V.VaultError("missing revision", V.EXIT_VERIFY)
        return rows[0]

    def call(self, actor, project, purpose, **args):
        # Return historical exit codes, never backend error messages (they may contain values).
        try:
            fn = {"catalog": self._catalog, "write": self._write, "rotate": self._rotate,
                  "grant": self._grant, "receive": self._receive}.get(purpose)
            if not fn:
                return V.EXIT_USAGE, None
            self._check(actor, project, purpose)
            with writing(self.db):
                result = fn(actor, project, **args)
            return 0, result
        except V.VaultError as exc:
            return exc.code, None
        except (OSError, KeyError):
            return V.EXIT_BW, None
        except (TypeError, ValueError):
            return V.EXIT_USAGE, None

    def _catalog(self, actor, project, expected=None):
        rows = sorted((digest([project, i["id"]]), i["type"], len(i.get("attachments") or []),
                       digest(i.get("revisionDate"))) for i in self._items(project))
        self._check(actor, project, "catalog")
        if expected is not None and digest(rows) != expected:
            raise V.VaultError("catalog changed", V.EXIT_DRIFT)
        return rows

    def _write(self, actor, project, site, account, value):
        self._items(project)
        def guard(item):
            target = self.bw.target_collection()
            if not target or (item and (item["organizationId"], *item["collectionIds"]) != target):
                raise V.VaultError("collection changed", V.EXIT_NOPLACE)
            self._check(actor, project, "write")

        name = writer.store(self.bw, project, site, account, value, "RunNorm", guard=guard)
        self._match(self._items(project), name)

    def _rotate(self, actor, project, name, revision):
        row = self._match(self._items(project), name)
        if digest(row["revisionDate"]) != revision:
            raise V.VaultError("revision changed", V.EXIT_DRIFT)
        def guard(item):
            if any(item.get(k) != row.get(k) for k in ("name", "id", "revisionDate", "organizationId", "collectionIds")):
                raise V.VaultError("item changed", V.EXIT_DRIFT)
            self._check(actor, project, "rotate")

        writer.rotate(self.bw, name, 32, "rotation", "RunNorm", guard=guard)

    @staticmethod
    def _binding(row, issuer, recipient, project, attachment):
        att_id = V.attachment_id(row, attachment) if attachment is not None else None
        return digest([issuer, recipient, project, row["id"], row["revisionDate"], att_id]), att_id

    def _grant(self, actor, project, name, recipient, attachment=None, ttl=300):
        if type(ttl) is not int or not 0 < ttl <= 300:
            raise V.VaultError("invalid lifetime", V.EXIT_USAGE)
        self._check(recipient, project, "receive")
        row = self._match(self._items(project), name)
        binding, _ = self._binding(row, actor, recipient, project, attachment)
        self._check(actor, project, "grant")
        self._check(recipient, project, "receive")
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO deliveries VALUES(?,?,?,NULL)", (digest(token), binding, self.clock()+ttl))
        return token

    def _receive(self, actor, project, name, issuer, token, attachment=None):
        self._check(issuer, project, "grant")
        key = digest(token)
        grant = self.db.execute("SELECT * FROM deliveries WHERE token=? AND spent IS NULL", (key,)).fetchone()
        if not grant or self.clock() >= grant["expires"]:
            raise V.VaultError("not available", V.EXIT_NOTFOUND)
        row = self._match(self._items(project), name)
        binding, att_id = self._binding(row, issuer, actor, project, attachment)
        if binding != grant["binding"]:
            raise V.VaultError("not available", V.EXIT_NOTFOUND)
        if att_id is None:
            value = (row.get("login") or {}).get("password")
            if not value:
                raise V.VaultError("no login", V.EXIT_NOTFOUND)
            data = value.encode()
        else:
            with TemporaryDirectory() as temp:
                path = Path(temp) / "item"
                self.bw.get_attachment(row["id"], att_id, str(path))
                data = path.read_bytes()
            # Attachment bytes come from a separate read; reject a changed item before delivery.
            current = self._match(self._items(project), name)
            if self._binding(current, issuer, actor, project, attachment)[0] != binding:
                raise V.VaultError("not available", V.EXIT_NOTFOUND)
        self._check(issuer, project, "grant")
        self._check(actor, project, "receive")
        now = self.clock()
        if now >= grant["expires"]:
            raise V.VaultError("expired", V.EXIT_NOTFOUND)
        # Commit the spend before returning any bytes. Unknown delivery requires a new grant.
        self.db.execute("UPDATE deliveries SET spent=? WHERE token=?", (now, key))
        return data
