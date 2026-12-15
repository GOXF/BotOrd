//! One subscription policy; no parallel delivery path on the desktop.
use crate::*;
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;

pub const EVENTS: [&str; 6] = ["task", "progress", "expiry", "reflect", "pr", "ci"];
pub const CHANNELS: [&str; 5] = ["default", "wx", "ntfy", "sct", "off"];
fn valid_clock(v: &Value) -> bool {
    v.as_str().is_some_and(|s| {
        s.len() == 5
            && s.as_bytes()[2] == b':'
            && s.bytes()
                .enumerate()
                .all(|(i, b)| i == 2 || b.is_ascii_digit())
            && &s[..2] < "24"
            && &s[3..] < "60"
    })
}
fn validate(v: &Value) -> Result<()> {
    keys(v, &["revision", "routes", "quiet"], &[])?;
    require(num(&v["revision"])? >= 0)?;
    keys(&v["routes"], &EVENTS, &[])?;
    for route in object(&v["routes"])?.values() {
        require(CHANNELS.contains(&string(route)?))?;
    }
    if !v["quiet"].is_null() {
        let q = list(&v["quiet"])?;
        require(q.len() == 2 && q[0] != q[1] && q.iter().all(valid_clock))?;
    }
    Ok(())
}
pub fn settings(db: &Connection, p: &str) -> Result<Value> {
    let row: Option<(i64, String, String)> = db
        .query_row(
            "SELECT revision,routes,quiet FROM subscriptions WHERE project=?",
            [p],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?;
    let v = if let Some((revision, routes, quiet)) = row {
        json!({"revision":revision,"routes":serde_json::from_str::<Value>(&routes)?,"quiet":serde_json::from_str::<Value>(&quiet)?})
    } else {
        let mut routes = json!({});
        for kind in EVENTS {
            routes[kind] = json!("default");
        }
        json!({"revision":0,"routes":routes,"quiet":null})
    };
    validate(&v)?;
    Ok(v)
}
pub fn quiet(cfg: &Value, now: i64) -> Result<bool> {
    let q = &cfg["quiet"];
    if q.is_null() {
        return Ok(false);
    }
    let (a, b) = (string(&q[0])?, string(&q[1])?);
    let time = local(now)?.strftime("%H:%M").to_string();
    let t = time.as_str();
    Ok(if a < b {
        a <= t && t < b
    } else {
        a <= t || t < b
    })
}
pub fn put(db: &Connection, p: &str, v: &Value) -> Result<()> {
    require(!db.is_autocommit())?;
    validate(v)?;
    if settings(db, p)?["revision"] != v["revision"] {
        return Err(Error::Stale);
    }
    let next = num(&v["revision"])?.checked_add(1).ok_or(Error::Invalid)?;
    db.execute(
        "INSERT OR REPLACE INTO subscriptions VALUES(?,?,?,?)",
        (p, next, v["routes"].to_string(), v["quiet"].to_string()),
    )?;
    Ok(())
}
pub fn view(db: &Connection, p: &str, now: i64) -> Result<Value> {
    let cfg = settings(db, p)?;
    Ok(json!({"settings":cfg,"editable":true,"quiet_now":quiet(&cfg,now)?,"history":[]}))
}
pub fn event(name: &str) -> &str {
    name.split_once(':')
        .map(|(p, _)| p)
        .filter(|p| EVENTS.contains(p))
        .unwrap_or("task")
}
pub fn hold(cfg: &Value, object: &str, bound: &str, now: i64) -> Result<Option<&'static str>> {
    validate(cfg)?;
    let route = string(&cfg["routes"][event(object)])?;
    Ok(if route == "off" {
        Some("disabled")
    } else if route != bound {
        Some("route-changed")
    } else if quiet(cfg, now)? {
        Some("quiet")
    } else {
        None
    })
}

