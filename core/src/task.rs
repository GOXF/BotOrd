use jiff::{civil::DateTime, tz::TimeZone};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

#[derive(Debug, Copy, Clone, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "snake_case")]
enum Phase {
    Open,
    Held,
    Done,
    Cancelled,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct State {
    phase: Phase,
    holder: Option<String>,
    attempt: u64,
    generation: u64,
    expires: Option<u64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Change {
    current: State,
    action: String,
    actor: String,
    generation: u64,
    now: u64,
    until: Option<u64>,
    notice: bool,
    confirmed: bool,
}

pub fn change(input: Change) -> Result<Value, &'static str> {
    use Phase::*;
    let mut s = input.current;
    let owner = s.holder.as_deref() == Some(&input.actor);
    if input.actor.trim().is_empty() || input.generation != s.generation {
        return Err("stale generation or unidentified holder");
    }
    let expired = s.expires.is_some_and(|t| t <= input.now);
    let can_finish = s.phase == Open || (s.phase == Held && owner && !expired);
    let bump = |n: u64| n.checked_add(1).ok_or("counter exhausted");
    match (s.phase, input.action.as_str()) {
        (Open, "claim") | (Held, "take") | (Held, "renew") => {
            if s.phase == Held {
                if input.action == "take" {
                    if owner || !expired || !input.notice || !input.confirmed {
                        return Err("contact owner and confirm takeover");
                    }
                } else if !owner || expired {
                    return Err("cannot renew");
                }
            }
            if input.until.is_none_or(|t| t <= input.now) {
                return Err("future expiry required");
            }
            if input.action != "renew" {
                s.generation = bump(s.generation)?;
            }
            if input.action == "claim" {
                s.attempt = bump(s.attempt)?;
            }
            s.phase = Held;
            s.holder = Some(input.actor);
            s.expires = input.until;
        }
        (Held, "release") if owner => s.phase = Open,
        (_, "finish") if can_finish => s.phase = Done,
        (_, "cancel") if can_finish => s.phase = Cancelled,
        (Done | Cancelled, "reopen") if input.confirmed => s.phase = Open,
        _ => return Err("invalid transition or holder"),
    }
    if s.phase != Held {
        s.generation = bump(s.generation)?;
        s.expires = None;
        s.holder = None;
    }
    Ok(json!(s))
}

pub fn occurrence(
    local: String,
    zone: String,
    period: String,
    index: u32,
) -> Result<Value, &'static str> {
    let tz = TimeZone::get(&zone).map_err(|_| "invalid timezone")?;
    let mut when = local
        .parse::<DateTime>()
        .map_err(|_| "invalid local time")?;
    let days = match period.as_str() {
        "once" if index == 0 => 0,
        "daily" => index,
        "weekly" => index.checked_mul(7).ok_or("date out of range")?,
        _ => return Err("invalid occurrence"),
    };
    if days > 366_000 {
        return Err("date out of range");
    }
    when = when
        .checked_add(jiff::Span::new().days(i64::from(days)))
        .map_err(|_| "date out of range")?;
    // One local slot: earlier offset in a fall fold, advance by the gap in spring.
    let actual = tz
        .to_ambiguous_zoned(when)
        .compatible()
        .map_err(|_| "invalid timezone conversion")?;
    Ok(
        json!({"at":actual.timestamp().as_second(),"wall":when.to_string(),"actual":actual.to_string()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dst_and_invalid_zone() {
        let ny = |s: &str, i| {
            occurrence(s.into(), "America/New_York".into(), "daily".into(), i).unwrap()
        };
        assert!(ny("2026-03-08T02:30:00", 0)["actual"]
            .as_str()
            .unwrap()
            .contains("T03:30:00-04:00"));
        assert!(ny("2026-11-01T01:30:00", 0)["actual"]
            .as_str()
            .unwrap()
            .contains("-04:00"));
        assert_eq!(
            ny("2026-11-01T01:30:00", 1)["at"].as_i64().unwrap()
                - ny("2026-11-01T01:30:00", 0)["at"].as_i64().unwrap(),
            25 * 3600
        );
        assert!(occurrence(
            "2026-01-05T10:00".into(),
            "unknown-zone".into(),
            "once".into(),
            0
        )
        .is_err());
    }
}
