CREATE TABLE IF NOT EXISTS work (
 project TEXT, task TEXT, attempt INTEGER, endpoint TEXT, holder TEXT, generation INTEGER,
 started INTEGER, through INTEGER, active INTEGER, channel TEXT, PRIMARY KEY(project,task));
CREATE TABLE IF NOT EXISTS reports (
 project TEXT, task TEXT, attempt INTEGER, due INTEGER, state TEXT,
 PRIMARY KEY(project,task,attempt,due));
CREATE TABLE IF NOT EXISTS report_intents (
 project TEXT, task TEXT, attempt INTEGER, due INTEGER, detail TEXT NOT NULL,
 PRIMARY KEY(project,task,attempt,due));
CREATE TABLE IF NOT EXISTS gates (
 project TEXT, task TEXT, endpoint TEXT, version TEXT, requested_write INTEGER, reason TEXT, at INTEGER);
