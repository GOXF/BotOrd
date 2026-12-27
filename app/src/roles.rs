//! 「机器定位」: the role table and each machine's position (role, one line, duties, now → target).
//! The source of truth is the server's machine registry; reads and writes go through the same
//! root helper as 全貌 edits (`sudo -n <helper> roles|role|role-undo|role-catalog`, JSON on stdin).
//! These are shape checks only; the helper checks again, backs up and records history.
use serde_json::Value;

/// The two top-level kinds a role belongs to (用户 2026-12-28：电脑 / 服务器).
pub const GROUPS: [&str; 2] = ["电脑", "服务器"];
const POSITION_KEYS: [&str; 5] = ["role", "line", "duties", "now", "target"];

fn text_ok(v: Option<&Value>, max: usize, empty: bool) -> bool {
    match v {
        None => empty,
        Some(Value::String(s)) => {
            (empty || !s.trim().is_empty())
                && s.chars().count() <= max
                && !s.chars().any(char::is_control)
        }
        _ => false,
    }
}

/// Role and machine ids: lowercase letters, digits and `-`, like the registry's machine ids.
pub fn id_ok(s: &str, max: usize) -> bool {
    !s.is_empty()
        && s.len() <= max
        && s.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        && !s.starts_with('-')
}

/// One machine's position; every key is optional and an empty `role` means 未定位.
pub fn valid_position(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let role_ok = match o.get("role") {
        None => true,
        Some(Value::String(r)) => r.is_empty() || id_ok(r, 32),
        _ => false,
    };
    let duties_ok = match o.get("duties") {
        None => true,
        Some(Value::Array(a)) => a.len() <= 20 && a.iter().all(|x| text_ok(Some(x), 40, false)),
        _ => false,
    };
    o.keys().all(|k| POSITION_KEYS.contains(&k.as_str()))
        && role_ok
        && duties_ok
        && text_ok(o.get("line"), 120, true)
        && text_ok(o.get("now"), 200, true)
        && text_ok(o.get("target"), 200, true)
}

/// `POST __machines/role`: `{id, position}`.
pub fn valid_role_edit(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    o.len() == 2
        && o.get("id")
            .and_then(Value::as_str)
            .is_some_and(|s| id_ok(s, 64))
        && o.get("position").is_some_and(valid_position)
}

/// `POST __machines/undo`: `{hid}`, a history entry id as the helper wrote it.
pub fn valid_undo(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    o.len() == 1
        && o.get("hid").and_then(Value::as_str).is_some_and(|s| {
            (1..=64).contains(&s.len()) && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
}

/// `POST __machines/catalog`: `{catalog:[{id,name,group,note?}]}`, the whole table, ids unique.
/// Whether a removed role is still in use is the helper's check (it holds the registry).
pub fn valid_catalog(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let Some(list) = o.get("catalog").and_then(Value::as_array) else {
        return false;
    };
    let mut seen = std::collections::HashSet::new();
    o.len() == 1
        && (1..=30).contains(&list.len())
        && list.iter().all(|r| {
            let Some(r) = r.as_object() else { return false };
            r.keys()
                .all(|k| ["id", "name", "group", "note"].contains(&k.as_str()))
                && r.get("id")
                    .and_then(Value::as_str)
                    .is_some_and(|s| id_ok(s, 32) && seen.insert(s.to_owned()))
                && text_ok(r.get("name"), 20, false)
                && r.get("group")
                    .and_then(Value::as_str)
                    .is_some_and(|g| GROUPS.contains(&g))
                && text_ok(r.get("note"), 120, true)
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn position_shape() {
        for ok in [
            json!({}),
            json!({"role":""}),
            json!({"role":"light","line":"轻量节点","duties":["推送中枢","备份落点"],"now":"负担重","target":"减负"}),
            json!({"role":"pc","duties":[]}),
            json!({"line":"字".repeat(120)}),
        ] {
            assert!(valid_position(&ok), "{ok}");
        }
        for bad in [
            json!({"role":"Main"}),
            json!({"role":"../x"}),
            json!({"role":"-x"}),
            json!({"role":1}),
            json!({"line":"字".repeat(121)}),
            json!({"line":"两行\n文字"}),
            json!({"duties":"推送"}),
            json!({"duties":[""]}),
            json!({"duties":["字".repeat(41)]}),
            json!({"duties":vec!["x";21]}),
            json!({"now":"字".repeat(201)}),
            json!({"ip":"192.0.2.1"}),
            json!(["light"]),
        ] {
            assert!(!valid_position(&bad), "{bad}");
        }
    }
    #[test]
    fn edit_undo_shape() {
        assert!(valid_role_edit(
            &json!({"id":"demo-a","position":{"role":"main"}})
        ));
        assert!(!valid_role_edit(&json!({"id":"demo-a"})));
        assert!(!valid_role_edit(&json!({"id":"Demo","position":{}})));
        assert!(!valid_role_edit(
            &json!({"id":"demo-a","position":{},"x":1})
        ));
        assert!(valid_undo(&json!({"hid":"20261228010203-ab12"})));
        for bad in [
            json!({"hid":""}),
            json!({"hid":"../x"}),
            json!({"hid":"a".repeat(65)}),
            json!({"hid":1}),
            json!({"hid":"a","x":1}),
        ] {
            assert!(!valid_undo(&bad), "{bad}");
        }
    }
    #[test]
    fn catalog_shape() {
        let ok = json!({"catalog":[
            {"id":"pc","name":"电脑","group":"电脑"},
            {"id":"main","name":"主控","group":"服务器","note":"规则与正本"},
        ]});
        assert!(valid_catalog(&ok));
        for bad in [
            json!({"catalog":[]}),
            json!({"catalog":[{"id":"a","name":"甲","group":"手机"}]}),
            json!({"catalog":[{"id":"a","name":"","group":"电脑"}]}),
            json!({"catalog":[{"id":"a","name":"甲","group":"电脑"},{"id":"a","name":"乙","group":"电脑"}]}),
            json!({"catalog":[{"id":"A","name":"甲","group":"电脑"}]}),
            json!({"catalog":[{"id":"a","name":"甲","group":"电脑","color":"red"}]}),
            json!({"catalog":[{"id":"a","name":"字".repeat(21),"group":"电脑"}]}),
            json!({"catalog":vec![json!({"id":"a","name":"甲","group":"电脑"}); 31]}),
            json!({"catalog":[{"id":"a","name":"甲","group":"电脑"}],"x":1}),
        ] {
            assert!(!valid_catalog(&bad), "{bad}");
        }
    }
}
