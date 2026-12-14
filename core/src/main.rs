//! Pure decisions over JSON lines. The adapter, not this binary, owns I/O and authority.
mod capacity;
mod health;
mod routing;
mod task;
use serde::Deserialize;
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    Identity {},
    Route {
        fixed: String,
        budget: u64,
        minimum: u32,
        options: Vec<routing::Candidate>,
    },
    Health {
        facts: health::Observation,
    },
    Capacity {
        budgets: Vec<capacity::Budget>,
    },
    Transition {
        change: task::Change,
    },
    Occurrence {
        local: String,
        zone: String,
        period: String,
        index: u32,
    },
    Gate {
        required: String,
        supplied: String,
        owner: bool,
        authorized: bool,
        active: bool,
        verified: bool,
        closed: bool,
        write: bool,
    },
    Progress {
        started: u64,
        now: u64,
        through: u64,
        active: bool,
        channel: bool,
    },
}

fn decide(req: Request) -> Result<Value, &'static str> {
    match req {
        Request::Identity {} => Ok(json!({
            "protocol":1, "os":std::env::consts::OS, "arch":std::env::consts::ARCH
        })),
        Request::Route {
            fixed,
            budget,
            minimum,
            options,
        } => routing::route(fixed, budget, minimum, options),
        Request::Health { facts } => Ok(health::examine(facts)),
        Request::Capacity { budgets } => Ok(json!({
            "choices":budgets.iter().map(capacity::Budget::evaluate).collect::<Vec<_>>()
        })),
        Request::Transition { change } => task::change(change),
        Request::Occurrence {
            local,
            zone,
            period,
            index,
        } => task::occurrence(local, zone, period, index),
        Request::Gate {
            required,
            supplied,
            owner,
            authorized,
            active,
            verified,
            closed,
            write,
        } => {
            let reason = if !active {
                "inactive"
            } else if !owner {
                "stale-owner"
            } else if !authorized {
                "revoked"
            } else if required.is_empty() || required != supplied {
                "stale-rules"
            } else if write && closed {
                "manual-only"
            } else if write && !verified {
                "unverified"
            } else {
                "ok"
            };
            Ok(json!({"ok": reason=="ok", "reason": reason}))
        }
        Request::Progress {
            started,
            now,
            through,
            active,
            channel,
        } => {
            const PERIOD: u64 = 30 * 60;
            if now < started || through < started || (through - started) % PERIOD != 0 {
                return Err("bad clock");
            }
            let state = if !active {
                "stopped"
            } else if !channel {
                "unarranged"
            } else {
                "scheduled"
            };
            let mut due = vec![];
            if active && channel && now >= through {
                // Bound each catch-up page without losing its cursor.
                for n in 1..=((now - through) / PERIOD).min(96) {
                    due.push(through + n * PERIOD);
                }
            }
            Ok(json!({"state":state,"due":due}))
        }
    }
}

fn line(input: &str) -> Value {
    match serde_json::from_str(input)
        .map_err(|_| "invalid request")
        .and_then(decide)
    {
        Ok(x) => x,
        Err(reason) => json!({"error":reason}),
    }
}

fn main() -> io::Result<()> {
    let mut out = io::stdout().lock();
    for input in io::stdin().lock().lines() {
        writeln!(out, "{}", line(&input?))?;
        out.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_implicit_defaults() {
        assert!(line(r#"{"op":"gate","owner":true}"#)["error"].is_string());
        assert!(line(r#"{"op":"progress","now":true}"#)["error"].is_string());
    }

    #[test]
    fn bounds() {
        for (min, count) in [(29, 0), (30, 1), (60, 2), (61, 2), (90, 3), (10000, 96)] {
            let result = decide(Request::Progress {
                started: 0,
                through: 0,
                now: min * 60,
                active: true,
                channel: true,
            })
            .unwrap();
            assert_eq!(result["due"].as_array().unwrap().len(), count);
        }
    }
}
