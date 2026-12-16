//! Confirmed dates, deadlines, capacity and calendar entries are independent.
use crate::*;
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

pub fn defaults() -> Value {
    json!({"owner":"","project_label":"","minutes":0,"priority":4,"depends":[],"commitment":"","blocked":"","next":"","plan":"","deferral":"","confirmed":false})
}
pub fn capacity(db: &Connection, data: &Value, now: i64) -> Result<()> {
    keys(data, &["day", "capacity"], &[])?;
    let d = day(&data["day"])?;
    if d != local(now)?.date().to_string() {
        return Err(Error::Stale);
    }
    db.execute(
        "INSERT OR REPLACE INTO local_capacity VALUES(?,?)",
        (d, range(&data["capacity"], 0, 1440)?),
    )?;
    Ok(())
}
fn dependencies(db: &Connection, t: &Value, data: &Value) -> Result<Value> {
    let input = list(data)?;
    require(input.len() <= 100)?;
    let tasks = book::all(db, PROJECT)?;
    let mut graph = BTreeMap::new();
    for v in &tasks {
        graph.insert(string(&v["id"])?, &v["attrs"]["depends"]);
    }
    let mut seen = BTreeSet::new();
    let mut direct = Vec::new();
    for dep in input {
        let key = string(dep)?;
        require(seen.insert(key))?;
        direct.push(desk::resolve(db, key)?);
    }
    seen.clear();
    let mut stack = direct.iter().map(String::as_str).collect::<Vec<_>>();
    while let Some(k) = stack.pop() {
        if t["id"] == k {
            return Err(Error::Message("不能依赖自己，或让几条任务互相等待。"));
        }
        if seen.insert(k) {
            if let Some(deps) = graph.get(k).ok_or(Error::Damaged)?.as_array() {
                for dep in deps {
                    stack.push(string(dep)?);
                }
            }
        }
    }
    Ok(json!(direct))
}
pub fn set(db: &Connection, d: &Value, now: i64) -> Result<()> {
    keys(d, &["id", "action"], &["plan", "fields", "reason", "day"])?;
    let action = string(&d["action"])?;
    let today = local(now)?.date().to_string();
    if let Some(v) = d.get("day") {
        if day(v)? != today {
            return Err(Error::Stale);
        }
    }
    let tid = desk::resolve(db, string(&d["id"])?)?;
    let mut t = book::get(db, PROJECT, &tid)?;
    require(t["visible"] == true && t["state"]["phase"] == "open")?;
    let a = &t["attrs"];
    let prior = a["plan"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or(&today);
    let mut fields = d.get("fields").cloned().unwrap_or(json!({}));
    keys(
        &fields,
        &[],
        &[
            "owner",
            "project_label",
            "minutes",
            "priority",
            "depends",
            "commitment",
            "blocked",
            "next",
        ],
    )?;
    for (k, v) in fields.as_object_mut().ok_or(Error::Invalid)? {
        match k.as_str() {
            "minutes" => {
                range(v, 0, 100000)?;
            }
            "priority" => {
                range(v, 1, 4)?;
            }
            "depends" => *v = dependencies(db, &t, v)?,
            _ if v != "" => {
                *v = json!(text(
                    v,
                    if matches!(k.as_str(), "owner" | "project_label") {
                        60
                    } else {
                        300
                    }
                )?)
            }
            _ => (),
        }
    }
    let base = defaults();
    let chosen = day(d
        .get("plan")
        .or_else(|| a.get("plan"))
        .unwrap_or(&base["plan"]))?
    .to_owned();
    let reason = d
        .get("reason")
        .or_else(|| {
            if prior == chosen {
                a.get("deferral")
            } else {
                None
            }
        })
        .unwrap_or(&base["deferral"]);
    let reason = if reason == "" {
        String::new()
    } else {
        text(reason, 300)?.to_owned()
    };
    match action {
        "clear" => {
            keys(d, &["id", "action"], &["day"])?;
            fields = json!({"plan":"","confirmed":false,"deferral":""});
        }
        "save" => {
            if a["confirmed"] == true && chosen != prior {
                return Err(Error::Message(
                    "这条计划已确认。改期请填写原因并点「确认计划」，或先取消计划。",
                ));
            }
            fields["plan"] = json!(chosen);
            fields["deferral"] = if chosen.is_empty() {
                json!("")
            } else {
                json!(reason)
            };
        }
        "confirm" => {
            if chosen.is_empty() || (chosen != prior && reason.is_empty()) {
                return Err(Error::Message("请选计划日。改到其他日期时，请写明原因。"));
            }
        }
        _ => return Err(Error::Invalid),
    }
    if object(&fields)?
        .iter()
        .any(|(k, v)| a.get(k).unwrap_or(&base[k]) != v)
    {
        t = book::edit(db, &t, now, "edit", fields)?;
    }
    if action == "confirm" {
        book::edit(
            db,
            &t,
            now,
            "edit",
            json!({"plan":chosen,"confirmed":true,"deferral":reason}),
        )?;
    }
    Ok(())
}
fn label<'a>(value: &'a Value, fallback: &'a str) -> &'a str {
    value.as_str().filter(|s| !s.is_empty()).unwrap_or(fallback)
}

pub fn draft(db: &Connection, data: &Value, layout: &Value, now: i64) -> Result<Value> {
    keys(data, &[], &["capacity"])?;
    let date = local(now)?.date();
    let day = date.to_string();
    let capacity = if let Some(v) = data.get("capacity") {
        range(v, 0, 1440)?
    } else {
        db.query_row(
            "SELECT minutes FROM local_capacity WHERE day=?",
            [&day],
            |r| r.get(0),
        )
        .optional()?
        .unwrap_or(480)
    };
    require((0..=1440).contains(&capacity))?;
    let mut order = BTreeMap::new();
    let mut seen = BTreeSet::new();
    for g in list(&layout["gorder"])?
        .iter()
        .filter_map(Value::as_str)
        .chain(object(&layout["order"])?.keys().map(String::as_str))
    {
        if seen.insert(g) {
            if let Some(items) = layout["order"][g].as_array() {
                for k in items {
                    order.insert(string(k)?, order.len());
                }
            }
        }
    }
    calculate(
        db,
        &[PROJECT],
        date,
        capacity,
        now,
        Some(&order),
        &Value::Null,
    )
}
/// A host supplies the already authorized project set and observations keyed by project and stable ID.
pub fn shared(
    db: &Connection,
    projects: &[&str],
    date: Date,
    capacity: i64,
    now: i64,
    facts: &Value,
) -> Result<Value> {
    require(capacity >= 0 && projects.iter().all(|p| !p.trim().is_empty()))?;
    let tx = db.unchecked_transaction()?;
    let draft = calculate(&tx, projects, date, capacity, now, None, facts)?;
    tx.commit()?;
    Ok(draft)
}
fn calculate(
    db: &Connection,
    projects: &[&str],
    date: Date,
    capacity: i64,
    now: i64,
    order: Option<&BTreeMap<&str, usize>>,
    facts: &Value,
) -> Result<Value> {
    let day = date.to_string();
    let mut items = Vec::new();
    let mut reminders = BTreeMap::new();
    for p in projects.iter().copied().collect::<BTreeSet<_>>() {
        items.extend(book::all(db, p)?);
        for r in reminders::rows(db, p, None)? {
            reminders
                .entry((p, r.key.task.clone()))
                .or_insert_with(Vec::new)
                .push(r);
        }
    }
    let mut states = BTreeMap::new();
    for t in &items {
        states.insert(
            (string(&t["project"])?, string(&t["id"])?),
            &t["state"]["phase"],
        );
    }
    let mut rows = Vec::new();
    let mut left = capacity;
    for t in &items {
        let id = string(&t["id"])?;
        let p = string(&t["project"])?;
        let k = t["legacy"]
            .as_str()
            .unwrap_or(id.get(..20).ok_or(Error::Damaged)?);
        let a = &t["attrs"];
        let final_task = book::finished(t);
        let fact = &facts[p][id];
        let at = if order.is_some() {
            Some(now)
        } else {
            observed(&fact["at"], now).filter(|t| *t > 0)
        };
        let stale = t["visible"] != true
            || at.is_none_or(|t| now - t > 300)
            || truth(&fact["error"])
            || truth(&fact["err"])
            || [
                "waiting", "next", "progress", "link", "resource", "check", "receipt", "pr",
            ]
            .iter()
            .any(|k| fact.get(k).is_some_and(|v| !v.is_string()));
        let fact = if stale { &Value::Null } else { fact };
        let mut block = label(&a["blocked"], label(&fact["waiting"], ""));
        if a["depends"].as_array().is_some_and(|deps| {
            deps.iter().any(|d| {
                d.as_str()
                    .and_then(|s| states.get(&(p, s)))
                    .is_none_or(|v| *v != "done")
            })
        }) {
            block = "依赖未完成";
        }
        if stale && !final_task {
            block = "数据未知 · 先核对来源";
        }
        let due = label(&a["due"], "");
        let prior = label(&a["plan"], &day);
        let carry = prior < day.as_str() && !final_task;
        let confirmed = a["confirmed"] == true;
        let deviation = confirmed && carry;
        let commitment = label(&a["commitment"], "");
        let reason = label(&a["deferral"], "");
        let manual = !label(&a["plan"], "").is_empty() && (confirmed || !reason.is_empty());
        let urgent = (!due.is_empty() && due <= day.as_str()) || !commitment.is_empty();
        let risk = !final_task
            && (stale
                || !block.is_empty()
                || truth(&fact["needs_me"])
                || (!due.is_empty() && due < day.as_str())
                || deviation);
        let minutes = a["minutes"].as_i64().unwrap_or(0);
        if manual && !final_task && prior == day {
            left = left.checked_sub(minutes).ok_or(Error::Damaged)?;
        }
        let mut upcoming = Vec::new();
        for r in reminders.remove(&(p, id.to_owned())).unwrap_or_default() {
            let v = r.preview(db, t, now)?;
            upcoming.push(json!({"name":r.key.name,"state":v["state"],"at":r.key.due,"zone":r.zone,"period":r.period,
                "channel":r.channel.as_deref().unwrap_or("无通道"),"last":v["last"],"deferred":v["deferred"]}));
        }
        let priority = a["priority"].as_i64().unwrap_or(4);
        let rank = order.map_or_else(
            || a["order"].as_u64().unwrap_or(0) as usize,
            |m| m.get(k).copied().unwrap_or(m.len()),
        );
        let sort_key = (
            final_task,
            !risk,
            !urgent,
            priority,
            rank,
            if due.is_empty() { "9999" } else { due },
            p,
            id,
        );
        let link = fact["link"]
            .as_str()
            .filter(|s| execution::evidence_link(s))
            .unwrap_or("");
        let mut row = json!({"id":if order.is_some(){k}else{id},"project":if order.is_some(){label(&a["project_label"],p)}else{p},"title":book::title(t),"rev":t["rev"],
            "owner":label(&a["owner"],label(&t["state"]["holder"],"待认领")),"order":rank,"group":label(&a["group"],"other"),
            "q":a["q"].as_i64().unwrap_or(4),"due":due,"original_due":t["original_due"],"plan":if carry{day.as_str()}else{prior},
            "prior":prior,"carry":carry,"commitment":commitment,"confirmed":confirmed,"manual":manual,"minutes":minutes,
            "priority":priority,"urgent":urgent,"block":block,"risk":risk,"deviation":deviation,"final":final_task,
            "phase":t["state"]["phase"],"at":at,"stale":stale,"evidence":label(&a["evidence"],""),"reason":reason,
            "next":label(&a["next"],label(&fact["next"],"核对任务")),"progress":label(&fact["progress"],"未知"),"link":link,
            "resource":label(&fact["resource"],"未知"),"check":label(&fact["check"],"未知"),
            "pr":label(&fact["pr"],if stale||order.is_some(){"未知"}else{"未关联"}),"receipt":label(&fact["receipt"],"未知"),"reminders":upcoming});
        if order.is_none() {
            row["legacy"] = json!(k);
            row["aliases"] = json!(list(&t["sources"])?
                .iter()
                .filter_map(|v| v.as_str()?.strip_prefix("legacy:"))
                .collect::<Vec<_>>());
        }
        rows.push((sort_key, row));
    }
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    let mut result = Vec::new();
    for (_, mut row) in rows {
        row["suggest"] = row["plan"].clone();
        if row["final"] != true
            && row["plan"] == day
            && (row["manual"] != true || row["carry"] == true)
        {
            let minutes = num(&row["minutes"])?;
            if row["block"] != "" || minutes > left {
                row["suggest"] = json!(date.tomorrow()?.to_string());
                if row["reason"] == "" {
                    row["reason"] = json!(label(&row["block"], "容量不足"));
                }
            } else {
                left -= minutes;
            }
        }
        result.push(row);
    }
    Ok(json!({"day":day,"capacity":capacity,"left":left,"rows":result}))
}

pub fn confirm(
    db: &Connection,
    row: &Value,
    actor: &str,
    now: i64,
    chosen: &str,
    event: &str,
    reason: &str,
) -> Result<Value> {
    require(!day(&json!(chosen))?.is_empty())?;
    store::atomic(db, |db| {
        let t = book::get(db, string(&row["project"])?, string(&row["id"])?)?;
        if t["rev"] != row["rev"] {
            return Err(Error::Stale);
        }
        let prior = label(&t["attrs"]["plan"], string(&row["prior"])?);
        require(chosen == prior || !reason.trim().is_empty())?;
        book::apply(
            db,
            &t,
            book::Change {
                event,
                action: "edit",
                actor,
                now,
                until: None,
                changes: json!({"plan":chosen,"confirmed":true,"deferral":reason}),
                confirm: false,
                evidence: None,
                keep_previews: false,
            },
        )
    })
}
