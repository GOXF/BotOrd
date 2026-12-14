//! W21: compare matched trials only; no credentials or actual provider calls.
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Candidate {
    name: String,
    matched: bool,
    allowed: bool,
    cost: Option<u64>,
    ceiling: Option<u64>,
    count: u32,
    correct: u32,
    rework: u32,
    p95_ms: u64,
}

pub fn route(
    fixed: String,
    budget: u64,
    minimum: u32,
    options: Vec<Candidate>,
) -> Result<Value, &'static str> {
    if minimum == 0 || fixed.is_empty() || options.iter().any(|c| c.correct > c.count) {
        return Err("invalid benchmark");
    }
    let base = options
        .iter()
        .find(|c| c.name == fixed)
        .ok_or("no baseline")?;
    let mut eligible = vec![];
    let mut reasons = serde_json::Map::new();
    for c in &options {
        if c.name.is_empty() || reasons.contains_key(&c.name) {
            return Err("duplicate or missing model");
        }
        let reason = if !c.allowed {
            "denied"
        } else if !c.matched || c.count != base.count {
            "unmatched"
        } else if c.count < minimum {
            "insufficient"
        } else if c.cost.is_none() || c.ceiling.is_none() {
            "unknown-cost"
        } else if c.ceiling.is_some_and(|v| v > budget) {
            "over-budget"
        } else {
            eligible.push(c);
            "comparable"
        };
        reasons.insert(c.name.clone(), json!(reason));
    }
    // An unpriced or unmatched fixed arm is not a usable comparator.
    if !eligible.iter().any(|c| c.name == fixed) {
        eligible.clear();
    }
    eligible.sort_by_key(|c| {
        (
            c.count - c.correct,
            c.rework,
            c.cost,
            c.p95_ms,
            c.name != fixed,
            &c.name,
        )
    });
    let winner = eligible.first();
    Ok(
        json!({"selected":winner.map(|c| &c.name), "reasons":reasons,
              "ranking":eligible.iter().map(|c| &c.name).collect::<Vec<_>>(),
              "reserve":winner.and_then(|c| c.ceiling),
              "mode":match winner {None=>"manual", Some(c) if c.name==fixed=>"fixed", _=>"recommend"}}),
    )
}
