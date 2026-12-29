//! 资源表缺口: 「立即备份」, CI 任务明细, 跳转链接, 订阅分组只读预览.
//! Every route goes through the same root helper as 全貌 edits
//! (`sudo -n <helper> backups|backup-run|ci-jobs|links|subs-groups`, JSON on stdin).
//! The helper keeps the whitelists (only registered backup units, only https links without key-like
//! parts, 10-minute limit per backup), so these are shape checks only; the helper checks again.
//! Contract: the server's `gap-contract-20261229.md` (kept on the server, not in this repo).
//! 订阅分组 (`__subs/groups`, `__subs/node`) work on the subscription source the server configures
//! (the machine that actually serves the subscriptions); the helper's reply carries `source`, its display name.
use serde_json::Value;

/// Read-only routes and the helper action each one runs.
pub const GETS: [(&str, &str); 4] = [
    ("__backups", "backups"),
    ("__ci/jobs", "ci-jobs"),
    ("__links", "links"),
    ("__subs/groups", "subs-groups"),
];

/// Write routes and the helper action each one runs.
pub const POSTS: [(&str, &str); 2] = [
    ("__backups/run", "backup-run"),
    ("__subs/node", "subs-node"),
];

/// Routes that change data a reader may have seen older: they need `If-Match: <rev>`.
pub fn needs_rev(route: &str) -> bool {
    route == "__subs/node"
}

/// The helper's body: the request plus the revision from `If-Match`.
pub fn with_rev(v: &Value, rev: i64) -> Value {
    let mut v = v.clone();
    if let Some(o) = v.as_object_mut() {
        o.insert("rev".into(), Value::from(rev));
    }
    v
}

/// The helper refused because the files changed since the reader's revision (HTTP 409).
pub fn is_stale(out: &str) -> bool {
    serde_json::from_str::<Value>(out)
        .ok()
        .is_some_and(|v| v["ok"] == false && v["reason"] == "stale")
}

/// A node name, or a `文件/分组` path: printable, no control characters, ≤160 chars.
fn label(v: Option<&Value>) -> bool {
    v.and_then(Value::as_str).is_some_and(|s| {
        !s.trim().is_empty() && s.chars().count() <= 160 && !s.chars().any(char::is_control)
    })
}

/// The helper action for a route, if it is one of ours.
pub fn action(route: &str, get: bool) -> Option<&'static str> {
    let table: &[(&str, &str)] = if get { &GETS } else { &POSTS };
    table.iter().find(|(r, _)| *r == route).map(|(_, a)| *a)
}

/// Backup id `<machine-id>:<unit without .timer>`, like `sg-liu:lly-backup`.
pub fn backup_id_ok(s: &str) -> bool {
    let Some((m, u)) = s.split_once(':') else {
        return false;
    };
    (1..=64).contains(&m.len())
        && !m.starts_with('-')
        && m.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        && (1..=90).contains(&u.len())
        && u.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"@._-".contains(&c))
        && !u.contains("..")
}

/// The body a write route must have before the helper sees it.
pub fn valid(route: &str, v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    match route {
        "__backups/run" => {
            o.len() == 1
                && o.get("id")
                    .and_then(Value::as_str)
                    .is_some_and(backup_id_ok)
        }
        // {node, op:"disable"|"enable"} or {node, op:"move", from:"文件/分组", to:"文件/分组"}
        "__subs/node" => {
            label(o.get("node"))
                && match o.get("op").and_then(Value::as_str) {
                    Some("disable" | "enable") => o.len() == 2,
                    Some("move") => {
                        o.len() == 4
                            && label(o.get("from"))
                            && label(o.get("to"))
                            && [o.get("from"), o.get("to")]
                                .iter()
                                .all(|x| x.and_then(Value::as_str).is_some_and(|s| s.contains('/')))
                    }
                    _ => false,
                }
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn routes_map_to_actions() {
        assert_eq!(action("__backups", true), Some("backups"));
        assert_eq!(action("__ci/jobs", true), Some("ci-jobs"));
        assert_eq!(action("__links", true), Some("links"));
        assert_eq!(action("__subs/groups", true), Some("subs-groups"));
        assert_eq!(action("__backups/run", false), Some("backup-run"));
        assert_eq!(action("__backups/run", true), None);
        assert_eq!(action("__backups", false), None);
        assert_eq!(action("__subs/node", false), Some("subs-node"));
        assert_eq!(action("__subs/node", true), None);
        assert!(needs_rev("__subs/node") && !needs_rev("__backups/run"));
    }
    #[test]
    fn backup_run_shape() {
        for ok in [
            "sg-liu:lly-backup",
            "oracle-a1:goplus-a1-backup-daily",
            "a:b@c.d_e",
        ] {
            assert!(valid("__backups/run", &json!({ "id": ok })), "{ok}");
        }
        for bad in [
            json!({"id":"sg-liu"}),
            json!({"id":"../x:y"}),
            json!({"id":"sg-liu:a;rm"}),
            json!({"id":"sg-liu:a b"}),
            json!({"id":"sg-liu:..x"}),
            json!({"id":"SG:x"}),
            json!({"id":"-a:x"}),
            json!({"id":":x"}),
            json!({"id":"a:"}),
            json!({"id": format!("a:{}", "x".repeat(91))}),
            json!({"id":5}),
            json!({"id":"sg-liu:lly-backup","force":true}),
            json!({}),
            json!(["sg-liu:lly-backup"]),
        ] {
            assert!(!valid("__backups/run", &bad), "{bad}");
        }
        assert!(!valid("__subs/node", &json!({"id":"a:b"})));
    }
    #[test]
    fn subs_node_shape() {
        for ok in [
            json!({"node":"东京-直连-Hysteria2 | 50M","op":"disable"}),
            json!({"node":"东京-直连-Hysteria2 | 50M","op":"enable"}),
            json!({"node":"a","op":"move","from":"全部节点/下载","to":"全部节点/日本"}),
        ] {
            assert!(valid("__subs/node", &ok), "{ok}");
        }
        for bad in [
            json!({"node":"a","op":"delete"}),
            json!({"node":"","op":"disable"}),
            json!({"node":"a\nb","op":"disable"}),
            json!({"node":"a","op":"disable","force":true}),
            json!({"node":"a","op":"move","from":"下载","to":"全部节点/日本"}),
            json!({"node":"a","op":"move","from":"全部节点/下载"}),
            json!({"node":5,"op":"enable"}),
            json!({"node":"x".repeat(161),"op":"enable"}),
            json!({"op":"enable"}),
        ] {
            assert!(!valid("__subs/node", &bad), "{bad}");
        }
        let v = with_rev(&json!({"node":"a","op":"enable"}), 42);
        assert_eq!(v["rev"], 42);
        assert!(is_stale(r#"{"ok":false,"reason":"stale","detail":"x"}"#));
        assert!(!is_stale(r#"{"ok":false,"reason":"unknown_node"}"#));
        assert!(!is_stale(r#"{"ok":true}"#));
    }
}
