//! 资源表缺口: 「立即备份」, CI 任务明细, 跳转链接, 订阅分组只读预览.
//! Every route goes through the same root helper as 全貌 edits
//! (`sudo -n <helper> backups|backup-run|ci-jobs|links|subs-groups`, JSON on stdin).
//! The helper keeps the whitelists (only registered backup units, only https links without key-like
//! parts, 10-minute limit per backup), so these are shape checks only; the helper checks again.
//! Contract: the server's `gap-contract-20261229.md` (kept on the server, not in this repo).
use serde_json::Value;

/// Read-only routes and the helper action each one runs.
pub const GETS: [(&str, &str); 4] = [
    ("__backups", "backups"),
    ("__ci/jobs", "ci-jobs"),
    ("__links", "links"),
    ("__subs/groups", "subs-groups"),
];

/// Write routes and the helper action each one runs.
pub const POSTS: [(&str, &str); 1] = [("__backups/run", "backup-run")];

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
        assert_eq!(action("__subs/node", false), None);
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
}
