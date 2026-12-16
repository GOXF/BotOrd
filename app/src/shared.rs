//! Opt-in adapter for an already authenticated host. Not mounted by the local desktop or rules MCP.
use crate::server::one;
use crate::*;
use axum::http::HeaderMap;
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::json;
use std::path::Path;

/// Both #199 refresh paths use the same external generator lock supplied by the trusted host.
/// This port does not mount a new desktop route or run the historical generator.
pub fn refresh(
    ops: &actions::Ops<'_>,
    action: &actions::Action,
    lock: &Path,
    port: &mut dyn actions::Port,
) -> Result<String> {
    require(
        action.kind == "render"
            && matches!(
                action.object.as_str(),
                "console:manual" | "console:after-add"
            ),
    )?;
    if !ops.permitted(action)? {
        return Ok("denied".into());
    }
    let lock = onboarding::external(&rules::root()?, lock)?;
    let _guard = actions::file_lock(&lock)?;
    let previous: Option<(String,String,i64)> = ops.db.query_row(
        "SELECT id,status,touched FROM effects WHERE project=? AND kind='render' AND object IN ('console:manual','console:after-add') ORDER BY rowid DESC LIMIT 1",
        [&action.project], |r| Ok((r.get(0)?,r.get(1)?,r.get(2)?))
    ).optional()?;
    if let Some((id, status, at)) = previous {
        if id != action.key() {
            if matches!(status.as_str(), "unknown" | "queued" | "manual") {
                return Ok("blocked".into());
            }
            if action.object == "console:manual"
                && status == "confirmed"
                && ops.auth.clock().saturating_sub(at) < 20
            {
                return Ok("cooldown".into());
            }
        }
    }
    ops.run(action, port, &|_, _| Ok(true), &|_, _| Ok(true))
}

pub struct Request<'a> {
    pub method: &'a str,
    pub path: &'a str,
    pub headers: &'a HeaderMap,
    pub body: &'a [u8],
}
#[derive(Debug)]
pub struct Reply {
    pub status: u16,
    pub content_type: &'static str,
    pub body: String,
    pub csp: &'static str,
    pub cache: &'static str,
}
fn response(status: u16, data: Value) -> Reply {
    Reply {
        status,
        content_type: "application/json; charset=utf-8",
        body: data.to_string(),
        csp: "default-src 'none'; frame-ancestors 'none'",
        cache: "no-store",
    }
}
fn reject(status: u16, reason: &str) -> Reply {
    response(status, json!({"error":reason}))
}
fn fields(bytes: &[u8]) -> Result<Value> {
    let source = std::str::from_utf8(bytes).map_err(|_| Error::Invalid)?;
    let mut out = Map::new();
    for pair in source.split('&') {
        let (key, value) = pair.split_once('=').ok_or(Error::Invalid)?;
        let decode = |s: &str| {
            percent_encoding::percent_decode_str(&s.replace('+', " "))
                .decode_utf8()
                .map(|s| s.into_owned())
                .map_err(|_| Error::Invalid)
        };
        let name = decode(key)?;
        require(
            !name.is_empty() && out.len() < 8 && out.insert(name, json!(decode(value)?)).is_none(),
        )?;
    }
    Ok(Value::Object(out))
}
fn post(r: &Request<'_>, settings: bool) -> std::result::Result<Value, u16> {
    let h = r.headers;
    if !(one(h, "sec-fetch-site") == Some("same-origin")
        || !settings
            && (!h.contains_key("sec-fetch-site") || one(h, "sec-fetch-site") == Some("none")))
    {
        return Err(403);
    }
    let max = if settings { 4096 } else { 65536 };
    let size = one(h, "content-length")
        .filter(|s| s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse::<usize>().ok());
    if size != Some(r.body.len())
        || !(1..=max).contains(&r.body.len())
        || h.contains_key("transfer-encoding")
    {
        return Err(413);
    }
    let media = one(h, "content-type")
        .and_then(|s| s.split(';').next())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    let data = match media.as_str() {
        "application/json" => parse_json(r.body),
        "application/x-www-form-urlencoded" if !settings => fields(r.body),
        _ => return Err(415),
    }
    .map_err(|_| 400u16)?;
    if !data.is_object() {
        return Err(400);
    }
    Ok(data)
}
pub fn mount(
    ops: &actions::Ops<'_>,
    p: &str,
    authenticated: bool,
    r: Request<'_>,
) -> Option<Reply> {
    let (path, query) = r.path.split_once('?').unwrap_or((r.path, ""));
    let settings = path == "/__tasks/notifications";
    if !settings && !matches!(path, "/__tasks/brief" | "/__tasks/handback") {
        return None;
    }
    if !authenticated {
        return Some(reject(401, "login required"));
    }
    if query.len() > 4096 || !query.is_empty() && path != "/__tasks/brief" {
        return Some(reject(400, "invalid query"));
    }
    if !matches!(
        (r.method, path),
        ("GET", "/__tasks/brief")
            | ("POST", "/__tasks/handback")
            | ("GET" | "POST", "/__tasks/notifications")
    ) {
        return Some(reject(405, "method not allowed"));
    }
    let input = if r.method == "POST" {
        match post(&r, settings) {
            Ok(v) => v,
            Err(status) => return Some(reject(status, "invalid request")),
        }
    } else if settings {
        Value::Null
    } else {
        match fields(query.as_bytes()) {
            Ok(v) => v,
            Err(_) => return Some(reject(400, "invalid query")),
        }
    };
    if settings {
        if !ops.auth.allowed(ops.actor, p, "read")
            || r.method == "POST" && !ops.auth.allowed(ops.actor, p, "manage_notifications")
        {
            return Some(reject(403, "not permitted"));
        }
        return Some(
            match notifications::shared(ops, p, (r.method == "POST").then_some(&input)) {
                Ok(v) => response(200, v),
                Err(Error::Stale) => reject(409, "reload settings"),
                Err(_) => reject(400, "invalid settings"),
            },
        );
    }
    let intake = handoff::Intake {
        db: ops.db,
        project: p,
        principal: ops.actor,
    };
    let (status, body) = intake.routes(true, path, r.method, &input, ops.auth.clock())?;
    if status == 200 && path == "/__tasks/brief" {
        let s = body.as_str()?;
        if input["kind"] == "browser" {
            return Some(Reply {
                status,
                content_type: "text/html; charset=utf-8",
                body: s.into(),
                csp: "default-src 'none'; form-action 'self'; frame-ancestors 'none'",
                cache: "no-store",
            });
        }
        return Some(match parse_json(s.as_bytes()) {
            Ok(data) => response(status, data),
            Err(_) => reject(409, "invalid brief"),
        });
    }
    Some(response(status, body))
}
pub fn cli(args: &[String], input: &Value, now: i64) -> Result<Value> {
    let [path, p, actor, op] = args else {
        return Err(Error::Invalid);
    };
    let path = Path::new(path);
    rules::unlinked(path)?;
    onboarding::external(&rules::root()?, path)?;
    require(store::regular(path)?)?;
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.execute_batch(
        "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
    )?;
    let intake = handoff::Intake {
        db: &db,
        project: p,
        principal: actor,
    };
    let call = match op.as_str() {
        "read" => "task_brief",
        "return" => "task_return",
        _ => return Err(Error::Invalid),
    };
    intake.bound("cli", call, input, now)
}
