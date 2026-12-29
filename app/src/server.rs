//! The desktop binds an ephemeral loopback port and a fresh, unlogged launch path.
//! `serve` binds a fixed address for a LAN or a server and requires the access password.
use crate::*;
use axum::{
    body::to_bytes,
    extract::{Request, State},
    http::{HeaderMap, Method, StatusCode},
    response::{IntoResponse, Response},
    Router,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::Connection;
use serde_json::json;
use std::{
    io::Write,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{net::TcpListener, sync::Notify};

const LIMIT: usize = 2_000_000;
const GETS: [&str; 16] = [
    "",
    "__prefs",
    "overview",
    "__overview",
    "__sched",
    "__machines/ability",
    "__agenda",
    "__notify",
    "__keepalive",
    "__vault/catalog",
    "__devices",
    "__tasks/state",
    "__tasks/notifications",
    "__life/direction",
    "__life/reflect",
    "__docs/opening",
];
const POSTS: [&str; 30] = [
    "__prefs",
    "__overview/edit",
    "__overview/refresh",
    "__overview/todo",
    "__sched/set",
    "__sched/undo",
    "__machines/ability/edit",
    "__machines/ability/undo",
    "__devices/uses",
    "__notify/set",
    "__notify/secret",
    "__notify/test",
    "__keepalive/login",
    "__keepalive/stop",
    "__keepalive/check",
    "__keepalive/enable",
    "__keepalive/add",
    "__tasks/add",
    "__tasks/state",
    "__tasks/plan",
    "__tasks/capacity",
    "__tasks/reminder",
    "__tasks/draft",
    "__tasks/history",
    "__tasks/notifications",
    "__tasks/review",
    "__tasks/reflect",
    "__life/direction",
    "__life/reflect",
    "__exit",
];
const CSP:&str="default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:";

pub struct Desktop {
    db: Mutex<Connection>,
    console: String,
    host: String,
    prefix: String,
    shutdown: Notify,
    access: Option<access::Access>,
    sessions: access::Sessions,
    rows: rows::Rows,
}
fn reply(code: StatusCode, body: String, html: bool) -> Response {
    (
        code,
        [
            (
                "content-type",
                if html {
                    "text/html; charset=utf-8"
                } else {
                    "application/json; charset=utf-8"
                },
            ),
            ("cache-control", "no-store"),
            ("x-content-type-options", "nosniff"),
            ("referrer-policy", "no-referrer"),
            ("content-security-policy", CSP),
        ],
        body,
    )
        .into_response()
}
fn reject(code: StatusCode, msg: &str) -> Response {
    let mut data = json!({"ok":false});
    if !msg.is_empty() {
        data["msg"] = json!(msg);
    }
    reply(code, data.to_string(), false)
}
pub(crate) fn one<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    let mut it = h.get_all(k).iter();
    let v = it.next()?.to_str().ok()?;
    it.next().is_none().then_some(v)
}
fn failure(err: Error, read: bool) -> Response {
    if read {
        return reject(
            StatusCode::INTERNAL_SERVER_ERROR,
            "本机账本读取失败，未重建或清空。",
        );
    }
    let status = match err {
        Error::Stale => StatusCode::CONFLICT,
        Error::Db(_) | Error::Io(_) | Error::Damaged | Error::Random => {
            StatusCode::INTERNAL_SERVER_ERROR
        }
        _ => StatusCode::BAD_REQUEST,
    };
    reject(status, &err.to_string())
}
async fn handler(State(app): State<Arc<Desktop>>, request: Request) -> Response {
    let (parts, body) = request.into_parts();
    let h = &parts.headers;
    // Loopback pins the exact host; a password-protected address answers under any name it is reached by.
    let host = match &app.access {
        None => Some(app.host.as_str()).filter(|host| one(h, "host") == Some(host)),
        Some(_) => one(h, "host").filter(|s| !s.is_empty() && s.len() <= 255),
    };
    let route = parts
        .uri
        .path_and_query()
        .and_then(|path| path.as_str().strip_prefix(&app.prefix))
        .filter(|_| host.is_some());
    let get = parts.method == Method::GET;
    // Old bookmarks of the removed page land on the workbench (or its login).
    if get && route == Some("classic") {
        return see_other("./", None);
    }
    let secure = one(h, "x-forwarded-proto") == Some("https");
    if let Some(access) = &app.access {
        let now = Timestamp::now().as_second();
        // Browsers may send `Origin: null` on a form post; then trust their Sec-Fetch-Site.
        let same_origin = host.is_some_and(|host| {
            one(h, "origin")
                .is_some_and(|o| o == format!("http://{host}") || o == format!("https://{host}"))
        }) || (one(h, "origin").is_none_or(|o| o == "null")
            && one(h, "sec-fetch-site") == Some("same-origin"));
        match (route, get) {
            (Some("login" | "login?e=1"), true) => {
                return login_reply(
                    StatusCode::OK,
                    access::login_page(route == Some("login?e=1")),
                )
            }
            (Some("__login"), false) => {
                if !same_origin {
                    return reject(StatusCode::FORBIDDEN, "");
                }
                let Ok(Ok(bytes)) =
                    tokio::time::timeout(Duration::from_secs(8), to_bytes(body, 4096)).await
                else {
                    return reject(StatusCode::BAD_REQUEST, "");
                };
                let password = access::form_password(&bytes).unwrap_or_default();
                if !access.check(&password) {
                    tokio::time::sleep(Duration::from_secs(1)).await;
                    return see_other("login?e=1", None);
                }
                return match app.sessions.open(now) {
                    Ok(token) => see_other("./", Some(access::set_cookie(&token, secure))),
                    Err(err) => failure(err, true),
                };
            }
            _ => {}
        }
        let cookie = one(h, "cookie");
        let signed_in = app.sessions.valid(cookie, now) || access.allows(one(h, "authorization"));
        if !signed_in {
            if one(h, "authorization").is_some() {
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            return if get && matches!(route, Some("" | "overview")) {
                see_other("login", None)
            } else if get && route.is_some_and(|r| r == "rows" || r.starts_with("rows/")) {
                see_other("/login", None)
            } else {
                reject(StatusCode::UNAUTHORIZED, "登录已失效，请刷新页面重新登录。")
            };
        }
        if route == Some("__exit") && !get && same_origin {
            // On a shared address, 「退出」 signs this browser out and keeps serving.
            app.sessions.close(cookie);
            return see_other_json(access::clear_cookie(secure));
        }
    }
    // BotRows web bundle: signed in like every page, its own CSP, 404 while BOTORD_WEB_DIR is unset.
    if let Some(rest) = route.filter(|_| get).and_then(|r| r.strip_prefix("rows")) {
        let Some(web) = app.rows.web.clone() else {
            return reject(StatusCode::NOT_FOUND, "");
        };
        if rest.is_empty() || rest.starts_with('?') {
            return see_other("rows/", None);
        }
        if let Some(rel) = rest.strip_prefix('/') {
            let rel = rel.split(['?', '#']).next().unwrap_or_default().to_owned();
            return match tokio::task::spawn_blocking(move || rows::file(&web, &rel)).await {
                Ok(Some((body, kind, cache))) => (
                    StatusCode::OK,
                    [
                        ("content-type", kind),
                        ("cache-control", cache),
                        ("x-content-type-options", "nosniff"),
                        ("referrer-policy", "no-referrer"),
                        ("content-security-policy", rows::CSP),
                    ],
                    body,
                )
                    .into_response(),
                _ => reject(StatusCode::NOT_FOUND, ""),
            };
        }
    }
    let (route, input) = if get {
        match route.filter(|s| {
            GETS.contains(s) || gap::action(s, true).is_some() || rows::page_query(s).is_some()
        }) {
            Some(r) => (r.to_owned(), None),
            None => return reject(StatusCode::NOT_FOUND, ""),
        }
    } else {
        let Some(r) = route.filter(|s| POSTS.contains(s) || gap::action(s, false).is_some()) else {
            return reject(StatusCode::FORBIDDEN, "");
        };
        if parts.method != Method::POST
            || !host.is_some_and(|host| {
                one(h, "origin").is_some_and(|o| {
                    o == format!("http://{host}")
                        || (app.access.is_some() && o == format!("https://{host}"))
                })
            })
            || !one(h, "content-type")
                .and_then(|s| s.split(';').next())
                .is_some_and(|s| s.trim().eq_ignore_ascii_case("application/json"))
            || h.contains_key("transfer-encoding")
        {
            return reject(StatusCode::FORBIDDEN, "");
        }
        let Some(n) = one(h, "content-length")
            .filter(|s| s.len() <= 7 && s.bytes().all(|c| c.is_ascii_digit()))
            .and_then(|s| s.parse::<usize>().ok())
        else {
            return reject(StatusCode::BAD_REQUEST, "");
        };
        if !(1..=LIMIT).contains(&n) {
            return reject(StatusCode::PAYLOAD_TOO_LARGE, "内容超出本机保存上限。");
        }
        let Ok(Ok(bytes)) =
            tokio::time::timeout(Duration::from_secs(8), to_bytes(body, LIMIT)).await
        else {
            return reject(StatusCode::BAD_REQUEST, "");
        };
        if bytes.len() != n {
            return reject(StatusCode::BAD_REQUEST, "");
        }
        let Ok(value) = crate::parse_json(&bytes) else {
            return failure(Error::Invalid, false);
        };
        if r == "__exit" {
            if value != json!({}) {
                return failure(Error::Invalid, false);
            }
            app.shutdown.notify_one();
            return reply(StatusCode::OK, json!({"ok":true}).to_string(), false);
        }
        let rev = one(h, "if-match").and_then(|s| s.parse::<i64>().ok());
        (r.to_owned(), Some((value, rev)))
    };
    let result = tokio::task::spawn_blocking(move || -> Result<(String, bool)> {
        let now = Timestamp::now().as_second();
        // BotRows reads one page: `GET __prefs?page=<页名>`.
        if let Some(page) = rows::page_query(&route) {
            return Ok((app.rows.page(&page)?.to_string(), false));
        }
        if route == "__prefs" {
            return Ok((
                app.rows.prefs(input.as_ref().map(|(v, _)| v))?.to_string(),
                false,
            ));
        }
        if route == "__vault/catalog" {
            return Ok((vault_catalog(), false));
        }
        if route == "__devices" {
            return Ok((devices(), false));
        }
        if route == "__docs/opening" {
            return Ok((opening(), false));
        }
        if route == "__overview" {
            return Ok((overview::read(&devices()), false));
        }
        // 资源表缺口: 立即备份, CI 任务明细, 跳转链接, 订阅分组预览 — same root helper as 全貌 edits.
        if let Some(action) = gap::action(&route, input.is_none()) {
            let body = input.as_ref().map(|(v, _)| v);
            if body.is_some_and(|v| !gap::valid(&route, v)) {
                return Err(Error::Invalid);
            }
            // 订阅分组写: If-Match is the revision `__subs/groups` gave; the helper compares it.
            if gap::needs_rev(&route) {
                let (Some(v), Some(rev)) = (body, input.as_ref().and_then(|(_, r)| *r)) else {
                    return Err(Error::Invalid);
                };
                let out = root_helper(
                    &overview::helper_bin(),
                    action,
                    Some(&gap::with_rev(v, rev)),
                );
                if gap::is_stale(&out) {
                    return Err(Error::Stale);
                }
                return Ok((out, false));
            }
            return Ok((root_helper(&overview::helper_bin(), action, body), false));
        }
        if matches!(
            route.as_str(),
            "__overview/edit" | "__overview/refresh" | "__overview/todo"
        ) {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            if (route == "__overview/edit" && !overview::valid_edit(value))
                || (route == "__overview/todo" && !overview::valid_todo(value))
            {
                return Err(Error::Invalid);
            }
            let action = route.trim_start_matches("__overview/");
            return Ok((
                root_helper(&overview::helper_bin(), action, Some(value)),
                false,
            ));
        }
        // 定时页: list, change a registered job's frequency, undo — same root helper as 全貌 edits.
        if route == "__sched" {
            return Ok((root_helper(&overview::helper_bin(), "sched", None), false));
        }
        if let Some(op) = route.strip_prefix("__sched/") {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            let (ok, action) = match op {
                "set" => (sched::valid_set(value), "sched-set"),
                "undo" => (sched::valid_undo(value), "sched-undo"),
                _ => (false, ""),
            };
            if !ok {
                return Err(Error::Invalid);
            }
            return Ok((
                root_helper(&overview::helper_bin(), action, Some(value)),
                false,
            ));
        }
        // 这台能做什么: fixed work, spare capacity, jobs it can take; edits only the registry's `ability` key.
        if route == "__machines/ability" {
            return Ok((root_helper(&overview::helper_bin(), "ability", None), false));
        }
        if let Some(op) = route.strip_prefix("__machines/ability/") {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            let (ok, action) = match op {
                "edit" => (ability::valid_edit(value), "ability-edit"),
                "undo" => (ability::valid_undo(value), "ability-undo"),
                _ => (false, ""),
            };
            if !ok {
                return Err(Error::Invalid);
            }
            return Ok((
                root_helper(&overview::helper_bin(), action, Some(value)),
                false,
            ));
        }
        if route == "__agenda" {
            return Ok((agenda(), false));
        }
        if route == "__notify" {
            return Ok((notify_ctl("status", None), false));
        }
        if let Some(action) = route.strip_prefix("__notify/") {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            return Ok((notify_ctl(action, Some(value)), false));
        }
        if route == "__keepalive" {
            return Ok((keepalive_ctl("status", None), false));
        }
        if let Some(action) = route.strip_prefix("__keepalive/") {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            return Ok((keepalive_ctl(action, Some(value)), false));
        }
        if route == "__devices/uses" {
            let Some((value, _)) = &input else {
                return Err(Error::Invalid);
            };
            return Ok((save_uses(value)?, false));
        }
        let mut db = app.db.lock().map_err(|_| Error::Damaged)?;
        let value = if let Some((v, rev)) = input {
            desk::post(&mut db, &route, &v, rev, now)?
        } else if route == "overview" {
            desk::read(&mut db, "", now)?
        } else {
            desk::read(&mut db, &route, now)?
        };
        drop(db);
        // The seven-centre workbench is the main page; the old page at `classic` was removed (BotRows stage 0).
        // 「全貌」 keeps its short address and the browser keeps `#p20` etc.; no hash means 机器 (#p19).
        if route.is_empty() || route == "overview" {
            Ok((ui::render(&app.console, &value, now)?, true))
        } else {
            Ok((value.to_string(), false))
        }
    })
    .await;
    match result {
        Ok(Ok((body, html))) => reply(StatusCode::OK, body, html),
        Ok(Err(err)) => failure(err, get),
        Err(_) => failure(Error::Damaged, get),
    }
}
/// The password-vault catalog written by a root timer on the server: names, collections, notes
/// (with any vault value already masked), flags and dates. Never carries a password, TOTP or key; fields outside the allow-list are dropped even if the file has them.
fn vault_catalog() -> String {
    let path = std::env::var_os("BOTORD_VAULT_CATALOG")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| "/var/lib/botord-vault/catalog.json".into());
    let missing = |detail: &str| json!({"ok": false, "detail": detail}).to_string();
    let Ok(meta) = std::fs::metadata(&path) else {
        return missing("本机还没有密码库目录。");
    };
    if meta.len() > LIMIT as u64 {
        return missing("密码库目录文件过大，没有读取。");
    }
    let Ok(bytes) = std::fs::read(&path) else {
        return missing("读不到密码库目录（权限不足）。");
    };
    let Ok(raw) = serde_json::from_slice::<serde_json::Value>(&bytes) else {
        return missing("密码库目录格式不对。");
    };
    let text = |v: &serde_json::Value, k: &str| -> String {
        v.get(k)
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .chars()
            .take(200)
            .collect()
    };
    let long = |v: &serde_json::Value, k: &str| -> String {
        v.get(k)
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .chars()
            .take(6000)
            .collect()
    };
    let list = |v: &serde_json::Value, k: &str| -> Vec<String> {
        v.get(k)
            .and_then(|x| x.as_array())
            .map(|a| {
                a.iter()
                    .take(30)
                    .filter_map(|x| x.as_str())
                    .map(|x| x.chars().take(200).collect())
                    .collect()
            })
            .unwrap_or_default()
    };
    let flag = |v: &serde_json::Value, k: &str| v.get(k).and_then(|x| x.as_bool()).unwrap_or(false);
    let items: Vec<serde_json::Value> = raw
        .get("items")
        .and_then(|x| x.as_array())
        .map(|a| {
            a.iter()
                .take(5000)
                .map(|i| {
                    json!({
                        "name": text(i, "name"),
                        "collection": text(i, "collection"),
                        "folder": text(i, "folder"),
                        "type": text(i, "type"),
                        "uri": text(i, "uri"),
                        "uris": list(i, "uris"),
                        "username": flag(i, "username"),
                        "user": text(i, "user"),
                        "password": flag(i, "password"),
                        "totp": flag(i, "totp"),
                        "purpose": text(i, "purpose"),
                        "date": text(i, "date"),
                        "notes": long(i, "notes"),
                        "fields": list(i, "fields"),
                        "attachments": i.get("attachments").and_then(|x| x.as_u64()).unwrap_or(0),
                        "files": list(i, "files"),
                        "created": text(i, "created"),
                        "updated": text(i, "updated"),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    json!({
        "ok": true,
        "generated": text(&raw, "generated"),
        "server": text(&raw, "server"),
        "items": items,
    })
    .to_string()
}
/// Devices (servers and local computers) with the status a root timer last checked.
/// The file holds no keys; fields outside the allow-list are dropped.
fn devices() -> String {
    let path = std::env::var_os("BOTORD_DEVICES")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| "/var/lib/botord-feed/devices.json".into());
    let missing = |detail: &str| json!({"ok": false, "detail": detail}).to_string();
    let Ok(meta) = std::fs::metadata(&path) else {
        return missing("本机还没有设备清单。");
    };
    if meta.len() > LIMIT as u64 {
        return missing("设备清单文件过大，没有读取。");
    }
    let Ok(bytes) = std::fs::read(&path) else {
        return missing("读不到设备清单（权限不足）。");
    };
    let Ok(raw) = serde_json::from_slice::<serde_json::Value>(&bytes) else {
        return missing("设备清单格式不对。");
    };
    let text = |v: &serde_json::Value, k: &str| -> String {
        v.get(k)
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .chars()
            .take(400)
            .collect()
    };
    const KEYS: [&str; 19] = [
        "id",
        "name",
        "kind",
        "provider",
        "location",
        "ip",
        "os",
        "spec",
        "cost",
        "account",
        "expiry",
        "note",
        "via",
        "state",
        "detail",
        "checked",
        "mcp",
        "mcp_new",
        "provider_url",
    ];
    let devices: Vec<serde_json::Value> = raw
        .get("devices")
        .and_then(|x| x.as_array())
        .map(|a| {
            a.iter()
                .take(500)
                .map(|d| {
                    let mut o = serde_json::Map::new();
                    for k in KEYS {
                        o.insert(k.to_owned(), json!(text(d, k)));
                    }
                    let uses: Vec<String> = d
                        .get("uses")
                        .and_then(|x| x.as_array())
                        .map(|a| {
                            a.iter()
                                .take(30)
                                .filter_map(|x| x.as_str())
                                .map(|x| x.chars().take(300).collect())
                                .collect()
                        })
                        .unwrap_or_default();
                    o.insert("uses".to_owned(), json!(uses));
                    if let Some(ms) = d.get("ms").and_then(|x| x.as_u64()) {
                        o.insert("ms".to_owned(), json!(ms));
                    }
                    serde_json::Value::Object(o)
                })
                .collect()
        })
        .unwrap_or_default();
    let mut devices = devices;
    let edits = read_uses();
    let probe = read_probe();
    let probes = probe
        .get("devices")
        .and_then(|x| x.as_object())
        .cloned()
        .unwrap_or_default();
    let metas = probe
        .get("meta")
        .and_then(|x| x.as_object())
        .cloned()
        .unwrap_or_default();
    for d in devices.iter_mut() {
        let id = d
            .get("id")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_owned();
        if let Some(uses) = edits.get(&id) {
            d["uses"] = uses.clone();
            d["edited"] = json!(true);
        }
        if let Some(p) = probes.get(&id) {
            d["probe"] = p.clone();
        }
        if let Some(m) = metas.get(&id) {
            d["auto"] = m.clone();
        }
    }
    json!({
        "ok": true,
        "generated": text(&raw, "generated"),
        "devices": devices,
        "probe_at": probe.get("generated").cloned().unwrap_or(json!("")),
        "monitors": probe.get("monitors").cloned().unwrap_or(json!([])),
        "vault_at": probe.get("vault_at").cloned().unwrap_or(json!("")),
        "vault_unmatched": probe.get("vault_unmatched").cloned().unwrap_or(json!([])),
    })
    .to_string()
}
/// 项目协作资料: the hand-over opening (short and full) and the key files, compiled in.
/// The BotRows pages read it here because the classic page that showed it is gone.
fn opening() -> String {
    const FILES: [(&str, &str); 6] = [
        ("README / onboarding", "入口和接入步骤"),
        ("GLOBAL-RULES", "所有项目通用规则"),
        ("WORKFLOW", "日常协作与回退"),
        ("STANDARD / CI / skills", "项目规范、离线验证和技能导出"),
        ("templates/OPENING.md", "完整接入步骤"),
        ("handoff/state.md", "项目交接与待核事项"),
    ];
    json!({
        "ok": true,
        "short": include_str!("../../templates/OPENING-SHORT.md").trim(),
        "opening": include_str!("../../templates/OPENING.md").trim(),
        "files": FILES.map(|(name, what)| json!({"name": name, "what": what})),
    })
    .to_string()
}
/// 日历日程: daily routine, timed jobs and upcoming renewals, written each minute by a root timer.
fn agenda() -> String {
    let path = std::env::var_os("BOTORD_AGENDA")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| "/var/lib/botord-feed/agenda.json".into());
    match std::fs::read(path)
        .ok()
        .filter(|b| b.len() <= LIMIT)
        .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
    {
        Some(mut v) if v.is_object() => {
            v["ok"] = json!(true);
            v.to_string()
        }
        _ => json!({"ok": false, "detail": "本机还没有日程数据。"}).to_string(),
    }
}
/// Live probe (Komari) and port-watch (Uptime Kuma) state, written each minute by a root timer.
fn read_probe() -> serde_json::Value {
    let path = std::env::var_os("BOTORD_PROBE")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| "/var/lib/botord-feed/probe.json".into());
    std::fs::read(path)
        .ok()
        .filter(|b| b.len() <= LIMIT)
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or(json!({}))
}
/// Uses edited on the 设备 page live in a file the service itself owns; which machine is checked
/// and how stays in the root-owned inventory, so the page cannot redirect a root check.
fn uses_path() -> std::path::PathBuf {
    std::env::var_os("BOTORD_DEVICE_USES")
        .map(std::path::PathBuf::from)
        .or_else(|| {
            std::env::var_os("HOME")
                .map(|h| std::path::PathBuf::from(h).join(".local/share/BotOrd/device-uses.json"))
        })
        .unwrap_or_else(|| "device-uses.json".into())
}
fn read_uses() -> serde_json::Map<String, serde_json::Value> {
    std::fs::read(uses_path())
        .ok()
        .filter(|b| b.len() <= LIMIT)
        .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
        .and_then(|v| v.get("uses").and_then(|u| u.as_object()).cloned())
        .unwrap_or_default()
}
fn save_uses(value: &serde_json::Value) -> Result<String> {
    let id = value.get("id").and_then(|x| x.as_str()).unwrap_or("");
    require(
        !id.is_empty()
            && id.len() <= 64
            && id
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-'),
    )?;
    let list = value
        .get("uses")
        .and_then(|x| x.as_array())
        .ok_or(Error::Invalid)?;
    require(list.len() <= 30)?;
    let mut uses = Vec::new();
    for u in list {
        let t = u.as_str().ok_or(Error::Invalid)?.trim();
        require(t.chars().count() <= 300 && !t.chars().any(char::is_control))?;
        if !t.is_empty() {
            uses.push(t.to_owned());
        }
    }
    let path = uses_path();
    let mut all = read_uses();
    let before = all.get(id).cloned();
    all.insert(id.to_owned(), json!(uses));
    let now = Timestamp::now();
    let body = json!({"note": "BotOrd 设备页编辑的用途（类别｜用途）。检查目标在 /etc/botord/devices.json。", "updated": now.to_string(), "uses": all});
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension("json.tmp");
    std::fs::write(
        &tmp,
        serde_json::to_vec_pretty(&body).map_err(|_| Error::Damaged)?,
    )?;
    std::fs::rename(&tmp, &path)?;
    let log = json!({"at": now.to_string(), "id": id, "before": before, "after": uses});
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path.with_file_name("device-uses.log"))
    {
        let _ = writeln!(f, "{log}");
    }
    Ok(json!({"ok": true, "id": id, "uses": uses}).to_string())
}
/// Notification channels (WeChat bot, WeChat test account, ntfy) live on another server. A root
/// helper on this machine relays to it over ssh; requests go in on stdin, the reply is one JSON
/// object on stdout. Secrets are write-only there: status never carries a secret, token or password.
fn notify_ctl(action: &str, input: Option<&serde_json::Value>) -> String {
    if !matches!(action, "status" | "set" | "secret" | "test") {
        return json!({"ok": false, "detail": "不支持的操作。"}).to_string();
    }
    let bin = std::env::var("BOTORD_NOTIFY_CTL")
        .unwrap_or_else(|_| "/usr/local/sbin/botord-notify".into());
    root_helper(&bin, action, input)
}
/// Account keep-alive browsers run on another server. A root helper here reaches it with a key
/// that can only run a fixed set of keep-alive commands; it never returns a password or token.
fn keepalive_ctl(action: &str, input: Option<&serde_json::Value>) -> String {
    if !matches!(
        action,
        "status" | "login" | "stop" | "check" | "enable" | "add"
    ) {
        return json!({"ok": false, "detail": "不支持的操作。"}).to_string();
    }
    let bin = std::env::var("BOTORD_KEEPALIVE_CTL")
        .unwrap_or_else(|_| "/usr/local/sbin/botord-keepalive".into());
    root_helper(&bin, action, input)
}
/// Runs `sudo -n <bin> <action>` with the request on stdin and expects one JSON object back.
fn root_helper(bin: &str, action: &str, input: Option<&serde_json::Value>) -> String {
    use std::process::{Command, Stdio};
    let fail = |d: &str| json!({"ok": false, "detail": d}).to_string();
    let Ok(mut child) = Command::new("sudo")
        .args(["-n", bin, action])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    else {
        return fail("本机没有中转程序。");
    };
    if let Some(mut stdin) = child.stdin.take() {
        let body = input.map(|v| v.to_string()).unwrap_or_default();
        let _ = stdin.write_all(body.as_bytes());
    }
    let Ok(out) = child.wait_with_output() else {
        return fail("中转程序没有响应。");
    };
    match serde_json::from_slice::<serde_json::Value>(&out.stdout) {
        Ok(v) if v.is_object() => v.to_string(),
        _ => fail("中转程序返回的内容格式不对。"),
    }
}
pub fn router(app: Arc<Desktop>) -> Router {
    Router::new().fallback(handler).with_state(app)
}
impl Desktop {
    pub fn new(mut db: Connection, host: String, rows: rows::Rows) -> Result<Arc<Self>> {
        let address = host
            .parse::<std::net::SocketAddr>()
            .map_err(|_| Error::Invalid)?;
        require(address.ip() == std::net::Ipv4Addr::LOCALHOST)?;
        desk::read(&mut db, "", Timestamp::now().as_second())?;
        Ok(Arc::new(Self {
            db: Mutex::new(db),
            console: ui::console()?,
            host,
            prefix: format!("/{}/", URL_SAFE_NO_PAD.encode(random::<24>()?)),
            shutdown: Notify::new(),
            access: None,
            sessions: access::Sessions::default(),
            rows,
        }))
    }
    /// A fixed address for a LAN or a server. The path is `/` so it can be bookmarked; the password guards it.
    pub fn shared(
        mut db: Connection,
        host: String,
        access: access::Access,
        sessions: access::Sessions,
        rows: rows::Rows,
    ) -> Result<Arc<Self>> {
        host.parse::<std::net::SocketAddr>()
            .map_err(|_| Error::Invalid)?;
        desk::read(&mut db, "", Timestamp::now().as_second())?;
        Ok(Arc::new(Self {
            db: Mutex::new(db),
            console: ui::console()?,
            host,
            prefix: "/".to_owned(),
            shutdown: Notify::new(),
            access: Some(access),
            sessions,
            rows,
        }))
    }
    pub fn url(&self) -> String {
        format!("http://{}{}", self.host, self.prefix)
    }
    pub async fn serve(self: Arc<Self>, listener: TcpListener) -> Result<()> {
        require(listener.local_addr()?.to_string() == self.host)?;
        axum::serve(listener, router(self.clone()))
            .with_graceful_shutdown(async move { self.shutdown.notified().await })
            .await?;
        Ok(())
    }
}
fn browse(url: &str) {
    use std::process::{Command, Stdio};
    #[cfg(windows)]
    let mut cmd = {
        let Some(root) = std::env::var_os("SystemRoot") else {
            return;
        };
        let mut c = Command::new(std::path::PathBuf::from(root).join("System32/rundll32.exe"));
        c.arg("url.dll,FileProtocolHandler");
        c
    };
    #[cfg(target_os = "macos")]
    let mut cmd = Command::new("open");
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut cmd = Command::new("xdg-open");
    let _ = cmd
        .arg(url)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
}
fn login_reply(code: StatusCode, body: String) -> Response {
    (
        code,
        [
            ("content-type", "text/html; charset=utf-8"),
            ("cache-control", "no-store"),
            ("x-content-type-options", "nosniff"),
            ("referrer-policy", "same-origin"),
            ("content-security-policy", access::LOGIN_CSP),
        ],
        body,
    )
        .into_response()
}
fn see_other(location: &str, cookie: Option<String>) -> Response {
    let mut response = (
        StatusCode::SEE_OTHER,
        [("location", location), ("cache-control", "no-store")],
    )
        .into_response();
    if let Some(c) = cookie.and_then(|c| c.parse().ok()) {
        response.headers_mut().insert("set-cookie", c);
    }
    response
}
fn see_other_json(cookie: String) -> Response {
    let mut response = reply(StatusCode::OK, json!({"ok":true}).to_string(), false);
    if let Ok(c) = cookie.parse() {
        response.headers_mut().insert("set-cookie", c);
    }
    response
}
/// `botord serve 地址:端口`: fixed address, password required, for a LAN or behind a server's HTTPS proxy.
pub async fn shared_run(listen: &str) -> Result<()> {
    let address = listen.parse::<std::net::SocketAddr>().map_err(|_| {
        Error::Message("地址格式应为 IP:端口，例如 0.0.0.0:8790 或 127.0.0.1:8790。")
    })?;
    require(address.port() != 0)?;
    let path = store::local_path()?;
    let access = access::Access::load(&access::path(&path)?)?;
    let db = store::open(&path)?;
    let listener = TcpListener::bind(address).await?;
    let host = listener.local_addr()?.to_string();
    let sessions = access::Sessions::stored(access::sessions_path(&path)?);
    let app = Desktop::shared(
        db,
        host.clone(),
        access,
        sessions,
        rows::Rows::from_env(&path)?,
    )?;
    println!(
        "BotOrd · 有序｜共享访问 v{}\n监听 {host}，访问需要密码。停止请按 Ctrl+C 或停止服务。",
        env!("CARGO_PKG_VERSION")
    );
    std::io::stdout().flush()?;
    app.serve(listener).await
}
pub async fn run() -> Result<()> {
    let path = store::local_path()?;
    let db = store::open(&path)?;
    let listener = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).await?;
    let app = Desktop::new(
        db,
        listener.local_addr()?.to_string(),
        rows::Rows::from_env(&path)?,
    )?;
    println!("BotOrd · 有序｜Rust 本机版 v{}\n只在本机保存，不发送通知。退出请点页面右上角「退出」或按 Ctrl+C。", env!("CARGO_PKG_VERSION"));
    println!("页面关闭后可重新打开： {}", app.url());
    std::io::stdout().flush()?;
    if std::env::var_os("BOTORD_NO_BROWSER").is_none()
        && std::env::var_os("RUNNORM_NO_BROWSER").is_none()
    {
        browse(&app.url());
    }
    app.serve(listener).await
}

#[cfg(test)]
mod tests {
    #[test]
    fn opening_is_compiled_in() {
        let v: serde_json::Value = serde_json::from_str(&super::opening()).unwrap();
        assert_eq!(v["ok"], true);
        assert!(v["short"].as_str().unwrap().contains("OPENING.md"));
        assert!(v["opening"].as_str().unwrap().len() > 500);
        assert_eq!(v["files"].as_array().unwrap().len(), 6);
        assert!(super::GETS.contains(&"__docs/opening"));
    }
    #[test]
    fn gap_routes_do_not_shadow_existing_ones() {
        for (r, _) in crate::gap::GETS {
            assert!(!super::GETS.contains(&r), "{r}");
        }
        for (r, _) in crate::gap::POSTS {
            assert!(!super::POSTS.contains(&r), "{r}");
        }
    }
}
