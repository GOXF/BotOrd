//! Calendar previews and the existing at-most-once ledger. This module has no transport.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::collections::BTreeSet;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Slot {
    pub project: String,
    pub task: String,
    pub name: String,
    pub rev: i64,
    pub due: i64,
}
#[derive(Debug, Clone)]
pub struct Reminder {
    pub key: Slot,
    pub local: String,
    pub zone: String,
    pub period: String,
    pub channel: Option<String>,
    pub idx: i64,
    pub enabled: bool,
    pub change: Option<String>,
}
pub fn occurrence(wall: &str, zone: &str, period: &str, idx: i64) -> Result<i64> {
    let r = runnorm_core::task::occurrence(
        wall.into(),
        zone.into(),
        period.into(),
        idx.try_into().map_err(|_| Error::Invalid)?,
    )
    .map_err(|_| Error::Invalid)?;
    num(&r["at"])
}
pub fn rows(db: &Connection, p: &str, tid: Option<&str>) -> Result<Vec<Reminder>> {
    let mut q=db.prepare("SELECT r.project,r.task,r.name,r.revision,r.next_at,r.local,r.zone,r.period,r.channel,r.idx,r.enabled,c.kind
        FROM reminders r LEFT JOIN reminder_changes c ON (r.project,r.task,r.name,r.revision,r.next_at)=(c.project,c.task,c.name,c.revision,c.due)
        WHERE r.project=? AND (?2 IS NULL OR r.task=?2) ORDER BY r.next_at,r.name")?;
    let v = q.query_map((p, tid), |r| {
        Ok(Reminder {
            key: Slot {
                project: r.get(0)?,
                task: r.get(1)?,
                name: r.get(2)?,
                rev: r.get(3)?,
                due: r.get(4)?,
            },
            local: r.get(5)?,
            zone: r.get(6)?,
            period: r.get(7)?,
            channel: r.get(8)?,
            idx: r.get(9)?,
            enabled: r.get(10)?,
            change: r.get(11)?,
        })
    })?;
    Ok(v.collect::<rusqlite::Result<_>>()?)
}
pub fn visible(db: &Connection, tid: Option<&str>) -> Result<Vec<Reminder>> {
    Ok(rows(db, PROJECT, tid)?
        .into_iter()
        .filter(|r| r.channel.is_none() && (r.enabled || r.change.as_deref() == Some("paused")))
        .collect())
}
fn check_delivery(db: &Connection, k: &Slot) -> Result<()> {
    let pending: bool = db.query_row(
        "SELECT EXISTS(SELECT 1 FROM slots WHERE project=? AND task=? AND name=? AND
       (status='unknown' OR (status IN ('delivered','recorded') AND due>=?)))",
        (&k.project, &k.task, &k.name, k.due),
        |r| r.get(0),
    )?;
    require(!pending)
}
fn cancel_queue(db: &Connection, k: &Slot) -> Result<()> {
    db.execute("UPDATE slots SET status='cancelled' WHERE project=? AND task=? AND name=? AND status='queued'",(&k.project,&k.task,&k.name))?;
    Ok(())
}
pub struct Schedule<'a> {
    pub name: &'a str,
    pub wall: &'a str,
    pub zone: &'a str,
    pub period: &'a str,
    pub channel: Option<&'a str>,
    pub expected: i64,
}
pub fn schedule(db: &Connection, p: &str, tid: &str, s: Schedule<'_>) -> Result<i64> {
    let Schedule {
        name,
        wall,
        zone,
        period,
        channel,
        expected,
    } = s;
    require(
        !db.is_autocommit()
            && !name.trim().is_empty()
            && channel.is_none_or(|c| !c.trim().is_empty()),
    )?;
    let t = book::get(db, p, tid)?;
    require(t["visible"] == true && !book::finished(&t))?;
    let due = occurrence(wall, zone, period, 0)?;
    let old = rows(db, p, Some(tid))?
        .into_iter()
        .find(|r| r.key.name == name);
    if old.as_ref().is_some_and(|r| {
        r.enabled
            && r.local == wall
            && r.zone == zone
            && r.period == period
            && r.channel.as_deref() == channel
    }) {
        return Ok(old.ok_or(Error::Invalid)?.key.rev);
    }
    if old.map_or(0, |r| r.key.rev) != expected {
        return Err(Error::Stale);
    }
    let rev = expected.checked_add(1).ok_or(Error::Invalid)?;
    let k = Slot {
        project: p.into(),
        task: tid.into(),
        name: name.into(),
        rev,
        due,
    };
    check_delivery(db, &k)?;
    cancel_queue(db, &k)?;
    db.execute(
        "INSERT OR REPLACE INTO reminders VALUES(?,?,?,?,?,?,?,?,0,?,1)",
        params![p, tid, name, rev, wall, zone, period, channel, due],
    )?;
    Ok(rev)
}
pub fn once(db: &Connection, tid: &str, name: &str, wall: &str) -> Result<()> {
    schedule(
        db,
        PROJECT,
        tid,
        Schedule {
            name,
            wall,
            zone: ZONE,
            period: "once",
            channel: None,
            expected: 0,
        },
    )?;
    Ok(())
}
impl Slot {
    pub fn digest(&self) -> String {
        digest(&json!([
            self.project,
            self.task,
            self.name,
            self.rev,
            self.due
        ]))
    }
}
impl Reminder {
    pub fn reserved(&self, db: &Connection, now: i64) -> Result<bool> {
        let current = match self.current(db) {
            Ok(r) => r,
            Err(Error::Stale) => return Ok(false),
            Err(e) => return Err(e),
        };
        let k = &current.key;
        Ok(current.enabled
            && (0..172800).contains(&now.saturating_sub(k.due))
            && current.preview(db, &book::get(db, &k.project, &k.task)?, now)?["state"]
                == "unknown")
    }
    pub(crate) fn block(&self, db: &Connection, now: i64) -> Result<()> {
        let k = &self.key;
        if db.execute("UPDATE slots SET status='blocked' WHERE project=? AND task=? AND name=? AND revision=? AND due=? AND status='unknown' AND receipt IS NULL",(&k.project,&k.task,&k.name,k.rev,k.due))?==1{
            self.advance(db,now.max(k.due))?;
        }
        Ok(())
    }
    fn following(&self, now: i64) -> Result<(i64, i64)> {
        let step = if self.period == "weekly" {
            604800
        } else {
            86400
        };
        let first = occurrence(&self.local, &self.zone, &self.period, 0)?;
        let mut idx = self
            .idx
            .checked_add(1)
            .ok_or(Error::Invalid)?
            .max(now.saturating_sub(first).div_euclid(step) - 1);
        loop {
            let at = occurrence(&self.local, &self.zone, &self.period, idx)?;
            if at > now {
                return Ok((idx, at));
            }
            idx += 1;
        }
    }
    fn display_time(&self, now: i64) -> Result<i64> {
        let start = local(now)?.start_of_day()?.timestamp().as_second();
        if self.period != "once" && self.enabled && self.key.due < start {
            return Ok(self.following(start - 1)?.1);
        }
        Ok(self.key.due)
    }
    pub fn info(&self, now: i64) -> Result<Value> {
        let at = self.display_time(now)?;
        let format = |t| stamp(t).map(|s| s.replace(' ', "T"));
        let upcoming = if !self.enabled {
            String::new()
        } else if at >= now {
            format(at)?
        } else if self.period != "once" {
            format(self.following(now - 1)?.1)?
        } else {
            String::new()
        };
        Ok(
            json!({"name":self.key.name,"revision":self.key.rev,"zone":self.zone,"period":self.period,"local":self.local,
            "at":format(at)?,"paused":!self.enabled,"deferred":self.change.as_deref()==Some("deferred")&&at==self.key.due,"upcoming":upcoming}),
        )
    }
    pub fn preview(&self, db: &Connection, t: &Value, now: i64) -> Result<Value> {
        let k = &self.key;
        require(t["id"] == k.task && t["project"] == k.project)?;
        let status:Option<String>=db.query_row("SELECT status FROM slots WHERE project=? AND task=? AND name=? AND revision=? AND due=?",
            (&k.project,&k.task,&k.name,k.rev,k.due),|r|r.get(0)).optional()?;
        let last:Option<(i64,String)>=db.query_row("SELECT due,receipt FROM slots WHERE project=? AND task=? AND name=? AND status='delivered' ORDER BY revision DESC,due DESC LIMIT 1",
            (&k.project,&k.task,&k.name),|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
        let old = now.saturating_sub(k.due) >= 172800;
        let state = if book::finished(t) {
            "stopped"
        } else if !self.enabled {
            match self.change.as_deref() {
                Some(c @ ("paused" | "cancelled")) => c,
                _ => status
                    .as_deref()
                    .filter(|s| {
                        matches!(
                            *s,
                            "delivered" | "missed" | "recorded" | "unknown" | "blocked"
                        )
                    })
                    .unwrap_or("stopped"),
            }
        } else if t["visible"] != true {
            "reconcile"
        } else if self.channel.is_none() {
            "unarranged"
        } else if let Some(s) = status.as_deref() {
            if s == "queued" && old {
                "missed"
            } else {
                s
            }
        } else if now < k.due {
            "future"
        } else if old {
            "missed"
        } else {
            "due"
        };
        Ok(
            json!({"state":state,"at":k.due,"channel":self.channel,"deferred":self.enabled&&self.change.as_deref()==Some("deferred"),
            "slot":[k.project,k.task,k.name,k.rev,k.due],"last":last.map(|(at,receipt)|json!({"at":at,"proof":&digest(&json!(receipt))[..12]}))}),
        )
    }
    fn current(&self, db: &Connection) -> Result<Self> {
        rows(db, &self.key.project, Some(&self.key.task))?
            .into_iter()
            .find(|r| r.key == self.key)
            .ok_or(Error::Stale)
    }
    fn advance(&self, db: &Connection, now: i64) -> Result<()> {
        let k = &self.key;
        if self.period == "once" {
            db.execute("UPDATE reminders SET enabled=0 WHERE project=? AND task=? AND name=? AND revision=? AND next_at=? AND enabled",(&k.project,&k.task,&k.name,k.rev,k.due))?;
        } else {
            let (idx, at) = self.following(now)?;
            db.execute("UPDATE reminders SET idx=?,next_at=? WHERE project=? AND task=? AND name=? AND revision=? AND next_at=? AND enabled",params![idx,at,k.project,k.task,k.name,k.rev,k.due])?;
        }
        Ok(())
    }
    pub fn change(&self, db: &Connection, kind: &str, to: Option<i64>, now: i64) -> Result<()> {
        let r = self.current(db)?;
        let paused = r.change.as_deref() == Some("paused");
        require(
            !db.is_autocommit()
                && matches!(kind, "paused" | "cancelled" | "deferred" | "resumed")
                && (r.enabled || paused && matches!(kind, "resumed" | "cancelled"))
                && (kind != "resumed" || paused),
        )?;
        let mut key = r.key.clone();
        if kind == "deferred" || to.is_some() {
            key.due = to.filter(|at| *at > key.due).ok_or(Error::Invalid)?;
        }
        if kind == "resumed" {
            require(key.due > now || to.is_none() && r.period != "once")?;
        }
        if kind != "cancelled" {
            let t = book::get(db, &key.project, &key.task)?;
            require(!book::finished(&t) && t["visible"] == true)?;
            check_delivery(db, &key)?;
        }
        cancel_queue(db, &key)?;
        let enabled = matches!(kind, "resumed" | "deferred");
        key.rev = key.rev.checked_add(1).ok_or(Error::Invalid)?;
        db.execute("UPDATE reminders SET next_at=?,enabled=?,revision=? WHERE project=? AND task=? AND name=?",params![key.due,enabled,key.rev,key.project,key.task,key.name])?;
        db.execute(
            "INSERT OR REPLACE INTO reminder_changes VALUES(?,?,?,?,?,?)",
            params![key.project, key.task, key.name, key.rev, key.due, kind],
        )?;
        if kind == "resumed" && key.due <= now {
            Self { key, enabled, ..r }.advance(db, now)?;
        }
        Ok(())
    }
    pub fn queue(&self, db: &Connection, now: i64) -> Result<String> {
        require(!db.is_autocommit())?;
        let r = self.current(db)?;
        let k = &r.key;
        let view = r.preview(db, &book::get(db, &k.project, &k.task)?, now)?;
        let state = string(&view["state"])?;
        if !matches!(state, "due" | "missed") {
            return Ok(state.into());
        }
        let new = if state == "due" { "queued" } else { "missed" };
        db.execute("INSERT INTO slots VALUES(?,?,?,?,?,?,NULL) ON CONFLICT(project,task,name,revision,due) DO UPDATE SET status=excluded.status WHERE slots.status='queued'",
            params![k.project,k.task,k.name,k.rev,k.due,new])?;
        if new == "missed" {
            r.advance(db, now)?;
        }
        Ok(new.into())
    }
    pub fn reserve(&self, db: &Connection, now: i64) -> Result<bool> {
        require(!db.is_autocommit())?;
        let r = match self.current(db) {
            Ok(r) => r,
            Err(Error::Stale) => return Ok(false),
            Err(e) => return Err(e),
        };
        let k = &r.key;
        if !(0..172800).contains(&now.saturating_sub(k.due))
            || r.preview(db, &book::get(db, &k.project, &k.task)?, now)?["state"] != "queued"
        {
            return Ok(false);
        }
        Ok(db.execute("UPDATE slots SET status='unknown' WHERE project=? AND task=? AND name=? AND revision=? AND due=? AND status='queued'",(&k.project,&k.task,&k.name,k.rev,k.due))?==1)
    }
    pub fn confirm(&self, db: &Connection, receipt: &str, now: i64) -> Result<bool> {
        let k = &self.key;
        require(!db.is_autocommit() && !receipt.trim().is_empty() && now >= k.due)?;
        let existing:Option<(String,Option<String>)>=db.query_row("SELECT status,receipt FROM slots WHERE project=? AND task=? AND name=? AND revision=? AND due=?",
            (&k.project,&k.task,&k.name,k.rev,k.due),|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
        match existing {
            Some((s, proof)) if s == "delivered" && proof.as_deref() == Some(receipt) => {
                return Ok(false)
            }
            Some((s, None)) if s == "unknown" => (),
            _ => return Err(Error::Invalid),
        }
        db.execute("UPDATE slots SET status='delivered',receipt=? WHERE project=? AND task=? AND name=? AND revision=? AND due=? AND status='unknown'",params![receipt,k.project,k.task,k.name,k.rev,k.due])?;
        self.advance(db, now)?;
        Ok(true)
    }
}

pub fn sync(db: &Connection, tid: &str, mut times: BTreeSet<String>, now: i64) -> Result<()> {
    let rows = visible(db, Some(tid))?;
    if rows
        .iter()
        .filter(|r| !r.enabled || r.period != "once")
        .count()
        + times.len()
        > 20
    {
        return Err(Error::Message("每条任务最多 20 个提醒，含暂停和周期提醒。"));
    }
    for r in rows.iter().filter(|r| r.period == "once") {
        let at = stamp(r.key.due)?.replace(' ', "T");
        if !r.enabled {
            if times.contains(&at) {
                return Err(Error::Message("该时点已暂停，请从「管理提醒」恢复。"));
            }
        } else if !times.remove(&at) {
            r.change(db, "cancelled", None, now)?;
        }
    }
    for at in times {
        once(db, tid, &format!("local:{}", id()?), &at)?;
    }
    Ok(())
}
pub fn adjust(db: &Connection, data: &Value, now: i64) -> Result<()> {
    let tid = desk::resolve(db, string(&data["id"])?)?;
    require(book::get(db, PROJECT, &tid)?["state"]["phase"] == "open")?;
    let rows = visible(db, Some(&tid))?;
    let action = string(&data["action"])?;
    if action == "repeat" {
        keys(data, &["id", "action", "local", "zone", "period"], &[])?;
        let (zone, period, wall) = (
            string(&data["zone"])?,
            string(&data["period"])?,
            minute(&data["local"])?,
        );
        require(
            ZONES.contains(&zone)
                && matches!(period, "daily" | "weekly")
                && ("1970"..="9998").contains(&&wall[..4]),
        )?;
        if rows.len() >= 20
            || rows
                .iter()
                .any(|r| r.zone == zone && r.period == period && r.local == wall)
        {
            return Err(Error::Message("周期提醒已存在，或该任务已有 20 个提醒。"));
        }
        schedule(
            db,
            PROJECT,
            &tid,
            Schedule {
                name: &format!("cycle:{}", id()?),
                wall,
                zone,
                period,
                channel: None,
                expected: 0,
            },
        )?;
        return Ok(());
    }
    keys(data, &["id", "action", "name", "revision"], &[])?;
    let rev = num(&data["revision"])?;
    let r = rows
        .iter()
        .find(|r| data["name"] == r.key.name && rev == r.key.rev)
        .ok_or(Error::Stale)?;
    match action {
        "pause" => r.change(db, "paused", None, now),
        "cancel" => r.change(db, "cancelled", None, now),
        "resume" => {
            if r.period == "once" && r.key.due <= now {
                return Err(Error::Message("原提醒已经过时，请选择「10 分钟后恢复」。"));
            }
            r.change(db, "resumed", None, now)
        }
        "later" | "resume_later" => {
            let at = r
                .display_time(now)?
                .max(now - now.rem_euclid(60))
                .checked_add(600)
                .ok_or(Error::Invalid)?;
            if rows
                .iter()
                .any(|x| x.key.name != r.key.name && x.key.due == at)
            {
                return Err(Error::Message("该时点已有提醒。"));
            }
            if action == "resume_later" {
                require(r.period == "once" && r.key.due <= now)?;
            }
            r.change(
                db,
                if action == "later" {
                    "deferred"
                } else {
                    "resumed"
                },
                Some(at),
                now,
            )
        }
        _ => Err(Error::Invalid),
    }
}
