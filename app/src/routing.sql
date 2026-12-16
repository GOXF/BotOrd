CREATE TABLE IF NOT EXISTS model_budget(
 project TEXT, period TEXT, unit TEXT, amount INTEGER, PRIMARY KEY(project,period));
CREATE TABLE IF NOT EXISTS model_holds(
 project TEXT, period TEXT, event TEXT, model TEXT, amount INTEGER, comparison TEXT,
 PRIMARY KEY(project,period,event));
