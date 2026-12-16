//! One durable pilot. Readback, operator approval and a drained ledger are independent gates.
//! This state machine never installs a service, starts a writer or switches live traffic.
use crate::*;
use actions::{Action, Authority, Ops};
use rusqlite::Connection;
use serde::{Deserialize, Serialize};
use serde_json::json;
pub const DAY: i64 = 86_400;
pub const SCHEMA: &str = include_str!("cutover.sql");
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub project: String,
    pub repository: String,
    pub kind: String,
    pub source: String,
    pub original: String,
    pub replacement: String,
    pub owner: String,
    pub recovery: String,
}
impl Plan {
    pub fn validate(&self) -> Result<()> {
        require(
            matches!(
                self.kind.as_str(),
                "notify" | "writeback" | "create" | "render"
            ) && self.replacement != self.original
                && sources::repo_name(&self.repository)
                && object(&json!(self))?.values().all(|v| {
                    v.as_str()
                        .is_some_and(|s| !s.trim().is_empty() && s.trim() == s)
                }),
        )
    }
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct State {
    pub plan: Plan,
    pub phase: String,
    pub writer: String,
    pub epoch: i64,
    pub since: i64,
}
pub type Observe<'a> = dyn Fn(&Plan, i64) -> Result<Value> + 'a;
pub struct Pilot<'a> {
    pub db: &'a Connection,
    pub auth: &'a dyn Authority,
    observe: &'a Observe<'a>,
    mode: &'static str,
}
pub struct Writer<'a> {
    pilot: &'a Pilot<'a>,
    state: State,
}
impl Authority for Writer<'_> {
    fn approval(&self, ticket: &str) -> Option<Value> {
        self.pilot.auth.approval(ticket)
    }
    fn clock(&self) -> i64 {
        self.pilot.auth.clock()
    }
    fn writer(&self) -> Option<(&str, &str, &str, i64)> {
        let s = &self.state;
        Some((&s.plan.project, &s.plan.kind, &s.writer, s.epoch))
    }
    fn allowed(&self, actor: &str, project: &str, kind: &str) -> bool {
        let s = &self.state;
        if project != s.plan.project || !self.pilot.auth.allowed(actor, project, kind) {
            return false;
        }
        if kind == "read" {
            return true;
        }
        if kind != s.plan.kind || !self.pilot.state().is_ok_and(|v| v == *s) {
            return false;
        }
        if self.pilot.read(&s.plan, s.epoch, &[&s.writer]).is_err() {
            let _ = self.pilot.stop(s.epoch, "unverified writer");
            return false;
        }
        true
    }
}
impl<'a> Pilot<'a> {
    pub fn new(
        db: &'a Connection,
        auth: &'a dyn Authority,
        observe: &'a Observe<'a>,
        synthetic: bool,
    ) -> Result<Self> {
        let path: String = db.query_row(
            "SELECT file FROM pragma_database_list WHERE name='main'",
            [],
            |r| r.get(0),
        )?;
        require(!path.is_empty() && auth.writer().is_none())?;
        db.execute_batch(actions::SCHEMA)?;
        db.execute_batch(SCHEMA)?;
        Ok(Self {
            db,
            auth,
            observe,
            mode: if synthetic { "synthetic" } else { "observed" },
        })
    }
    pub fn state(&self) -> Result<State> {
        let (config, phase, writer, epoch, since, p, k): (
            String,
            String,
            String,
            i64,
            i64,
            String,
            String,
        ) = self.db.query_row(
            "SELECT plan,phase,writer,epoch,since,project,kind FROM pilot WHERE singleton=1",
            [],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            },
        )?;
        let data = parse_json(config.as_bytes())?;
        require(data["mode"] == self.mode)?;
        let plan: Plan = serde_json::from_value(data["plan"].clone())?;
        plan.validate()?;
        require(
            plan.project == p
                && plan.kind == k
                && (writer == plan.original || writer == plan.replacement)
                && epoch >= 0
                && since >= 0
                && matches!(phase.as_str(), "active" | "frozen" | "drained"),
        )?;
        Ok(State {
            plan,
            phase,
            writer,
            epoch,
            since,
        })
    }
    pub fn permitted(&self, actor: &str, ticket: &str, action: &Action) -> Result<bool> {
        Ops {
            db: self.db,
            auth: self.auth,
            actor,
            ticket,
        }
        .permitted(action)
    }
    fn accepted(&self, plan: &Plan, sample: &Value) -> Result<String> {
        let report = &sample["acceptance"];
        let action =
            acceptance::request(plan, string(&sample["running"])?, report, self.auth.clock())?;
        require(self.permitted(
            string(&report["reviewer"])?,
            string(&sample["review_ticket"])?,
            &action,
        )?)?;
        Ok(action.version)
    }
    fn read(&self, plan: &Plan, epoch: i64, writers: &[&str]) -> Result<Value> {
        let sample = (self.observe)(plan, epoch)?;
        let now = self.auth.clock();
        require(
            sample["scope"] == digest(&json!(plan))
                && (self.mode != "observed" || sample["mode"] == "observed")
                && sample["epoch"] == epoch
                && observed(&sample["at"], now).is_some_and(|t| now - t <= 60)
                && sample["sensitive"] == false
                && sample["writers"] == json!(writers)
                && ["original", "candidate", "rendered", "loaded", "running"]
                    .iter()
                    .all(|k| sample[k].as_str().is_some_and(|s| !s.trim().is_empty()))
                && sample["original"] == sample["candidate"]
                && sample["rendered"] == sample["loaded"]
                && sample["loaded"] == sample["running"]
                && sample["inflight"].as_i64().is_some_and(|n| n >= 0),
        )?;
        if self.mode == "observed" && writers == [plan.replacement.as_str()] {
            let signed: String = self.db.query_row(
                "SELECT evidence FROM writer_reviews WHERE epoch=?",
                [epoch],
                |r| r.get(0),
            )?;
            require(self.accepted(plan, &sample)? == signed)?;
        }
        Ok(sample)
    }
    fn event(
        &self,
        phase: &str,
        writer: &str,
        epoch: i64,
        reason: &str,
        proof: &Value,
    ) -> Result<()> {
        let now = self.auth.clock();
        require(
            now >= 0
                && self.db.execute(
                    "UPDATE pilot SET phase=?,writer=?,epoch=?,since=? WHERE singleton=1",
                    (phase, writer, epoch, now),
                )? == 1,
        )?;
        self.db.execute(
            "INSERT INTO writer_events VALUES(?,?,?,?,?,?)",
            (epoch, phase, writer, now, reason, digest(proof)),
        )?;
        Ok(())
    }
    fn unresolved(&self, plan: &Plan) -> Result<Vec<String>> {
        let mut q=self.db.prepare("SELECT id FROM effects WHERE project=? AND kind=? AND status NOT IN ('confirmed','blocked') ORDER BY id")?;
        let mut keys = q
            .query_map((&plan.project, &plan.kind), |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (kind, table, field) in [
            ("notify", "slots", "status"),
            ("notify", "reports", "state"),
            ("writeback", "source_checks", "status"),
        ] {
            if kind != plan.kind {
                continue;
            }
            let exists: bool = self.db.query_row(
                "SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?)",
                [table],
                |r| r.get(0),
            )?;
            if exists&&self.db.query_row(&format!("SELECT EXISTS(SELECT 1 FROM {table} WHERE project=? AND {field}='unknown')"),[&plan.project],|r|r.get(0))?{
                keys.push("projection".into());break
            }
        }
        Ok(keys)
    }
    pub fn pending(&self) -> Result<Vec<String>> {
        self.unresolved(&self.state()?.plan)
    }
    pub fn register(&self, actor: &str, plan: &Plan) -> Result<State> {
        plan.validate()?;
        require(actor == plan.owner && self.auth.allowed(actor, &plan.project, "cutover"))?;
        store::atomic(self.db, |db| {
            let sample = self.read(plan, 0, &[&plan.original])?;
            require(sample["inflight"] == 0 && self.unresolved(plan)?.is_empty())?;
            let config = json!({"plan":plan,"mode":self.mode}).to_string();
            db.execute(
                "INSERT INTO pilot VALUES(1,?,?,?,'active',?,0,?)",
                (
                    &plan.project,
                    &plan.kind,
                    config,
                    &plan.original,
                    self.auth.clock(),
                ),
            )?;
            self.event("active", &plan.original, 0, "comparison", &sample)?;
            self.state()
        })
    }
    fn stop(&self, epoch: i64, reason: &str) -> Result<bool> {
        store::atomic(self.db, |_| {
            let s = self.state()?;
            if s.epoch != epoch || s.phase != "active" {
                return Ok(false);
            }
            self.event(
                "frozen",
                &s.writer,
                epoch.checked_add(1).ok_or(Error::Invalid)?,
                reason,
                &json!(s.writer),
            )?;
            Ok(true)
        })
    }
    pub fn freeze(&self, actor: &str, epoch: i64) -> Result<bool> {
        require(
            self.auth
                .allowed(actor, &self.state()?.plan.project, "cutover"),
        )?;
        self.stop(epoch, "operator stop")
    }
    pub fn writer(&self, name: &str, epoch: i64) -> Result<Writer<'_>> {
        let state = self.state()?;
        require(state.phase == "active" && state.writer == name && state.epoch == epoch)?;
        Ok(Writer { pilot: self, state })
    }
    pub fn drain(&self, actor: &str) -> Result<Vec<String>> {
        let _lock = actions::lock(self.db, "writer")?;
        store::atomic(self.db, |_| {
            let s = self.state()?;
            require(s.phase == "frozen" && self.auth.allowed(actor, &s.plan.project, "cutover"))?;
            let sample = self.read(&s.plan, s.epoch, &[])?;
            require(sample["inflight"] == 0)?;
            self.event(
                "drained",
                &s.writer,
                s.epoch.checked_add(1).ok_or(Error::Invalid)?,
                "idle",
                &sample,
            )?;
            self.unresolved(&s.plan)
        })
    }
    pub fn request(&self, target: &str) -> Result<Action> {
        let s = self.state()?;
        let plan = &s.plan;
        require(
            s.phase == "drained"
                && (target == plan.original || target == plan.replacement)
                && self.unresolved(plan)?.is_empty(),
        )?;
        let sample = self.read(plan, s.epoch, &[])?;
        require(sample["inflight"] == 0)?;
        let mut detail = json!({"plan":plan,"mode":self.mode,"target":target,"state":sample["original"],"revision":sample["running"]});
        if self.mode == "observed" && target == plan.replacement {
            detail["acceptance"] = json!(self.accepted(plan, &sample)?);
        }
        Action::new(
            &plan.project,
            "cutover",
            &plan.kind,
            &s.epoch.to_string(),
            &detail.to_string(),
        )
    }
    pub fn transfer(&self, actor: &str, target: &str, ticket: &str) -> Result<State> {
        let _lock = actions::lock(self.db, "writer")?;
        store::atomic(self.db, |db| {
            let s = self.state()?;
            let action = self.request(target)?;
            require(
                actor == s.plan.owner
                    && self.permitted(actor, ticket, &action)?
                    && self.request(target)? == action,
            )?;
            let next = s.epoch.checked_add(1).ok_or(Error::Invalid)?;
            if self.mode == "observed" && target == s.plan.replacement {
                db.execute(
                    "INSERT INTO writer_reviews VALUES(?,?)",
                    (
                        next,
                        string(&parse_json(action.detail.as_bytes())?["acceptance"])?,
                    ),
                )?;
            }
            self.event("active", target, next, "approved", &action.expected(actor))?;
            self.state()
        })
    }
    pub fn observe_day(&self) -> Result<()> {
        let s = self.state()?;
        require(s.phase == "active" && s.writer == s.plan.replacement)?;
        let check = || -> Result<()> {
            let sample = self.read(&s.plan, s.epoch, &[&s.writer])?;
            let row = &sample["interval"];
            let start = num(&row["start"])?;
            let stop = num(&row["stop"])?;
            let executions = num(&row["executions"])?;
            let proof = string(&row["proof"])?;
            require(
                executions >= 0
                    && row["receipts"] == executions
                    && !proof.is_empty()
                    && proof.trim() == proof
                    && start.checked_add(DAY) == Some(stop)
                    && stop <= num(&sample["at"])?
                    && start >= s.since
                    && row["single"] == true
                    && row["authorized"] == true
                    && self.pending()?.is_empty(),
            )?;
            store::atomic(self.db, |db| {
                require(self.state()? == s && self.pending()?.is_empty())?;
                let hash = digest(&row["proof"]);
                let mut q=db.prepare("SELECT epoch,start,stop,executions,proof FROM writer_checks WHERE proof=? OR (epoch=? AND start<? AND stop>?)")?;
                let records = q
                    .query_map((&hash, s.epoch, stop, start), |r| {
                        Ok((
                            r.get(0)?,
                            r.get(1)?,
                            r.get(2)?,
                            r.get(3)?,
                            r.get::<_, String>(4)?,
                        ))
                    })?
                    .collect::<rusqlite::Result<Vec<_>>>()?;
                if !records.is_empty() {
                    return require(records == [(s.epoch, start, stop, executions, hash)]);
                }
                db.execute(
                    "INSERT INTO writer_checks VALUES(?,?,?,?,?)",
                    (s.epoch, start, stop, executions, hash),
                )?;
                Ok(())
            })
        };
        if check().is_err() {
            self.stop(s.epoch, "unsafe observation")?;
            return Err(Error::Message("观察证据不完整，已冻结试点。"));
        }
        Ok(())
    }
    pub fn week(&self) -> Result<Value> {
        let s = self.state()?;
        let (mut end, mut count) = (0, 0i64);
        let mut proofs = Vec::new();
        let mut q = self.db.prepare(
            "SELECT start,stop,executions,proof FROM writer_checks WHERE epoch=? ORDER BY start",
        )?;
        let mut rows = q.query([s.epoch])?;
        while let Some(row) = rows.next()? {
            if row.get::<_, i64>(0)? != end {
                proofs.clear();
                count = 0;
            }
            end = row.get(1)?;
            count = count.checked_add(row.get(2)?).ok_or(Error::Damaged)?;
            proofs.push(row.get::<_, String>(3)?);
        }
        let ready = self.mode == "observed"
            && proofs.len() >= 7
            && count > 0
            && (0..DAY).contains(&self.auth.clock().saturating_sub(end))
            && s.phase == "active"
            && s.writer == s.plan.replacement
            && self.pending()?.is_empty();
        Ok(
            json!({"mode":self.mode,"days":proofs.len(),"executions":count,"end":end,"ready":ready,"proof":digest(&json!(proofs))}),
        )
    }
    pub fn signoff(&self) -> Result<Action> {
        let s = self.state()?;
        let report = self.week()?;
        require(report["ready"] == true && self.state()? == s)?;
        let sample = self.read(&s.plan, s.epoch, &[&s.writer])?;
        require(sample["inflight"] == 0 && self.week()? == report && self.state()? == s)?;
        Action::new(
            &s.plan.project,
            "cutover",
            &format!("week:{}", s.plan.kind),
            &s.epoch.to_string(),
            &json!([s.plan, report]).to_string(),
        )
    }
}
