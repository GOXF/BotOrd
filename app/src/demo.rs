//! W22: a real cross-day synthetic replay, including an interrupted acknowledgement.
use crate::{
    actions::{self, Action, Authority, Ops, Port},
    reminders::{Reminder, Schedule},
    *,
};
use rusqlite::Connection;
use serde_json::json;
use std::{fs, path::PathBuf};
const ACTOR: &str = "reviewer";
const DAY: &str = "2026-01-03";
const TITLE: &str = "核对延期回执";
const PR: &str = "pr:example/demo#9";
struct MemoryHost {
    now: i64,
    approved: Option<Value>,
}
impl Authority for MemoryHost {
    fn clock(&self) -> i64 {
        self.now
    }
    fn allowed(&self, actor: &str, p: &str, kind: &str) -> bool {
        actor == ACTOR && p == PROJECT && matches!(kind, "read" | "notify")
    }
    fn approval(&self, ticket: &str) -> Option<Value> {
        self.approved.clone().filter(|_| ticket == "demo")
    }
}
#[derive(Default)]
struct MemoryPort {
    applied: Vec<String>,
    reads: Vec<String>,
}
impl Port for MemoryPort {
    fn apply(&mut self, key: &str, _: &Action) -> Result<Value> {
        self.applied.push(key.into());
        Err(Error::Message("模拟接收后、本机回执保存前中断"))
    }
    fn lookup(&mut self, key: &str) -> Result<Value> {
        self.reads.push(key.into());
        if self.applied.iter().any(|k| k == key) {
            Ok(json!({"key":key,"state":"confirmed","proof":"demo-ack"}))
        } else {
            Ok(json!({"key":key,"state":"unknown"}))
        }
    }
}
struct Scratch(PathBuf);
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0.join("joint.db.recovery"));
        let _ = fs::remove_file(self.0.join("joint.db"));
        let _ = fs::remove_dir(&self.0);
    }
}
impl Scratch {
    fn new() -> Result<Self> {
        let path = std::env::temp_dir().join(format!("runnorm-demo-{}", id()?));
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            fs::DirBuilder::new().mode(0o700).create(&path)?;
        }
        #[cfg(windows)]
        fs::create_dir(&path)?;
        Ok(Self(path))
    }
    fn open(&self) -> Result<Connection> {
        let db = Connection::open(self.0.join("joint.db"))?;
        db.execute_batch(
            "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
        )?;
        db.execute_batch(include_str!("schema.sql"))?;
        db.execute_batch(actions::SCHEMA)?;
        db.execute_batch(sources::SCHEMA)?;
        Ok(db)
    }
}
fn source<'a>(event: &'a str, name: &'a str, title: &'a str) -> book::Source<'a> {
    book::Source {
        project: PROJECT,
        event,
        source: name,
        title,
        legacy: None,
        link: None,
        fields: json!({}),
    }
}
fn find(db: &Connection, tid: &str, name: &str) -> Result<Reminder> {
    reminders::rows(db, PROJECT, Some(tid))?
        .into_iter()
        .find(|r| r.key.name == name)
        .ok_or(Error::Invalid)
}
fn view(db: &Connection, now: i64) -> Result<Value> {
    plan::draft(
        db,
        &json!({"capacity":60}),
        &json!({"gorder":[],"order":{}}),
        now,
    )
}
pub fn replay() -> Result<Value> {
    let tmp = Scratch::new()?;
    let before = reminders::occurrence("2026-01-02T23:30", ZONE, "once", 0)?;
    let due = reminders::occurrence("2026-01-03T08:00", ZONE, "once", 0)?;
    let later = due + 3600;
    let manual = json!({"group":"手工","q":2,"order":5,"due":DAY,"plan":"2026-01-02","confirmed":true,"depends":["pending"]});
    let tid = {
        let db = tmp.open()?;
        sources::register(&db, PROJECT, "example/demo", "v1", "demo", "group")?;
        let tid = store::atomic(&db, |db| {
            let t = book::ingest(
                db,
                book::Source {
                    legacy: Some("old-7"),
                    fields: json!({"due":DAY}),
                    ..source("start", "todo:7", "核对回执")
                },
            )?;
            let tid = string(&t["id"])?.to_owned();
            book::edit(db, &t, before, "edit", manual.clone())?;
            book::ingest(
                db,
                book::Source {
                    link: Some(&tid),
                    ..source("pr", PR, "关联交付")
                },
            )?;
            let row = book::ingest(db, source("rename", "todo:7", TITLE))?;
            for (name, wall, channel) in [
                ("morning", "2026-01-03T08:00", Some("in-memory")),
                ("none", "2026-01-03T08:00", None),
                ("stale", "2026-01-03T09:00", Some("in-memory")),
            ] {
                reminders::schedule(
                    db,
                    PROJECT,
                    &tid,
                    Schedule {
                        name,
                        wall,
                        zone: ZONE,
                        period: "once",
                        channel,
                        expected: 0,
                    },
                )?;
            }
            let morning = find(db, &tid, "morning")?;
            require(morning.key.due == due)?;
            morning.change(db, "deferred", Some(later), before)?;
            book::edit(db, &row, before, "missing", Value::Null)?;
            Ok(tid)
        })?;
        let gap = view(&db, due)?;
        let info =
            find(&db, &tid, "morning")?.preview(&db, &book::get(&db, PROJECT, &tid)?, due)?;
        require(
            gap["rows"][0]["stale"] == true
                && gap["rows"][0]["final"] == false
                && info["state"] == "reconcile",
        )?;
        tid
    };
    let mut port = MemoryPort::default();
    let mut host = MemoryHost {
        now: later,
        approved: None,
    };
    let (send, slot, count, manual_preserved, old_sent, no_channel, unauthorized) = {
        let db = tmp.open()?;
        store::atomic(&db, |db| {
            book::rebuild(db, PROJECT)?;
            for key in [PR, "todo:7"] {
                require(book::resolve(db, PROJECT, key)?.as_deref() == Some(&tid))?;
            }
            book::ingest(db, source("back", "todo:7", TITLE))?;
            Ok(())
        })?;
        let draft = view(&db, due)?;
        let row = &draft["rows"][0];
        require(
            row["title"] == TITLE
                && row["carry"] == true
                && row["block"] == "依赖未完成"
                && row["suggest"] == "2026-01-04",
        )?;
        let preserved = book::get(&db, PROJECT, &tid)?["attrs"] == manual;
        require(preserved)?;
        let morning = find(&db, &tid, "morning")?;
        let no_channel = store::atomic(&db, |db| {
            require(morning.queue(db, due)? == "future")?;
            let state = find(db, &tid, "none")?.queue(db, due)?;
            let n: i64 = db.query_row("SELECT count(*) FROM slots", [], |r| r.get(0))?;
            require(n == 0 && state == "unarranged" && morning.queue(db, later)? == "queued")?;
            Ok(state)
        })?;
        let old_sent = port.applied.len();
        let send =
            Action::new(PROJECT, "notify", &tid, &morning.key.digest(), "延期提醒")?.bound(&db)?;
        let ops = Ops {
            db: &db,
            auth: &host,
            actor: ACTOR,
            ticket: "",
        };
        require(
            ops.send(&send, &mut port, &morning, false, None)? == "denied"
                && actions::record(&db, &send)?.is_none(),
        )?;
        let unauthorized = port.applied.len();
        let mut approved = send.expected(ACTOR);
        approved["expires"] = json!(later + 3600);
        host.approved = Some(approved);
        let ops = Ops {
            db: &db,
            auth: &host,
            actor: ACTOR,
            ticket: "demo",
        };
        let interrupted = ops.send(&send, &mut port, &morning, false, None);
        require(
            matches!(
                interrupted,
                Err(Error::Message("模拟接收后、本机回执保存前中断"))
            ) && morning.reserved(&db, later)?
                && actions::record(&db, &send)?.is_some_and(|r| r.status == "unknown"),
        )?;
        (
            send,
            morning,
            list(&draft["rows"])?.len(),
            preserved,
            old_sent,
            no_channel,
            unauthorized,
        )
    };
    let db = tmp.open()?;
    let ops = Ops {
        db: &db,
        auth: &host,
        actor: ACTOR,
        ticket: "demo",
    };
    for _ in 0..2 {
        require(ops.send(&send, &mut port, &slot, true, None)? == "confirmed")?;
    }
    require(port.applied == [send.key()] && port.applied == port.reads)?;
    let sent = port.applied.len();
    let stale = find(&db, &tid, "stale")?;
    store::atomic(&db, |db| require(stale.queue(db, later)? == "queued"))?;
    let repo = json!({"full_name":"example/demo"});
    let event = json!({"action":"closed","repository":repo,"pull_request":{"base":{"repo":repo},"number":9,"merged":true,
        "merge_commit_sha":"d".repeat(40),"body":format!("关闭待办：{TITLE}")}});
    for expected in ["settled", "already-settled"] {
        require(sources::settle(&db, PROJECT, &event, true, later + 1)? == expected)?;
    }
    store::atomic(&db, |db| {
        require(
            !stale.reserve(db, later + 2)?
                && find(db, &tid, "morning")?.queue(db, later + 2)? == "stopped",
        )
    })?;
    let review = reflection::Review {
        db: &db,
        actor: ACTOR,
        project: PROJECT,
        purpose: "review",
        grant: &|a, p, u, k| {
            a == ACTOR
                && p == PROJECT
                && u == "review"
                && matches!(
                    k,
                    "read" | "receipt" | "summary" | "adopt" | "zone:Asia/Shanghai"
                )
        },
    };
    let proof = book::get(&db, PROJECT, &tid)?["attrs"]["evidence"].clone();
    for (kind, event) in [("receipt", "merged"), ("summary", "noted")] {
        review.capture(kind,event,kind=="receipt",false,||Ok(json!({"project":PROJECT,"task":tid,"at":later+2,"kind":kind,"evidence":proof,"verified":true,"delivered":true,"text":"纠正：先查回执"})))?;
    }
    let summary = review.day(DAY, ZONE)?;
    let row = &summary["rows"][0];
    require(row["delivered"] == true && list(&row["proofs"])?.contains(&json!(digest(&proof))))?;
    let suggestion = string(&row["suggestion"])?;
    let next = review.adopt(DAY, ZONE, suggestion, true)?;
    require(
        next == review.adopt(DAY, ZONE, suggestion, true)? && next["attrs"]["plan"] == "2026-01-04",
    )?;
    store::atomic(&db, |db| book::rebuild(db, PROJECT))?;
    let old = book::get(&db, PROJECT, &tid)?;
    require(
        old["legacy"] == "old-7"
            && old["title"] == TITLE
            && old["state"]["phase"] == "done"
            && old["attrs"]["group"] == "手工"
            && old["attrs"]["order"] == 5,
    )?;
    require(ops.send(&send, &mut port, &slot, false, None)? == "confirmed")?;
    let tomorrow = book::all(&db, PROJECT)?
        .len()
        .checked_sub(1)
        .ok_or(Error::Damaged)?;
    require(tomorrow == 1 && sent == port.applied.len() && unauthorized == 0 && old_sent == 0)?;
    Ok(
        json!({"mode":"synthetic","original_tasks":count,"manual_preserved":manual_preserved,"old_time_sent":old_sent,"delayed_sent":sent,
        "receipt_reads":port.reads.len(),"no_channel":no_channel,"after_done_sent":port.applied.len()-sent,"tomorrow":tomorrow,
        "authorized_evidence":row["delivered"],"unauthorized_writes":unauthorized,"real_notifications":0}),
    )
}
