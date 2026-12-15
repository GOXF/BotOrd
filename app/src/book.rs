//! The event log is authoritative. Use the caller's single transaction for log, projection and aliases.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde_json::json;
use std::collections::BTreeSet;

pub fn finished(t: &Value) -> bool {
    matches!(t["state"]["phase"].as_str(), Some("done" | "cancelled"))
}
pub fn title(t: &Value) -> &str {
    t["attrs"]["edit"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or_else(|| t["title"].as_str())
        .unwrap_or_default()
}
pub fn updated(t: &Value, added: &str) -> String {
    if t["event_time"]["rev"] == t["rev"] {
        if let Some(s) = t["event_time"]["at"].as_i64().and_then(|n| stamp(n).ok()) {
            return s;
        }
    }
    if t["rev"] == 1 {
        added.into()
    } else {
        String::new()
    }
}
pub fn mark_time(t: &Value) -> String {
    let s = updated(t, "");
    if s.is_empty() && t["state"]["phase"] == "done" {
        if let Some(v) = t["attrs"]["evidence"].as_str().filter(|v| valid_done(v)) {
            return v.into();
        }
    }
    s
}
pub fn valid_done(s: &str) -> bool {
    s.as_bytes().get(10) == Some(&b' ') && minute(&json!(s.replace(' ', "T"))).is_ok()
}
pub(crate) fn validate(fields: &Value) -> Result<()> {
    for (k, v) in object(fields)? {
        match k.as_str() {
            "minutes" | "capacity" | "order" | "priority" => require(num(v)? >= 0)?,
            "q" => {
                range(v, 1, 4)?;
            }
            "depends" => require(
                list(v)?
                    .iter()
                    .all(|x| x.as_str().is_some_and(|s| !s.is_empty())),
            )?,
            "confirmed" => require(v.is_boolean())?,
            "plan" | "due" => {
                day(v)?;
            }
            "group" | "edit" | "deferral" | "blocked" | "next" | "owner" | "evidence"
            | "commitment" | "project_label" => require(v.is_string())?,
            _ => return Err(Error::Invalid),
        }
    }
    Ok(())
}
fn checked(p: &str, row: &Row<'_>) -> Result<Value> {
    let id: String = row.get(0)?;
    let rev: i64 = row.get(1)?;
    let t: Value = serde_json::from_str(&row.get::<_, String>(2)?)?;
    if t["project"] != p
        || t["id"] != id
        || t["rev"] != rev
        || digest(&t) != row.get::<_, String>(3)?
        || !t["attrs"].is_object()
        || !t["state"].is_object()
        || !t["title"].is_string()
        || !t["sources"].is_array()
    {
        return Err(Error::Damaged);
    }
    Ok(t)
}
pub fn get(db: &Connection, p: &str, tid: &str) -> Result<Value> {
    let mut q =
        db.prepare("SELECT task,rev,snapshot,checksum FROM tasks WHERE project=? AND task=?")?;
    let mut rows = q.query((p, tid))?;
    checked(p, rows.next()?.ok_or(Error::Invalid)?)
}
pub fn all(db: &Connection, p: &str) -> Result<Vec<Value>> {
    let mut q =
        db.prepare("SELECT task,rev,snapshot,checksum FROM tasks WHERE project=? ORDER BY task")?;
    let mut rows = q.query([p])?;
    let mut v = Vec::new();
    while let Some(r) = rows.next()? {
        v.push(checked(p, r)?);
    }
    Ok(v)
}
pub fn resolve(db: &Connection, p: &str, source: &str) -> Result<Option<String>> {
    Ok(db
        .query_row(
            "SELECT task FROM aliases WHERE project=? AND source=?",
            (p, source),
            |r| r.get(0),
        )
        .optional()?)
}
fn repeat(db: &Connection, p: &str, event: &str, sig: &str) -> Result<Option<Value>> {
    require(!p.trim().is_empty() && !event.trim().is_empty())?;
    let row: Option<(String, String)> = db
        .query_row(
            "SELECT task,input_hash FROM task_events WHERE project=? AND event=?",
            (p, event),
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    if let Some((tid, prev)) = row {
        if prev != sig {
            return Err(Error::Review);
        }
        return Ok(Some(get(db, p, &tid)?));
    }
    Ok(None)
}
fn project(db: &Connection, t: &Value) -> Result<()> {
    let (p, tid) = (string(&t["project"])?, string(&t["id"])?);
    db.execute(
        "INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?)",
        params![p, tid, num(&t["rev"])?, t.to_string(), digest(t)],
    )?;
    for alias in list(&t["sources"])? {
        let source = string(alias)?;
        if resolve(db, p, source)?.is_some_and(|id| id != tid) {
            return Err(Error::Review);
        }
        db.execute(
            "INSERT OR IGNORE INTO aliases VALUES(?,?,?)",
            (p, source, tid),
        )?;
    }
    Ok(())
}
fn record(
    db: &Connection,
    mut t: Value,
    event: &str,
    action: &str,
    sig: &str,
    prev: &str,
) -> Result<Value> {
    let rev = num(&t["rev"])?.checked_add(1).ok_or(Error::Damaged)?;
    t["rev"] = json!(rev);
    db.execute(
        "INSERT INTO task_events VALUES(?,?,?,?,?,?,?,?,?)",
        params![
            string(&t["project"])?,
            event,
            string(&t["id"])?,
            rev,
            action,
            sig,
            t.to_string(),
            prev,
            digest(&t)
        ],
    )?;
    project(db, &t)?;
    Ok(t)
}
pub struct Source<'a> {
    pub project: &'a str,
    pub event: &'a str,
    pub source: &'a str,
    pub title: &'a str,
    pub link: Option<&'a str>,
    pub legacy: Option<&'a str>,
    pub fields: Value,
}
pub fn ingest(db: &Connection, s: Source<'_>) -> Result<Value> {
    let Source {
        project: p,
        event,
        source,
        title,
        link,
        legacy,
        fields,
    } = s;
    require(!db.is_autocommit() && !source.trim().is_empty() && !title.trim().is_empty())?;
    validate(&fields)?;
    let mut aliases = vec![source.to_owned()];
    if let Some(k) = legacy {
        require(!k.is_empty())?;
        aliases.push(format!("legacy:{k}"))
    }
    let signature = digest(&json!(["ingest", aliases, link, title, fields]));
    if let Some(t) = repeat(db, p, event, &signature)? {
        return Ok(t);
    }
    let mut ids = BTreeSet::new();
    for a in &aliases {
        if let Some(id) = resolve(db, p, a)? {
            ids.insert(id);
        }
    }
    if let Some(id) = link {
        get(db, p, id)?;
        ids.insert(id.to_owned());
    }
    if ids.len() > 1 || (!ids.is_empty() && link.is_none() && resolve(db, p, source)?.is_none()) {
        return Err(Error::Review);
    }
    let (t, previous) = if let Some(tid) = ids.first() {
        let mut t = get(db, p, tid)?;
        let prev = digest(&t);
        if legacy.is_some() && t["legacy"].is_null() {
            t["legacy"] = json!(legacy);
        }
        if t["primary"] == source && !finished(&t) {
            t["title"] = json!(title);
            t["visible"] = json!(true);
        }
        for v in list(&t["sources"])? {
            aliases.push(string(v)?.into());
        }
        aliases.sort();
        aliases.dedup();
        t["sources"] = json!(aliases);
        (t, prev)
    } else {
        if all(db, p)?.iter().any(|x| {
            x["title"]
                .as_str()
                .is_some_and(|s| s.to_lowercase() == title.to_lowercase())
        }) {
            return Err(Error::Review);
        }
        aliases.sort();
        aliases.dedup();
        (
            json!({"project":p,"id":id()?,"rev":0,"title":title,"primary":source,"sources":aliases,"legacy":legacy,
            "visible":true,"original_due":fields["due"].as_str().unwrap_or(""),"attrs":fields,
            "state":{"phase":"open","holder":null,"expires":null,"attempt":0,"generation":0},"contact":null}),
            String::new(),
        )
    };
    record(db, t, event, "ingest", &signature, &previous)
}

pub struct Change<'a> {
    pub event: &'a str,
    pub action: &'a str,
    pub actor: &'a str,
    pub now: i64,
    pub until: Option<i64>,
    pub changes: Value,
    pub confirm: bool,
    pub evidence: Option<&'a str>,
    pub keep_previews: bool,
}
pub fn apply(db: &Connection, expected: &Value, change: Change<'_>) -> Result<Value> {
    let Change {
        event,
        action,
        actor,
        now,
        until,
        changes,
        confirm,
        evidence,
        keep_previews,
    } = change;
    let p = string(&expected["project"])?;
    let tid = string(&expected["id"])?;
    let rev = num(&expected["rev"])?;
    let generation = num(&expected["state"]["generation"])?;
    require(!db.is_autocommit() && !actor.trim().is_empty())?;
    let sig = digest(&json!([
        tid, rev, action, actor, generation, now, until, changes, confirm, evidence
    ]));
    if let Some(t) = repeat(db, p, event, &sig)? {
        return Ok(t);
    }
    let mut t = get(db, p, tid)?;
    if t["rev"] != rev || t["state"]["generation"] != generation {
        return Err(Error::Stale);
    }
    let prev = digest(&t);
    let s = &t["state"];
    if matches!(action, "edit" | "missing" | "contact") && finished(&t) {
        return Err(Error::Review);
    }
    match action {
        "edit" => {
            validate(&changes)?;
            if s["phase"] == "held" && (s["holder"] != actor || now >= num(&s["expires"])?) {
                return Err(Error::Review);
            }
            if changes["depends"]
                .as_array()
                .is_some_and(|d| d.iter().any(|x| x == tid))
            {
                return Err(Error::Review);
            }
            if ["plan", "due"].iter().any(|k| {
                changes.get(*k).is_some()
                    && t["attrs"][*k].as_str().is_some_and(|x| !x.is_empty())
                    && changes[*k] != t["attrs"][*k]
            }) {
                stop(db, p, tid, keep_previews)?;
            }
            t["attrs"]
                .as_object_mut()
                .ok_or(Error::Damaged)?
                .extend(object(&changes)?.clone());
        }
        "missing" => t["visible"] = json!(false),
        "contact" => {
            require(
                s["phase"] == "held"
                    && now >= num(&s["expires"])?
                    && evidence.is_some_and(|v| !v.is_empty()),
            )?;
            t["contact"] = json!({"actor":actor,"at":now,"evidence":evidence});
        }
        _ => {
            let notice = t["contact"]["actor"] == actor
                && t["contact"]["at"].as_i64().is_some_and(|at| at <= now);
            let input = serde_json::from_value(
                json!({"current":s,"action":action,"actor":actor,"generation":generation,"now":now,"until":until,"notice":notice,"confirmed":confirm}),
            )?;
            t["state"] = runnorm_core::task::change(input).map_err(|_| Error::Review)?;
            t["contact"] = Value::Null;
            if let Some(e) = evidence {
                t["attrs"]["evidence"] = json!(e);
            }
            if finished(&t) {
                stop(db, p, tid, false)?;
            }
        }
    }
    t["event_time"] = json!({"rev":rev.checked_add(1).ok_or(Error::Damaged)?,"at":now});
    record(db, t, event, action, &sig, &prev)
}
pub fn edit(db: &Connection, t: &Value, now: i64, action: &str, fields: Value) -> Result<Value> {
    let evidence = stamp(now)?;
    apply(
        db,
        t,
        Change {
            event: &id()?,
            action,
            actor: PROJECT,
            now,
            until: None,
            changes: fields,
            confirm: action == "reopen",
            evidence: if action == "finish" {
                Some(&evidence)
            } else {
                None
            },
            keep_previews: true,
        },
    )
}
fn stop(db: &Connection, p: &str, tid: &str, keep: bool) -> Result<()> {
    db.execute("UPDATE reminders SET enabled=0,revision=revision+1 WHERE project=? AND task=? AND (NOT ? OR channel IS NOT NULL)",(p,tid,keep))?;
    db.execute(
        "UPDATE slots SET status='cancelled' WHERE project=? AND task=? AND status='queued'",
        (p, tid),
    )?;
    Ok(())
}
pub fn history(db: &Connection, p: &str, tid: &str) -> Result<Vec<Value>> {
    let mut q=db.prepare("SELECT task,rev,snapshot,checksum,previous FROM task_events WHERE project=? AND task=? ORDER BY rev")?;
    let mut rows = q.query((p, tid))?;
    let mut events = Vec::new();
    let mut previous = String::new();
    while let Some(row) = rows.next()? {
        let t = checked(p, row)?;
        if t["rev"] != events.len() + 1 || row.get::<_, String>(4)? != previous {
            return Err(Error::Damaged);
        }
        previous = row.get(3)?;
        events.push(t);
    }
    Ok(events)
}
pub fn verify(db: &Connection, p: &str) -> Result<()> {
    let tasks = all(db, p)?;
    let n: i64 = db.query_row(
        "SELECT count(DISTINCT task) FROM task_events WHERE project=?",
        [p],
        |r| r.get(0),
    )?;
    if n != tasks.len() as i64 {
        return Err(Error::Damaged);
    }
    for t in tasks {
        let tid = string(&t["id"])?;
        if history(db, p, tid)?.last() != Some(&t) {
            return Err(Error::Damaged);
        }
        for alias in list(&t["sources"])? {
            if resolve(db, p, string(alias)?)?.as_deref() != Some(tid) {
                return Err(Error::Damaged);
            }
        }
    }
    Ok(())
}
pub fn rebuild(db: &Connection, p: &str) -> Result<()> {
    require(!db.is_autocommit())?;
    let mut q = db.prepare("SELECT DISTINCT task FROM task_events WHERE project=?")?;
    let ids = q
        .query_map([p], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut latest = Vec::new();
    for tid in ids {
        latest.push(history(db, p, &tid)?.pop().ok_or(Error::Damaged)?);
    }
    db.execute("DELETE FROM tasks WHERE project=?", [p])?;
    db.execute("DELETE FROM aliases WHERE project=?", [p])?;
    for item in latest {
        project(db, &item)?;
    }
    verify(db, p)
}
