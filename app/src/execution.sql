CREATE TABLE IF NOT EXISTS executions(
 project TEXT, task TEXT, attempt INTEGER, generation INTEGER, owner TEXT, job INTEGER, worker TEXT,
 url TEXT, queued INTEGER, eta INTEGER, state TEXT, observed INTEGER, proof TEXT, released INTEGER,
 PRIMARY KEY(project,task,attempt), UNIQUE(project,job));
CREATE TABLE IF NOT EXISTS execution_exits(
 project TEXT, job INTEGER, proof TEXT NOT NULL, PRIMARY KEY(project,job),
 FOREIGN KEY(project,job) REFERENCES executions(project,job));
