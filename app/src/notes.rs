//! Personal entries never feed project evidence, the main snapshot or task history.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::collections::BTreeSet;

const QUESTIONS: [(&str, &str); 6] = [
    ("09:00", "今天最想完成什么？"),
    ("12:00", "上午有什么进展？"),
    ("15:00", "现在卡在哪里？"),
    ("18:00", "今天完成了什么？"),
    ("20:00", "还有哪件事需要跟进？"),
    ("22:00", "明天先做哪件事？"),
];
const DIRECTION: [&str; 6] = ["anti", "vision", "year", "month", "levers", "rules"];
fn week(now: i64) -> Result<(String, String)> {
    let end = local(now)?.date();
    Ok((
        end.checked_sub(jiff::Span::new().days(6))?.to_string(),
        end.to_string(),
    ))
}
pub fn personal(db: &Connection, route: &str, now: i64) -> Result<Value> {
    if route == "__life/direction" {
        let prior: Option<(String, String)> = db
            .query_row(
                "SELECT body,saved FROM local_notes WHERE day='' AND slot='direction'",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        let mut body = json!({});
        if let Some((data, saved)) = prior {
            body = serde_json::from_str(&data)?;
            keys(&body, &DIRECTION, &[])?;
            body["saved"] = json!(saved);
        }
        return Ok(json!({"direction":body}));
    }
    let mut q =
        db.prepare("SELECT day,slot,body,saved FROM local_notes WHERE day>=? AND day<=?")?;
    let mut rows = q.query(week(now)?)?;
    let mut answers = json!({});
    while let Some(r) = rows.next()? {
        let (day, slot): (String, String) = (r.get(0)?, r.get(1)?);
        answers[day][slot] = json!({"a":r.get::<_,String>(2)?,"t":r.get::<_,String>(3)?});
    }
    Ok(json!({"reflect":answers,"questions":QUESTIONS.map(|(slot,q)|json!({"slot":slot,"q":q}))}))
}
pub fn save_personal(db: &Connection, route: &str, d: &Value, now: i64, saved: &str) -> Result<()> {
    let (date, slot, body) = if route == "__life/direction" {
        keys(d, &DIRECTION, &[])?;
        let mut fields = json!({});
        for k in DIRECTION {
            fields[k] = if string(&d[k])?.trim().is_empty() {
                json!("")
            } else {
                json!(text(&d[k], 2000)?)
            };
        }
        ("", "direction", fields.to_string())
    } else {
        keys(d, &["date", "slot", "a"], &[])?;
        let (first, last) = week(now)?;
        let date = day(&d["date"])?;
        let slot = string(&d["slot"])?;
        require(
            QUESTIONS.iter().any(|(s, _)| *s == slot)
                && date >= first.as_str()
                && date <= last.as_str(),
        )?;
        let body = string(&d["a"])?.trim();
        require(body.chars().count() <= 4000 && !body.contains('\0'))?;
        (date, slot, body.to_owned())
    };
    if body.is_empty() {
        db.execute(
            "DELETE FROM local_notes WHERE day=? AND slot=?",
            (date, slot),
        )?;
    } else {
        db.execute(
            "INSERT OR REPLACE INTO local_notes VALUES(?,?,?,?)",
            (date, slot, body, saved),
        )?;
    }
    Ok(())
}
pub fn review(db: &Connection, data: &Value, now: i64) -> Result<Value> {
    keys(data, &["day"], &[])?;
    let d = day(&data["day"])?;
    require(d >= "1970-01-01" && d <= local(now)?.date().to_string().as_str())?;
    let start = reminders::occurrence(&format!("{d}T00:00"), ZONE, "once", 0)?;
    let end = reminders::occurrence(&format!("{d}T00:00"), ZONE, "daily", 1)?;
    let mut out = Vec::new();
    let tasks = book::all(db, PROJECT)?;
    let count: i64 = db.query_row(
        "SELECT count(DISTINCT task) FROM task_events WHERE project=?",
        [PROJECT],
        |r| r.get(0),
    )?;
    require(count as usize == tasks.len())?;
    let mut q=db.prepare("SELECT fact,proof FROM reflection_index WHERE actor=? AND project=? AND purpose='review' AND kind='summary' AND task=? AND at>=? AND at<? ORDER BY at,event")?;
    for t in tasks {
        let tid = string(&t["id"])?;
        let events = book::history(db, PROJECT, tid)?;
        require(events.last() == Some(&t))?;
        let a = &t["attrs"];
        let planned = a["confirmed"] == true && a["plan"] == d;
        let mut was_planned = false;
        let mut prior = false;
        let mut done = false;
        let mut moves = Vec::new();
        let mut activity = Vec::new();
        for e in &events {
            let fields = &e["attrs"];
            let plan = if fields["confirmed"] == true {
                fields["plan"].as_str().unwrap_or("")
            } else {
                ""
            };
            if prior && !plan.is_empty() && plan != d {
                moves.push((
                    plan,
                    fields["deferral"]
                        .as_str()
                        .filter(|s| !s.is_empty())
                        .unwrap_or("原因未记录"),
                ));
            }
            prior = plan == d;
            was_planned |= prior;
            let current = e["state"]["phase"] == "done";
            if current != done {
                let at = book::mark_time(e);
                if at.starts_with(&format!("{d} ")) {
                    activity.push(json!({"at":at,"done":current}));
                }
            }
            done = current;
        }
        let mut facts = Vec::<String>::new();
        let mut labels = Vec::new();
        let mut proofs = Vec::<String>::new();
        let mut corrections = BTreeSet::new();
        let mut rows = q.query(params![PROJECT, PROJECT, tid, start, end])?;
        while let Some(r) = rows.next()? {
            let fact: String = r.get(0)?;
            let proof: String = r.get(1)?;
            if fact == "correction" {
                corrections.insert(proof.clone());
            }
            if !facts.contains(&fact) {
                match fact.as_str() {
                    "correction" => labels.push("已纠正"),
                    "commitment" => labels.push("已承诺"),
                    "omission" => labels.push("有明确遗漏"),
                    "deferred" => labels.push("已延期"),
                    "unknown" => (),
                    _ => return Err(Error::Damaged),
                }
                facts.push(fact);
            }
            proofs.push(proof);
        }
        if !was_planned && proofs.is_empty() && activity.is_empty() {
            continue;
        }
        let recurring = corrections.len() >= 2;
        let (suggestion, adopted, new_reasons) =
            reflection::proposal(db, PROJECT, tid, d, ZONE, &facts)?;
        let adopted = adopted
            .map(|id| book::get(db, PROJECT, &id).map(|t| t["legacy"].clone()))
            .transpose()?;
        let completed = activity
            .last()
            .filter(|m| m["done"] == true)
            .map_or(json!(""), |m| m["at"].clone());
        let mut row = json!({"legacy":t["legacy"],"title":book::title(&t),"planned":planned,"delivered":false,
            "proofs":proofs,"facts":labels,"recurring":recurring,"adopted":adopted,"new_reasons":new_reasons,
            "inference":if recurring{"疑似重复问题，待核对"}else{""},"unknown":"未核实交付，不判违规",
            "suggestion":suggestion,"activity":activity,"completed":completed,
            "deferred":if facts.iter().any(|f|f=="deferred"){a["deferral"].clone()}else{Value::Null}});
        if was_planned && !planned {
            row["moved"] = if a["confirmed"] == true {
                json!(format!("已改至 {}", string(&a["plan"])?))
            } else {
                json!("已取消计划")
            };
            row["deferred"] = json!("");
        }
        if !moves.is_empty() {
            row["deferred"] =
                if moves.len() == 1 && a["confirmed"] == true && a["plan"] == moves[0].0 {
                    json!(moves[0].1)
                } else {
                    json!(moves
                        .iter()
                        .map(|(date, reason)| format!("当时改至 {date}：{reason}"))
                        .collect::<Vec<_>>()
                        .join("；"))
                };
        }
        out.push(row);
    }
    Ok(json!({"project":PROJECT,"day":d,"zone":ZONE,"rows":out}))
}
pub fn mark(db: &Connection, data: &Value, now: i64) -> Result<()> {
    let d = day(&data["day"])?;
    let today = local(now)?.date();
    if d != today.to_string() {
        return Err(Error::Stale);
    }
    if data.get("marker").is_some() {
        keys(data, &["id", "day", "marker"], &[])?;
        let fact = match string(&data["marker"])? {
            "纠正" => "correction",
            "遗漏" => "omission",
            "承诺" => "commitment",
            "延期" => "deferred",
            _ => return Err(Error::Invalid),
        };
        let tid = desk::resolve(db, string(&data["id"])?)?;
        let proof = digest(&json!(id()?));
        db.execute(
            "INSERT INTO reflection_index VALUES(?,?,'review','summary',?,?,?,?,?)",
            params![PROJECT, PROJECT, proof, tid, now, fact, proof],
        )?;
        return Ok(());
    }
    keys(data, &["day", "suggestion", "confirm"], &[])?;
    require(data["confirm"] == true)?;
    let suggestion = text(&data["suggestion"], 64)?;
    let view = review(db, &json!({"day":d}), now)?;
    let row = list(&view["rows"])?
        .iter()
        .find(|r| r["suggestion"] == suggestion)
        .ok_or(Error::Invalid)?;
    if !row["adopted"].is_null() {
        return Ok(());
    }
    let tid = desk::resolve(db, string(&row["legacy"])?)?;
    let tomorrow = today.tomorrow()?.to_string();
    let key = format!("review:{suggestion}");
    let title = format!("复核改进 · {} · {tomorrow}", string(&row["title"])?);
    let task = book::ingest(
        db,
        book::Source {
            project: PROJECT,
            event: &key,
            source: &key,
            title: &title,
            link: None,
            legacy: None,
            fields: json!({"plan":tomorrow,"confirmed":true,"evidence":format!("task:{tid}")}),
        },
    )?;
    let id = string(&task["id"])?;
    let k = id.get(..20).ok_or(Error::Damaged)?;
    book::ingest(
        db,
        book::Source {
            project: PROJECT,
            event: &format!("link:{k}"),
            source: &format!("local:{k}"),
            title: &title,
            link: Some(id),
            legacy: Some(k),
            fields: json!({}),
        },
    )?;
    db.execute("INSERT INTO local_cards VALUES(?,?,4)", (k, stamp(now)?))?;
    Ok(())
}
