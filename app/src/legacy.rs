//! Keep compatible aliases, dated manual overrides and outbox identities. No filesystem or timer entry.
use crate::*;
use actions::{Action, Ops, Port};
use reminders::{Reminder, Schedule};
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

const FIELDS: [(&str, &str); 5] = [
    ("assign", "group"),
    ("qset", "q"),
    ("edits", "edit"),
    ("due", "due"),
    ("order", "order"),
];
fn aliases(t: &Value) -> BTreeSet<&str> {
    t["sources"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|v| v.as_str()?.strip_prefix("legacy:"))
        .collect()
}
fn times(value: &Value) -> Result<Vec<&str>> {
    if let Some(s) = value.as_str() {
        return Ok(vec![s]);
    }
    let items = list(value)?;
    require(items.len() <= 20)?;
    items.iter().map(string).collect()
}
pub fn row(t: &Value) -> Result<Value> {
    let a = &t["attrs"];
    let phase = &t["state"]["phase"];
    let id = match t["legacy"].as_str() {
        Some(s) => s,
        None => string(&t["id"])?.get(..20).ok_or(Error::Damaged)?,
    };
    Ok(
        json!({"id":id,"stable_id":t["id"],"text":book::title(t),"proj":t["project"],"q":a["q"].as_i64().unwrap_or(4),
        "grp":a["group"].as_str().unwrap_or("other"),"due":a["due"].as_str().unwrap_or(""),"sources":t["sources"],"order":a["order"].as_i64().unwrap_or(0),
        "plan":a["plan"].as_str().unwrap_or(""),"fin":match phase.as_str(){Some("done")=>"已完成",Some("cancelled")=>"已取消",_=>""},
        "status":if t["visible"]==true{string(phase)?}else{"需对账"}}),
    )
}
struct Controls {
    defaults: Value,
    overrides: Value,
    done: bool,
    times: Option<Vec<String>>,
}
fn controls(
    r: &Value,
    m: &Value,
    names: &BTreeSet<&str>,
    prior: &Value,
    last: &Value,
) -> Result<Controls> {
    let mut overrides = json!({});
    for (key, field) in FIELDS
        .into_iter()
        .chain([("done", "done"), ("remind", "remind")])
    {
        let Some(mapping) = m.get(key) else { continue };
        object(mapping)?;
        if key == "order" {
            continue;
        }
        for name in names {
            if let Some(value) = mapping.get(*name) {
                require(overrides.get(field).is_none_or(|v| v == value))?;
                overrides[field] = value.clone();
            }
        }
    }
    let base = r
        .get("grp")
        .or_else(|| r.get("auto"))
        .or_else(|| last.get("group"))
        .cloned()
        .unwrap_or(json!("other"));
    let group = overrides
        .get("group")
        .or_else(|| {
            if m.get("assign").is_none() {
                prior["attrs"].get("group")
            } else {
                None
            }
        })
        .unwrap_or(&base);
    let order = m["order"]
        .get(string(group)?)
        .map(list)
        .transpose()?
        .map_or(&[][..], Vec::as_slice);
    for (i, name) in order.iter().enumerate() {
        if names.contains(string(name)?) {
            require(overrides.get("order").is_none())?;
            overrides["order"] = json!(i);
        }
    }
    let defaults = json!({"group":base,"order":order.len(),"edit":"","q":r.get("qa").or_else(||r.get("q")).or_else(||last.get("q")).cloned().unwrap_or(json!(4)),
        "due":r.get("due").or_else(||last.get("due")).cloned().unwrap_or(json!(""))});
    book::validate(&defaults)?;
    let map = overrides.as_object_mut().ok_or(Error::Invalid)?;
    let done = map.remove("done").as_ref().is_some_and(truth)
        || matches!(r["fin"].as_str(), Some("正本已勾" | "页面标完成"));
    let selected = map
        .remove("remind")
        .filter(|v| !v.is_null())
        .map(|v| -> Result<Vec<String>> {
            let raw = times(&v)?;
            for s in &raw {
                minute(&json!(s))?;
            }
            Ok(raw.into_iter().map(str::to_owned).collect())
        })
        .transpose()?;
    book::validate(&overrides)?;
    Ok(Controls {
        defaults,
        overrides,
        done,
        times: selected,
    })
}
fn changes(
    t: &Value,
    c: &Controls,
    applied: &mut Value,
    manual: &Value,
    full: bool,
    last: &Value,
) -> Result<Value> {
    let mut changes = json!({});
    for (name, field) in FIELDS {
        let current = &t["attrs"][field];
        let old = applied.get(field);
        let local = old.is_some_and(|v| *v != digest(current));
        let next = if let Some(value) = c.overrides.get(field) {
            let hash = digest(value);
            if local && old.is_some_and(|v| *v == hash) {
                continue;
            }
            if local && value != current {
                return Err(Error::Review);
            }
            applied[field] = json!(hash);
            value
        } else if full && manual.get(name).is_some() && old.is_some() {
            applied.as_object_mut().ok_or(Error::Damaged)?.remove(field);
            if local {
                continue;
            }
            &c.defaults[field]
        } else if old.is_none()
            && matches!(field, "group" | "q" | "due")
            && last.get(field) == Some(current)
        {
            &c.defaults[field]
        } else {
            continue;
        };
        if next != current {
            changes[field] = next.clone();
        }
    }
    Ok(changes)
}
pub struct Import<'a> {
    pub project: &'a str,
    pub source: &'a str,
    pub zone: &'a str,
    pub channel: Option<&'a str>,
    pub sent: &'a Value,
}
impl Import<'_> {
    fn sync_times(
        &self,
        db: &Connection,
        t: &Value,
        selected: Option<&[String]>,
        mut removed: Option<&mut Value>,
    ) -> Result<()> {
        let (p, tid) = (self.project, string(&t["id"])?);
        let current = reminders::rows(db, p, Some(tid))?
            .into_iter()
            .filter(|r| r.key.name.starts_with("manual:"))
            .collect::<Vec<_>>();
        let mut ids = current
            .iter()
            .map(|r| (r.local.as_str(), r.key.name.clone()))
            .collect::<BTreeMap<_, _>>();
        require(ids.len() == current.len())?;
        if let Some(times) = selected {
            let mut index = 0;
            let mut seen = BTreeSet::new();
            for wall in times {
                if !seen.insert(wall) {
                    continue;
                }
                let schedule = |name: &str, expected| {
                    reminders::schedule(
                        db,
                        p,
                        tid,
                        Schedule {
                            name,
                            wall,
                            zone: self.zone,
                            period: "once",
                            channel: self.channel,
                            expected,
                        },
                    )
                };
                if let Some(name) = ids.get(wall.as_str()) {
                    if let Some(rev) = removed
                        .as_deref_mut()
                        .and_then(Value::as_object_mut)
                        .and_then(|m| m.remove(name))
                    {
                        if current.iter().any(|r| {
                            r.key.name == *name
                                && r.change.as_deref() == Some("cancelled")
                                && rev == r.key.rev
                        }) {
                            schedule(name, num(&rev)?)?;
                        }
                    }
                } else {
                    while ids.values().any(|n| *n == format!("manual:{index}")) {
                        index += 1;
                    }
                    let name = format!("manual:{index}");
                    schedule(&name, 0)?;
                    ids.insert(wall, name);
                }
            }
            for r in &current {
                if !seen.contains(&r.local) && (r.enabled || r.change.as_deref() == Some("paused"))
                {
                    r.change(db, "cancelled", None, 0)?;
                    if let Some(map) = removed.as_deref_mut().filter(|_| r.enabled) {
                        map[&r.key.name] = json!(r.key.rev.checked_add(1).ok_or(Error::Damaged)?);
                    }
                }
            }
        }
        let names = aliases(t);
        for r in reminders::rows(db, p, Some(tid))? {
            if !r.key.name.starts_with("manual:")
                || !r.enabled && !matches!(r.change.as_deref(), Some("paused" | "cancelled"))
            {
                continue;
            }
            if names
                .iter()
                .any(|id| self.sent.get(format!("{id}|{}", r.local)).is_some())
            {
                let k = (p, tid, &r.key.name, r.key.rev, r.key.due);
                db.execute("DELETE FROM reminder_changes WHERE project=? AND task=? AND name=? AND revision=? AND due=?",k)?;
                db.execute("INSERT INTO slots VALUES(?,?,?,?,?,'recorded',NULL) ON CONFLICT(project,task,name,revision,due) DO UPDATE SET status='recorded' WHERE slots.status='queued'",k)?;
                db.execute(
                    "UPDATE reminders SET enabled=0 WHERE project=? AND task=? AND name=?",
                    (p, tid, &r.key.name),
                )?;
            }
        }
        Ok(())
    }
    pub fn import(&self, db: &Connection, r: &Value, manual: &Value) -> Result<Value> {
        let legacy = string(&r["id"])?;
        let p = self.project;
        require(
            (1..=20).contains(&legacy.len())
                && legacy
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
                && r.get("proj").is_none_or(|v| v == p),
        )?;
        object(manual)?;
        object(self.sent)?;
        store::atomic(db, |db| {
            let known = book::resolve(db, p, self.source)?;
            let prior = known
                .as_deref()
                .map(|id| book::get(db, p, id))
                .transpose()?
                .unwrap_or_default();
            let mut names = aliases(&prior);
            names.insert(legacy);
            let old:Option<(String,String,String)>=db.query_row("SELECT defaults,applied,removed FROM legacy_controls WHERE project=? AND task=?",(p,&known),|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional()?;
            let has_controls = old.is_some();
            let (last, mut applied, mut removed) = if let Some((d, a, r)) = old {
                (
                    parse_json(d.as_bytes())?,
                    parse_json(a.as_bytes())?,
                    parse_json(r.as_bytes())?,
                )
            } else {
                (
                    json!({"due":prior["original_due"].as_str().unwrap_or("")}),
                    json!({}),
                    json!({}),
                )
            };
            object(&last)?;
            object(&applied)?;
            object(&removed)?;
            let mut c = controls(r, manual, &names, &prior, &last)?;
            let missing = truth(&r["fin"]) && !c.done;
            let mut fields = c.defaults.clone();
            for (k, v) in object(&c.overrides)? {
                if k != "due" {
                    fields[k] = v.clone();
                }
            }
            let stamp = &manual["saved"];
            let key = digest(&json!([
                self.source,
                legacy,
                r["text"],
                fields,
                c.overrides,
                c.done,
                missing,
                c.times,
                stamp
            ]));
            let event = format!("import:{key}");
            let previous: Option<String> = db
                .query_row(
                    "SELECT task FROM task_events WHERE project=? AND event=?",
                    (p, &event),
                    |r| r.get(0),
                )
                .optional()?;
            if let Some(id) = previous {
                let t = book::get(db, p, &id)?;
                if !book::finished(&t) && t["visible"] == true && truth(self.sent) {
                    self.sync_times(db, &t, None, None)?;
                }
                return Ok(t);
            }
            let mut t = book::ingest(
                db,
                book::Source {
                    project: p,
                    event: &event,
                    source: self.source,
                    title: string(&r["text"])?,
                    legacy: Some(legacy),
                    fields,
                    link: None,
                },
            )?;
            if book::finished(&t) {
                return Ok(t);
            }
            let id = string(&t["id"])?.to_string();
            let prev: Option<(String, String)> = db
                .query_row(
                    "SELECT saved,checksum FROM legacy_reads WHERE project=? AND task=?",
                    (p, &id),
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            let mut full = false;
            if !stamp.is_null() {
                let s = string(stamp)?;
                require(
                    s.len() == 19
                        && s.as_bytes()[10] == b' '
                        && s.parse::<DateTime>().is_ok_and(|dt| {
                            dt.year() > 0 && dt.strftime("%Y-%m-%d %H:%M:%S").to_string() == s
                        }),
                )?;
                let checksum = digest(manual);
                if prev
                    .as_ref()
                    .is_some_and(|(at, fp)| s < at.as_str() || s == at && checksum != *fp)
                {
                    return Err(Error::Stale);
                }
                full = prev.as_ref().is_none_or(|(at, _)| s > at.as_str());
                db.execute(
                    "INSERT OR REPLACE INTO legacy_reads VALUES(?,?,?,?)",
                    (p, &id, s, checksum),
                )?;
                if c.times.is_none() && manual.get("remind").is_some() {
                    c.times = Some(Vec::new());
                }
            } else if prev.is_some()
                && (truth(&c.overrides)
                    || c.times.is_some()
                    || names.iter().any(|k| manual["done"].get(*k).is_some()))
            {
                return Err(Error::Stale);
            }
            let update =
                |t: &Value, prefix: &str, action: &str, fields: Value, evidence: Option<&str>| {
                    book::apply(
                        db,
                        t,
                        book::Change {
                            event: &format!("{prefix}:{key}"),
                            action,
                            actor: "import",
                            now: 0,
                            until: None,
                            changes: fields,
                            confirm: false,
                            evidence,
                            keep_previews: false,
                        },
                    )
                };
            if (c.done || missing) && t["state"]["phase"] == "held" {
                return update(&t, "status", "missing", Value::Null, None);
            }
            let delta = changes(
                &t,
                &c,
                &mut applied,
                manual,
                full,
                if has_controls { &last } else { &Value::Null },
            )?;
            if truth(&delta) {
                t = update(&t, "manual", "edit", delta, None)?;
            }
            if c.done || missing {
                t = update(
                    &t,
                    "status",
                    if c.done { "finish" } else { "missing" },
                    Value::Null,
                    Some(&format!("legacy:{legacy}")),
                )?;
            } else if t["visible"] == true {
                self.sync_times(db, &t, c.times.as_deref(), full.then_some(&mut removed))?;
            }
            db.execute(
                "INSERT OR REPLACE INTO legacy_controls VALUES(?,?,?,?,?)",
                (
                    p,
                    &id,
                    c.defaults.to_string(),
                    applied.to_string(),
                    removed.to_string(),
                ),
            )?;
            Ok(t)
        })
    }
}
pub fn select(
    p: &str,
    kind: &str,
    items: &[Value],
    sent: &Value,
    at: i64,
    until: i64,
) -> Result<Value> {
    object(sent)?;
    require(!p.is_empty() && until > at)?;
    let now = local(at)?;
    let today = now.date();
    let mut output = json!({});
    let mut add = |key: String, detail: String| -> Result<()> {
        require(output.get(&key).is_none())?;
        if sent.get(&key).is_none() {
            output[&key] = json!({"project":p,"event":kind,"key":key,"active":true,"due":at,"until":until,"detail":detail});
        }
        Ok(())
    };
    match kind {
        "expiry" => {
            for item in items {
                if !truth(&item["due"]) {
                    continue;
                }
                let due = string(&item["due"])?;
                let date = due.get(..10).ok_or(Error::Invalid)?.parse::<Date>()?;
                let left = (date - today).get_days();
                if (-3..=1).contains(&left)
                    || left == 7
                    || left == if item["type"] == "域名" { 30 } else { 3 }
                {
                    let name = text(&item["name"], 1024)?;
                    add(
                        format!("{name}|{due}|{left}"),
                        format!("{name} · 到期时间 {due}"),
                    )?;
                }
            }
        }
        "reflect" => {
            let mut best = None;
            let clock = i32::from(now.hour()) * 60 + i32::from(now.minute());
            for item in items {
                let slot = string(&item["slot"])?;
                let t = slot.parse::<jiff::civil::Time>()?;
                require(t.strftime("%H:%M").to_string() == slot)?;
                let delta = (clock - i32::from(t.hour()) * 60 - i32::from(t.minute())).abs();
                if best.is_none_or(|(d, _, _)| delta < d) {
                    best = Some((delta, slot, item));
                }
            }
            let (_, slot, item) = best.ok_or(Error::Invalid)?;
            require(items.iter().filter(|i| i["slot"] == slot).count() == 1)?;
            add(
                format!("{today}|{slot}"),
                format!("自问 · {slot} · {}", text(&item["q"], 4096)?),
            )?;
        }
        _ => return Err(Error::Invalid),
    }
    Ok(output)
}
pub struct Timer<'a> {
    pub ops: &'a Ops<'a>,
    pub project: &'a str,
    pub read: &'a dyn Fn() -> Result<Value>,
}
impl Timer<'_> {
    fn snapshot(&self) -> Result<Value> {
        require(self.ops.auth.allowed(self.ops.actor, self.project, "read"))?;
        let source = (self.read)()?;
        object(&source["manual"]["remind"])?;
        list(&source["rows"])?;
        object(&source["sent"])?;
        Ok(source)
    }
    pub fn selection(&self) -> Result<Vec<String>> {
        let source = self.snapshot()?;
        let now = self.ops.auth.clock();
        let mut q=self.ops.db.prepare("SELECT a.source,r.local,r.next_at FROM aliases a CROSS JOIN reminder_changes c USING(project,task)
            JOIN reminders r USING(project,task,name,revision) WHERE a.project=? AND c.due=r.next_at AND c.kind IN ('deferred','resumed')
            AND r.enabled=1 AND r.name LIKE 'manual:%' AND r.period='once' AND r.zone='Asia/Shanghai' AND a.source GLOB 'legacy:*'")?;
        let shifted = q
            .query_map([self.project], |r| {
                Ok((
                    (r.get::<_, String>(0)?, r.get::<_, String>(1)?),
                    r.get::<_, i64>(2)?,
                ))
            })?
            .collect::<rusqlite::Result<BTreeMap<_, _>>>()?;
        let mut hits = BTreeSet::new();
        for (name, entries) in object(&source["manual"]["remind"])? {
            for wall in times(entries)? {
                let key = format!("{name}|{wall}");
                if source["sent"].get(&key).is_some() {
                    continue;
                }
                let Some(due) = shifted
                    .get(&(format!("legacy:{name}"), wall.to_string()))
                    .copied()
                    .or_else(|| reminders::occurrence(wall, ZONE, "once", 0).ok())
                else {
                    continue;
                };
                if (0..172800).contains(&now.saturating_sub(due)) {
                    hits.insert((due, name, key));
                }
            }
        }
        Ok(hits.into_iter().map(|row| row.2).collect())
    }
    fn notice(&self, t: &Value, r: &Reminder) -> Result<Action> {
        let detail = json!({"text":book::title(t),"channel":r.channel,"at":r.key.due});
        Action::new(
            self.project,
            "notify",
            &r.key.task,
            &r.key.digest(),
            &detail.to_string(),
        )?
        .bound(self.ops.db)
    }
    fn current(&self, key: &str) -> Result<(Action, Reminder, String)> {
        let (name, wall) = key.split_once('|').ok_or(Error::Invalid)?;
        let db = self.ops.db;
        let p = self.project;
        let tid = book::resolve(db, p, &format!("legacy:{name}"))?.ok_or(Error::Review)?;
        let s = self.snapshot()?;
        let manual = &s["manual"];
        let t = book::get(db, p, &tid)?;
        let aliases = aliases(&t);
        let saved: String = db.query_row(
            "SELECT checksum FROM legacy_reads WHERE project=? AND task=?",
            (p, &tid),
            |r| r.get(0),
        )?;
        require(
            saved == digest(manual)
                && t["visible"] == true
                && !book::finished(&t)
                && times(&manual["remind"][name])?.contains(&wall)
                && !aliases.iter().any(|n| {
                    truth(&manual["done"][n]) || s["sent"].get(format!("{n}|{wall}")).is_some()
                }),
        )?;
        let mut rows = list(&s["rows"])?
            .iter()
            .filter(|r| r["id"].as_str().is_some_and(|n| aliases.contains(n)));
        let row = rows.next().ok_or(Error::Review)?;
        require(
            rows.next().is_none()
                && row["proj"] == p
                && !truth(&row["fin"])
                && (row["text"] == t["title"] || row["text"] == book::title(&t)),
        )?;
        let mut active = reminders::rows(db, p, Some(&tid))?.into_iter().filter(|r| {
            r.key.name.starts_with("manual:")
                && r.local == wall
                && r.zone == ZONE
                && r.period == "once"
                && r.enabled
        });
        let r = active.next().ok_or(Error::Review)?;
        require(active.next().is_none())?;
        let view = r.preview(db, &t, self.ops.auth.clock())?;
        let state = string(&view["state"])?;
        require(matches!(state, "due" | "queued" | "unknown"))?;
        Ok((self.notice(&t, &r)?, r, state.into()))
    }
    pub fn handle(&self, key: &str, dry: bool, port: &mut dyn Port) -> Result<Value> {
        let Ok((a, r, state)) = self.current(key) else {
            return Ok(json!("review"));
        };
        let db = self.ops.db;
        let p = self.project;
        let now = self.ops.auth.clock();
        if state != "unknown" {
            if let Some(reason) =
                notifications::hold(&notifications::settings(db, p)?, &a.object, &a.route, now)?
            {
                return Ok(json!(reason));
            }
        }
        if dry {
            let mut v = self.ops.preview(&a)?;
            v["approval"] = a.expected(self.ops.actor);
            return Ok(v);
        }
        if self.ops.auth.writer().is_none() {
            return Ok(json!("denied"));
        }
        if port.route() != a.route {
            return Ok(json!("unavailable"));
        }
        let ticket = a.key();
        let ops = Ops {
            ticket: &ticket,
            ..*self.ops
        };
        if state == "due" {
            if !ops.permitted(&a)? {
                return Ok(json!("denied"));
            }
            if store::atomic(db, |db| r.queue(db, now))? != "queued" {
                return Ok(json!("review"));
            }
        }
        if state == "unknown" && !actions::record(db, &a).is_ok_and(|old| old.is_some()) {
            return Ok(json!("review"));
        }
        let current = |_: &Connection, _| {
            Ok(self
                .current(key)
                .is_ok_and(|(next, slot, _)| next == a && slot.key == r.key))
        };
        Ok(json!(ops.send(
            &a,
            port,
            &r,
            state == "unknown",
            Some(&current)
        )?))
    }
    pub fn reconcile(&self, port: &mut dyn Port) -> Result<Value> {
        let ops = Ops {
            ticket: "",
            ..*self.ops
        };
        let p = self.project;
        require(ops.auth.allowed(ops.actor, p, "read"))?;
        let mut q=ops.db.prepare("SELECT task,name,revision,due FROM slots WHERE project=? AND name LIKE 'manual:%' AND status='unknown'")?;
        let slots = q
            .query_map([p], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                    r.get::<_, i64>(3)?,
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let mut results = json!({});
        for (tid, name, rev, due) in slots {
            let mut r = reminders::rows(ops.db, p, Some(&tid))?
                .into_iter()
                .find(|r| r.key.name == name)
                .ok_or(Error::Damaged)?;
            r.key.rev = rev;
            r.key.due = due;
            let mut matched = false;
            for t in book::history(ops.db, p, &tid)?.iter().rev() {
                let action = self.notice(t, &r)?;
                match actions::record(ops.db, &action) {
                    Err(Error::Invalid) => continue,
                    Err(e) => return Err(e),
                    Ok(record) => {
                        results[action.key()] = if record.is_some() {
                            json!(ops.send(&action, port, &r, true, None)?)
                        } else {
                            json!("review")
                        };
                        matched = true;
                        break;
                    }
                }
            }
            if !matched {
                results[r.key.digest()] = json!("review");
            }
        }
        Ok(results)
    }
}

/// Project a trusted draft into the portable task format without turning manual browser overrides into source defaults.
pub fn join(
    items: &[Value],
    view: &Value,
    stamp: &str,
    groups: &mut Vec<Value>,
    history: &Value,
    state: &Value,
) -> Result<Vec<Value>> {
    let mut positions = BTreeMap::new();
    let mut joined = items.to_vec();
    for (i, item) in items.iter().enumerate() {
        require(positions.insert(string(&item["id"])?, i).is_none())?;
    }
    let mut known = groups
        .iter()
        .map(|g| string(&g[0]).map(str::to_owned))
        .collect::<Result<BTreeSet<_>>>()?;
    known.insert("other".into());
    let mut ids = BTreeSet::new();
    let mut additions = Vec::new();
    for row in list(&view["rows"])? {
        let key = string(&row["legacy"])?;
        let mut aliases = list(&row["aliases"])?
            .iter()
            .map(string)
            .collect::<Result<BTreeSet<_>>>()?;
        aliases.insert(key);
        require(aliases.iter().all(|k| {
            (1..=20).contains(&k.len())
                && k.bytes()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
                && ids.insert(*k)
        }))?;
        let mut hits = aliases.iter().filter_map(|k| positions.get(k));
        let index = hits.next().copied();
        require(hits.next().is_none())?;
        let group = string(&row["group"])?;
        if known.insert(group.into()) {
            additions.push(json!([group, group, "(?!)"]));
        }
        let mut t = if let Some(i) = index {
            require(items[i]["proj"] == row["project"])?;
            items[i].clone()
        } else {
            json!({"full":row["title"],"proj":row["project"],"date":"","you":false,"added":stamp})
        };
        t["id"] = json!(key);
        t["rn_aliases"] = json!(aliases);
        if truth(&history[key]["first"]) {
            t["added"] = history[key]["first"].clone();
        }
        for (name, field, source) in [
            ("edits", "text", "title"),
            ("assign", "grp", "group"),
            ("qset", "q", "q"),
            ("due", "due", "due"),
        ] {
            t[field] = if let Some(i) = index.filter(|_| state[name].get(key).is_some()) {
                items[i].get(field).cloned().unwrap_or(json!(""))
            } else {
                row[source].clone()
            };
        }
        if row["final"] == true && !truth(&t["fin"]) {
            t["fin"] = json!(if row["phase"] == "done" {
                "已完成"
            } else {
                "已取消"
            });
        }
        if let Some(i) = index {
            joined[i] = t;
        } else {
            joined.push(t);
        }
    }
    groups.extend(additions);
    groups.retain(|g| {
        g[2] != "(?!)"
            || joined.iter().any(|item| item["grp"] == g[0])
                && !state["groups"]
                    .as_array()
                    .is_some_and(|rows| rows.iter().any(|r| r["id"] == g[0]))
    });
    Ok(joined)
}
