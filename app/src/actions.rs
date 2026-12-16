//! W11/W17. The caller supplies independently trusted readers and a conditional port.
//! A committed intent is not proof of delivery. No production port is installed by the desktop.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::fs::{File, OpenOptions};
pub const SCHEMA: &str = include_str!("actions.sql");
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Action {
    pub project: String,
    pub kind: String,
    pub object: String,
    pub version: String,
    pub detail: String,
    pub route: String,
}
impl Action {
    pub fn new(p: &str, kind: &str, object: &str, version: &str, detail: &str) -> Result<Self> {
        let a = Self {
            project: p.into(),
            kind: kind.into(),
            object: object.into(),
            version: version.into(),
            detail: detail.into(),
            route: "default".into(),
        };
        a.validate()?;
        Ok(a)
    }
    pub fn validate(&self) -> Result<()> {
        require(
            matches!(
                self.kind.as_str(),
                "dispatch"
                    | "cancel"
                    | "comment"
                    | "notify"
                    | "writeback"
                    | "create"
                    | "render"
                    | "deploy"
                    | "repair"
                    | "acceptance"
                    | "cutover"
                    | "retire"
                    | "publish_rule"
            ) && [
                &self.project,
                &self.kind,
                &self.object,
                &self.version,
                &self.detail,
            ]
            .iter()
            .all(|v| !v.trim().is_empty())
                && (self.route == "default"
                    || self.kind == "notify"
                        && notifications::CHANNELS.contains(&self.route.as_str())),
        )
    }
    pub fn key(&self) -> String {
        digest(&json!([self.project, self.kind, self.object, self.version]))
    }
    pub fn expected(&self, actor: &str) -> Value {
        let mut scope = json!({"action":self.kind,"project":self.project,"object":self.object,"version":self.version,
            "content":digest(&json!(self.detail)),"principal":actor});
        if self.route != "default" {
            scope["route"] = json!(self.route);
        }
        scope
    }
    pub fn bound(mut self, db: &Connection) -> Result<Self> {
        require(self.kind == "notify")?;
        let route:Option<String>=db.query_row("SELECT coalesce(r.route,'default') FROM effects e LEFT JOIN notification_routes r USING(id) WHERE e.id=?",[self.key()],|r|r.get(0)).optional()?;
        self.route = match route {
            Some(s) => s,
            None => string(
                &notifications::settings(db, &self.project)?["routes"]
                    [notifications::event(&self.object)],
            )?
            .to_owned(),
        };
        self.validate()?;
        Ok(self)
    }
}
pub fn permit(ticket: &Value, expected: &Value, now: i64) -> bool {
    let (Some(t), Some(e)) = (ticket.as_object(), expected.as_object()) else {
        return false;
    };
    !e.is_empty()
        && t.get("expires")
            .and_then(Value::as_i64)
            .is_some_and(|at| now < at)
        && t.get("revoked").is_none_or(|v| v == false)
        && t.keys()
            .all(|k| matches!(k.as_str(), "expires" | "revoked") || e.contains_key(k))
        && e.iter().all(|(k, v)| t.get(k) == Some(v))
}
pub trait Authority {
    fn clock(&self) -> i64;
    fn allowed(&self, actor: &str, p: &str, kind: &str) -> bool;
    fn approval(&self, ticket: &str) -> Option<Value>;
    fn writer(&self) -> Option<(&str, &str, &str, i64)> {
        None
    }
}
pub trait Port {
    fn apply(&mut self, key: &str, action: &Action) -> Result<Value>;
    fn lookup(&mut self, key: &str) -> Result<Value>;
    fn route(&self) -> &str {
        "default"
    }
}
#[derive(Debug, PartialEq, Eq)]
pub struct Record {
    pub status: String,
    pub proof: Option<String>,
    pub tries: i64,
    pub touched: i64,
}
pub fn record(db: &Connection, a: &Action) -> Result<Option<Record>> {
    a.validate()?;
    let row=db.query_row("SELECT e.status,e.receipt,e.tries,e.touched,e.content,coalesce(r.route,'default') FROM effects e LEFT JOIN notification_routes r USING(id) WHERE e.id=?",
        [a.key()],|r|Ok((Record{status:r.get(0)?,proof:r.get(1)?,tries:r.get(2)?,touched:r.get(3)?},r.get::<_,String>(4)?,r.get::<_,String>(5)?))).optional()?;
    if let Some((r, hash, route)) = row {
        require(hash == digest(&json!(a.detail)) && route == a.route)?;
        return Ok(Some(r));
    }
    Ok(None)
}
pub fn lock(db: &Connection, suffix: &str) -> Result<Option<File>> {
    let path: String = db.query_row(
        "SELECT file FROM pragma_database_list WHERE name='main'",
        [],
        |r| r.get(0),
    )?;
    if path.is_empty() {
        return Ok(None);
    } // One in-memory connection cannot be shared between processes.
    require(matches!(suffix, "recovery" | "writer" | "pilot"))?;
    let name = std::path::PathBuf::from(format!("{path}.{suffix}"));
    Ok(Some(file_lock(&name)?))
}
pub(crate) fn file_lock(name: &std::path::Path) -> Result<File> {
    rules::unlinked(name)?;
    store::regular(name)?;
    let file = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(name)?;
    file.try_lock()
        .map_err(|_| Error::Message("账本正由其他进程处理。"))?;
    Ok(file)
}
pub struct Ops<'a> {
    pub db: &'a Connection,
    pub auth: &'a dyn Authority,
    pub actor: &'a str,
    pub ticket: &'a str,
}
type Check<'a> = dyn Fn(&Connection, i64) -> Result<bool> + 'a;
impl Ops<'_> {
    fn writer(&self, a: &Action) -> Result<bool> {
        let row = self
            .db
            .query_row(
                "SELECT writer,epoch,phase FROM pilot WHERE project=? AND kind=?",
                (&a.project, &a.kind),
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()?;
        Ok(match row {
            None => self.auth.writer().is_none(),
            Some((writer, epoch, phase)) => {
                phase == "active"
                    && self.auth.writer() == Some((&a.project, &a.kind, &writer, epoch))
            }
        })
    }
    fn authorized(&self, a: &Action) -> Result<bool> {
        Ok(self.auth.allowed(self.actor, &a.project, &a.kind) && self.writer(a)?)
    }
    pub fn permitted(&self, a: &Action) -> Result<bool> {
        a.validate()?;
        if self.ticket.is_empty() || self.actor.is_empty() || !self.authorized(a)? {
            return Ok(false);
        }
        let Some(ticket) = self.auth.approval(self.ticket) else {
            return Ok(false);
        };
        Ok(permit(&ticket, &a.expected(self.actor), self.auth.clock()) && self.authorized(a)?)
    }
    pub fn preview(&self, a: &Action) -> Result<Value> {
        a.validate()?;
        require(self.auth.allowed(self.actor, &a.project, "read"))?;
        Ok(json!({"id":a.key(),"kind":a.kind,"object":a.object,"status":"preview"}))
    }
    fn hold(&self, a: &Action) -> Result<Option<&'static str>> {
        if a.kind != "notify" {
            return Ok(None);
        }
        notifications::hold(
            &notifications::settings(self.db, &a.project)?,
            &a.object,
            &a.route,
            self.auth.clock(),
        )
    }
    fn save(&self, a: &Action, status: &str, reason: &str, proof: Option<&str>) -> Result<String> {
        store::atomic(self.db, |db| {
            let old = record(db, a)?.ok_or(Error::Invalid)?;
            if old.status == "confirmed" {
                require(proof.is_none() || old.proof.as_deref() == proof)?;
                return Ok(old.status);
            }
            if old.status == "manual" && status != "confirmed" {
                return Ok(old.status);
            }
            require(status != "confirmed" || proof.is_some_and(|p| !p.trim().is_empty()))?;
            db.execute(
                "UPDATE effects SET status=?,receipt=?,touched=?,reason=? WHERE id=?",
                (status, proof, self.auth.clock(), reason, a.key()),
            )?;
            Ok(status.into())
        })
    }
    fn acknowledge(&self, a: &Action, result: &Value) -> Result<Option<String>> {
        if result["key"] == a.key() && result["state"] == "confirmed" {
            if let Some(proof) = result["proof"].as_str().filter(|x| !x.trim().is_empty()) {
                return Ok(Some(self.save(a, "confirmed", "readback", Some(proof))?));
            }
        }
        Ok(None)
    }
    fn submit(&self, a: &Action, port: &mut dyn Port, current: &Check<'_>) -> Result<String> {
        if !self.permitted(a)? {
            return self.save(a, "blocked", "authorization changed", None);
        }
        if !current(self.db, self.auth.clock())? {
            return self.save(a, "blocked", "reservation changed", None);
        }
        if !self.authorized(a)? || self.hold(a)?.is_some() || port.route() != a.route {
            return self.save(a, "blocked", "authorization changed", None);
        }
        let response = match port.apply(&a.key(), a) {
            Ok(r) => r,
            Err(Error::Io(_)) => port.lookup(&a.key()).unwrap_or_default(),
            Err(e) => return Err(e),
        };
        if let Some(s) = self.acknowledge(a, &response)? {
            return Ok(s);
        }
        if response["key"] == a.key()
            && matches!(response["state"].as_str(), Some("failed" | "queued"))
        {
            return self.save(
                a,
                string(&response["state"])?,
                "awaiting reconciliation",
                None,
            );
        }
        Ok("unknown".into())
    }
    pub fn execute(&self, a: &Action, port: &mut dyn Port) -> Result<String> {
        if matches!(
            a.kind.as_str(),
            "notify"
                | "render"
                | "dispatch"
                | "cancel"
                | "comment"
                | "acceptance"
                | "cutover"
                | "retire"
                | "repair"
        ) || a.kind == "writeback" && a.object.starts_with("todo-close:")
        {
            return Ok("denied".into());
        }
        self.run(a, port, &|_, _| Ok(true), &|_, _| Ok(true))
    }
    pub(crate) fn run(
        &self,
        a: &Action,
        port: &mut dyn Port,
        prepare: &Check<'_>,
        current: &Check<'_>,
    ) -> Result<String> {
        let _writer = if self.auth.writer().is_some() {
            lock(self.db, "writer")?
        } else {
            None
        };
        if !self.permitted(a)? {
            return Ok("denied".into());
        }
        if port.route() != a.route {
            return Ok("unavailable".into());
        }
        let answer = store::atomic(self.db, |db| {
            if let Some(old) = record(db, a)? {
                return Ok(Some(old.status));
            }
            if let Some(reason) = self.hold(a)? {
                return Ok(Some(reason.into()));
            }
            if !prepare(db, self.auth.clock())? {
                return Ok(Some("blocked".into()));
            }
            db.execute(
                "INSERT INTO effects VALUES(?,?,?,?,?,'unknown',NULL,1,?,'intent')",
                params![
                    a.key(),
                    a.project,
                    a.kind,
                    a.object,
                    digest(&json!(a.detail)),
                    self.auth.clock()
                ],
            )?;
            if a.kind == "notify" {
                db.execute(
                    "INSERT INTO notification_routes VALUES(?,?)",
                    (a.key(), &a.route),
                )?;
            }
            Ok(None)
        })?;
        if let Some(s) = answer {
            if matches!(s.as_str(), "unknown" | "failed" | "queued" | "manual")
                && self.auth.allowed(self.actor, &a.project, "read")
            {
                let response = port.lookup(&a.key()).unwrap_or_default();
                if let Some(s) = self.acknowledge(a, &response)? {
                    return Ok(s);
                }
            }
            return Ok(s);
        }
        self.submit(a, port, current)
    }
    pub fn reconcile(
        &self,
        a: &Action,
        port: &mut dyn Port,
        current: &Check<'_>,
    ) -> Result<String> {
        if matches!(
            a.kind.as_str(),
            "notify"
                | "dispatch"
                | "cancel"
                | "comment"
                | "acceptance"
                | "cutover"
                | "retire"
                | "repair"
        ) || a.kind == "writeback" && a.object.starts_with("todo-close:")
        {
            return Ok("denied".into());
        }
        self.recover(a, port, current)
    }
    pub(crate) fn recover(
        &self,
        a: &Action,
        port: &mut dyn Port,
        current: &Check<'_>,
    ) -> Result<String> {
        if !self.auth.allowed(self.actor, &a.project, "read") || a.route != port.route() {
            return Ok("denied".into());
        }
        let _recovery =
            lock(self.db, "recovery")?.ok_or(Error::Message("恢复前需要持久化账本。"))?;
        let _writer = if self.auth.writer().is_some() {
            lock(self.db, "writer")?
        } else {
            None
        };
        let old = record(self.db, a)?.ok_or(Error::Invalid)?;
        if matches!(old.status.as_str(), "confirmed" | "blocked") {
            return Ok(old.status);
        }
        let now = self.auth.clock();
        let (count, due): (i64, i64) = self
            .db
            .query_row(
                "SELECT checks,due FROM recoveries WHERE id=?",
                [a.key()],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?
            .unwrap_or((0, 0));
        if now < due {
            return Ok("cooldown".into());
        }
        let r = port.lookup(&a.key()).unwrap_or_default();
        if let Some(s) = self.acknowledge(a, &r)? {
            return Ok(s);
        }
        if old.status == "manual" {
            return Ok(old.status);
        }
        let definite = r["key"] == a.key()
            && r["state"] == "failed"
            && r["applied"] == false
            && r["retryable"] == true
            && r["attempt"] == old.tries
            && r["proof"].as_str().is_some_and(|p| !p.trim().is_empty());
        if definite {
            if let Some(s) = self.hold(a)? {
                return Ok(s.into());
            }
        }
        let checks = count.checked_add(1).ok_or(Error::Invalid)?;
        let reason = if definite {
            "proven failure"
        } else {
            "unresolved receipt"
        };
        self.db.execute(
            "INSERT OR REPLACE INTO recoveries VALUES(?,?,?,?)",
            (
                a.key(),
                checks,
                now.checked_add(60).ok_or(Error::Invalid)?,
                reason,
            ),
        )?;
        if checks >= 5 || (definite && old.tries >= 3) {
            return self.save(a, "manual", "budget exhausted", None);
        }
        if !definite {
            return Ok(if r["key"] == a.key() && r["state"] == "queued" {
                "queued"
            } else {
                "unknown"
            }
            .into());
        }
        if !matches!(a.kind.as_str(), "notify" | "writeback" | "comment") {
            return self.save(a, "manual", "owner review required", None);
        }
        if now.saturating_sub(old.touched) < 60 {
            return Ok("cooldown".into());
        }
        if !self.permitted(a)? || !current(self.db, self.auth.clock())? {
            return self.save(a, "blocked", "authority or object changed", None);
        }
        let retry = store::atomic(self.db, |db| {
            if record(db, a)?.as_ref() != Some(&old) || !self.writer(a)? {
                return Ok(false);
            }
            db.execute("UPDATE effects SET tries=tries+1,status='unknown',touched=?,reason='retry intent' WHERE id=?",(now,a.key()))?;
            Ok(true)
        })?;
        if !retry {
            return Ok("changed".into());
        }
        self.submit(a, port, current)
    }
    pub fn send(
        &self,
        a: &Action,
        port: &mut dyn Port,
        r: &reminders::Reminder,
        recovery: bool,
        source: Option<&Check<'_>>,
    ) -> Result<String> {
        let k = &r.key;
        if a.kind != "notify"
            || a.project != k.project
            || a.object != k.task
            || a.version != k.digest()
            || a.clone().bound(self.db)? != *a
            || notifications::event(&a.object) != "task"
        {
            return Ok("denied".into());
        }
        let bound = |db: &Connection| -> Result<bool> {
            if !k.name.starts_with("manual:") {
                return Ok(true);
            }
            let legacy: bool = db.query_row(
                "SELECT EXISTS(SELECT 1 FROM legacy_reads WHERE project=? AND task=?)",
                (&k.project, &k.task),
                |r| r.get(0),
            )?;
            Ok(!legacy || self.auth.writer().is_some() && source.is_some())
        };
        if !recovery && !bound(self.db)? {
            return Ok("denied".into());
        }
        let current = |db: &Connection, now| -> Result<bool> {
            Ok(bound(db)?
                && match source {
                    Some(f) => f(db, now)?,
                    None => true,
                }
                && r.reserved(db, now)?)
        };
        let status = if recovery {
            self.recover(a, port, &current)?
        } else {
            self.run(a, port, &|db, now| r.reserve(db, now), &current)?
        };
        if status == "confirmed" {
            let proof = record(self.db, a)?
                .and_then(|r| r.proof)
                .ok_or(Error::Damaged)?;
            store::atomic(self.db, |db| r.confirm(db, &proof, self.auth.clock()))?;
        } else if status == "blocked" && record(self.db, a)?.is_some_and(|r| r.status == "blocked")
        {
            store::atomic(self.db, |db| r.block(db, self.auth.clock()))?;
        }
        Ok(status)
    }
}
