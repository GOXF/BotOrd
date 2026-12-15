CREATE TABLE IF NOT EXISTS effects (
 id TEXT PRIMARY KEY, project TEXT, kind TEXT, object TEXT, content TEXT,
 status TEXT, receipt TEXT, tries INTEGER, touched INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS recoveries (
 id TEXT PRIMARY KEY, checks INTEGER, due INTEGER, last_error TEXT);
CREATE TABLE IF NOT EXISTS pilot (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), project TEXT NOT NULL, kind TEXT NOT NULL,
 plan TEXT NOT NULL, phase TEXT NOT NULL, writer TEXT NOT NULL, epoch INTEGER NOT NULL, since INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS subscriptions (
 project TEXT PRIMARY KEY, revision INTEGER NOT NULL, routes TEXT NOT NULL, quiet TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notification_routes (
 id TEXT PRIMARY KEY REFERENCES effects(id), route TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS notification_history ON effects(project, kind, touched DESC);
