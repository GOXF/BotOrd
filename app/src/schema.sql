CREATE TABLE IF NOT EXISTS task_events (
 project TEXT, event TEXT, task TEXT, rev INTEGER, action TEXT, input_hash TEXT, snapshot TEXT,
 previous TEXT, checksum TEXT, PRIMARY KEY(project,event), UNIQUE(project,task,rev));
CREATE TABLE IF NOT EXISTS tasks (
 project TEXT, task TEXT, rev INTEGER, snapshot TEXT, checksum TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS legacy_reads (
 project TEXT, task TEXT, saved TEXT, checksum TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS legacy_controls (
 project TEXT, task TEXT, defaults TEXT, applied TEXT, removed TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS aliases (
 project TEXT, source TEXT, task TEXT, PRIMARY KEY(project,source));

CREATE TABLE IF NOT EXISTS reminders (
 project TEXT, task TEXT, name TEXT, revision INTEGER, local TEXT, zone TEXT, period TEXT,
 channel TEXT, idx INTEGER, next_at INTEGER, enabled INTEGER, PRIMARY KEY(project,task,name));
CREATE TABLE IF NOT EXISTS reminder_changes (
 project TEXT, task TEXT, name TEXT, revision INTEGER, due INTEGER, kind TEXT,
 PRIMARY KEY(project,task,name));
CREATE TABLE IF NOT EXISTS slots (
 project TEXT, task TEXT, name TEXT, revision INTEGER, due INTEGER, status TEXT, receipt TEXT,
 PRIMARY KEY(project,task,name,revision,due));

CREATE TABLE IF NOT EXISTS reflection_index (
 actor TEXT, project TEXT, purpose TEXT, kind TEXT, event TEXT, task TEXT, at INTEGER,
 fact TEXT, proof TEXT, PRIMARY KEY(actor,project,purpose,kind,event));

CREATE TABLE IF NOT EXISTS subscriptions (
 project TEXT PRIMARY KEY, revision INTEGER NOT NULL, routes TEXT NOT NULL, quiet TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS local_page (
 id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, saved TEXT, layout TEXT);
CREATE TABLE IF NOT EXISTS local_capacity (day TEXT PRIMARY KEY, minutes INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS local_cards (id TEXT PRIMARY KEY, added TEXT, original_q INTEGER);
CREATE TABLE IF NOT EXISTS local_notes (day TEXT, slot TEXT, body TEXT, saved TEXT, PRIMARY KEY(day,slot));
INSERT OR IGNORE INTO local_page VALUES(1,0,'','{"gorder":[],"groups":[],"names":{},"order":{},"showdone":false}');
