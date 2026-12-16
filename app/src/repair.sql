CREATE TABLE IF NOT EXISTS diagnoses(
 project TEXT, signature TEXT, file TEXT, author TEXT, state TEXT, original TEXT,
 candidate TEXT, patch TEXT, reviewer TEXT, outcome TEXT,
 PRIMARY KEY(project,signature));
CREATE TABLE IF NOT EXISTS failures(
 project TEXT, event TEXT, signature TEXT, at INTEGER, evidence TEXT, PRIMARY KEY(project,event));