/// Shared host only. The desktop above deliberately has no outbox or external history.
pub fn shared(ops: &actions::Ops<'_>, p: &str, change: Option<&Value>) -> Result<Value> {
    let read = |db: &Connection| {
        require(!ops.actor.is_empty() && !p.is_empty() && ops.auth.allowed(ops.actor, p, "read"))?;
        let editable = ops.auth.allowed(ops.actor, p, "manage_notifications");
        if let Some(cfg) = change {
            require(editable)?;
            put(db, p, cfg)?;
        }
        let mut page = view(db, p, ops.auth.clock())?;
        page["editable"] = json!(editable);
        let mut q=db.prepare("SELECT substr(e.id,1,12),e.object,coalesce(r.route,'default'),e.status,e.tries,e.touched FROM effects e LEFT JOIN notification_routes r USING(id)
            WHERE e.project=? AND e.kind='notify' ORDER BY e.touched DESC,e.id LIMIT 50")?;
        let history=q.query_map([p],|r|Ok(json!({"ref":r.get::<_,String>(0)?,"event":event(&r.get::<_,String>(1)?),"route":r.get::<_,String>(2)?,
            "status":r.get::<_,String>(3)?,"tries":r.get::<_,i64>(4)?,"at":r.get::<_,i64>(5)?})))?.collect::<rusqlite::Result<Vec<_>>>()?;
        page["history"] = Value::Array(history);
        require(
            ops.auth.allowed(ops.actor, p, "read")
                && (change.is_none() || ops.auth.allowed(ops.actor, p, "manage_notifications")),
        )?;
        Ok(page)
    };
    if change.is_some() {
        store::atomic(ops.db, read)
    } else {
        let tx = ops.db.unchecked_transaction()?;
        let result = read(&tx)?;
        tx.commit()?;
        Ok(result)
    }
}
pub fn pr_alert(
    p: &str,
    repo: &str,
    number: i64,
    judgment: &Value,
    at: i64,
    until: i64,
    eta: &Value,
) -> Option<Value> {
    let state = judgment[0].as_str()?;
    let detail = judgment[2].as_str()?.trim();
    if detail.is_empty() || !sources::repo_name(repo) || number <= 0 || until <= at {
        return None;
    }
    let legacy = format!("{}#{number}", repo.rsplit('/').next()?);
    for (name, status) in eta["watch"].as_object()? {
        if !name.eq_ignore_ascii_case(&legacy) {
            continue;
        }
        let value = status.as_str()?;
        let (tag, s) = value.split_once(':')?;
        if value == state
            || s.is_empty()
            || !(tag == "owner"
                || matches!(tag, "late" | "stale") && s.bytes().all(|c| c.is_ascii_digit()))
        {
            return None;
        }
    }
    Some(
        json!({"project":p,"event":"pr","key":format!("{repo}#{number}|{state}"),"active":true,"due":at,"until":until,"detail":detail}),
    )
}
pub fn ci_alert(db: &Connection, p: &str, worker: &str) -> Result<Option<Value>> {
    let subject = digest(&json!([p, worker]));
    let current:Option<(i64,String,String,i64)>=db.query_row("SELECT a.opened,a.reason,c.snapshot,c.checked FROM alarms a JOIN checks c USING(subject) WHERE a.subject=? AND a.cleared IS NULL",[&subject],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?))).optional()?;
    let Some((opened, reason, snapshot, checked)) = current else {
        return Ok(None);
    };
    let report = parse_json(snapshot.as_bytes())?;
    if report["alert"] != true
        || report["project"] != p
        || report["worker"] != worker
        || report["reason"] != reason
        || report["checked"] != checked
    {
        return Ok(None);
    }
    Ok(Some(
        json!({"project":p,"event":"ci","key":digest(&json!([subject,opened])),"active":true,"due":checked,
        "until":checked.saturating_add(120).min(num(&report["next"])?),"detail":format!("{worker} · {}",health::labels(&reason).0)}),
    ))
}
pub struct SourceEvents<'a> {
    pub ops: &'a actions::Ops<'a>,
    pub project: &'a str,
    pub kind: &'a str,
    pub read: &'a dyn Fn(&str) -> Result<Value>,
}
impl SourceEvents<'_> {
    fn notice(&self, key: &str, detail: &str) -> Result<actions::Action> {
        require(!key.trim().is_empty() && matches!(self.kind, "expiry" | "reflect" | "pr" | "ci"))?;
        actions::Action::new(
            self.project,
            "notify",
            &format!("{}:{}", self.kind, digest(&json!(key))),
            &digest(&json!([self.kind, key])),
            detail,
        )?
        .bound(self.ops.db)
    }
    fn current(&self, key: &str) -> Result<actions::Action> {
        let row = (self.read)(key)?;
        let now = self.ops.auth.clock();
        require(
            row["project"] == self.project
                && row["event"] == self.kind
                && row["key"] == key
                && row["active"] == true
                && num(&row["due"])? <= now
                && now < num(&row["until"])?,
        )?;
        self.notice(key, string(&row["detail"])?)
    }
    pub fn reconcile(
        &self,
        key: &str,
        detail: &str,
        port: &mut dyn actions::Port,
    ) -> Result<String> {
        let ops = self.ops;
        if !ops.auth.allowed(ops.actor, self.project, "read") {
            return Ok("denied".into());
        }
        let action = self.notice(key, detail)?;
        if actions::record(ops.db, &action)?.is_none() {
            return Ok("review".into());
        }
        if action.route != port.route() {
            return Ok("unavailable".into());
        }
        let reader = actions::Ops { ticket: "", ..*ops };
        reader.recover(&action, port, &|_, _| Ok(false))
    }
    pub fn handle(&self, key: &str, dry: bool, port: &mut dyn actions::Port) -> Result<Value> {
        let ops = self.ops;
        if !ops.auth.allowed(ops.actor, self.project, "read") {
            return Ok(json!("denied"));
        }
        let Ok(action) = self.current(key) else {
            return Ok(json!("review"));
        };
        let old = match actions::record(ops.db, &action) {
            Ok(r) => r,
            Err(Error::Invalid) => return Ok(json!("review")),
            Err(e) => return Err(e),
        };
        if let Some(r) = &old {
            if matches!(r.status.as_str(), "confirmed" | "blocked") {
                return Ok(json!(r.status));
            }
        } else if let Some(reason) = hold(
            &settings(ops.db, self.project)?,
            &action.object,
            &action.route,
            ops.auth.clock(),
        )? {
            return Ok(json!(reason));
        }
        if dry {
            let mut v = ops.preview(&action)?;
            v["approval"] = action.expected(ops.actor);
            return Ok(v);
        }
        if action.route != port.route() {
            return Ok(json!("unavailable"));
        }
        if ops.auth.writer().is_none() {
            return Ok(json!("denied"));
        }
        let ticket = action.key();
        let writer = actions::Ops {
            ticket: &ticket,
            ..*ops
        };
        let current = |_: &Connection, _| {
            Ok(ops.auth.allowed(ops.actor, self.project, "read")
                && self.current(key).is_ok_and(|a| a == action))
        };
        let state = if old.is_some() {
            writer.recover(&action, port, &current)?
        } else {
            writer.run(&action, port, &current, &current)?
        };
        Ok(json!(state))
    }
}
