// Operator-only tests are gated on the `ops` feature; slim builds keep the shared helpers.
#![cfg_attr(not(feature = "ops"), allow(dead_code, unused_imports))]
//! Synthetic hosts only: none of these ports connect to a real service.
mod common;
use common::Scratch;
use runnorm::{
    actions::{Action, Authority, Ops, Port},
    *,
};
use rusqlite::Connection;
use serde_json::{json, Value};
use std::cell::{Cell, RefCell};

const T: &str = "2026-01-03T09:30";
const PROJECT_ID: &str = "p";
fn at() -> i64 {
    reminders::occurrence(T, ZONE, "once", 0).unwrap()
}
struct Host {
    now: Cell<i64>,
    writer: Option<&'static str>,
    ticket: RefCell<Value>,
    authorized: Cell<bool>,
}
impl Host {
    fn new(db: &Connection, writer: Option<&'static str>) -> Result<Self> {
        db.execute_batch(actions::SCHEMA)?;
        if let Some(kind) = writer {
            db.execute(
                "INSERT INTO pilot VALUES(1,'p',?,'fixture','active','old',1,?)",
                (kind, at()),
            )?;
        }
        Ok(Self {
            now: Cell::new(at()),
            writer,
            ticket: RefCell::new(Value::Null),
            authorized: Cell::new(true),
        })
    }
    fn approve(&self, preview: &Value) {
        assert_eq!(preview["status"], "preview");
        let mut approval = preview["approval"].clone();
        approval["expires"] = json!(self.now.get() + 3600);
        self.ticket
            .replace(json!({"id":preview["id"],"receipt":approval}));
    }
    fn ops<'a>(&'a self, db: &'a Connection) -> Ops<'a> {
        Ops {
            db,
            auth: self,
            actor: "holder",
            ticket: "",
        }
    }
}
impl Authority for Host {
    fn clock(&self) -> i64 {
        self.now.get()
    }
    fn allowed(&self, actor: &str, p: &str, kind: &str) -> bool {
        self.authorized.get()
            && actor == "holder"
            && p == PROJECT_ID
            && matches!(
                kind,
                "read" | "notify" | "writeback" | "manage_notifications" | "render"
            )
    }
    fn approval(&self, key: &str) -> Option<Value> {
        let v = self.ticket.borrow();
        (v["id"] == key).then(|| v["receipt"].clone())
    }
    fn writer(&self) -> Option<(&str, &str, &str, i64)> {
        self.writer.map(|k| ("p", k, "old", 1))
    }
}
fn task(db: &Connection, p: &str) -> Result<Value> {
    store::atomic(db, |db| {
        book::ingest(
            db,
            book::Source {
                project: p,
                event: "first",
                source: "todo:7",
                title: "合成 <script> 任务",
                link: None,
                legacy: None,
                fields: json!({"minutes":30,"due":"2026-01-03"}),
            },
        )
    })
}
#[cfg(feature = "ops")]
#[test]
fn renamed_import_keeps_one_task_manual_values_and_old_outbox_without_making_an_ack() -> Result<()>
{
    let db = store::memory()?;
    let host = Host::new(&db, None)?;
    let import = legacy::Import {
        project: "p",
        source: "todo:7",
        zone: ZONE,
        channel: Some("legacy"),
        sent: &json!({}),
    };
    let mut row = json!({"id":"old","proj":"p","text":"旧名","q":3,"due":"2026-01-01"});
    let mut manual = json!({"saved":"2026-01-03 08:00:00","edits":{"old":"手动标题"},"qset":{"old":1},
        "due":{"old":"2026-01-04"},"assign":{"old":"g"},"remind":{"old":[T,T]}});
    let first = import.import(&db, &row, &manual)?;
    assert_eq!(first, import.import(&db, &row, &manual)?);
    let id = string(&first["id"])?;
    row["id"] = json!("new");
    row["text"] = json!("新名");
    let renamed = import.import(&db, &row, &manual)?;
    assert_eq!(book::all(&db, "p")?.len(), 1);
    for alias in ["old", "new"] {
        assert_eq!(
            book::resolve(&db, "p", &format!("legacy:{alias}"))?.as_deref(),
            Some(id)
        );
    }
    let projected = legacy::row(&renamed)?;
    for (key, expected) in [
        ("text", json!("手动标题")),
        ("q", json!(1)),
        ("due", json!("2026-01-04")),
        ("grp", json!("g")),
    ] {
        assert_eq!(projected[key], expected);
    }
    assert_eq!(renamed["original_due"], "2026-01-01");
    let mut stale = manual.clone();
    stale["saved"] = json!("2026-01-02 09:00:00");
    stale["qset"]["old"] = json!(4);
    assert!(matches!(
        import.import(&db, &row, &stale),
        Err(Error::Stale)
    ));
    assert_eq!(book::get(&db, "p", id)?, renamed);
    let reminders = reminders::rows(&db, "p", Some(id))?;
    assert_eq!(reminders.len(), 1);
    let key = format!("old|{T}");
    let timer = legacy::Timer {
        ops: &host.ops(&db),
        project: "p",
        read: &|| Ok(json!({"rows":[row],"manual":manual,"sent":{}})),
    };
    assert_eq!(timer.selection()?, std::slice::from_ref(&key));
    store::atomic(&db, |db| {
        reminders[0].change(db, "deferred", Some(at() + 300), at())
    })?;
    assert!(timer.selection()?.is_empty());
    host.now.set(at() + 300);
    assert_eq!(timer.selection()?, std::slice::from_ref(&key));
    let sent = json!({key:true});
    let seen = legacy::Import {
        sent: &sent,
        ..import
    };
    seen.import(&db, &row, &manual)?;
    assert!(!reminders::rows(&db, "p", Some(id))?[0].enabled);
    let status: (String, Option<String>) =
        db.query_row("SELECT status,receipt FROM slots", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    assert_eq!(status, ("recorded".into(), None));
    manual["saved"] = json!("2026-01-03 09:45:00");
    manual["qset"] = json!({});
    assert_eq!(seen.import(&db, &row, &manual)?["attrs"]["q"], 3);
    book::verify(&db, "p")?;
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn expiry_and_nearest_reflection_use_beijing_dates_and_old_keys() -> Result<()> {
    let samples = [
        json!({"type":"域名","name":"domain","due":"2026-02-02"}),
        json!({"type":"账号","name":"account","due":"2026-01-06"}),
        json!({"type":"域名","name":"other","due":"2026-01-06"}),
        json!({"name":"old","due":"2025-12-30"}),
        json!({"name":"today","due":"2026-01-03"}),
    ];
    let expiry = legacy::select(
        "p",
        "expiry",
        &samples,
        &json!({"today|2026-01-03|0":true}),
        at(),
        at() + 60,
    )?;
    assert_eq!(object(&expiry)?.len(), 2);
    assert_eq!(expiry["domain|2026-02-02|30"]["active"], true);
    assert_eq!(expiry["account|2026-01-06|3"]["due"], at());
    let slots = [
        json!({"slot":"08:30","q":"早间"}),
        json!({"slot":"09:35","q":"上午"}),
    ];
    let selected = legacy::select("p", "reflect", &slots, &json!({}), at(), at() + 60)?;
    assert_eq!(
        selected["2026-01-03|09:35"]["detail"],
        "自问 · 09:35 · 上午"
    );
    assert!(!truth(&legacy::select(
        "p",
        "reflect",
        &slots,
        &selected,
        at(),
        at() + 60
    )?));
    Ok(())
}
#[test]
fn shared_plan_never_uses_stale_facts_or_other_projects_and_requires_reason_and_revision(
) -> Result<()> {
    let db = store::memory()?;
    let first = task(&db, "p")?;
    let second = task(&db, "other")?;
    let id = string(&first["id"])?;
    let date = local(at())?.date();
    let mut facts = json!({"p":{id:{"at":at()-301,"progress":"old","receipt":"past","link":"https://example.invalid/test"}},
        "other":{(string(&second["id"])?):{"at":at(),"progress":"private"}}});
    let draft = |facts: &Value| plan::shared(&db, &["p", "p"], date, 30, at(), facts);
    let v = draft(&facts)?;
    assert_eq!(list(&v["rows"])?.len(), 1);
    let stale = &v["rows"][0];
    assert_eq!(stale["stale"], true);
    assert_eq!(stale["progress"], "未知");
    assert_eq!(stale["receipt"], "未知");
    assert_eq!(stale["link"], "");
    assert_eq!(stale["suggest"], "2026-01-04");
    assert_eq!(v["left"], 30);
    facts["p"][id] = json!({"at":at(),"progress":"fresh","receipt":"new","link":"javascript:bad"});
    let live = draft(&facts)?;
    let row = &live["rows"][0];
    assert_eq!(row["progress"], "fresh");
    assert_eq!(row["link"], "");
    assert_eq!(live["left"], 0);
    assert!(plan::confirm(&db, row, "holder", at(), "2026-01-04", "invalid", "").is_err());
    let saved = plan::confirm(&db, row, "holder", at(), "2026-01-04", "valid", "等待核对")?;
    assert_eq!(saved["attrs"]["deferral"], "等待核对");
    assert_eq!(saved["original_due"], "2026-01-03");
    assert!(matches!(
        plan::confirm(&db, row, "holder", at(), "2026-01-03", "old", "撤销"),
        Err(Error::Stale)
    ));
    assert_eq!(book::get(&db, "other", string(&second["id"])?)?, second);
    Ok(())
}
#[test]
fn authenticated_routes_bind_holder_reject_ambiguous_input_and_never_finish_on_handback(
) -> Result<()> {
    use axum::http::HeaderMap;
    let db = store::memory()?;
    let host = Host::new(&db, None)?;
    for schema in [work::SCHEMA, handoff::SCHEMA, releases::SCHEMA] {
        db.execute_batch(schema)?;
    }
    let t = task(&db, "p")?;
    let id = string(&t["id"])?;
    releases::append(&db, &rules::package(&rules::root()?, 1)?)?;
    releases::register(&db, "pc", "p", "managed")?;
    releases::assign(&db, "pc", id, &["workflow".into()], "running")?;
    work::Work {
        db: &db,
        project: "p",
        task: id,
    }
    .start("pc", "holder", at(), None)?;
    let intake = handoff::Intake {
        db: &db,
        project: "p",
        principal: "holder",
    };
    let invoke = |auth, method: &str, path: &str, headers: &HeaderMap, body: &[u8]| {
        shared::mount(
            &host.ops(&db),
            "p",
            auth,
            shared::Request {
                method,
                path,
                headers,
                body,
            },
        )
        .unwrap()
    };
    let get = |auth, path: &str| invoke(auth, "GET", path, &HeaderMap::new(), b"");
    let path = format!("/__tasks/brief?task={id}");
    let back = "/__tasks/handback";
    let prefs = "/__tasks/notifications";
    assert_eq!(get(false, &path).status, 401);
    assert_eq!(get(true, &path).status, 403);
    intake.grant(true, false, true)?;
    assert_eq!(get(true, &format!("{path}&task={id}")).status, 400);
    let html = get(true, &format!("{path}&kind=browser"));
    assert!(html.body.contains("&lt;script&gt;") && !html.body.contains("<script>"));
    assert!(html.csp.contains("form-action 'self'"));
    assert_eq!(html.cache, "no-store");
    let packet = parse_json(get(true, &path).body.as_bytes())?;
    let input = json!({"packet":packet,"evidence":"合成凭据"}).to_string();
    let post = |path: &str, s: &str, media: &'static str, site: &'static str| {
        let mut h = HeaderMap::new();
        h.insert("content-length", s.len().into());
        h.insert("content-type", media.parse().unwrap());
        h.insert("sec-fetch-site", site.parse().unwrap());
        invoke(true, "POST", path, &h, s.as_bytes())
    };
    let send = |path: &str, s: &str| post(path, s, "application/json", "same-origin").status;
    assert_eq!(
        post(back, &input, "application/json", "cross-site").status,
        403
    );
    assert_eq!(post(back, &input, "text/plain", "same-origin").status, 415);
    assert_eq!(send(back, &" ".repeat(65537)), 413);
    assert_eq!(send(back, r#"{"packet":1,"packet":2}"#), 400);
    assert_eq!(
        post(
            back,
            "packet=1&packet=2",
            "application/x-www-form-urlencoded",
            "same-origin"
        )
        .status,
        400
    );
    assert_eq!(send(back, &input), 200);
    assert_eq!(send(back, &input.replace("合成凭据", "不同凭据")), 409);
    assert!(!book::finished(&book::get(&db, "p", id)?));
    intake.grant(true, false, false)?;
    assert_eq!(send(back, &input), 403);
    let cfg = notifications::settings(&db, "p")?.to_string();
    assert_eq!(post(prefs, &cfg, "application/json", "none").status, 403);
    assert_eq!(send(prefs, &cfg), 200);
    assert_eq!(send(prefs, &cfg), 409);
    host.authorized.set(false);
    assert_eq!(get(true, prefs).status, 403);
    Ok(())
}

#[derive(Default)]
struct Outbox {
    sent: usize,
    lookups: usize,
    confirmed: bool,
}
impl Port for Outbox {
    fn apply(&mut self, _: &str, _: &Action) -> Result<Value> {
        self.sent += 1;
        Ok(Value::Null)
    }
    fn lookup(&mut self, key: &str) -> Result<Value> {
        self.lookups += 1;
        Ok(if self.confirmed {
            json!({"state":"confirmed","key":key,"proof":"sensitive-receipt"})
        } else {
            json!({"state":"absent","key":key})
        })
    }
}
#[test]
fn notifications_keep_the_original_route_and_reconcile_unknown_before_any_new_send() -> Result<()> {
    let dir = Scratch::new()?;
    let db = store::open(&dir.0.join("outbox.db"))?;
    let host = Host::new(&db, Some("notify"))?;
    let ops = host.ops(&db);
    let read = |key: &str| {
        Ok(
            json!({"key":key,"project":"p","event":"ci","due":at(),"until":at()+900,"active":true,"detail":"sensitive-event"}),
        )
    };
    let events = notifications::SourceEvents {
        ops: &ops,
        project: "p",
        kind: "ci",
        read: &read,
    };
    let mut sink = Outbox::default();
    let configure = |quiet: Value, route: &str| -> Result<()> {
        let mut cfg = notifications::settings(&db, "p")?;
        cfg["routes"]["ci"] = json!(route);
        cfg["quiet"] = quiet;
        notifications::shared(&ops, "p", Some(&cfg))?;
        Ok(())
    };
    configure(json!(["22:00", "10:00"]), "default")?;
    assert_eq!(events.handle("job", true, &mut sink)?, "quiet");
    configure(Value::Null, "default")?;
    assert_eq!(events.handle("job", false, &mut sink)?, "denied");
    host.approve(&events.handle("job", true, &mut sink)?);
    assert_eq!(events.handle("job", false, &mut sink)?, "unknown");
    configure(Value::Null, "wx")?;
    assert_eq!(events.handle("another", false, &mut sink)?, "unavailable");
    assert_eq!(events.handle("job", false, &mut sink)?, "unknown");
    assert_eq!(events.handle("job", false, &mut sink)?, "cooldown");
    assert_eq!((sink.sent, sink.lookups), (1, 1));
    sink.confirmed = true;
    host.now.set(at() + 61);
    assert_eq!(
        events.reconcile("job", "sensitive-event", &mut sink)?,
        "confirmed"
    );
    assert_eq!(events.handle("job", false, &mut sink)?, "confirmed");
    let history = notifications::shared(&ops, "p", None)?["history"].clone();
    assert_eq!(list(&history)?.len(), 1);
    assert_eq!(history[0]["route"], "default");
    assert_eq!(history[0]["status"], "confirmed");
    assert!(!history.to_string().contains("sensitive"));
    assert_eq!((sink.sent, sink.lookups), (1, 2));
    Ok(())
}
struct Document {
    data: Vec<u8>,
    backup: Option<Vec<u8>>,
}
#[cfg(feature = "ops")]
impl writeback::Markdown for Document {
    fn replace(&mut self, key: &str, p: &str, before: &[u8], after: &[u8]) -> Result<Value> {
        assert_eq!(p, "p");
        assert_eq!(before, self.data);
        assert!(self.backup.is_none());
        self.backup = Some(std::mem::replace(&mut self.data, after.to_vec()));
        Ok(
            json!({"key":key,"state":"confirmed","proof":"fixture","backup":sha(before),"updated":sha(after)}),
        )
    }
    fn lookup(&mut self, _: &str) -> Result<Value> {
        panic!("confirmation already stored")
    }
}
#[cfg(feature = "ops")]
#[test]
fn verified_merge_changes_one_line_preserves_crlf_and_requires_conditional_backup() -> Result<()> {
    const BEFORE: &str = "标题\r\n- [ ] test\r\n* [ ] other\n";
    let dir = Scratch::new()?;
    let db = store::open(&dir.0.join("close.db"))?;
    db.execute_batch(sources::SCHEMA)?;
    let host = Host::new(&db, Some("writeback"))?;
    let ops = host.ops(&db);
    sources::register(&db, "p", "example/demo", "v1", "controlled", "")?;
    let alias = writeback::alias("p", "test");
    let task = store::atomic(&db, |db| {
        book::ingest(
            db,
            book::Source {
                project: "p",
                source: "pr:example/demo#8",
                title: "test",
                legacy: Some(&alias),
                link: None,
                event: "pr",
                fields: json!({}),
            },
        )
    })?;
    let repo = json!({"full_name":"example/demo"});
    let merge = json!({"repository":repo,"action":"closed","pull_request":{"number":8,"base":{"repo":repo},"merged":true,"body":"关闭待办：test","merged_at":"2026-01-02T23:00:00Z","merge_commit_sha":"a".repeat(40)}});
    let src = RefCell::new(BEFORE.to_owned());
    let close = writeback::TodoClose {
        ops: &ops,
        project: "p",
        read: &|repo, number| {
            assert_eq!((repo, number), ("example/demo", 8));
            Ok((merge.clone(), src.borrow().as_bytes().to_vec()))
        },
    };
    let mut port = Document {
        data: BEFORE.as_bytes().to_vec(),
        backup: None,
    };
    host.approve(&close.handle(&merge, true, &mut port)?);
    src.borrow_mut().push_str("- [ ] test again\n");
    assert_eq!(close.handle(&merge, false, &mut port)?, "review");
    assert!(port.backup.is_none());
    src.replace(BEFORE.into());
    assert_eq!(close.handle(&merge, false, &mut port)?, "confirmed");
    assert_eq!(port.backup.as_deref(), Some(BEFORE.as_bytes()));
    assert_eq!(
        port.data,
        "标题\r\n- [x] test（2026-01-03 北京 · PR #8 合并）\r\n* [ ] other\n".as_bytes()
    );
    assert_eq!(close.handle(&merge, false, &mut port)?, "confirmed");
    assert!(book::finished(&book::get(&db, "p", string(&task["id"])?)?));
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn read_only_review_requires_exact_base_complete_runs_latest_attempt_and_both_receipts(
) -> Result<()> {
    const REPO: &str = "example/demo";
    let head = "a".repeat(40);
    let base = "b".repeat(40);
    let policy = json!({"repo":REPO,"pull_request":["ci.yml"],"push":["ci.yml"]});
    let run = json!({"repository":{"full_name":REPO},"path":".github/workflows/ci.yml","head_sha":head,"event":"pull_request",
        "pull_requests":[{"number":8,"head":{"sha":head},"base":{"sha":base}}],"id":5,"run_number":2,"run_attempt":1,"status":"completed","conclusion":"success"});
    let mut push = run.clone();
    push["head_sha"] = json!(base);
    push["head_branch"] = json!("main");
    push["event"] = json!("push");
    let pr = json!({"number":8,"base":{"repo":{"full_name":REPO},"ref":"main","sha":base},"head":{"sha":head},"state":"open","draft":false,
        "mergeable":true,"changed_files":1,"body":"负责：待认领","user":{"login":"fixture"}});
    let data = RefCell::new(json!({"total_count":1,"workflow_runs":[run]}));
    let read = |path: &str| {
        let path = path
            .strip_prefix("/repos/example/demo")
            .ok_or(Error::Invalid)?;
        Ok(match path {
            "/pulls/8" => pr.clone(),
            "/branches/main" => json!({"commit":{"sha":base}}),
            "/pulls/8/files?per_page=100&page=1" => {
                json!([{"filename":"app/src/desk.rs","status":"modified"}])
            }
            _ if path.starts_with("/actions/runs?") && path.contains("event=pull_request") => {
                data.borrow().clone()
            }
            _ if path.starts_with("/actions/runs?") && path.contains("event=push") => {
                json!({"total_count":1,"workflow_runs":[push]})
            }
            _ => return Err(Error::Invalid),
        })
    };
    let permits = Cell::new(0);
    let reviewer = merge_review::Review {
        repo: REPO,
        clock: &at,
        read: &read,
        rules: &|_| Ok(policy.clone()),
        receipts: &|ticket| {
            let fence = ticket == "fence-T";
            if permits.get() < if fence { 1 } else { 2 } {
                return Ok(Value::Null);
            }
            Ok(
                json!({"repo":REPO,"pr":8,"sha":head,"base":"main","base_sha":base,"method":"merge","action":if fence{"isolate_deployment"}else{"merge"},"expires":at()+90}),
            )
        },
    };
    let review = || reviewer.review(8, "merge", "T", None);
    assert_eq!(review()["gaps"], json!(["deployment-fence"]));
    permits.set(1);
    assert_eq!(review()["gaps"], json!(["merge-receipt"]));
    permits.set(2);
    assert_eq!(
        review(),
        json!({"approved":false,"mode":"read-only","gaps":[]})
    );
    data.borrow_mut()["workflow_runs"][0]["pull_requests"][0]["base"]["sha"] = json!(head);
    assert_eq!(review()["gaps"], json!(["checks"]));
    data.replace(json!({"total_count":2,"workflow_runs":[run]}));
    assert_eq!(review()["gaps"], json!(["unverified"]));
    let mut failed = run.clone();
    failed["id"] = json!(6);
    failed["run_attempt"] = json!(2);
    failed["conclusion"] = json!("failure");
    data.replace(json!({"total_count":2,"workflow_runs":[failed,run]}));
    assert_eq!(review()["gaps"], json!(["checks"]));
    assert!(!merge_review::walkthrough(
        &["docs/mcp-rules.md".into()],
        ""
    ));
    Ok(())
}

#[test]
fn incomplete_reference_index_is_unknown_not_a_withdrawal_and_no_rebind_on_replay() -> Result<()> {
    let root = rules::root()?;
    let tmp = Scratch::new()?;
    let dir = &tmp.0;
    let index = "references/README.md";
    let item = "references/items/teamai-cli.md";
    std::fs::create_dir_all(dir.join("references/items"))?;
    for f in [index, item] {
        std::fs::copy(root.join(f), dir.join(f))?;
    }
    let db = store::memory()?;
    db.execute_batch(sources::SCHEMA)?;
    sources::register(&db, "p", "example/demo", "v1", "controlled", "")?;
    let own = json!({"p":"fixture"});
    let observed = json!({"p":{"repo":"example/demo","version":"v1","scope":"controlled","customization":"","owner":"fixture"}});
    assert_eq!(
        sources::audit_consumers(&db, &["p".into()], &own, &observed)?["matched"],
        1
    );
    assert!(sources::audit_consumers(&db, &["other".into()], &own, &observed).is_err());
    let row = json!({"ref":"teamai-cli","point":"订阅","ticket":"T","pr":"P","test":"proof","omitted":""});
    assert!(sources::adopt(&db, dir, "p", "event", &row, false)?);
    let read = || sources::adoption_status(&db, dir, "p").map(|v| v[0].clone());
    assert_eq!(
        read()?["revision"],
        "d93bfb8e99454027a762588cce2b8f4090c22305b7290bfe1c0d6bcecbb2ddc2"
    );
    assert_eq!(read()?["state"], "current");
    std::fs::write(dir.join(index), "missing")?;
    assert_eq!(read()?["state"], "unknown");
    assert!(!sources::adopt(&db, dir, "p", "event", &row, false)?);
    assert!(sources::adopt(&db, dir, "p", "new", &row, false).is_err());
    std::fs::write(dir.join(index), sources::index(dir)?)?;
    let content = std::fs::read_to_string(dir.join(item))?;
    std::fs::write(dir.join(item), format!("{content}不引入额外通道。\n"))?;
    assert_eq!(read()?["state"], "changed");
    std::fs::remove_file(dir.join(item))?;
    assert_eq!(read()?["state"], "unknown");
    std::fs::write(dir.join(index), sources::index(dir)?)?;
    assert_eq!(read()?["state"], "withdrawn");
    Ok(())
}

#[test]
fn refresh_paths_share_one_lock_and_only_a_confirmed_render_starts_cooldown() -> Result<()> {
    struct Renderer(usize, &'static str);
    impl Port for Renderer {
        fn apply(&mut self, key: &str, _: &Action) -> Result<Value> {
            self.0 += 1;
            Ok(json!({"key":key,"state":self.1,"proof":"synthetic"}))
        }
        fn lookup(&mut self, _: &str) -> Result<Value> {
            Ok(Value::Null)
        }
    }
    let folder = Scratch::new()?;
    let name = folder.0.join("generator.lock");
    let db = store::memory()?;
    let host = Host::new(&db, None)?;
    let run = |entry: &str, rev: &str, port: &mut Renderer| -> Result<String> {
        let a = Action::new("p", "render", entry, rev, "offline")?;
        let mut approval = a.expected("holder");
        approval["expires"] = json!(at() + 300);
        let key = a.key();
        host.ticket.replace(json!({"id":key,"receipt":approval}));
        let ops = Ops {
            ticket: &key,
            ..host.ops(&db)
        };
        assert_eq!(ops.execute(&a, port)?, "denied");
        shared::refresh(&ops, &a, &name, port)
    };
    let mut port = Renderer(0, "confirmed");
    let held = std::fs::File::create(&name)?;
    held.try_lock().unwrap();
    assert!(run("console:after-add", "1", &mut port).is_err());
    assert!(run("console:manual", "2", &mut port).is_err());
    assert_eq!(port.0, 0);
    drop(held);
    assert_eq!(run("console:after-add", "1", &mut port)?, "confirmed");
    assert_eq!(run("console:manual", "2", &mut port)?, "cooldown");
    port.1 = "failed";
    assert_eq!(run("console:after-add", "3", &mut port)?, "failed");
    port.1 = "confirmed";
    assert_eq!(run("console:manual", "2", &mut port)?, "confirmed");
    host.now.set(at() + 20);
    port.1 = "unknown";
    assert_eq!(run("console:manual", "4", &mut port)?, "unknown");
    assert_eq!(run("console:after-add", "5", &mut port)?, "blocked");
    host.authorized.set(false);
    assert_eq!(run("console:manual", "6", &mut port)?, "denied");
    assert_eq!(port.0, 4);
    Ok(())
}
