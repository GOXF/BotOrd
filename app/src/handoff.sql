CREATE TABLE IF NOT EXISTS access (
 project TEXT, principal TEXT, read_ok INTEGER, export_ok INTEGER, return_ok INTEGER,
 generation INTEGER, PRIMARY KEY(project,principal));
CREATE TABLE IF NOT EXISTS tickets (
 ref TEXT PRIMARY KEY, project TEXT, principal TEXT, generation INTEGER, task TEXT,
 rev INTEGER, kind TEXT, required TEXT, expires INTEGER, issued_hash TEXT);
CREATE TABLE IF NOT EXISTS handbacks (
 ref TEXT PRIMARY KEY, result TEXT, evidence TEXT, at INTEGER, reviewer TEXT, reviewed INTEGER);
