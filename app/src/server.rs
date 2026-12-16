//! The desktop binds an ephemeral loopback port and a fresh, unlogged launch path.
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
const GETS: [&str; 5] = [
    "",
    "__tasks/state",
    "__tasks/notifications",
    "__life/direction",
    "__life/reflect",
];
const POSTS: [&str; 13] = [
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
/// Placeholder the desktop template carries on every inline `<script>` and `<style>` tag.
const NONCE: &str = "@@CSP_NONCE@@";
/// JSON replies never run script; HTML replies get a per-response nonce instead of `'unsafe-inline'`.
const CSP: &str = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'; script-src 'none'; style-src 'none'; img-src data:; font-src data:";
fn page_csp(nonce: &str) -> String {
    format!("default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; style-src-attr 'unsafe-inline'; img-src data:; font-src data:")
}
/// Mark every inline script and style block of the compiled template for the nonce.
fn nonced(template: &str) -> Result<String> {
    require(!template.contains(NONCE))?;
    let out = template
        .replace("<script>", &format!("<script nonce=\"{NONCE}\">"))
        .replace("<script id=", &format!("<script nonce=\"{NONCE}\" id="))
        .replace("<style>", &format!("<style nonce=\"{NONCE}\">"));
    require(
        !out.contains("<script ")
            || out.matches("<script ").count() == out.matches("<script nonce=").count(),
    )?;
    Ok(out)
}

pub struct Desktop {
    db: Mutex<Connection>,
    template: String,
    host: String,
    prefix: String,
    shutdown: Notify,
}
fn reply(code: StatusCode, body: String, html: bool) -> Response {
    respond(code, body, html, CSP.to_owned())
}
fn respond(code: StatusCode, body: String, html: bool, csp: String) -> Response {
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
        ],
        [("content-security-policy", csp)],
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
    let route = parts
        .uri
        .path_and_query()
        .and_then(|path| path.as_str().strip_prefix(&app.prefix))
        .filter(|_| one(h, "host") == Some(&app.host));
    let get = parts.method == Method::GET;
    let (route, input) = if get {
        match route.filter(|s| GETS.contains(s)) {
            Some(r) => (r.to_owned(), None),
            None => return reject(StatusCode::NOT_FOUND, ""),
        }
    } else {
        let Some(r) = route.filter(|s| POSTS.contains(s)) else {
            return reject(StatusCode::FORBIDDEN, "");
        };
        if parts.method != Method::POST
            || one(h, "origin") != Some(&format!("http://{}", app.host))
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
    let result = tokio::task::spawn_blocking(move || -> Result<(String, Option<String>)> {
        let now = Timestamp::now().as_second();
        let mut db = app.db.lock().map_err(|_| Error::Damaged)?;
        let value = if let Some((v, rev)) = input {
            desk::post(&mut db, &route, &v, rev, now)?
        } else {
            desk::read(&mut db, &route, now)?
        };
        drop(db);
        if route.is_empty() {
            let nonce = URL_SAFE_NO_PAD.encode(random::<18>()?);
            let page = ui::render(&app.template.replace(NONCE, &nonce), &value, now)?;
            Ok((page, Some(nonce)))
        } else {
            Ok((value.to_string(), None))
        }
    })
    .await;
    match result {
        Ok(Ok((body, Some(nonce)))) => respond(StatusCode::OK, body, true, page_csp(&nonce)),
        Ok(Ok((body, None))) => reply(StatusCode::OK, body, false),
        Ok(Err(err)) => failure(err, get),
        Err(_) => failure(Error::Damaged, get),
    }
}
pub fn router(app: Arc<Desktop>) -> Router {
    Router::new().fallback(handler).with_state(app)
}
impl Desktop {
    pub fn new(mut db: Connection, host: String) -> Result<Arc<Self>> {
        let address = host
            .parse::<std::net::SocketAddr>()
            .map_err(|_| Error::Invalid)?;
        require(address.ip() == std::net::Ipv4Addr::LOCALHOST)?;
        desk::read(&mut db, "", Timestamp::now().as_second())?;
        Ok(Arc::new(Self {
            db: Mutex::new(db),
            template: nonced(&ui::template()?)?,
            host,
            prefix: format!("/{}/", URL_SAFE_NO_PAD.encode(random::<24>()?)),
            shutdown: Notify::new(),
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
pub async fn run() -> Result<()> {
    let path = store::local_path()?;
    let db = store::open(&path)?;
    let listener = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).await?;
    let app = Desktop::new(db, listener.local_addr()?.to_string())?;
    println!("RunNorm · 有序｜Rust 本机版 v{}\n只在本机保存，不发送通知。退出请点页面右上角「退出」或按 Ctrl+C。", env!("CARGO_PKG_VERSION"));
    println!("页面关闭后可重新打开： {}", app.url());
    std::io::stdout().flush()?;
    if std::env::var_os("RUNNORM_NO_BROWSER").is_none() {
        browse(&app.url());
    }
    app.serve(listener).await
}
