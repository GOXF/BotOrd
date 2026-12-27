//! 「全貌」: machines, routes, monitors, domains, credentials and providers on one page.
//! A root timer writes an allow-listed copy of the server inventory (no passwords, tokens or URL
//! keys, only vault entry names); edits and 「立即刷新」 go through a root helper on stdin.
use serde_json::{json, Value};

const LIMIT: u64 = 4_000_000;
pub const EDITABLE: [&str; 4] = ["uses", "note", "expiry", "provider_url"];

fn feed_path() -> std::path::PathBuf {
    std::env::var_os("BOTORD_OVERVIEW")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| "/var/lib/botord-feed/overview.json".into())
}

pub fn helper_bin() -> String {
    std::env::var("BOTORD_OVERVIEW_CTL")
        .unwrap_or_else(|_| "/usr/local/sbin/botord-overview".into())
}

/// The inventory copy plus the live device list (`devices` is the 设备 feed as JSON text).
pub fn read(devices: &str) -> String {
    let devs = serde_json::from_str::<Value>(devices).unwrap_or(json!({"ok": false}));
    let path = feed_path();
    let fail =
        |detail: &str| json!({"ok": true, "inv": {"detail": detail}, "devices": devs}).to_string();
    let Ok(meta) = std::fs::metadata(&path) else {
        return fail("本机还没有全貌清单副本。");
    };
    if meta.len() > LIMIT {
        return fail("全貌清单副本过大，没有读取。");
    }
    let Ok(bytes) = std::fs::read(&path) else {
        return fail("读不到全貌清单副本（权限不足）。");
    };
    match serde_json::from_slice::<Value>(&bytes) {
        Ok(inv) if inv.is_object() => json!({"ok": true, "inv": inv, "devices": devs}).to_string(),
        _ => fail("全貌清单副本格式不对。"),
    }
}

/// Shape check before the root helper sees an edit; the helper checks again and backs up first.
pub fn valid_edit(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let id_ok = o.get("id").and_then(|x| x.as_str()).is_some_and(|id| {
        !id.is_empty()
            && id.len() <= 64
            && id
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
    });
    let field = o.get("field").and_then(|x| x.as_str()).unwrap_or("");
    let value_ok = match (field, o.get("value")) {
        ("uses", Some(Value::Array(a))) => {
            a.len() <= 30
                && a.iter()
                    .all(|x| x.as_str().is_some_and(|s| s.chars().count() <= 300))
        }
        (f, Some(Value::String(s))) if EDITABLE.contains(&f) && f != "uses" => {
            s.chars().count() <= 600
        }
        _ => false,
    };
    id_ok && value_ok && o.len() == 3
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn edit_shape() {
        assert!(valid_edit(
            &json!({"id":"sg-liu","field":"note","value":"x"})
        ));
        assert!(valid_edit(
            &json!({"id":"line5","field":"uses","value":["代理｜节点"]})
        ));
        assert!(!valid_edit(
            &json!({"id":"sg-liu","field":"ip","value":"192.0.2.1"})
        ));
        assert!(!valid_edit(
            &json!({"id":"../x","field":"note","value":"x"})
        ));
        assert!(!valid_edit(&json!({"id":"a","field":"uses","value":"x"})));
        assert!(!valid_edit(
            &json!({"id":"a","field":"note","value":"x","more":1})
        ));
    }
    #[test]
    fn read_missing_feed() {
        std::env::set_var("BOTORD_OVERVIEW", "/nonexistent/overview.json");
        let v: Value = serde_json::from_str(&read(r#"{"ok":true,"devices":[]}"#)).unwrap();
        assert_eq!(v["ok"], json!(true));
        assert!(v["inv"]["detail"].as_str().unwrap().contains("副本"));
        assert_eq!(v["devices"]["ok"], json!(true));
    }
}
