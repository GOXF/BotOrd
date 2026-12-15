CREATE TABLE IF NOT EXISTS consumers (
 project TEXT PRIMARY KEY, repo TEXT UNIQUE, version TEXT, scope TEXT, customization TEXT);
CREATE TABLE IF NOT EXISTS adoption_events (
 project TEXT, ref TEXT, event TEXT, record TEXT, PRIMARY KEY(project,event));
CREATE TABLE IF NOT EXISTS adoption (
 project TEXT, ref TEXT, point TEXT, record TEXT, PRIMARY KEY(project,ref,point));
CREATE TABLE IF NOT EXISTS todo_intents (
 project TEXT, event TEXT, id TEXT UNIQUE, task TEXT, detail TEXT, PRIMARY KEY(project,event));
CREATE TABLE IF NOT EXISTS source_checks (
 project TEXT, source TEXT, status TEXT, proof TEXT, PRIMARY KEY(project,source));
