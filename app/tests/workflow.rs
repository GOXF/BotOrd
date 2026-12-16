// Operator-only tests are gated on the `ops` feature; slim builds keep the shared helpers.
#![cfg_attr(not(feature = "ops"), allow(dead_code, unused_imports))]
//! Offline fixtures only: no remote project, real worker, approval or outbound notification.
use runnorm::*;
use rusqlite::Connection;
use serde_json::{json, Value};
use std::collections::BTreeMap;
const NOW: i64 = 1_767_403_800;
fn db() -> Result<Connection> {
    let db = store::memory()?;
    for schema in [
        releases::SCHEMA,
        work::SCHEMA,
        handoff::SCHEMA,
        actions::SCHEMA,
        sources::SCHEMA,
        health::SCHEMA,
        execution::SCHEMA,
    ] {
        db.execute_batch(schema)?;
    }
    #[cfg(feature = "ops")]
    db.execute_batch(scheduling::SCHEMA)?;
    Ok(db)
}
fn task(db: &Connection) -> Result<Value> {
    store::atomic(db, |db| {
        book::ingest(
            db,
            book::Source {
                project: "a",
                event: "new",
                source: "todo:41",
                title: "合成 <任务>",
                legacy: None,
                link: None,
                fields: json!({}),
            },
        )
    })
}
fn load(files: Value) -> Result<Value> {
    let mut seen = json!({});
    for (k, v) in object(&files)? {
        seen[k] = json!(sha(string(v)?));
    }
    Ok(seen)
}
fn provision(db: &Connection, tid: &str) -> Result<Value> {
    let head = rules::package(&rules::root()?, 1)?;
    releases::append(db, &head)?;
    for endpoint in ["pc", "other"] {
        releases::register(db, endpoint, "a", "managed")?;
        releases::assign(db, endpoint, tid, &["workflow".to_string()], "running")?;
    }
    Ok(head)
}
#[test]
fn trusted_snapshot_requires_receipt_load_and_digest_not_just_push() -> Result<()> {
    let db = db()?;
    rules::validate_catalog()?;
    let mut head = provision(&db, "T")?;
    let w = work::Work {
        db: &db,
        project: "a",
        task: "T",
    };
    let lease = w.start("pc", "one", NOW, Some("fixture"))?;
    let (version, _) = w.handoff()?;
    assert_eq!(w.check("one", lease, &version, NOW, true)?["ok"], false);
    assert!(releases::sync(&db, "pc", NOW, "push", |_| Ok(json!({"seq":1}))).is_err());
    assert_eq!(list(&releases::sweep(&db, NOW)?["pc"])?.len(), 27);
    assert!(releases::acknowledge(&db, "pc", 1, "verified", NOW, false).is_err());
    assert!(!releases::load_and_verify(&db, "pc", NOW, true, |_| Ok(
        json!({})
    ))?);
    assert!(!releases::load_and_verify(
        &db,
        "pc",
        NOW,
        true,
        |_| panic!("do not silently retry")
    )?);
    assert!(releases::load_and_verify(&db, "pc", NOW, false, load)?);
    assert_eq!(w.check("one", lease, &version, NOW, true)?["ok"], true);
    assert_eq!(
        w.tick("one", lease, &version, NOW + 3600)?["due"],
        json!([NOW + 1800, NOW + 3600])
    );
    assert_eq!(
        w.tick("one", lease, &version, NOW + 3600)?["due"],
        json!([])
    );
    head["seq"] = json!(2);
    head["entries"]["workflow"]["text"] = json!("改版");
    assert!(releases::append(&db, &head).is_err());
    head["entries"]["workflow"]["sha256"] = json!(sha("改版"));
    releases::append(&db, &head)?;
    assert_eq!(
        w.check("one", lease, &version, NOW + 3601, true)?["ok"],
        false
    );
    assert_eq!(
        releases::sync(&db, "pc", NOW + 3602, "resume", |h| Ok(h.clone()))?,
        ["workflow"]
    );
    assert!(releases::acknowledge(&db, "pc", 1, "loaded", NOW + 3603, false).is_err());
    assert!(!releases::load_and_verify(
        &db,
        "pc",
        NOW + 3603,
        false,
        |files| {
            releases::restore(&db, 1, 3)?;
            releases::sweep(&db, NOW + 3604)?;
            load(files)
        }
    )?);
    assert!(releases::load_and_verify(
        &db,
        "pc",
        NOW + 3605,
        true,
        load
    )?);
    assert_eq!(
        w.check("one", lease, &version, NOW + 3606, true)?["ok"],
        true
    );
    let next = w.take("one", lease, "two", "other")?;
    assert_eq!(
        w.check("one", lease, &version, NOW + 3607, true)?["ok"],
        false
    );
    assert!(w.finish("one", lease).is_err());
    w.finish("two", next)?;
    assert_eq!(
        w.tick("two", next, &version, NOW + 7200)?["state"],
        "stopped"
    );
    releases::disable(&db, "workflow")?;
    assert!(releases::read(&db, "pc")?["entries"]
        .get("workflow")
        .is_none());
    releases::revoke(&db, "pc")?;
    assert!(releases::read(&db, "pc").is_err());
    Ok(())
}
#[test]
fn all_handoffs_bind_permissions_holder_revision_and_independent_review() -> Result<()> {
    let db = db()?;
    let t = task(&db)?;
    let tid = string(&t["id"])?;
    provision(&db, tid)?;
    let w = work::Work {
        db: &db,
        project: "a",
        task: tid,
    };
    let token = w.start("pc", "one", NOW, None)?;
    let inbox = handoff::Intake {
        db: &db,
        project: "a",
        principal: "one",
    };
    assert!(inbox.issue(tid, "cli", NOW).is_err());
    inbox.grant(true, true, true)?;
    for kind in handoff::KINDS {
        let p = inbox.issue(tid, kind, NOW)?;
        let view = handoff::display(&p)?;
        if kind == "browser" {
            assert!(string(&view)?.contains("&lt;任务&gt;"));
        }
        let mut pieces = handoff::split_packet(&p, 26)?;
        pieces.reverse();
        assert_eq!(handoff::assemble(&pieces)?, p);
        pieces[0]["part"] = json!("tampered");
        assert!(handoff::assemble(&pieces).is_err());
        let mut wrong = p.clone();
        wrong["kind"] = json!("invalid");
        assert!(inbox.submit(&wrong, "proof", NOW).is_err());
        assert_eq!(inbox.submit(&p, "proof", NOW)?["replay"], false);
        assert_eq!(inbox.submit(&p, "proof", NOW)?["replay"], true);
        assert!(inbox.submit(&p, "conflict", NOW).is_err());
        assert!(inbox.review(&p, "one", NOW, |_, _, _| true).is_err());
        assert!(
            inbox.review(&p, "reviewer", NOW, |task, proof, v| task == tid
                && proof == "proof"
                && v == p["version"])?
        );
        assert!(inbox.submit(&p, "proof", NOW + 86400).is_err());
    }
    assert!(handoff::reviewed_tasks(&db, "a", "pc")?.contains(tid));
    let p = inbox.issue(tid, "cli", NOW)?;
    inbox.grant(true, false, true)?;
    assert!(inbox.submit(&p, "proof", NOW).is_err());
    assert!(inbox.issue(tid, "file", NOW).is_err());
    assert!(handoff::reviewed_tasks(&db, "a", "pc")?.is_empty());
    let p = inbox.issue(tid, "chat", NOW)?;
    w.take("one", token, "two", "other")?;
    assert!(inbox.submit(&p, "proof", NOW).is_err());
    assert_eq!(
        inbox
            .routes(false, "/__tasks/brief", "GET", &json!({"task":tid}), NOW)
            .unwrap()
            .0,
        401
    );
    Ok(())
}
#[test]
fn references_and_consumers_use_public_objects_not_live_repositories() -> Result<()> {
    let root = rules::root()?;
    let db = db()?;
    let history = sources::historical()?;
    let library = sources::library(&root)?;
    assert_eq!(object(&history)?.len(), 28);
    let hits = sources::search(&root, "", "", 50)?;
    assert_eq!(list(&hits)?.len(), object(&library)?.len());
    assert!(!list(&hits)?.is_empty());
    let fields = json!({"a":{"repo":"example/project","owner":"fixture","version":"v1","scope":"limited","customization":""}});
    assert_eq!(
        sources::consumer_report(&["a".into()], &fields, &fields)?["matched"],
        1
    );
    sources::register(&db, "a", "example/project", "v1", "limited", "")?;
    let r = json!({"ref":hits[0]["slug"],"ticket":"T","point":"分类","pr":"P","test":"fixture","omitted":""});
    assert!(sources::adopt(&db, &root, "a", "adopt", &r, false)?);
    assert!(!sources::adopt(&db, &root, "a", "adopt", &r, false)?);
    assert_eq!(sources::adoption_status(&db, &root, "a")?.len(), 1);
    let mut offline = r.clone();
    offline["ref"] = json!("opening-short");
    assert!(sources::adopt(&db, &root, "a", "offline", &offline, true)?);
    let statuses = sources::adoption_status(&db, &root, "a")?;
    let snapshot = statuses
        .iter()
        .find(|s| s["ref"] == "opening-short")
        .unwrap();
    assert_eq!(snapshot["state"], "unknown");
    assert_eq!(snapshot["version"], "templates/OPENING-SHORT.md");
    Ok(())
}
fn machine() -> Value {
    json!({"name":"ci","os":"linux","arch":"x64","projects":["a","b"],"kind":"ci","max_heavy":2})
}
fn fixture() -> (Value, Value, Value) {
    let job = json!({"repo":"a","created":NOW-60,"private":true,"status":"queued","labels":["self-hosted","goxf-any","linux"],"url":"https://example.invalid/a/actions/runs/21/job/41"});
    let snap =
        json!({"jobs":[job],"machines":[{"name":"ci","ok":true}],"at":NOW,"repos":["a"],"err":""});
    let probes = json!({"ci":{"name":"ci","ONLINE":1,"CORES":8,"LOAD":2,"MEM":8,"DISK":4,"TMP":2,"BUSY":0,"ARCH":"x86_64","at":NOW,"source":"agent"}});
    let policy = json!({"a":{"memory":3,"peak":1,"reserve":2,"disk":2,"tmp":1}});
    (snap, probes, policy)
}
#[cfg(feature = "ops")]
#[test]
fn shadow_capacity_debits_reservations_but_never_authorizes_dispatch() -> Result<()> {
    let db = db()?;
    let (raw, probes, policy) = fixture();
    let compare = |raw: &Value, probes: &Value, now| {
        scheduling::compare(
            &db,
            &scheduling::collect(raw, probes),
            &[machine()],
            &policy,
            now,
            &BTreeMap::new(),
        )
    };
    for (field, bad) in [
        ("MEM", json!(5)),
        ("MEM", json!("8")),
        ("BUSY", Value::Null),
        ("TMP", json!(0)),
        ("LOAD", json!(8)),
        ("ONLINE", json!(0)),
    ] {
        let mut p = probes.clone();
        p["ci"][field] = bad;
        assert!(
            compare(&raw, &p, NOW)?["choices"][0]["suggested"].is_null(),
            "{field}"
        );
    }
    assert_eq!(compare(&raw, &probes, NOW + 301)?["state"], "unknown");
    assert_eq!(
        compare(&raw, &probes, NOW)?["choices"][0]["suggested"],
        "ci"
    );
    assert_eq!(
        compare(&raw, &probes, NOW)?["choices"][0]["reason"],
        "已有预留"
    );
    assert_eq!(
        compare(&raw, &probes, NOW + 60)?["choices"][0]["generation"],
        2
    );
    assert!(!scheduling::release(&db, "a", 41, 1)?);
    assert!(scheduling::release(&db, "a", 41, 2)?);
    let labels = json!(["self-hosted", "linux", "x64"]);
    let probe = json!({"READY":1,"tmp_mb":512});
    assert_eq!(
        agent::eligibility(&[machine()], "ci", ("linux", "x64"), &labels, &probe),
        "eligible"
    );
    assert_eq!(
        agent::eligibility(
            &[machine(), machine()],
            "ci",
            ("linux", "x64"),
            &labels,
            &probe
        ),
        "disabled-or-unknown"
    );
    assert_eq!(
        agent::eligibility(&[machine()], "ci", ("windows", "x64"), &labels, &probe),
        "platform-mismatch"
    );
    Ok(())
}
#[test]
fn observation_distinguishes_approval_stale_loop_and_pressure() -> Result<()> {
    let db = db()?;
    let ci = json!({"at":NOW,"sched":{"at":NOW}});
    let mut signals = json!({"heartbeat":NOW,"executor":NOW,"progress":NOW-901,"pressure":false,"computing":false,"changed":true});
    for (worker, input, reason) in [
        ("loop", json!({"at":NOW,"sched":{"at":NOW-181}}), "loop"),
        ("old", json!({"at":NOW-301,"sched":{"at":NOW}}), "stale"),
    ] {
        let report = health::check(&db, "a", worker, &input, &signals, NOW, 2)?;
        assert_eq!(report["reason"], reason);
        assert_eq!(
            health::dispatch_limit(&db, "a", worker, NOW, None)?,
            Some(0)
        );
        assert_eq!(
            health::check(&db, "a", worker, &input, &signals, NOW, 2)?,
            report
        );
    }
    signals["approval"] = json!("PR 12");
    signals["remind"] = json!(NOW + 60);
    let wait = health::check(&db, "a", "ci", &ci, &signals, NOW, 2)?;
    assert_eq!(wait["reason"], "approval");
    assert_eq!(wait["next"], NOW + 60);
    assert_eq!(
        health::dispatch_limit(&db, "a", "ci", NOW + 60, None)?,
        Some(0)
    );
    signals["pressure"] = json!(true);
    assert_eq!(
        health::check(&db, "a", "pressure", &ci, &signals, NOW, 2)?["limit"],
        0
    );
    Ok(())
}
#[test]
fn release_requires_matching_attempt_terminal_state_and_exit_proof() -> Result<()> {
    let db = db()?;
    let t = task(&db)?;
    let claim = store::atomic(&db, |db| {
        book::apply(
            db,
            &t,
            book::Change {
                event: "lease",
                action: "claim",
                actor: "owner",
                now: NOW,
                until: Some(NOW + 3600),
                changes: json!({}),
                confirm: false,
                evidence: None,
                keep_previews: false,
            },
        )
    })?;
    let run = execution::Run::from_claim(&claim, 41, "ci")?;
    let link = "https://github.com/example/demo/actions/runs/21/job/41";
    assert!(run.register(&db, link, NOW, None, NOW, || false).is_err());
    run.register(&db, link, NOW, None, NOW, || true)?;
    let mut receipt = json!({"run":run,"at":NOW,"state":"running","proof":"receipt"});
    assert!(!run.release(&db, &receipt, || panic!("not terminal"), || NOW, &|| true)?);
    receipt["state"] = json!("cancelled");
    let mut exit = json!({"run":run,"exited":true,"proof":"exit"});
    exit["run"]["generation"] = json!(9);
    assert!(!run.release(&db, &receipt, || Ok(exit.clone()), || NOW, &|| true)?);
    exit["run"] = json!(run);
    assert!(run.release(&db, &receipt, || Ok(exit), || NOW, &|| true)?);
    assert!(run.observe(&db, &receipt, NOW, &|| true)?.is_none());
    Ok(())
}

