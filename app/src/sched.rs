//! 「定时」页: every machine's scheduled jobs, and the frequency of the registered ones.
//! The source of truth is the server's schedule registry (kept on the server, not in this repo);
//! reads and writes go through the same root helper as 全貌 edits
//! (`sudo -n <helper> sched|sched-set|sched-undo`, JSON on stdin). The helper keeps the whitelist
//! (only registered jobs, only their frequency), backs up, reads the timer back, rolls back on a bad
//! read-back and writes the audit log. These are shape checks only; the helper checks again.
use serde_json::{Map, Value};

/// Frequency presets the page offers (Beijing time).
pub const PRESETS: [&str; 5] = ["interval", "hourly", "daily", "weekly", "custom"];

/// Registry ids: lowercase letters, digits and `-`, like `spof-backup`.
pub fn id_ok(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && s.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        && !s.starts_with('-')
}

fn int_in(v: Option<&Value>, lo: u64, hi: u64) -> bool {
    v.and_then(Value::as_u64)
        .is_some_and(|n| (lo..=hi).contains(&n))
}

/// `HH:MM`, 00:00–23:59.
pub fn hm_ok(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() == 5
        && b[2] == b':'
        && [0, 1, 3, 4].iter().all(|&i| b[i].is_ascii_digit())
        && (b[0] - b'0') * 10 + (b[1] - b'0') < 24
        && b[3] < b'6'
}

/// A custom expression goes to the helper as is (systemd OnCalendar or the five cron fields);
/// only these characters are allowed, so it can never carry a shell or a second line.
pub fn expr_ok(s: &str) -> bool {
    let t = s.trim();
    (1..=100).contains(&t.chars().count())
        && t.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b" *,/:.~+_-".contains(&c))
}

fn keys_are(o: &Map<String, Value>, want: &[&str]) -> bool {
    o.len() == want.len() && want.iter().all(|k| o.contains_key(*k))
}

/// One frequency: `{preset, …}` with exactly the fields that preset needs.
pub fn valid_freq(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    let s = |k: &str| o.get(k).and_then(Value::as_str);
    match s("preset") {
        Some("interval") => {
            keys_are(o, &["preset", "minutes"]) && int_in(o.get("minutes"), 1, 1440)
        }
        Some("hourly") => keys_are(o, &["preset", "minute"]) && int_in(o.get("minute"), 0, 59),
        Some("daily") => keys_are(o, &["preset", "time"]) && s("time").is_some_and(hm_ok),
        Some("weekly") => {
            keys_are(o, &["preset", "days", "time"])
                && s("time").is_some_and(hm_ok)
                && o.get("days").and_then(Value::as_array).is_some_and(|d| {
                    (1..=7).contains(&d.len()) && d.iter().all(|x| int_in(Some(x), 1, 7))
                })
        }
        Some("custom") => keys_are(o, &["preset", "expr"]) && s("expr").is_some_and(expr_ok),
        _ => false,
    }
}

/// `POST __sched/set`: `{id, freq}`.
pub fn valid_set(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    keys_are(o, &["id", "freq"])
        && o.get("id").and_then(Value::as_str).is_some_and(id_ok)
        && o.get("freq").is_some_and(valid_freq)
}

/// `POST __sched/undo`: `{id}` — undo that job's last change (the helper checks it still applies).
pub fn valid_undo(v: &Value) -> bool {
    let Some(o) = v.as_object() else { return false };
    keys_are(o, &["id"]) && o.get("id").and_then(Value::as_str).is_some_and(id_ok)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn freq_shape() {
        for ok in [
            json!({"preset":"interval","minutes":10}),
            json!({"preset":"interval","minutes":1440}),
            json!({"preset":"hourly","minute":0}),
            json!({"preset":"daily","time":"05:10"}),
            json!({"preset":"daily","time":"23:59"}),
            json!({"preset":"weekly","days":[1,7],"time":"06:00"}),
            json!({"preset":"custom","expr":"*-*-* 04:00:00 Asia/Shanghai"}),
            json!({"preset":"custom","expr":"10 21 * * 1-5"}),
        ] {
            assert!(valid_freq(&ok), "{ok}");
        }
        for bad in [
            json!({}),
            json!({"preset":"yearly"}),
            json!({"preset":"interval","minutes":0}),
            json!({"preset":"interval","minutes":1441}),
            json!({"preset":"interval","minutes":"10"}),
            json!({"preset":"interval","minutes":10,"unit":"x.timer"}),
            json!({"preset":"hourly","minute":60}),
            json!({"preset":"daily","time":"24:00"}),
            json!({"preset":"daily","time":"5:10"}),
            json!({"preset":"daily","time":"05:60"}),
            json!({"preset":"weekly","days":[],"time":"06:00"}),
            json!({"preset":"weekly","days":[0],"time":"06:00"}),
            json!({"preset":"weekly","days":[1],"time":"06:00","x":1}),
            json!({"preset":"custom","expr":""}),
            json!({"preset":"custom","expr":"* * * * *; rm -rf /"}),
            json!({"preset":"custom","expr":"$(id)"}),
            json!({"preset":"custom","expr":"a'b"}),
            json!({"preset":"custom","expr":"a\nb"}),
            json!({"preset":"custom","expr":"x".repeat(101)}),
        ] {
            assert!(!valid_freq(&bad), "{bad}");
        }
    }

    #[test]
    fn set_and_undo_shape() {
        let f = json!({"preset":"daily","time":"05:10"});
        assert!(valid_set(&json!({"id":"spof-backup","freq":f})));
        assert!(!valid_set(&json!({"id":"spof-backup"})));
        assert!(!valid_set(&json!({"id":"Spof","freq":f})));
        assert!(!valid_set(&json!({"id":"../etc","freq":f})));
        assert!(!valid_set(&json!({"id":"-x","freq":f})));
        assert!(!valid_set(
            &json!({"id":"spof-backup","freq":f,"unit":"x.timer"})
        ));
        assert!(valid_undo(&json!({"id":"goplus-a1-pull"})));
        assert!(!valid_undo(&json!({"id":"goplus-a1-pull","hid":"x"})));
        assert!(!valid_undo(&json!({"id":""})));
        assert!(!valid_undo(&json!([])));
    }
}
