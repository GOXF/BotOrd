//! The task editor's wire format uses short legacy keys. Never expose the underlying book or diary.
use crate::*;
use rusqlite::{Connection, TransactionBehavior};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

const AUTO: [&str; 10] = [
    "renew", "ops", "fork", "ci", "pr", "test", "dev", "login", "doc", "other",
];
const LAYOUT: [&str; 5] = ["groups", "names", "order", "gorder", "showdone"];
const MAPS: [&str; 6] = ["assign", "edits", "due", "remind", "done", "qset"];
/// Optional layout keys: `qlimit` = tasks shown per quadrant before folding (0 = all).
const LAYOUT_OPT: [&str; 1] = ["qlimit"];
const STATE_OPT: [&str; 7] = ["assign", "edits", "due", "remind", "done", "qset", "qlimit"];

pub fn resolve(db: &Connection, k: &str) -> Result<String> {
    let tid = book::resolve(db, PROJECT, &format!("local:{k}"))?.ok_or(Error::Invalid)?;
    require(book::get(db, PROJECT, &tid)?["legacy"] == k)?;
    Ok(tid)
}
fn groups(layout: &Value) -> Result<BTreeSet<&str>> {
    let mut groups = BTreeSet::from(AUTO);
    let user = list(&layout["groups"])?;
    require(user.len() <= 100)?;
    for g in user {
        keys(g, &["id", "name"], &[])?;
        let k = string(&g["id"])?;
        require(
            (2..=40).contains(&k.len())
                && k.starts_with('u')
                && k.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
                && groups.insert(k),
        )?;
        text(&g["name"], 40)?;
    }
    Ok(groups)
}
fn unique_order(values: &Value, allowed: &BTreeSet<&str>) -> Result<()> {
    let mut seen = BTreeSet::new();
    for v in list(values)? {
        let s = string(v)?;
        require(allowed.contains(s) && seen.insert(s))?;
    }
    Ok(())
}
fn validate(s: &Value, ids: &BTreeSet<&str>) -> Result<()> {
    keys(s, &LAYOUT, &STATE_OPT)?;
    require(s["showdone"].is_boolean())?;
    if let Some(v) = s.get("qlimit") {
        range(v, 0, 999)?;
    }
    for m in MAPS {
        require(object(&s[m])?.keys().all(|k| ids.contains(k.as_str())))?;
    }
    let gr = groups(s)?;
    for (k, v) in object(&s["names"])? {
        require(AUTO.contains(&k.as_str()))?;
        text(v, 40)?;
    }
    unique_order(&s["gorder"], &gr)?;
    for (k, vs) in object(&s["order"])? {
        require(gr.contains(k.as_str()))?;
        unique_order(vs, ids)?;
    }
    for v in object(&s["qset"])?.values() {
        range(v, 1, 4)?;
    }
    for v in object(&s["due"])?.values() {
        day(v)?;
    }
    for v in object(&s["edits"])?.values() {
        text(v, 1000)?;
    }
    for v in object(&s["assign"])?.values() {
        require(gr.contains(string(v)?))?;
    }
    for a in object(&s["remind"])?.values() {
        let times = list(a)?;
        require(times.len() <= 20)?;
        let mut seen = BTreeSet::new();
        for t in times {
            require(seen.insert(minute(t)?))?;
        }
    }
    for v in object(&s["done"])?.values() {
        require(book::valid_done(string(v)?))?;
    }
    Ok(())
}
fn head(db: &Connection) -> Result<(i64, String, Value)> {
    let (rev, saved, layout): (i64, String, String) = db.query_row(
        "SELECT revision,saved,layout FROM local_page WHERE id=1",
        [],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let layout: Value = serde_json::from_str(&layout)?;
    keys(&layout, &LAYOUT, &LAYOUT_OPT)?;
    require(rev >= 0)?;
    Ok((rev, saved, layout))
}
pub fn snapshot(db: &Connection, now: i64) -> Result<Value> {
    let (rev, saved, mut state) = head(db)?;
    for m in MAPS {
        state[m] = json!({});
    }
    let items = book::all(db, PROJECT)?;
    let mut tasks = BTreeMap::new();
    let mut ids = BTreeMap::new();
    for t in &items {
        let k = string(&t["legacy"])?;
        require(tasks.insert(k, t).is_none() && ids.insert(string(&t["id"])?, k).is_none())?;
    }
    let mut cards = Vec::new();
    let mut plans = json!({});
    let mut q = db.prepare("SELECT id,added,original_q FROM local_cards ORDER BY rowid DESC")?;
    let mut rows = q.query([])?;
    while let Some(row) = rows.next()? {
        let key: String = row.get(0)?;
        let k = key.as_str();
        let added: String = row.get(1)?;
        let quad: i64 = row.get(2)?;
        let t = tasks.get(k).ok_or(Error::Damaged)?;
        let a = &t["attrs"];
        let mut p = plan::defaults();
        for (name, v) in p.as_object_mut().ok_or(Error::Damaged)? {
            if let Some(new) = a.get(name) {
                *v = new.clone();
            }
        }
        p["updated"] = json!(book::updated(t, &added));
        for dep in p["depends"].as_array_mut().ok_or(Error::Damaged)? {
            *dep = json!(ids.get(string(dep)?).ok_or(Error::Damaged)?);
        }
        let label = a["project_label"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(PROJECT);
        plans[k] = p;
        cards.push(
            json!({"id":k,"text":t["title"],"full":t["title"],"proj":label,"q":quad,"qa":quad,
            "auto":"other","due":t["original_due"],"added":added}),
        );
        for (m, attr, base) in [
            ("qset", "q", json!(quad)),
            ("due", "due", t["original_due"].clone()),
            ("edits", "edit", json!("")),
            ("assign", "group", json!("other")),
        ] {
            if let Some(v) = a.get(attr).filter(|v| **v != base) {
                state[m][k] = v.clone();
            }
        }
        if t["state"]["phase"] == "done" {
            state["done"][k] = a["evidence"].clone();
        }
    }
    if cards.len() != tasks.len() {
        return Err(Error::Damaged);
    }
    let mut schedules = json!({});
    for r in reminders::visible(db, None)? {
        let k = *ids.get(r.key.task.as_str()).ok_or(Error::Damaged)?;
        let info = r.info(now)?;
        if r.period == "once" && r.enabled {
            push(&mut state["remind"][k], info["at"].clone())?;
        }
        push(&mut schedules[k], info)?;
    }
    validate(&state, &tasks.keys().copied().collect())?;
    Ok(
        json!({"tasks":cards,"state":state,"plans":plans,"schedules":schedules,"zones":ZONES,"saved":saved,"revision":rev}),
    )
}
fn push(a: &mut Value, v: Value) -> Result<()> {
    if a.is_null() {
        *a = json!([]);
    }
    a.as_array_mut().ok_or(Error::Damaged)?.push(v);
    Ok(())
}
fn add(db: &Connection, d: &Value, layout: &Value, now: i64) -> Result<()> {
    keys(d, &["text", "q", "due", "group"], &["remind"])?;
    let title = text(&d["text"], 1000)?;
    let q = range(&d["q"], 1, 4)?;
    let due = day(&d["due"])?;
    let group = string(&d["group"])?;
    let group = if group.is_empty() { "other" } else { group };
    require(groups(layout)?.contains(group))?;
    let k = &id()?[..20];
    let task = book::ingest(
        db,
        book::Source {
            project: PROJECT,
            event: &format!("add:{k}"),
            source: &format!("local:{k}"),
            title,
            legacy: Some(k),
            link: None,
            fields: json!({"q":q,"due":due,"group":group}),
        },
    )?;
    if let Some(t) = d.get("remind").filter(|t| *t != "") {
        let at = minute(t)?;
        reminders::once(db, string(&task["id"])?, &format!("local:{at}"), at)?;
    }
    db.execute("INSERT INTO local_cards VALUES(?,?,?)", (k, stamp(now)?, q))?;
    Ok(())
}
fn save(db: &Connection, s: &Value, now: i64) -> Result<Value> {
    let before = snapshot(db, now)?;
    let cards = list(&before["tasks"])?;
    let ids = cards
        .iter()
        .map(|c| string(&c["id"]))
        .collect::<Result<BTreeSet<_>>>()?;
    validate(s, &ids)?;
    for c in cards {
        let k = string(&c["id"])?;
        if !MAPS.iter().any(|m| s[*m][k] != before["state"][*m][k]) {
            continue;
        }
        let tid = resolve(db, k)?;
        let mut t = book::get(db, PROJECT, &tid)?;
        let fields = json!({"q":s["qset"].get(k).unwrap_or(&c["q"]),"due":s["due"].get(k).unwrap_or(&c["due"]),
            "group":s["assign"].get(k).unwrap_or(&c["auto"]),"edit":s["edits"][k].as_str().unwrap_or_default().trim()});
        if t["state"]["phase"] == "done" {
            if !s["done"][k].is_null() {
                return Err(Error::Review);
            }
            t = book::edit(db, &t, now, "reopen", Value::Null)?;
        }
        if object(&fields)?
            .iter()
            .any(|(field, v)| t["attrs"].get(field).map_or(v != "", |old| old != v))
        {
            t = book::edit(db, &t, now, "edit", fields)?;
        }
        if !s["done"][k].is_null() {
            book::edit(db, &t, now, "finish", Value::Null)?;
        } else {
            let mut times = BTreeSet::new();
            if let Some(v) = s["remind"].get(k) {
                for x in list(v)? {
                    times.insert(minute(x)?.to_owned());
                }
            }
            reminders::sync(db, &tid, times, now)?;
        }
    }
    let mut layout: serde_json::Map<String, Value> = LAYOUT
        .into_iter()
        .map(|k| (k.to_owned(), s[k].clone()))
        .collect();
    // Pages that do not know `qlimit` (the classic page) keep the saved value.
    if let Some(q) = s.get("qlimit").or_else(|| before["state"].get("qlimit")) {
        layout.insert("qlimit".into(), q.clone());
    }
    Ok(Value::Object(layout))
}
fn history(db: &Connection, data: &Value) -> Result<Value> {
    keys(data, &["id"], &[])?;
    let k = string(&data["id"])?;
    let tid = resolve(db, k)?;
    let added: String = db.query_row("SELECT added FROM local_cards WHERE id=?", [k], |r| {
        r.get(0)
    })?;
    let events = book::history(db, PROJECT, &tid)?;
    require(events.last() == Some(&book::get(db, PROJECT, &tid)?))?;
    let mut results = Vec::new();
    let mut previous: Vec<String> = Vec::new();
    let mut done = false;
    let label = |s: &str| {
        if s.is_empty() {
            "未设".to_owned()
        } else {
            s.to_owned()
        }
    };
    for t in events {
        let a = &t["attrs"];
        let plan = match a["plan"].as_str() {
            None | Some("") => String::new(),
            Some(p) => format!(
                "{} {p}",
                if a["confirmed"] == true {
                    "已确认"
                } else {
                    "草稿"
                }
            ),
        };
        let values = vec![
            book::title(&t).to_owned(),
            string(a.get("due").unwrap_or(&t["original_due"]))?.into(),
            plan,
            a["deferral"].as_str().unwrap_or("").into(),
        ];
        let mut changes = Vec::new();
        for (i, name) in ["名称", "截止", "计划", "改期原因"].into_iter().enumerate() {
            let old = previous.get(i).map_or("", String::as_str);
            let val = &values[i];
            if old != val {
                let delta = if previous.is_empty() {
                    val.clone()
                } else {
                    format!("{} → {}", label(old), label(val))
                };
                changes.push(format!("{name}：{delta}"));
            }
        }
        let final_now = t["state"]["phase"] == "done";
        let at = if final_now != done {
            changes.push(
                if final_now {
                    "标完成"
                } else {
                    "取消完成"
                }
                .into(),
            );
            book::mark_time(&t)
        } else {
            book::updated(&t, &added)
        };
        if !changes.is_empty() {
            results.push(json!({"rev":t["rev"],"at":at,"changes":changes}));
        }
        previous = values;
        done = final_now;
    }
    results.reverse();
    Ok(json!({"id":k,"rows":results}))
}
pub fn read(db: &mut Connection, route: &str, now: i64) -> Result<Value> {
    let tx = db.transaction()?;
    let data = match route {
        "" | "__tasks/state" => snapshot(&tx, now)?,
        "__tasks/notifications" => notifications::view(&tx, PROJECT, now)?,
        "__life/direction" | "__life/reflect" => notes::personal(&tx, route, now)?,
        _ => return Err(Error::Invalid),
    };
    tx.commit()?;
    Ok(data)
}
pub fn post(
    db: &mut Connection,
    route: &str,
    data: &Value,
    rev: Option<i64>,
    now: i64,
) -> Result<Value> {
    let reading = matches!(
        route,
        "__tasks/draft" | "__tasks/history" | "__tasks/review"
    );
    let tx = db.transaction_with_behavior(if reading {
        TransactionBehavior::Deferred
    } else {
        TransactionBehavior::Immediate
    })?;
    if route == "__tasks/notifications" {
        notifications::put(&tx, PROJECT, data)?;
        let value = notifications::view(&tx, PROJECT, now)?;
        tx.commit()?;
        return Ok(value);
    }
    let (current, _, mut layout) = head(&tx)?;
    if current != rev.ok_or(Error::Invalid)? {
        return Err(Error::Stale);
    }
    if reading {
        let view = match route {
            "__tasks/draft" => plan::draft(&tx, data, &layout, now)?,
            "__tasks/history" => history(&tx, data)
                .map_err(|_| Error::Message("无法核对这条任务的记录，原数据未改动。"))?,
            _ => notes::review(&tx, data, now)
                .map_err(|_| Error::Message("无法核对当天的复盘记录，原数据未改动。"))?,
        };
        tx.commit()?;
        return Ok(json!({"ok":true,"revision":current,"view":view}));
    }
    let saved = local(now)?.strftime("%Y-%m-%d %H:%M:%S").to_string();
    match route {
        "__tasks/add" => add(&tx, data, &layout, now)?,
        "__tasks/state" => layout = save(&tx, data, now)?,
        "__tasks/plan" => plan::set(&tx, data, now)?,
        "__tasks/capacity" => plan::capacity(&tx, data, now)?,
        "__tasks/reminder" => reminders::adjust(&tx, data, now)?,
        "__life/direction" | "__life/reflect" => {
            notes::save_personal(&tx, route, data, now, &saved)?
        }
        "__tasks/reflect" => notes::mark(&tx, data, now)?,
        _ => return Err(Error::Invalid),
    }
    let revision = current.checked_add(1).ok_or(Error::Damaged)?;
    require(
        tx.execute(
            "UPDATE local_page SET revision=?,saved=?,layout=? WHERE id=1 AND revision=?",
            (revision, &saved, layout.to_string(), current),
        )? == 1,
    )?;
    let mut result = json!({"ok":true,"revision":revision,"saved":saved});
    if matches!(route, "__tasks/plan" | "__tasks/state" | "__tasks/reminder") {
        let snap = snapshot(&tx, now)?;
        if route == "__tasks/plan" {
            result["plan"] = snap["plans"][string(&data["id"])?].clone();
        } else {
            result["schedules"] = snap["schedules"].clone();
            if route == "__tasks/reminder" {
                result["remind"] = snap["state"]["remind"]
                    .get(string(&data["id"])?)
                    .cloned()
                    .unwrap_or(json!([]));
            } else {
                result["updated"] = Value::Object(
                    object(&snap["plans"])?
                        .iter()
                        .map(|(k, p)| (k.clone(), p["updated"].clone()))
                        .collect(),
                );
            }
        }
    }
    tx.commit()?;
    Ok(result)
}
