use botord::*;
use rusqlite::Connection;
use serde_json::{json, Value};
use std::fs;
mod common;
use common::Scratch;

fn at(wall: &str) -> i64 {
    reminders::occurrence(wall, ZONE, "once", 0).unwrap()
}
fn add(db: &mut Connection, title: &str, rev: i64, t: i64) -> Result<String> {
    desk::post(
        db,
        "__tasks/add",
        &json!({"text":title,"group":"","q":2,"due":"2026-12-20","remind":"2026-12-16T09:00"}),
        Some(rev),
        t,
    )?;
    Ok(string(&desk::read(db, "", t)?["tasks"][0]["id"])?.into())
}
#[test]
fn transactional_editor_ids_reopen_and_no_script_injection() -> Result<()> {
    let dir = Scratch::new()?;
    let path = dir.0.join("test.db");
    let now = at("2026-12-14T23:59");
    let mut db = store::open(&path)?;
    let title = "测试 </script> @@DAY@@ & 引号";
    let key = add(&mut db, title, 0, now)?;
    let first = desk::read(&mut db, "", now)?;
    let html = ui::render(&ui::console()?, &first, now)?;
    assert!(!html.contains(title));
    assert!(html.contains(r"\u003c/script> @@DAY@@"));
    assert_eq!(key.len(), 20);
    assert!(matches!(add(&mut db, "旧窗口", 0, now), Err(Error::Stale)));
    assert!(matches!(add(&mut db, title, 1, now), Err(Error::Review)));
    let mut s = first["state"].clone();
    s["due"][&key] = json!("2026-12-22");
    s["edits"][&key] = json!("改名");
    s["qset"][&key] = json!(1);
    let save = desk::post(&mut db, "__tasks/state", &s, Some(1), now)?;
    assert_eq!(save["updated"][&key], "2026-12-14 23:59");
    drop(db);
    let mut db = store::open(&path)?;
    let again = desk::read(&mut db, "", now)?;
    assert_eq!(again["state"], s);
    assert_eq!(again["tasks"][0]["due"], "2026-12-20");
    assert_eq!(again["schedules"][&key][0]["at"], "2026-12-16T09:00");
    s["done"][&key] = json!("2026-12-14 23:58");
    desk::post(&mut db, "__tasks/state", &s, Some(2), now)?;
    let done = desk::read(&mut db, "", now)?;
    assert_eq!(done["state"]["done"][&key], "2026-12-14 23:59");
    assert_eq!(done["schedules"], json!({}));
    let mut open = done["state"].clone();
    open["done"] = json!({});
    desk::post(&mut db, "__tasks/state", &open, Some(3), now + 60)?;
    assert_eq!(desk::read(&mut db, "", now + 60)?["schedules"], json!({}));
    let history = desk::post(
        &mut db,
        "__tasks/history",
        &json!({"id":key}),
        Some(4),
        now + 60,
    )?;
    assert_eq!(history["view"]["rows"][0]["changes"], json!(["取消完成"]));
    assert!(!history.to_string().contains("evidence"));
    Ok(())
}
#[test]
fn refuse_other_damaged_and_linked_databases_without_reset() -> Result<()> {
    let dir = Scratch::new()?;
    let path = dir.0.join("test.db");
    let db = Connection::open(&path)?;
    db.execute_batch("CREATE TABLE foreign_rows(x);INSERT INTO foreign_rows VALUES('keep');")?;
    drop(db);
    let orig = fs::read(&path)?;
    assert!(store::open(&path).is_err());
    assert_eq!(orig, fs::read(&path)?);
    let bad = dir.0.join("broken.db");
    let mut db = store::open(&bad)?;
    let now = at("2026-12-15T07:00");
    let key = add(&mut db, "保留原记录", 0, now)?;
    db.execute("DELETE FROM task_events", [])?;
    assert!(desk::post(&mut db, "__tasks/history", &json!({"id":key}), Some(1), now).is_err());
    drop(db);
    let bytes = fs::read(&bad)?;
    assert!(store::open(&bad).is_err());
    assert_eq!(fs::read(&bad)?, bytes);
    let alias = dir.0.join("alias.db");
    fs::hard_link(&path, &alias)?;
    assert!(store::regular(&alias).is_err());
    Ok(())
}
#[test]
fn simultaneous_writers_only_one_wins() -> Result<()> {
    let dir = Scratch::new()?;
    let path = dir.0.join("writers.db");
    let a = store::open(&path)?;
    let b = store::open(&path)?;
    let barrier = std::sync::Arc::new(std::sync::Barrier::new(2));
    let threads = [a, b]
        .into_iter()
        .enumerate()
        .map(|(n, mut db)| {
            let start = barrier.clone();
            std::thread::spawn(move || {
                start.wait();
                add(&mut db, &format!("窗口{n}"), 0, 1_800_000_000)
            })
        })
        .collect::<Vec<_>>();
    let result = threads
        .into_iter()
        .map(|t| t.join().unwrap())
        .collect::<Vec<_>>();
    assert_eq!(result.iter().filter(|r| r.is_ok()).count(), 1);
    assert_eq!(
        result
            .iter()
            .filter(|r| matches!(r, Err(Error::Stale)))
            .count(),
        1
    );
    assert_eq!(book::all(&store::open(&path)?, PROJECT)?.len(), 1);
    Ok(())
}
#[test]
fn plans_are_not_deadlines_and_drafts_are_read_only() -> Result<()> {
    let mut db = store::memory()?;
    let now = at("2026-12-14T23:59");
    let a = add(&mut db, "等待资料", 0, now)?;
    let b = add(&mut db, "整理材料", 1, now)?;
    let save = |db: &mut Connection, d: Value, r| desk::post(db, "__tasks/plan", &d, Some(r), now);
    save(
        &mut db,
        json!({"id":b,"action":"save","fields":{"minutes":20,"project_label":"甲"}}),
        2,
    )?;
    save(
        &mut db,
        json!({"id":a,"action":"save","fields":{"owner":"组长","minutes":35,"depends":[b],"priority":1,"commitment":"交付"}}),
        3,
    )?;
    for fields in [
        json!({"depends":[a]}),
        json!({"depends":[b]}),
        json!({"priority":5}),
        json!({"minutes":true}),
        json!({"due":"2027-01-01"}),
    ] {
        assert!(save(&mut db, json!({"id":b,"action":"save","fields":fields}), 4).is_err());
    }
    let before = desk::read(&mut db, "", now)?;
    let view = desk::post(
        &mut db,
        "__tasks/draft",
        &json!({"capacity":15}),
        Some(4),
        now,
    )?;
    assert_eq!(desk::read(&mut db, "", now)?, before);
    let rows = &view["view"]["rows"];
    assert_eq!(rows[0]["id"], a);
    assert_eq!(rows[0]["block"], "依赖未完成");
    assert_eq!(rows[1]["reason"], "容量不足");
    assert_eq!(rows[1]["suggest"], "2026-12-15");
    assert_eq!(rows[0]["reminders"][0]["state"], "unarranged");
    save(
        &mut db,
        json!({"id":a,"action":"confirm","plan":"2026-12-14"}),
        4,
    )?;
    assert!(save(
        &mut db,
        json!({"id":a,"action":"confirm","plan":"2026-12-18"}),
        5
    )
    .is_err());
    assert!(save(
        &mut db,
        json!({"id":a,"action":"save","plan":"2026-12-18"}),
        5
    )
    .is_err());
    let next = desk::post(&mut db, "__tasks/draft", &json!({}), Some(5), now + 60)?;
    assert_eq!(next["view"]["rows"][0]["deviation"], true);
    assert_eq!(next["view"]["rows"][0]["prior"], "2026-12-14");
    assert!(matches!(
        desk::post(
            &mut db,
            "__tasks/capacity",
            &json!({"day":"2026-12-14","capacity":90}),
            Some(5),
            now + 60
        ),
        Err(Error::Stale)
    ));
    save(
        &mut db,
        json!({"id":a,"action":"confirm","plan":"2026-12-18","reason":"等资料"}),
        5,
    )?;
    let review = desk::post(
        &mut db,
        "__tasks/review",
        &json!({"day":"2026-12-14"}),
        Some(6),
        now + 60,
    )?;
    assert_eq!(review["view"]["rows"][0]["deferred"], "等资料");
    assert_eq!(review["view"]["rows"][0]["moved"], "已改至 2026-12-18");
    Ok(())
}
#[test]
fn reminders_dst_elapsed_pause_later_and_duplicates() -> Result<()> {
    let mut db = store::memory()?;
    let now = at("2026-12-17T10:00");
    let id = add(&mut db, "时区", 0, now)?;
    let adjust = |db: &mut Connection, r, action: &str, revision| {
        desk::post(
            db,
            "__tasks/reminder",
            &json!({"id":id,"action":action,"name":"local:2026-12-16T09:00","revision":revision}),
            Some(r),
            now,
        )
    };
    let pause = adjust(&mut db, 1, "pause", 1)?;
    assert_eq!(pause["remind"], json!([]));
    assert!(adjust(&mut db, 2, "resume", 2).is_err());
    assert!(matches!(adjust(&mut db, 2, "later", 1), Err(Error::Stale)));
    let resumed = adjust(&mut db, 2, "resume_later", 2)?;
    assert_eq!(resumed["remind"], json!(["2026-12-17T10:10"]));
    assert_eq!(
        adjust(&mut db, 3, "later", 3)?["remind"],
        json!(["2026-12-17T10:20"])
    );
    assert_eq!(adjust(&mut db, 4, "cancel", 4)?["schedules"], json!({}));
    let cycle = json!({"id":id,"action":"repeat","period":"daily","local":"2026-03-07T02:30","zone":"America/New_York"});
    let result = desk::post(
        &mut db,
        "__tasks/reminder",
        &cycle,
        Some(5),
        at("2026-03-08T09:00"),
    )?;
    assert_eq!(result["schedules"][&id][0]["at"], "2026-03-08T15:30");
    assert!(desk::post(&mut db, "__tasks/reminder", &cycle, Some(6), now).is_err());
    assert_eq!(
        db.query_row("SELECT count(*) FROM slots", [], |r| r.get::<_, i64>(0))?,
        0
    );
    Ok(())
}
#[test]
fn privacy_review_and_adoption_are_separate() -> Result<()> {
    let mut db = store::memory()?;
    let now = at("2026-12-14T23:59");
    let key = add(&mut db, "要复核的任务", 0, now)?;
    let day = "2026-12-14";
    let personal = json!({"date":day,"slot":"09:00","a":"私人内容 </script>"});
    desk::post(&mut db, "__life/reflect", &personal, Some(1), now)?;
    let note = desk::read(&mut db, "__life/reflect", now)?;
    assert_eq!(note["reflect"][day]["09:00"]["a"], personal["a"]);
    assert_eq!(
        desk::read(&mut db, "__life/reflect", now + 7 * 86400)?["reflect"],
        json!({})
    );
    let marker = json!({"id":key,"day":day,"marker":"遗漏"});
    desk::post(&mut db, "__tasks/reflect", &marker, Some(2), now)?;
    let view = desk::post(&mut db, "__tasks/review", &json!({"day":day}), Some(3), now)?;
    assert!(!view.to_string().contains("私人内容"));
    let row = &view["view"]["rows"][0];
    assert_eq!(row["facts"], json!(["有明确遗漏"]));
    assert_eq!(row["delivered"], false);
    let accept = json!({"day":day,"suggestion":row["suggestion"],"confirm":true});
    for rev in 3..=4 {
        desk::post(&mut db, "__tasks/reflect", &accept, Some(rev), now)?;
    }
    desk::post(
        &mut db,
        "__tasks/reflect",
        &json!({"id":key,"day":day,"marker":"纠正"}),
        Some(5),
        now,
    )?;
    let updated = desk::post(&mut db, "__tasks/review", &json!({"day":day}), Some(6), now)?;
    assert_eq!(updated["view"]["rows"][0]["new_reasons"], true);
    assert_eq!(updated["view"]["rows"][0]["suggestion"], row["suggestion"]);
    let snap = desk::read(&mut db, "", now)?;
    assert_eq!(list(&snap["tasks"])?.len(), 2);
    assert!(!snap.to_string().contains("私人内容"));
    assert_eq!(
        snap["plans"][string(&updated["view"]["rows"][0]["adopted"])?]["plan"],
        "2026-12-15"
    );
    Ok(())
}
#[test]
fn subscription_scope_overnight_and_stale_writes() -> Result<()> {
    let mut db = store::memory()?;
    let endpoint = "__tasks/notifications";
    let now = at("2026-12-14T22:00");
    let mut cfg = desk::read(&mut db, endpoint, now)?["settings"].clone();
    cfg["routes"]["ci"] = json!("off");
    cfg["quiet"] = json!(["22:00", "07:00"]);
    let saved = desk::post(&mut db, endpoint, &cfg, None, now)?;
    assert_eq!(saved["history"], json!([]));
    assert_eq!(saved["quiet_now"], true);
    assert_eq!(
        desk::read(&mut db, endpoint, now + 9 * 3600)?["quiet_now"],
        false
    );
    assert!(matches!(
        desk::post(&mut db, endpoint, &cfg, None, now),
        Err(Error::Stale)
    ));
    assert_eq!(desk::read(&mut db, "", now)?["revision"], 0);
    assert_eq!(
        notifications::hold(&cfg, "ci:7", "default", now)?,
        Some("disabled")
    );
    cfg["quiet"] = json!(["09:00", "09:00"]);
    cfg["revision"] = json!(1);
    assert!(desk::post(&mut db, endpoint, &cfg, None, now).is_err());
    Ok(())
}
#[test]
fn bad_inputs_are_atomic_and_bounded() -> Result<()> {
    let mut db = store::memory()?;
    let now = at("2026-12-14T23:59");
    let k = add(&mut db, "事务", 0, now)?;
    let before = desk::read(&mut db, "", now)?;
    for (name, v) in [
        ("due", json!("2026-02-29")),
        ("qset", json!(true)),
        ("assign", json!("missing")),
        ("remind", json!(["2032-01-02T10:00", "2032-01-02T10:00"])),
        ("edits", json!("x".repeat(1001))),
        ("done", json!("2026-01-01T00:00")),
    ] {
        let mut s = before["state"].clone();
        s[name][&k] = v;
        assert!(desk::post(&mut db, "__tasks/state", &s, Some(1), now).is_err());
    }
    assert!(parse_json(br#"{"x":{"q":2,"q":3}}"#).is_err());
    assert!(parse_json(br#"{"group":"a","\u0067roup":"b"}"#).is_err());
    assert_eq!(desk::read(&mut db, "", now)?, before);
    Ok(())
}
#[test]
fn preview_dashboard_and_versioned_sheet_are_intact() -> Result<()> {
    let template = ui::preview()?;
    // The preview carries its own styles too; the embedded theme is the block with the fonts.
    let css = template
        .split("<style>")
        .skip(1)
        .filter_map(|s| s.split_once("</style>").map(|x| x.0))
        .find(|c| c.contains("data:font/woff2;base64,"))
        .unwrap();
    assert_eq!(sha(css), ui::STYLE_ID);
    assert_eq!(css.matches("data:font/woff2;base64,").count(), 2);
    assert_eq!(template.matches("<section id=\"").count(), 17);
    assert_eq!(template.matches("class=\"q q").count(), 4);
    assert_eq!(template.matches("data-ref=").count(), 28);
    assert_eq!(
        sha(ui::trial()?),
        "ad33fc59f99180b7132e3181857ee7a8b5b76b74ad19466ce7be03be550dcd8c"
    );
    let answers = (0..10)
        .map(|i| json!([i, 10000, 2, i, i]))
        .collect::<Vec<_>>();
    let mut result = json!({"page":ui::TRIAL_ID,"answers":answers});
    assert_eq!(ui::grade(&result, ui::TRIAL_ID)?["passed"], 10);
    result["answers"][1][0] = json!(0);
    assert!(ui::grade(&result, ui::TRIAL_ID).is_err());
    Ok(())
}
#[test]
fn interrupted_receipt_is_read_not_replayed() -> Result<()> {
    let report = demo::replay()?;
    assert_eq!(report["delayed_sent"], 1);
    assert_eq!(report["receipt_reads"], 1);
    assert_eq!(report["unauthorized_writes"], 0);
    assert_eq!(report["real_notifications"], 0);
    Ok(())
}

#[test]
fn shared_address_requires_the_password() -> Result<()> {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use std::io::{Read, Write};
    let rt = tokio::runtime::Runtime::new()?;
    let listener = rt.block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))?;
    let host = listener.local_addr()?.to_string();
    let access = botord::access::Access::new("correct horse battery")?;
    let app = server::Desktop::shared(
        store::memory()?,
        host.clone(),
        access,
        botord::access::Sessions::default(),
        botord::rows::Rows::new(None, None),
    )?;
    rt.spawn(app.serve(listener));
    let send = |raw: String| -> Result<String> {
        let mut s = std::net::TcpStream::connect(&host)?;
        s.write_all(raw.as_bytes())?;
        let mut out = String::new();
        s.read_to_string(&mut out)?;
        Ok(out)
    };
    const H: &str = "Host: app.example\r\n";
    let get = |path: &str, extra: &str| {
        send(format!(
            "GET {path} HTTP/1.1\r\n{H}{extra}Connection: close\r\n\r\n"
        ))
    };
    let post = |path: &str, origin: &str, extra: &str, ctype: &str, body: &str| {
        send(format!(
            "POST {path} HTTP/1.1\r\n{H}Origin: {origin}\r\n{extra}Content-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        ))
    };
    // Signed out: the page sends the browser to the login form; the API refuses.
    let out = get("/", "")?;
    assert!(
        out.starts_with("HTTP/1.1 303") && out.contains("location: login"),
        "{out}"
    );
    assert!(get("/__tasks/state", "")?.starts_with("HTTP/1.1 401"));
    assert!(get("/login", "")?.contains("访问密码"));
    // Wrong password goes back with an error; cross-site posts are refused.
    let form = "application/x-www-form-urlencoded";
    let out = post(
        "/__login",
        "https://app.example",
        "",
        form,
        "password=nope-nope-nope",
    )?;
    assert!(out.contains("location: login?e=1"), "{out}");
    assert!(get("/login?e=1", "")?.contains("密码不对"));
    assert!(post(
        "/__login",
        "https://evil.example",
        "",
        form,
        "password=correct+horse+battery"
    )?
    .starts_with("HTTP/1.1 403"));
    // A form post with `Origin: null` counts only when the browser says it is same-origin.
    assert!(post(
        "/__login",
        "null",
        "",
        form,
        "password=correct+horse+battery"
    )?
    .starts_with("HTTP/1.1 403"));
    let out = post(
        "/__login",
        "null",
        "Sec-Fetch-Site: same-origin\r\n",
        form,
        "password=correct+horse+battery",
    )?;
    assert!(out.contains("location: ./"), "{out}");
    // Right password: a session cookie, then the workbench.
    let out = post(
        "/__login",
        "https://app.example",
        "X-Forwarded-Proto: https\r\n",
        form,
        "password=correct+horse+battery",
    )?;
    assert!(
        out.starts_with("HTTP/1.1 303") && out.contains("location: ./"),
        "{out}"
    );
    let set = out
        .lines()
        .find_map(|l| l.strip_prefix("set-cookie: "))
        .expect("session cookie");
    assert!(set.contains("HttpOnly") && set.contains("Secure") && set.contains("SameSite=Strict"));
    let cookie = format!("Cookie: {}\r\n", set.split(';').next().unwrap_or_default());
    // The seven-centre workbench is the only page; the removed `classic` address sends old bookmarks there.
    let new = get("/", &cookie)?;
    assert!(
        new.starts_with("HTTP/1.1 200"),
        "{}",
        &new[..new.len().min(300)]
    );
    assert!(
        new.contains("AI 协作中心") && !new.contains("href=\"classic\"") && !new.contains("@@")
    );
    let old = get("/classic", &cookie)?;
    assert!(
        old.starts_with("HTTP/1.1 303") && old.contains("location: ./"),
        "{old}"
    );
    // Scripts may still use HTTP Basic.
    let basic = format!(
        "Authorization: Basic {}\r\n",
        STANDARD.encode("u:correct horse battery")
    );
    assert!(get("/__tasks/state", &basic)?.starts_with("HTTP/1.1 200"));
    // Exit from another origin is refused; from the page it signs out and keeps serving.
    let json_type = "application/json";
    assert!(
        post("/__exit", "https://evil.example", &cookie, json_type, "{}")?
            .starts_with("HTTP/1.1 403")
    );
    let out = post("/__exit", "https://app.example", &cookie, json_type, "{}")?;
    assert!(
        out.starts_with("HTTP/1.1 200") && out.contains("Max-Age=0"),
        "{out}"
    );
    assert!(get("/", &cookie)?.starts_with("HTTP/1.1 303"));
    assert!(get("/login", "")?.starts_with("HTTP/1.1 200"));
    Ok(())
}

#[test]
fn rows_bundle_and_prefs_need_sign_in() -> Result<()> {
    use std::io::{Read, Write};
    let dir = Scratch::new()?;
    let web = dir.0.join("web");
    fs::create_dir_all(web.join("assets"))?;
    fs::write(
        web.join("index.html"),
        "<!doctype html><div id=root>BotRows</div>",
    )?;
    fs::write(web.join("assets/app-1a2b.js"), "console.log(1)")?;
    fs::write(dir.0.join("secret.txt"), "outside")?;
    let rt = tokio::runtime::Runtime::new()?;
    let start = |web: Option<std::path::PathBuf>| -> Result<String> {
        let listener = rt.block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))?;
        let host = listener.local_addr()?.to_string();
        let app = server::Desktop::shared(
            store::memory()?,
            host.clone(),
            botord::access::Access::new("correct horse battery")?,
            botord::access::Sessions::default(),
            botord::rows::Rows::new(web, Some(dir.0.join("prefs.json"))),
        )?;
        rt.spawn(app.serve(listener));
        Ok(host)
    };
    let send = |host: &str, raw: String| -> Result<String> {
        let mut s = std::net::TcpStream::connect(host)?;
        s.write_all(raw.as_bytes())?;
        let mut out = String::new();
        s.read_to_string(&mut out)?;
        Ok(out)
    };
    let auth = "Authorization: Basic dTpjb3JyZWN0IGhvcnNlIGJhdHRlcnk=\r\n";
    let get = |host: &str, path: &str, extra: &str| {
        send(
            host,
            format!("GET {path} HTTP/1.1\r\nHost: app.example\r\n{extra}Connection: close\r\n\r\n"),
        )
    };
    let post = |host: &str, body: &str| {
        send(host, format!(
            "POST /__prefs HTTP/1.1\r\nHost: app.example\r\nOrigin: https://app.example\r\n{auth}Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        ))
    };
    // Without BOTORD_WEB_DIR the path does not exist; the workbench is unaffected.
    let off = start(None)?;
    assert!(get(&off, "/rows/", auth)?.starts_with("HTTP/1.1 404"));
    assert!(get(&off, "/", auth)?.starts_with("HTTP/1.1 200"));
    let on = start(Some(web))?;
    // Signed out: pages go to the login form, the API refuses.
    let out = get(&on, "/rows/", "")?;
    assert!(
        out.starts_with("HTTP/1.1 303") && out.contains("location: /login"),
        "{out}"
    );
    assert!(get(&on, "/__prefs", "")?.starts_with("HTTP/1.1 401"));
    assert!(get(&on, "/rows", auth)?.contains("location: rows/"));
    let page = get(&on, "/rows/", auth)?;
    assert!(
        page.starts_with("HTTP/1.1 200") && page.contains("BotRows"),
        "{page}"
    );
    assert!(page.contains("script-src 'self'") && page.contains("cache-control: no-cache"));
    let js = get(&on, "/rows/assets/app-1a2b.js?v=1", auth)?;
    assert!(
        js.contains("text/javascript")
            && js.contains("immutable")
            && js.ends_with("console.log(1)")
    );
    // App routes fall back to the shell; missing files and escapes do not.
    assert!(get(&on, "/rows/machines/lly", auth)?.contains("BotRows"));
    for bad in [
        "/rows/assets/none.js",
        "/rows/../secret.txt",
        "/rows/%2e%2e/secret.txt",
        "/rows/.env",
    ] {
        let out = get(&on, bad, auth)?;
        assert!(
            out.starts_with("HTTP/1.1 404") && !out.contains("outside"),
            "{bad} {out}"
        );
    }
    // Preferences: defaults, save one view, refuse bad shapes, restore defaults; saved beside the ledger.
    let read = get(&on, "/__prefs", auth)?;
    assert!(
        read.contains(r#""views":{}"#) && read.contains(r#""hidden":[]"#),
        "{read}"
    );
    let saved = post(
        &on,
        r#"{"view":"machines","columns":["name","cpu"],"hidden":["tech"]}"#,
    )?;
    assert!(
        saved.starts_with("HTTP/1.1 200") && saved.contains(r#""columns":["name","cpu"]"#),
        "{saved}"
    );
    assert!(fs::read_to_string(dir.0.join("prefs.json"))?.contains("machines"));
    assert!(post(&on, r#"{"view":"machines","columns":["a","a"]}"#)?.starts_with("HTTP/1.1 400"));
    let reset = post(&on, r#"{"view":"machines","reset":true}"#)?;
    assert!(reset.contains(r#""views":{}"#), "{reset}");
    Ok(())
}
