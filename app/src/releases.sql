CREATE TABLE IF NOT EXISTS releases (
 seq INTEGER PRIMARY KEY, checksum TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS endpoints (
 name TEXT PRIMARY KEY, project TEXT NOT NULL, mode TEXT NOT NULL, allowed INTEGER NOT NULL,
 received INTEGER, loaded INTEGER, verified INTEGER, last_seen INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS assignments (
 project TEXT, task TEXT, endpoint TEXT, scope TEXT NOT NULL, phase TEXT NOT NULL,
 required TEXT, PRIMARY KEY(project,task,endpoint));
CREATE TABLE IF NOT EXISTS changes (
 endpoint TEXT, seq INTEGER, changed TEXT, at INTEGER, PRIMARY KEY(endpoint,seq));
CREATE TABLE IF NOT EXISTS denied (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS reloads (endpoint TEXT PRIMARY KEY, generation INTEGER NOT NULL);
