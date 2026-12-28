//! 「这台能做什么」: each machine's fixed work, spare capacity and the extra jobs it can take,
//! plus what the user adjusts by hand (extra jobs, hidden suggestions, assigned jobs, a note).
//! The source of truth is the server's machine registry (`ability` key per machine); reads and writes
//! go through the same root helper as 全貌 edits (`sudo -n <helper> ability|ability-edit|ability-undo`,
//! JSON on stdin). The helper computes capacity and suggestions, checks again, backs up, re-reads
//! before writing and records history. These are shape checks only. Nothing here moves a service.
use serde_json::{Map, Value};

/// The lists a user can add to or remove from.
pub const FIELDS: [&str; 3] = ["extra", "hide", "assigned"];
const ITEM_LEN: usize = 40;
const NOTE_LEN: usize = 300;

fn text_ok(s: &str, max: usize, empty: bool) -> bool {
    (empty || !s.trim().is_empty()) && s.chars().count() <= max && !s.chars().any(char::is_control)
}

/// Machine and job ids: lowercase letters, digits and `-`, like the registry's machine ids.
pub fn id_ok(s: &str, max: usize) -> bool {
    !s.is_empty()
        && s.len() <= max
        && s.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        && !s.starts_with('-')
}

fn keys_are(o: &Map<String, Value>, want: &[&str]) -> bool {
    o.len() == want.len() && want.iter().all(|k| o.contains_key(*k))
}

/// `POST __machines/ability/edit`: one change to one machine.
/// `{id, op:"add"|"remove", field:"extra"|"hide"|"assigned", value}` or `{id, op:"note", value}`.
/// `hide` takes a job id from the helper's job list; the others take a line of text.
pub fn valid_edit(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let s = |k: &str| o.get(k).and_then(Value::as_str);
    if !s("id").is_some_and(|x| id_ok(x, 64)) {
        return false;
    }
    match s("op") {
        Some("note") => {
            keys_are(o, &["id", "op", "value"])
                && s("value").is_some_and(|x| text_ok(x, NOTE_LEN, true))
        }
        Some("add" | "remove") => {
            keys_are(o, &["id", "op", "field", "value"])
                && match s("field") {
                    Some("hide") => s("value").is_some_and(|x| id_ok(x, 32)),
                    Some(f) if FIELDS.contains(&f) => {
                        s("value").is_some_and(|x| text_ok(x, ITEM_LEN, false))
                    }
                    _ => false,
                }
        }
        _ => false,
    }
}

/// `POST __machines/ability/undo`: `{hid}`, a history entry id as the helper wrote it.
pub fn valid_undo(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    o.len() == 1
        && o.get("hid").and_then(Value::as_str).is_some_and(|s| {
            (1..=64).contains(&s.len()) && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn edit_shape() {
        for ok in [
            json!({"id":"demo-a","op":"add","field":"extra","value":"轻量常驻脚本"}),
            json!({"id":"demo-a","op":"remove","field":"assigned","value":"盯价"}),
            json!({"id":"demo-a","op":"add","field":"hide","value":"download"}),
            json!({"id":"demo-a","op":"note","value":""}),
            json!({"id":"demo-a","op":"note","value":"字".repeat(300)}),
            json!({"id":"demo-a","op":"add","field":"extra","value":"字".repeat(40)}),
        ] {
            assert!(valid_edit(&ok), "{ok}");
        }
        for bad in [
            json!({"id":"Demo","op":"note","value":""}),
            json!({"id":"demo-a","op":"note","value":"两行\n文字"}),
            json!({"id":"demo-a","op":"note","value":"字".repeat(301)}),
            json!({"id":"demo-a","op":"note","field":"extra","value":"a"}),
            json!({"id":"demo-a","op":"add","field":"extra","value":""}),
            json!({"id":"demo-a","op":"add","field":"extra","value":"字".repeat(41)}),
            json!({"id":"demo-a","op":"add","field":"hide","value":"Not Id"}),
            json!({"id":"demo-a","op":"add","field":"roles","value":"a"}),
            json!({"id":"demo-a","op":"move","field":"extra","value":"a"}),
            json!({"id":"demo-a","op":"add","field":"extra"}),
            json!({"id":"demo-a","op":"add","field":"extra","value":"a","x":1}),
            json!({"id":"demo-a","op":"add","field":"extra","value":1}),
            json!(["demo-a"]),
        ] {
            assert!(!valid_edit(&bad), "{bad}");
        }
    }
    #[test]
    fn undo_shape() {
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
}
