CREATE TABLE IF NOT EXISTS shadow_holds(
 repo TEXT, job TEXT, worker TEXT, generation INTEGER, expires INTEGER,
 memory REAL, disk REAL, temporary REAL, PRIMARY KEY(repo,job));
CREATE TABLE IF NOT EXISTS shadow_choices(
 repo TEXT, job TEXT, decision TEXT, PRIMARY KEY(repo,job));
