CREATE TABLE IF NOT EXISTS checks(
 subject TEXT PRIMARY KEY, checked INTEGER, snapshot TEXT, signal TEXT);
CREATE TABLE IF NOT EXISTS alarms(
 subject TEXT, opened INTEGER, reason TEXT, cleared INTEGER, PRIMARY KEY(subject,opened));
