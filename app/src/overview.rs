//! 「全貌」: machines, routes, monitors, domains, credentials and providers on one page.
//! A root timer writes an allow-listed copy of the server inventory (no passwords, tokens or URL
//! keys, only vault entry names); edits and 「立即刷新」 go through a root helper on stdin.
use serde_json::{json, Value};

const LIMIT: u64 = 4_000_000;
/// `due` is the push date (devices.json `due`, from which the expiry reminders are generated);
/// `expiry` stays as a free-text note.
pub const EDITABLE: [&str; 5] = ["uses", "note", "expiry", "due", "provider_url"];

/// `YYYY-MM-DD` or `YYYY-MM-DD HH:MM` / `YYYY-MM-DDTHH:MM` (Beijing time); empty clears it.
pub fn valid_due(s: &str) -> bool {
    let b = s.as_bytes();
    let num = |r: std::ops::Range<usize>| -> Option<u32> {
        let t = s.get(r)?;
        if t.bytes().all(|c| c.is_ascii_digit()) {
            t.parse().ok()
        } else {
            None
        }
    };
    if s.is_empty() {
        return true;
    }
    if !(b.len() == 10 || b.len() == 16) || b[4] != b'-' || b[7] != b'-' {
        return false;
    }
    let date_ok = matches!((num(0..4), num(5..7), num(8..10)),
        (Some(y), Some(m), Some(d)) if (2000..=2100).contains(&y) && (1..=12).contains(&m) && (1..=31).contains(&d));
    if b.len() == 10 {
        return date_ok;
    }
    date_ok
        && (b[10] == b' ' || b[10] == b'T')
        && b[13] == b':'
        && matches!((num(11..13), num(14..16)), (Some(h), Some(m)) if h < 24 && m < 60)
}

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
    read_at(&feed_path(), devices)
}

fn read_at(path: &std::path::Path, devices: &str) -> String {
    let devs = serde_json::from_str::<Value>(devices).unwrap_or(json!({"ok": false}));
    let fail =
        |detail: &str| json!({"ok": true, "inv": {"detail": detail}, "devices": devs}).to_string();
    let Ok(meta) = std::fs::metadata(path) else {
        return fail("本机还没有全貌清单副本。");
    };
    if meta.len() > LIMIT {
        return fail("全貌清单副本过大，没有读取。");
    }
    let Ok(bytes) = std::fs::read(path) else {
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
        ("due", Some(Value::String(s))) => valid_due(s),
        (f, Some(Value::String(s))) if EDITABLE.contains(&f) && f != "uses" => {
            s.chars().count() <= 600
        }
        _ => false,
    };
    id_ok && value_ok && o.len() == 3
}

/// Shape check for 待办 write-back (`botord-overview todo`): add / done / undone / edit.
/// The root helper checks again (the file must exist, the id must match a line) and backs up first.
pub fn valid_todo(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let s = |k: &str| o.get(k).and_then(|x| x.as_str());
    let text_ok = || {
        s("text").is_some_and(|t| {
            !t.trim().is_empty() && t.chars().count() <= 300 && !t.chars().any(char::is_control)
        })
    };
    let id_ok = || {
        s("id").is_some_and(|id| {
            (1..=128).contains(&id.len())
                && id
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"_-:.".contains(&c))
                && !id.contains("..")
        })
    };
    let file_ok = || {
        s("file").is_some_and(|f| {
            (1..=64).contains(&f.len())
                && f.bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
        })
    };
    match s("op") {
        Some("add") => o.len() == 3 && file_ok() && text_ok(),
        Some("done" | "undone") => o.len() == 2 && id_ok(),
        Some("edit") => o.len() == 3 && id_ok() && text_ok(),
        _ => false,
    }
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
        for ok in ["2027-01-31", "2027-01-31 18:00", "2027-01-31T18:00", ""] {
            assert!(
                valid_edit(&json!({"id":"line5","field":"due","value":ok})),
                "{ok}"
            );
        }
        for bad in [
            "2027-1-31",
            "2027-13-01",
            "2027-01-32",
            "2027-01-31 24:00",
            "2027-01-31 18:60",
            "2027-01-31 18:00:00",
            "2027/01/31",
            "明年一月",
            "2027-01-31x18:00",
        ] {
            assert!(
                !valid_edit(&json!({"id":"line5","field":"due","value":bad})),
                "{bad}"
            );
        }
        assert!(!valid_edit(
            &json!({"id":"line5","field":"due","value":20270131})
        ));
        assert!(!valid_edit(
            &json!({"id":"a","field":"note","value":"x","more":1})
        ));
    }
    #[test]
    fn todo_shape() {
        for ok in [
            json!({"op":"add","file":"demo-proj","text":"补一条待办"}),
            json!({"op":"done","id":"demo-proj:0a1b2c3d"}),
            json!({"op":"undone","id":"demo_proj:0a1b2c3d"}),
            json!({"op":"edit","id":"demo-proj:0a1b2c3d","text":"改过的文字"}),
            json!({"op":"add","file":"a","text":"字".repeat(300)}),
        ] {
            assert!(valid_todo(&ok), "{ok}");
        }
        for bad in [
            json!({"op":"add","file":"../etc","text":"x"}),
            json!({"op":"add","file":"demo.md","text":"x"}),
            json!({"op":"add","file":"a".repeat(65),"text":"x"}),
            json!({"op":"add","file":"demo","text":"字".repeat(301)}),
            json!({"op":"add","file":"demo","text":"两行\n文字"}),
            json!({"op":"add","file":"demo","text":"   "}),
            json!({"op":"add","file":"demo"}),
            json!({"op":"add","file":"demo","text":"x","id":"demo:1"}),
            json!({"op":"done","id":"demo:1","text":"x"}),
            json!({"op":"done","id":"../x"}),
            json!({"op":"done","id":"a/b"}),
            json!({"op":"done","id":""}),
            json!({"op":"edit","id":"demo:1","text":""}),
            json!({"op":"delete","id":"demo:1"}),
            json!({"op":1,"id":"demo:1"}),
            json!(["done"]),
        ] {
            assert!(!valid_todo(&bad), "{bad}");
        }
    }
    #[test]
    fn read_fixture_keeps_new_blocks() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../tests/fixtures/overview-p2.json");
        let v: Value = serde_json::from_str(&read_at(&path, "{}")).unwrap();
        let inv = &v["inv"];
        for key in [
            "jobs",
            "push_channels",
            "ci",
            "sites",
            "project_machines",
            "cloud_accounts",
            "routing",
            "provider_links",
            "ssh_keys",
            "backups",
        ] {
            assert!(!inv[key].is_null(), "{key}");
        }
        assert_eq!(inv["todos"][0]["gh"]["mark"], json!("merged"));
        assert!(inv["machines"][0]["roles"].is_array());
        assert!(inv.get("machine_extra").is_none());
        assert!(valid_due(inv["machines"][0]["due"].as_str().unwrap()));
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