#[cfg(feature = "ops")]
#[test]
fn original_console_reports_real_stages_and_escapes_every_untrusted_field() -> Result<()> {
    let db = db()?;
    let rows = |db: &Connection| console::receipts(db, "a", &["pc", "<unknown>"]);
    assert_eq!(rows(&db)?[0]["reason"], "未登记");
    provision(&db, "<task>")?;
    let work = work::Work {
        db: &db,
        project: "a",
        task: "<task>",
    };
    work.start("pc", "one", NOW, None)?;
    releases::register(&db, "private", "b", "managed")?;
    releases::sweep(&db, NOW)?;
    let status = |db: &Connection| -> Result<Value> {
        Ok(rows(db)?
            .into_iter()
            .find(|r| r["endpoint"] == "pc")
            .unwrap()["reason"]
            .clone())
    };
    assert_eq!(status(&db)?, "已送达 · 加载未知");
    releases::acknowledge(&db, "pc", 1, "loaded", NOW + 1, false)?;
    assert_eq!(status(&db)?, "已加载 · 待验证");
    releases::acknowledge(&db, "pc", 1, "verified", NOW + 2, false)?;
    let html = console::receipt_panel(&rows(&db)?)?;
    assert!(
        html.contains("验证通过")
            && html.contains("无通道")
            && html.contains("&lt;task&gt;")
            && html.contains("&lt;unknown&gt;")
    );
    assert!(!html.contains("private") && !html.contains("<task>"));
    releases::disable(&db, "workflow")?;
    assert_eq!(status(&db)?, "适用规则已停用");
    releases::revoke(&db, "pc")?;
    assert_eq!(status(&db)?, "已撤权");
    let health = console::health_panel(&[
        json!({"worker":"<tag>","reason":"approval","approval":"<tag>","checked":NOW,"remind":NOW-1}),
    ]);
    let shadow = console::shadow_panel(
        &json!({"choices":[{"job":1,"repo":"<tag>","reasons":{"<tag>":"bad"}}],"state":"unknown"}),
    )?;
    let run = console::run_panel(&[
        json!({"project":"<tag>","state":"queued","url":"javascript:bad","proof":"private"}),
    ]);
    assert!(
        health.contains("提醒已到期")
            && shadow.contains("暂停建议")
            && run.contains("保留")
            && !run.contains("href=")
    );
    for panel in [health, shadow, run] {
        assert!(
            panel.contains("&lt;tag&gt;") && !panel.contains("<tag>") && !panel.contains("private")
        );
    }
    Ok(())
}

#[cfg(feature = "ops")]
#[test]
fn windows_peak_must_stay_strictly_below_eighty_even_when_configuration_is_wrong() {
    let mut m = json!({"name":"w","kind":"prod","os":"windows","arch":"x64","peak_cpu_pct":5,"peak_mem_pct":10});
    let probe = json!({"READY":1,"BASH":2,"CPU":74,"MEM":69,"RUNNERS":0,"tmp_mb":1});
    let reason = |m: &Value, p: &Value| {
        agent::eligibility(
            std::slice::from_ref(m),
            "w",
            ("windows", "x64"),
            &json!(["self-hosted", "goxf-win"]),
            p,
        )
    };
    assert_eq!(reason(&m, &probe), "eligible");
    for (k, x) in [("CPU", 75), ("MEM", 70), ("RUNNERS", 1), ("CPU", -1)] {
        let mut bad = probe.clone();
        bad[k] = json!(x);
        assert_eq!(reason(&m, &bad), "production-budget");
    }
    for gate in [json!(81), json!("80"), Value::Null, json!(0)] {
        m["gate"] = gate;
        assert_eq!(reason(&m, &probe), "production-budget");
    }
}
