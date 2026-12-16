CREATE TABLE IF NOT EXISTS writer_events (
 epoch INTEGER PRIMARY KEY, phase TEXT, writer TEXT, at INTEGER, reason TEXT, proof TEXT);
CREATE TABLE IF NOT EXISTS writer_reviews (epoch INTEGER PRIMARY KEY, evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS writer_checks (
 epoch INTEGER, start INTEGER, stop INTEGER, executions INTEGER, proof TEXT UNIQUE,
 PRIMARY KEY(epoch,start));
