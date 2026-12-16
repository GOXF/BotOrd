//! Synthetic data for the RunNorm browser checks. Does not open a user ledger or socket.
use runnorm::*;
use rusqlite::Connection;
use serde_json::{json, Value};
fn save(db: &mut Connection, route: &str, data: Value, rev: i64, t: i64) -> Result<Value> {
    desk::post(db, route, &data, Some(rev), t)
}
fn links(db: &mut Connection) -> Result<Value> {
    let now = jiff::Timestamp::now().as_second();
    for (idx, title) in ["第一张卡", "第二张卡"].iter().enumerate() {
        save(
            db,
            "__tasks/add",
            json!({"text":title,"q":1,"group":"","due":"","remind":format!("2032-06-05T0{}:15",idx+8)}),
            idx as i64,
            now,
        )?;
    }
    let snap = desk::read(db, "", now)?;
    let key = string(&snap["tasks"][1]["id"])?;
    let mut state = snap["state"].clone();
    for t in list(&snap["tasks"])? {
        state["edits"][string(&t["id"])?] = json!("同一显示名");
    }
    save(db, "__tasks/state", state, 2, now)?;
    let history = save(db, "__tasks/history", json!({"id":key}), 3, now)?;
    let page = ui::render(&ui::template()?, &desk::read(db, "", now)?, now)?;
    let mut response = json!({});
    for name in [
        "__life/direction",
        "__life/reflect",
        "__tasks/notifications",
    ] {
        response[name] = desk::read(db, name, now)?;
    }
    Ok(json!({"local":page,"preview":ui::preview()?,"response":response,"history":history["view"]}))
}
fn clock(db: &mut Connection) -> Result<Value> {
    let mut times = Vec::new();
    for wall in ["14T23:56:00", "14T23:57:15", "14T23:58:15", "15T00:01:00"] {
        times.push(reminders::occurrence(
            &format!("2026-12-{wall}"),
            ZONE,
            "once",
            0,
        )?);
    }
    let now = times[0];
    save(
        db,
        "__tasks/add",
        json!({"text":"昨日确认项","q":2,"group":"","due":"","remind":"2026-12-14T23:57"}),
        0,
        now,
    )?;
    let id = desk::read(db, "", now)?["tasks"][0]["id"].clone();
    save(
        db,
        "__tasks/reminder",
        json!({"id":id,"action":"repeat","period":"daily","local":"2026-12-14T23:58","zone":ZONE}),
        1,
        now,
    )?;
    save(
        db,
        "__tasks/plan",
        json!({"id":id,"action":"confirm","plan":"2026-12-14","fields":{"minutes":30}}),
        2,
        now,
    )?;
    save(
        db,
        "__tasks/add",
        json!({"text":"今天截止项","q":1,"group":"","due":"2026-12-15"}),
        3,
        now,
    )?;
    save(
        db,
        "__life/reflect",
        json!({"date":"2026-12-14","slot":"09:00","a":"昨日记录"}),
        4,
        times[1],
    )?;
    let mut states = Vec::new();
    let mut drafts = Vec::new();
    for &t in &times {
        states.push(desk::read(db, "", t)?);
        drafts.push(save(db, "__tasks/draft", json!({}), 5, t)?["view"].clone());
    }
    let html = ui::render(&ui::template()?, &states[0], now)?;
    assert!(!html.contains("昨日记录") && !json!(drafts).to_string().contains("昨日记录"));
    Ok(
        json!({"html":html,"times":times.iter().map(|t|t*1000).collect::<Vec<_>>(),"states":states,"drafts":drafts,
        "prefs":desk::read(db,"__tasks/notifications",now)?,"notes":desk::read(db,"__life/reflect",now)?}),
    )
}
fn main() -> Result<()> {
    let mut db = store::memory()?;
    let kind = std::env::args().nth(1).ok_or(Error::Invalid)?;
    let value = match kind.as_str() {
        "links" => links(&mut db)?,
        "clock" => clock(&mut db)?,
        _ => return Err(Error::Invalid),
    };
    println!("{value}");
    Ok(())
}
