//! W16: data freshness, loop progress and worker liveness are independent clocks.
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    now: u64,
    collected: Option<u64>,
    error: bool,
    loop_step: Option<u64>,
    #[serde(default)]
    direct_loop: bool,
    heartbeat: Option<u64>,
    executor: Option<u64>,
    progress: Option<u64>,
    pressure: Option<bool>,
    computing: Option<bool>,
    approval: bool,
    dependency: bool,
    previous_limit: u32,
    max_heavy: u32,
}

pub fn examine(f: Observation) -> Value {
    let age = |at: Option<u64>| at.and_then(|t| f.now.checked_sub(t));
    let stale = f.error || age(f.collected).is_none_or(|a| a > 300);
    // A cached step can only prove a stall that was already visible at collection.
    let loop_clock = if f.direct_loop {
        Some(f.now)
    } else {
        f.collected.filter(|_| !stale)
    };
    let loop_stuck = loop_clock
        .zip(f.loop_step)
        .is_some_and(|(at, step)| at.saturating_sub(step) > 180);
    let lost = age(f.executor).is_some_and(|a| a > 180);
    let unknown = age(f.loop_step).is_none_or(|a| a > 180)
        || age(f.executor).is_none()
        || age(f.heartbeat).is_none()
        || f.pressure.is_none();
    let reason = if loop_stuck {
        "loop"
    } else if lost {
        "lost"
    } else if stale {
        "stale"
    } else if unknown {
        "unknown"
    } else if f.pressure == Some(true) {
        "pressure"
    } else if f.approval {
        "approval"
    } else if f.dependency {
        "dependency"
    } else if age(f.heartbeat).is_some_and(|a| a > 180) {
        "heartbeat"
    } else if f.computing == Some(true) {
        "computing"
    } else if f.computing.is_none() || age(f.progress).is_none() {
        "unknown"
    } else if age(f.progress).is_some_and(|a| a >= 900) {
        "stalled"
    } else {
        "running"
    };
    let alert = matches!(
        reason,
        "loop" | "lost" | "stalled" | "heartbeat" | "pressure"
    );
    let limit = if matches!(reason, "running" | "computing" | "approval" | "dependency") {
        f.max_heavy.min(f.previous_limit.saturating_add(1))
    } else {
        0
    };
    json!({"reason": reason, "alert":alert, "stale":stale, "limit":limit,
           "isolated":lost, "next":f.now.saturating_add(if alert {60} else {120})})
}
