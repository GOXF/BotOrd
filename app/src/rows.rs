//! BotRows web bundle under `/rows/` and per-user interface preferences (`__prefs`).
//! The bundle directory comes from `BOTORD_WEB_DIR`; unset means `/rows/` answers 404.
use crate::*;
use serde_json::json;
use std::{
    fs,
    path::{Path, PathBuf},
    sync::Mutex,
};

/// Only for `/rows/`: the bundle loads its own JS files; the workbench keeps the stricter global CSP.
pub const CSP: &str = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; manifest-src 'self'";
const MAX_FILE: u64 = 32 << 20;
const MAX_PREFS: usize = 256 * 1024;

pub struct Rows {
    pub web: Option<PathBuf>,
    prefs: Mutex<Value>,
    file: Option<PathBuf>,
}
impl Rows {
    /// `web`: the bundle directory (usually a `current` symlink, resolved on every request so a
    /// switch needs no restart). `file`: where preferences persist; `None` keeps them in memory only.
    pub fn new(web: Option<PathBuf>, file: Option<PathBuf>) -> Self {
        let saved = file
            .as_ref()
            .and_then(|f| fs::read(f).ok())
            .filter(|b| b.len() <= MAX_PREFS)
            .and_then(|b| parse_json(&b).ok())
            .filter(|v| v["views"].is_object())
            .unwrap_or_else(|| json!({"views":{}}));
        Self {
            web,
            prefs: Mutex::new(saved),
            file,
        }
    }
    /// Beside the ledger, like the access and session files.
    pub fn from_env(ledger: &Path) -> Result<Self> {
        let web = std::env::var_os("BOTORD_WEB_DIR")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from);
        let file = ledger.parent().ok_or(Error::Invalid)?.join("prefs.json");
        Ok(Self::new(web, Some(file)))
    }
    /// GET returns saved views plus the defaults; POST sets one view, or resets one view or all.
    pub fn prefs(&self, input: Option<&Value>) -> Result<Value> {
        let mut saved = self.prefs.lock().map_err(|_| Error::Damaged)?;
        if let Some(v) = input {
            let mut next = saved.clone();
            change(&mut next["views"], v)?;
            require(next.to_string().len() <= MAX_PREFS)?;
            self.persist(&next)?;
            *saved = next;
        }
        Ok(json!({"ok":true,"defaults":default_view(),"views":saved["views"]}))
    }
    /// `GET __prefs?page=<页名>` (BotRows web/desktop): that page's saved columns/order/hidden,
    /// missing keys as `[]`; a page never saved answers without them, so the page keeps its own default.
    pub fn page(&self, page: &str) -> Result<Value> {
        require(name(page, 40))?;
        let saved = self.prefs.lock().map_err(|_| Error::Damaged)?;
        let mut out = json!({"ok":true,"page":page,"defaults":default_view()});
        if let Some(row) = saved["views"].get(page).and_then(Value::as_object) {
            for k in ["columns", "order", "hidden"] {
                out[k] = row.get(k).cloned().unwrap_or_else(|| json!([]));
            }
        }
        Ok(out)
    }
    fn persist(&self, value: &Value) -> Result<()> {
        let Some(file) = &self.file else {
            return Ok(());
        };
        let tmp = file.with_extension("json.tmp");
        let _ = fs::remove_file(&tmp);
        let mut opts = fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        use std::io::Write;
        let mut f = opts.open(&tmp)?;
        f.write_all(value.to_string().as_bytes())?;
        f.sync_all()?;
        fs::rename(&tmp, file)?;
        Ok(())
    }
}
/// `null` columns/order mean "the page's own default"; nothing hidden by default.
fn default_view() -> Value {
    json!({"columns":null,"order":null,"hidden":[]})
}
fn name(s: &str, max: usize) -> bool {
    !s.is_empty()
        && s.chars().count() <= max
        && s.chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_' | '.' | ':'))
}
fn names(v: &Value) -> Result<Value> {
    let items = list(v)?;
    let mut seen = std::collections::BTreeSet::new();
    require(items.len() <= 100)?;
    for item in items {
        let s = string(item)?;
        require(name(s, 80) && seen.insert(s))?;
    }
    Ok(v.clone())
}
/// The page name of a `GET __prefs?page=<名>` query (percent-decoded), `None` for anything else.
pub fn page_query(route: &str) -> Option<String> {
    let q = route.strip_prefix("__prefs?page=")?;
    let bytes = q.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'%' => {
                let hex = std::str::from_utf8(bytes.get(i + 1..i + 3)?).ok()?;
                out.push(u8::from_str_radix(hex, 16).ok()?);
                i += 3;
            }
            b'&' | b'#' | b'+' => return None,
            c => {
                out.push(c);
                i += 1;
            }
        }
    }
    String::from_utf8(out).ok().filter(|s| name(s, 40))
}
/// BotRows sends `page` where the workbench sends `view`; both name the same entry.
/// `{page, columns:[], order:[], hidden:[]}` (all three empty) is BotRows' 「恢复默认」.
fn alias(v: &Value) -> Result<Value> {
    let Some(page) = v.get("page") else {
        return Ok(v.clone());
    };
    require(v.get("view").is_none())?;
    let mut next = object(v)?.clone();
    next.remove("page");
    let empty = |k: &str| {
        next.get(k)
            .and_then(Value::as_array)
            .is_some_and(Vec::is_empty)
    };
    if ["columns", "order", "hidden"].iter().all(|k| empty(k)) {
        return Ok(json!({"view": page, "reset": true}));
    }
    next.insert("view".into(), page.clone());
    Ok(Value::Object(next))
}
fn change(views: &mut Value, v: &Value) -> Result<()> {
    keys(
        v,
        &[],
        &["view", "page", "columns", "order", "hidden", "reset"],
    )?;
    let v = &alias(v)?;
    let views = views.as_object_mut().ok_or(Error::Damaged)?;
    let view = match v.get("view") {
        Some(x) => Some(
            string(x)
                .ok()
                .filter(|s| name(s, 40))
                .ok_or(Error::Invalid)?,
        ),
        None => None,
    };
    if v.get("reset").is_some() {
        // 恢复默认: one view, or every view when none is named.
        require(v["reset"] == true && object(v)?.len() == 1 + usize::from(view.is_some()))?;
        match view {
            Some(name) => drop(views.remove(name)),
            None => views.clear(),
        }
        return Ok(());
    }
    let view = view.ok_or(Error::Invalid)?;
    let mut row = json!({});
    for k in ["columns", "order", "hidden"] {
        if let Some(x) = v.get(k) {
            row[k] = names(x)?;
        }
    }
    require(!object(&row)?.is_empty() && (views.contains_key(view) || views.len() < 64))?;
    views.insert(view.to_owned(), row);
    Ok(())
}
/// A file of the bundle for the path after `/rows/` (query already removed): body, type, cache.
/// Unknown page-like paths fall back to `index.html` (the app routes them); anything else is `None`.
pub fn file(web: &Path, rel: &str) -> Option<(Vec<u8>, &'static str, &'static str)> {
    let parts: Vec<&str> = rel.split('/').filter(|s| !s.is_empty()).collect();
    let safe = |s: &&str| {
        !s.starts_with('.')
            && s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"-_.@~+".contains(&c))
    };
    if !parts.iter().all(safe) {
        return None;
    }
    let root = fs::canonicalize(web).ok()?;
    let wanted = parts.iter().fold(root.clone(), |p, s| p.join(s));
    let found = fs::canonicalize(&wanted)
        .ok()
        .filter(|p| p.starts_with(&root) && p.is_file());
    let (path, index) = match found {
        Some(p) => (p.clone(), p == root.join("index.html")),
        // Missing paths that look like app routes (no extension) get the app shell.
        None if parts.last().is_none_or(|s| !s.contains('.')) => (root.join("index.html"), true),
        None => return None,
    };
    let meta = fs::metadata(&path).ok().filter(|m| m.is_file())?;
    if meta.len() > MAX_FILE {
        return None;
    }
    let body = fs::read(&path).ok()?;
    let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("");
    let kind = match ext.to_ascii_lowercase().as_str() {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" | "map" => "application/json",
        "webmanifest" => "application/manifest+json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "ico" => "image/x-icon",
        "woff2" => "font/woff2",
        "woff" => "font/woff",
        "ttf" => "font/ttf",
        "wasm" => "application/wasm",
        "txt" => "text/plain; charset=utf-8",
        _ => "application/octet-stream",
    };
    // Vite puts content-hashed names under assets/; everything else must revalidate.
    let cache = if !index && parts.first() == Some(&"assets") {
        "private, max-age=31536000, immutable"
    } else {
        "no-cache"
    };
    Some((body, kind, cache))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn prefs_set_reset_and_refuse() -> Result<()> {
        let rows = Rows::new(None, None);
        let set = json!({"view":"machines","columns":["name","cpu"],"hidden":["tech"]});
        let out = rows.prefs(Some(&set))?;
        assert_eq!(out["views"]["machines"]["columns"], json!(["name", "cpu"]));
        assert_eq!(out["defaults"]["hidden"], json!([]));
        for bad in [
            json!({"view":"m","columns":["a","a"]}),
            json!({"view":"../x","columns":["a"]}),
            json!({"view":"m"}),
            json!({"view":"m","columns":"a"}),
            json!({"view":"m","extra":1}),
            json!({"reset":false}),
            json!({"view":"m","reset":true,"columns":["a"]}),
        ] {
            assert!(rows.prefs(Some(&bad)).is_err(), "{bad}");
        }
        rows.prefs(Some(&json!({"view":"tasks","order":["a","b"]})))?;
        let out = rows.prefs(Some(&json!({"view":"machines","reset":true})))?;
        assert!(out["views"].get("machines").is_none() && out["views"]["tasks"].is_object());
        assert_eq!(
            rows.prefs(Some(&json!({"reset":true})))?["views"],
            json!({})
        );
        Ok(())
    }
    #[test]
    fn page_alias_for_botrows() -> Result<()> {
        let rows = Rows::new(None, None);
        // never saved: no columns, so the page keeps its default
        let out = rows.page("lines.groups")?;
        assert_eq!(out["page"], "lines.groups");
        assert!(out.get("columns").is_none());
        let set = json!({"page":"lines.groups","columns":["file","type"],"order":["-missing"],"hidden":[]});
        rows.prefs(Some(&set))?;
        let out = rows.page("lines.groups")?;
        assert_eq!(out["columns"], json!(["file", "type"]));
        assert_eq!(out["order"], json!(["-missing"]));
        assert_eq!(out["hidden"], json!([]));
        // same entry as the workbench's `view`
        assert!(rows.prefs(None)?["views"]["lines.groups"].is_object());
        rows.prefs(Some(&json!({"view":"lines.groups","hidden":["tech"]})))?;
        assert_eq!(rows.page("lines.groups")?["hidden"], json!(["tech"]));
        assert_eq!(rows.page("lines.groups")?["columns"], json!([]));
        // all three empty = 恢复默认
        rows.prefs(Some(
            &json!({"page":"lines.groups","columns":[],"order":[],"hidden":[]}),
        ))?;
        assert!(rows.page("lines.groups")?.get("columns").is_none());
        for bad in [
            json!({"page":"a","view":"a","columns":["x"]}),
            json!({"page":"../a","columns":["x"]}),
            json!({"page":5,"columns":["x"]}),
        ] {
            assert!(rows.prefs(Some(&bad)).is_err(), "{bad}");
        }
        assert!(rows.page("../x").is_err());
        Ok(())
    }
    #[test]
    fn page_query_parse() {
        assert_eq!(
            page_query("__prefs?page=machines").as_deref(),
            Some("machines")
        );
        assert_eq!(
            page_query("__prefs?page=lines.groups").as_deref(),
            Some("lines.groups")
        );
        assert_eq!(
            page_query("__prefs?page=%E6%9C%BA%E5%99%A8").as_deref(),
            Some("机器")
        );
        for bad in [
            "__prefs",
            "__prefs?page=",
            "__prefs?page=a&b=1",
            "__prefs?page=..%2Fx",
            "__prefs?page=%zz",
            "__prefs?view=a",
            "__prefsx?page=a",
            "__prefs?page=a+b",
        ] {
            assert_eq!(page_query(bad), None, "{bad}");
        }
    }
}
