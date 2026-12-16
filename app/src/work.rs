//! Assignment scope, holder generation and independent receipt gates.
use crate::*;
use actions::{Action, Ops, Port};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
pub const SCHEMA: &str = include_str!("work.sql");
pub type Token = (i64, i64);
pub struct Work<'a> {
    pub db: &'a Connection,
    pub project: &'a str,
    pub task: &'a str,
}
struct State {
    token: Token,
    holder: String,
    endpoint: String,
    started: i64,
    through: i64,
    active: bool,
    channel: Option<String>,
    version: String,
    scope: Vec<String>,
    allowed: bool,
    closed: bool,
    loaded: Option<i64>,
    verified: Option<i64>,
    error: Option<String>,
}
impl State {
    fn matches(&self, holder: &str, token: Token) -> bool {
        self.holder == holder && self.token == token
    }
}
impl Work<'_> {
    fn state(&self) -> Result<State> {
        let mut q=self.db.prepare("SELECT w.attempt,w.generation,w.holder,w.endpoint,w.started,w.through,w.active,w.channel,a.required,a.scope,e.allowed,e.mode,e.loaded,e.verified,e.error
        FROM work w JOIN assignments a USING(project,task,endpoint) JOIN endpoints e ON e.name=w.endpoint AND e.project=w.project
        WHERE w.project=? AND w.task=?")?;
        let mut rows = q.query((self.project, self.task))?;
        let r = rows.next()?.ok_or(Error::Invalid)?;
        let scope = serde_json::from_str::<Vec<String>>(&r.get::<_, String>(9)?)?;
        let mut allowed: bool = r.get(10)?;
        for k in &scope {
            if self.db.query_row(
                "SELECT EXISTS(SELECT 1 FROM denied WHERE name=?)",
                [k],
                |r| r.get(0),
            )? {
                allowed = false;
                break;
            }
        }
        Ok(State {
            token: (r.get(0)?, r.get(1)?),
            holder: r.get(2)?,
            endpoint: r.get(3)?,
            started: r.get(4)?,
            through: r.get(5)?,
            active: r.get(6)?,
            channel: r.get(7)?,
            version: r.get(8)?,
            scope,
            allowed,
            closed: r.get::<_, String>(11)? == "chat",
            loaded: r.get(12)?,
            verified: r.get(13)?,
            error: r.get(14)?,
        })
    }
    pub fn start(
        &self,
        endpoint: &str,
        holder: &str,
        now: i64,
        channel: Option<&str>,
    ) -> Result<Token> {
        require(
            !holder.trim().is_empty() && now >= 0 && channel.is_none_or(|c| !c.trim().is_empty()),
        )?;
        store::atomic(self.db, |db| {
            let prev: Option<(i64, bool)> = db
                .query_row(
                    "SELECT attempt,active FROM work WHERE project=? AND task=?",
                    (self.project, self.task),
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            let (last, active) = prev.unwrap_or((0, false));
            require(!active)?;
            let attempt = last.checked_add(1).ok_or(Error::Invalid)?;
            db.execute(
                "INSERT OR REPLACE INTO work VALUES(?,?,?,?,?,1,?,?,1,?)",
                params![
                    self.project,
                    self.task,
                    attempt,
                    endpoint,
                    holder,
                    now,
                    now,
                    channel
                ],
            )?;
            require(self.state()?.allowed)?;
            Ok((attempt, 1))
        })
    }
    pub fn handoff(&self) -> Result<(String, Token)> {
        let row = self.state()?;
        require(row.active && row.allowed)?;
        Ok((row.version, row.token))
    }
    pub fn owner(&self) -> Result<String> {
        Ok(self.state()?.holder)
    }
    pub fn take(
        &self,
        holder: &str,
        token: Token,
        successor: &str,
        endpoint: &str,
    ) -> Result<Token> {
        require(!successor.trim().is_empty() && successor != holder)?;
        store::atomic(self.db, |db| {
            let old = self.state()?;
            require(old.active && old.allowed && old.matches(holder, token))?;
            db.execute("UPDATE work SET holder=?,endpoint=?,generation=generation+1 WHERE project=? AND task=?",(successor,endpoint,self.project,self.task))?;
            let new = self.state()?;
            require(new.allowed && new.scope == old.scope)?;
            Ok(new.token)
        })
    }
    pub fn finish(&self, holder: &str, token: Token) -> Result<()> {
        store::atomic(self.db, |db| {
            let r = self.state()?;
            require(r.active && r.matches(holder, token))?;
            db.execute(
                "UPDATE work SET active=0 WHERE project=? AND task=?",
                (self.project, self.task),
            )?;
            db.execute("UPDATE reports SET state='cancelled' WHERE project=? AND task=? AND attempt=? AND state='queued'",(self.project,self.task,token.0))?;
            Ok(())
        })
    }
    fn gate(
        &self,
        r: &State,
        holder: &str,
        token: Token,
        version: &str,
        now: i64,
        write: bool,
    ) -> Result<Value> {
        let verified = match r.verified {
            Some(seq) if r.error.is_none() && r.loaded == Some(seq) => {
                rules::projection(&releases::get(self.db, Some(seq))?, &r.scope)? == r.version
            }
            _ => false,
        };
        let mut result = decide(
            &json!({"op":"gate","required":r.version,"supplied":version,"owner":r.matches(holder,token),
            "authorized":r.allowed,"active":r.active,"verified":verified,"closed":r.closed,"write":write}),
        )?;
        self.db.execute(
            "INSERT INTO gates VALUES(?,?,?,?,?,?,?)",
            params![
                self.project,
                self.task,
                r.endpoint,
                r.version,
                write,
                string(&result["reason"])?,
                now
            ],
        )?;
        result["required"] = json!(r.version);
        result["loaded"] = json!(r.loaded);
        Ok(result)
    }
    pub fn check(
        &self,
        holder: &str,
        token: Token,
        version: &str,
        now: i64,
        write: bool,
    ) -> Result<Value> {
        store::atomic(self.db, |_| {
            self.gate(&self.state()?, holder, token, version, now, write)
        })
    }
    pub fn tick(&self, holder: &str, token: Token, version: &str, now: i64) -> Result<Value> {
        store::atomic(self.db, |db| {
            let r = self.state()?;
            if !r.active {
                return Ok(json!({"state":"stopped","due":[]}));
            }
            let gate = self.gate(&r, holder, token, version, now, true)?;
            if gate["ok"] != true {
                return Ok(json!({"state":gate["reason"],"due":[]}));
            }
            let run = decide(
                &json!({"op":"progress","started":r.started,"through":r.through,"now":now,"active":true,"channel":r.channel.is_some()}),
            )?;
            let due = list(&run["due"])?;
            for slot in due {
                db.execute(
                    "INSERT INTO reports VALUES(?,?,?,?,'queued')",
                    (self.project, self.task, token.0, num(slot)?),
                )?;
            }
            if let Some(t) = due.last() {
                db.execute(
                    "UPDATE work SET through=? WHERE project=? AND task=?",
                    (num(t)?, self.project, self.task),
                )?;
            }
            Ok(run)
        })
    }
    fn notice(&self, attempt: i64, due: i64, detail: &str) -> Result<Action> {
        let version = digest(&json!(["progress", self.project, self.task, attempt, due]));
        Action::new(
            self.project,
            "notify",
            &format!("progress:{}", self.task),
            &version,
            detail,
        )?
        .bound(self.db)
    }
    fn action(&self, r: &State, due: i64) -> Result<Action> {
        let detail = digest(&json!([
            r.channel, r.endpoint, r.holder, r.token.1, r.version
        ]));
        self.notice(r.token.0, due, &detail)
    }
    fn status(&self, attempt: i64, due: i64) -> Result<String> {
        Ok(self.db.query_row(
            "SELECT state FROM reports WHERE project=? AND task=? AND attempt=? AND due=?",
            (self.project, self.task, attempt, due),
            |r| r.get(0),
        )?)
    }
    pub fn progress_action(&self, due: i64) -> Result<Action> {
        let r = self.state()?;
        require(r.active && r.channel.is_some() && self.status(r.token.0, due)? == "queued")?;
        self.action(&r, due)
    }
    fn project_report(&self, attempt: i64, due: i64, status: String) -> Result<String> {
        if !matches!(status.as_str(), "confirmed" | "blocked") {
            return Ok(status);
        }
        let state = if status == "confirmed" {
            "delivered"
        } else {
            "blocked"
        };
        self.db.execute("UPDATE reports SET state=? WHERE project=? AND task=? AND attempt=? AND due=? AND state='unknown'",(state,self.project,self.task,attempt,due))?;
        Ok(state.into())
    }
    pub fn reconcile(
        &self,
        ops: &Ops<'_>,
        attempt: i64,
        due: i64,
        port: &mut dyn Port,
    ) -> Result<String> {
        require(
            std::ptr::eq(self.db, ops.db) && ops.auth.allowed(ops.actor, self.project, "read"),
        )?;
        let detail:Option<String>=self.db.query_row("SELECT detail FROM report_intents WHERE project=? AND task=? AND attempt=? AND due=?",(self.project,self.task,attempt,due),|r|r.get(0)).optional()?;
        let Some(detail) = detail else {
            return Ok("review".into());
        };
        let action = self.notice(attempt, due, &detail)?;
        let status = ops.recover(&action, port, &|_, _| Ok(false))?;
        self.project_report(attempt, due, status)
    }
    pub fn deliver(
        &self,
        ops: &Ops<'_>,
        token: Token,
        version: &str,
        due: i64,
        port: &mut dyn Port,
    ) -> Result<String> {
        let r = self.state()?;
        if !std::ptr::eq(ops.db, self.db) || !ops.auth.allowed(ops.actor, self.project, "read") {
            return Ok("denied".into());
        }
        if !r.matches(ops.actor, token) {
            return Ok("stale-owner".into());
        }
        let state = self.status(token.0, due)?;
        if state == "unknown" {
            return self.reconcile(ops, token.0, due, port);
        }
        let now = ops.auth.clock();
        if state != "queued" || now < due {
            return Ok(state);
        }
        let check = self.check(ops.actor, token, version, now, true)?;
        if check["ok"] != true {
            return Ok(string(&check["reason"])?.into());
        }
        let action = self.progress_action(due)?;
        if let Some(reason) = notifications::hold(
            &notifications::settings(self.db, self.project)?,
            &action.object,
            &action.route,
            now,
        )? {
            return Ok(reason.into());
        }
        if ops.auth.writer().is_none() || !ops.permitted(&action)? || port.route() != action.route {
            return Ok("denied".into());
        }
        let observed = port.lookup(&action.key())?;
        if observed != "absent"
            && !(observed["key"] == action.key() && observed["state"] == "absent")
        {
            self.db.execute("UPDATE reports SET state='unknown' WHERE project=? AND task=? AND attempt=? AND due=? AND state='queued'",(self.project,self.task,token.0,due))?;
            return Ok("review".into());
        }
        let prepare = |db: &Connection, _| {
            if self.status(token.0, due)? != "queued" {
                return Ok(false);
            }
            db.execute(
                "INSERT INTO report_intents VALUES(?,?,?,?,?)",
                (self.project, self.task, token.0, due, &action.detail),
            )?;
            db.execute("UPDATE reports SET state='unknown' WHERE project=? AND task=? AND attempt=? AND due=?",(self.project,self.task,token.0,due))?;
            Ok(true)
        };
        let current = |_: &Connection, at| {
            Ok(ops.auth.allowed(ops.actor, self.project, "read")
                && at >= due
                && self.status(token.0, due)? == "unknown"
                && self.check(ops.actor, token, version, at, true)?["ok"] == true
                && self.action(&self.state()?, due)? == action)
        };
        let result = ops.run(&action, port, &prepare, &current)?;
        self.project_report(token.0, due, result)
    }
}
