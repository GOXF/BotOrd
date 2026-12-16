//! Bind each operation to one claimed job; cancellation alone never frees capacity.
use crate::*;
use actions::{Action, Ops, Port};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::json;
pub const SCHEMA: &str = include_str!("execution.sql");
#[derive(Clone, Debug, Serialize, Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Run {
    pub project: String,
    pub task: String,
    pub attempt: i64,
    pub generation: i64,
    pub owner: String,
    pub job: i64,
    pub worker: String,
}
pub(crate) fn terminal(v: &Value) -> bool {
    matches!(
        v.as_str(),
        Some("success" | "failure" | "cancelled" | "timed_out")
    )
}
pub fn evidence_link(url: &str) -> bool {
    url.starts_with("https://github.com/")
        && !url.contains(['?', '#', '\\'])
        && !url.contains(char::is_whitespace)
        && !url.contains(char::is_control)
}
impl Run {
    pub fn from_claim(t: &Value, job: i64, worker: &str) -> Result<Self> {
        let s = &t["state"];
        require(s["phase"] == "held")?;
        let run = Self {
            project: string(&t["project"])?.into(),
            task: string(&t["id"])?.into(),
            attempt: num(&s["attempt"])?,
            generation: num(&s["generation"])?,
            owner: string(&s["holder"])?.into(),
            job,
            worker: worker.into(),
        };
        run.validate()?;
        Ok(run)
    }
    fn validate(&self) -> Result<()> {
        require(
            self.attempt > 0
                && self.generation > 0
                && self.job > 0
                && [&self.project, &self.task, &self.worker, &self.owner]
                    .iter()
                    .all(|v| !v.trim().is_empty()),
        )
    }
    fn matches(&self, r: &Value) -> bool {
        self.validate().is_ok()
            && r["run"] == json!(self)
            && r["proof"].as_str().is_some_and(|s| !s.trim().is_empty())
    }
    fn current(&self, db: &Connection, now: i64) -> Result<bool> {
        let t = book::get(db, &self.project, &self.task)?;
        let s = &t["state"];
        Ok(s["phase"] == "held"
            && s["holder"] == self.owner
            && s["attempt"] == self.attempt
            && s["generation"] == self.generation
            && now < num(&s["expires"])?)
    }
    pub fn action(&self, kind: &str) -> Result<Action> {
        self.validate()?;
        require(matches!(kind, "dispatch" | "cancel" | "comment"))?;
        let data = json!(self);
        Action::new(
            &self.project,
            kind,
            &self.job.to_string(),
            &digest(&data),
            &data.to_string(),
        )
    }
    pub fn record(&self, db: &Connection) -> Result<Option<Value>> {
        let row=db.query_row("SELECT e.generation,e.owner,e.job,e.worker,e.url,e.queued,e.eta,e.state,e.observed,e.proof,e.released,x.proof FROM executions e LEFT JOIN execution_exits x USING(project,job)
            WHERE project=? AND task=? AND attempt=?",(&self.project,&self.task,self.attempt),|r|{
            Ok(json!({"project":self.project,"task":self.task,"attempt":self.attempt,"generation":r.get::<_,i64>(0)?,
                "owner":r.get::<_,String>(1)?,"job":r.get::<_,i64>(2)?,"worker":r.get::<_,String>(3)?,
                "url":r.get::<_,String>(4)?,"queued":r.get::<_,i64>(5)?,"eta":r.get::<_,Option<i64>>(6)?,
                "state":r.get::<_,String>(7)?,"observed":r.get::<_,Option<i64>>(8)?,"proof":r.get::<_,Option<String>>(9)?,
                "released":r.get::<_,Option<i64>>(10)?,"exit_proof":r.get::<_,Option<String>>(11)?}))
        }).optional()?;
        if let Some(v) = &row {
            require(object(&json!(self))?.iter().all(|(k, val)| v[k] == *val))?;
        }
        Ok(row)
    }
    pub fn register(
        &self,
        db: &Connection,
        url: &str,
        queued: i64,
        eta: Option<i64>,
        now: i64,
        primary: impl Fn() -> bool,
    ) -> Result<Value> {
        self.validate()?;
        require(
            evidence_link(url)
                && url.ends_with(&format!("/job/{}", self.job))
                && (0..=now).contains(&queued)
                && eta.is_none_or(|t| t >= queued),
        )?;
        store::atomic(db, |db| {
            require(primary() && self.current(db, now)?)?;
            if let Some(old) = self.record(db)? {
                require(old["url"] == url)?;
                return Ok(old);
            }
            let active:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM executions WHERE project=? AND task=? AND released IS NULL)",(&self.project,&self.task),|r|r.get(0))?;
            require(!active)?;
            db.execute(
                "INSERT INTO executions VALUES(?,?,?,?,?,?,?,?,?,?,'queued',NULL,NULL,NULL)",
                params![
                    self.project,
                    self.task,
                    self.attempt,
                    self.generation,
                    self.owner,
                    self.job,
                    self.worker,
                    url,
                    queued,
                    eta
                ],
            )?;
            self.record(db)?.ok_or(Error::Damaged)
        })
    }
    pub fn observe(
        &self,
        db: &Connection,
        receipt: &Value,
        now: i64,
        primary: &dyn Fn() -> bool,
    ) -> Result<Option<Value>> {
        if !self.matches(receipt)
            || !terminal(&receipt["state"])
                && !matches!(receipt["state"].as_str(), Some("queued" | "running"))
        {
            return Ok(None);
        }
        let Some(at) = observed(&receipt["at"], now).filter(|at| now - at <= 120) else {
            return Ok(None);
        };
        store::atomic(db, |db| {
            let Some(row) = self.record(db)? else {
                return Ok(None);
            };
            if !row["released"].is_null()
                || !primary()
                || at < row["observed"].as_i64().unwrap_or(num(&row["queued"])?)
                || terminal(&row["state"]) && receipt["state"] != row["state"]
                || row["state"] == "running" && receipt["state"] == "queued"
            {
                return Ok(None);
            }
            db.execute(
                "UPDATE executions SET state=?,observed=?,proof=? WHERE project=? AND job=?",
                (
                    string(&receipt["state"])?,
                    at,
                    digest(&receipt["proof"]),
                    &self.project,
                    self.job,
                ),
            )?;
            self.record(db)
        })
    }
    fn room(&self, db: &Connection, now: i64) -> Result<bool> {
        let Some(limit) = health::dispatch_limit(db, &self.project, &self.worker, now, None)?
        else {
            return Ok(true);
        };
        let busy:i64=db.query_row("SELECT count(*) FROM executions e WHERE e.worker=? AND e.released IS NULL AND NOT(e.project=? AND e.job=?) AND
        (e.state!='queued' OR EXISTS(SELECT 1 FROM effects a WHERE a.project=e.project AND a.kind='dispatch' AND a.object=CAST(e.job AS TEXT) AND a.status!='blocked'))",(&self.worker,&self.project,self.job),|r|r.get(0))?;
        Ok(busy < limit)
    }
    pub fn execute(
        &self,
        ops: &Ops<'_>,
        kind: &str,
        port: &mut dyn Port,
        recovery: bool,
        primary: &dyn Fn() -> bool,
        inspect: impl Fn() -> Result<Value>,
    ) -> Result<String> {
        let action = self.action(kind)?;
        if ops.actor != self.owner || !primary() || self.record(ops.db)?.is_none() {
            return Ok("denied".into());
        }
        let eligible = |db: &Connection, now| {
            let Ok(receipt) = inspect() else {
                return Ok(false);
            };
            let Some(r) = self.observe(db, &receipt, now, primary)? else {
                return Ok(false);
            };
            Ok(primary()
                && self.current(db, ops.auth.clock())?
                && r["released"].is_null()
                && match kind {
                    "dispatch" => r["state"] == "queued" && self.room(db, ops.auth.clock())?,
                    "cancel" => matches!(r["state"].as_str(), Some("queued" | "running")),
                    "comment" => terminal(&r["state"]),
                    _ => false,
                })
        };
        if recovery {
            ops.recover(&action, port, &eligible)
        } else {
            ops.run(
                &action,
                port,
                &|db, now| Ok(kind != "dispatch" || self.room(db, now)?),
                &eligible,
            )
        }
    }
    pub fn release(
        &self,
        db: &Connection,
        receipt: &Value,
        stopped: impl FnOnce() -> Result<Value>,
        clock: impl Fn() -> i64,
        primary: &dyn Fn() -> bool,
    ) -> Result<bool> {
        if !primary() {
            return Ok(false);
        }
        let Some(current) = self.observe(db, receipt, clock(), primary)? else {
            return Ok(false);
        };
        if !terminal(&current["state"]) {
            return Ok(false);
        }
        let Ok(exit) = stopped() else {
            return Ok(false);
        };
        if !self.matches(&exit) || exit["exited"] != true {
            return Ok(false);
        }
        store::atomic(db, |db| {
            let now = clock();
            if !primary()
                || self.record(db)?.as_ref() != Some(&current)
                || !(0..=120).contains(&now.saturating_sub(num(&current["observed"])?))
            {
                return Ok(false);
            }
            db.execute(
                "INSERT INTO execution_exits VALUES(?,?,?)",
                (&self.project, self.job, digest(&exit["proof"])),
            )?;
            db.execute(
                "UPDATE executions SET released=? WHERE project=? AND job=?",
                (now, &self.project, self.job),
            )?;
            Ok(true)
        })
    }
}
