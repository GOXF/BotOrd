//! Private W22 input. Return only predefined names and diagnostics, never reviewer data or proof values.
use crate::*;
use actions::Action;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};
pub const TEMPLATES: &str = "1b9e92bdf828672b80a1483c83678665c15604b5d9f9e609cdc4b2d9b035ff8e";
pub const PERIODS: [(&str, i64); 6] = [
    ("ci-state", 120),
    ("task-remind", 300),
    ("infra-page-gen", 3600),
    ("expiry-remind", 86400),
    ("expiry-whois", 86400),
    ("reflect-push", 50400),
];
pub const DAEMONS: [&str; 3] = ["infra-page-refresh", "infra-tunnel", "task-watch"];
pub const CHECKS: [&str; 16] = [
    "windows-x64",
    "linux-x86_64",
    "linux-arm64",
    "chat",
    "file",
    "browser",
    "http",
    "cli",
    "mcp",
    "legacy",
    "authorization",
    "compatibility",
    "performance",
    "rollback",
    "generation_lock",
    "joint",
];
pub fn hash(v: &Value) -> Option<&str> {
    v.as_str().filter(|s| {
        s.len() == 64
            && s.bytes()
                .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
    })
}
pub fn units() -> BTreeMap<String, Option<i64>> {
    let mut keys = BTreeMap::new();
    for name in DAEMONS {
        keys.insert(format!("{name}.service"), None);
    }
    for (name, period) in PERIODS {
        keys.insert(format!("{name}.service"), None);
        keys.insert(format!("{name}.timer"), Some(period));
    }
    keys
}
fn unit_diagnostics<'a>(
    data: &'a Value,
    at: Option<i64>,
    counts: &mut BTreeMap<&'a str, usize>,
) -> Value {
    let expected = units();
    let at = at.filter(|t| *t > 0);
    let mut gaps: BTreeMap<String, Vec<&str>> = BTreeMap::new();
    let mut activations: BTreeMap<_, Vec<String>> = BTreeMap::new();
    let mut sources = json!({});
    for name in expected.keys() {
        let row = &data[name];
        if let Some(proof) = hash(&row["proof"]) {
            *counts.entry(proof).or_default() += 1;
        }
        sources[name] = row["source"].clone();
    }
    if !data
        .as_object()
        .is_some_and(|m| m.keys().eq(expected.keys()))
        || digest(&sources) != TEMPLATES
    {
        gaps.entry("units".into()).or_default().push("templates");
    }
    if at.is_none() {
        gaps.entry("units".into())
            .or_default()
            .push("observation-time");
    }
    for (name, period) in expected {
        let row = &data[&name];
        let base = name.split_once('.').expect("known unit").0;
        if !row.is_object() {
            gaps.insert(name, vec!["missing"]);
            continue;
        }
        let mut reasons = Vec::new();
        if hash(&row["rendered"]).is_none()
            || row["rendered"] != row["loaded"]
            || row["loaded"] != row["running"]
        {
            reasons.push("definition");
        }
        match hash(&row["proof"]) {
            None => reasons.push("proof"),
            Some(p) if counts[p] > 1 => reasons.push("reused-proof"),
            _ => (),
        }
        if (period.is_some() || DAEMONS.contains(&base)) && row["active"] != true {
            reasons.push(if row["active"] == false {
                "inactive"
            } else {
                "activity-unknown"
            });
        }
        if let Some(seconds) = period {
            let service = &data[format!("{base}.service")];
            if let Some((at, when)) = at
                .zip(row["last_trigger"].as_i64())
                .filter(|(at, t)| *t > 0 && t <= at)
            {
                if at - when > seconds {
                    reasons.push("overdue");
                }
                if !service["last_success"]
                    .as_i64()
                    .is_some_and(|t| (when..=at).contains(&t))
                {
                    reasons.push("success");
                }
            } else {
                reasons.push("trigger");
            }
            if let Some(id) =
                hash(&row["activation"]).filter(|_| service["activation"] == row["activation"])
            {
                activations.entry(id).or_default().push(name.clone());
            } else {
                reasons.push("activation");
            }
        }
        if !reasons.is_empty() {
            gaps.insert(name, reasons);
        }
    }
    for names in activations.values().filter(|g| g.len() > 1) {
        for name in names {
            gaps.entry(name.clone())
                .or_default()
                .push("reused-activation");
        }
    }
    json!(gaps)
}
pub fn unit_gaps(data: &Value, at: Option<i64>) -> Value {
    unit_diagnostics(data, at, &mut BTreeMap::new())
}
fn private(report: &Value) -> Result<Vec<&str>> {
    let groups = ["extensions", "downstream", "backups"];
    for k in ["inventory", "results"] {
        keys(&report[k], &groups, &[])?;
    }
    let mut proofs = Vec::new();
    for group in groups {
        let expected = list(&report["inventory"][group])?;
        let results = object(&report["results"][group])?;
        let ids = expected
            .iter()
            .map(|k| hash(k).ok_or(Error::Invalid))
            .collect::<Result<BTreeSet<_>>>()?;
        require(
            (!ids.is_empty() || group == "extensions")
                && ids.len() == expected.len()
                && ids.into_iter().eq(results.keys().map(String::as_str)),
        )?;
        for row in results.values() {
            require(
                row["verified"] == true
                    && (group != "backups"
                        || hash(&row["backup"]).is_some() && row["restored"] == row["backup"]),
            )?;
            proofs.push(hash(&row["proof"]).ok_or(Error::Invalid)?);
        }
    }
    Ok(proofs)
}
fn valid_name(v: &str) -> bool {
    !v.is_empty() && v == v.trim()
}
pub fn report_gaps(report: &Value, revision: &str, now: i64) -> Result<Value> {
    object(report)?;
    let mut gaps = json!({});
    let at = report["at"].as_i64();
    if report["mode"] != "observed"
        || report["complete"] != true
        || hash(&report["scope"]).is_none()
        || !at.is_some_and(|t| t > 0 && t <= now)
        || !report["reviewer"].as_str().is_some_and(valid_name)
    {
        gaps["observation"] = json!(true);
    }
    if !valid_name(revision) || report["revision"] != revision {
        gaps["revision"] = json!(true);
    }
    let checks = &report["checks"];
    let mut missing = BTreeSet::new();
    if checks
        .as_object()
        .is_some_and(|m| m.keys().any(|k| !CHECKS.contains(&k.as_str())))
    {
        missing.insert("unexpected");
    }
    let mut counts = BTreeMap::new();
    let mut proofs = Vec::new();
    for k in CHECKS {
        let item = &checks[k];
        if let Some(p) = hash(&item["proof"]).filter(|_| item["passed"] == true) {
            *counts.entry(p).or_default() += 1;
            proofs.push((k, p));
        } else {
            missing.insert(k);
        }
    }
    let trial = &report["trial"];
    if trial["independent"] != true
        || trial["page"] != ui::TRIAL_ID
        || !ui::grade(&trial["result"], ui::TRIAL_ID).is_ok_and(|r| r["threshold"] == true)
    {
        gaps["trial"] = json!(true);
    }
    let restricted = private(report).unwrap_or_else(|_| {
        gaps["private"] = json!(true);
        Vec::new()
    });
    for p in &restricted {
        *counts.entry(*p).or_default() += 1;
    }
    let units = unit_diagnostics(&report["units"], at, &mut counts);
    for (k, p) in proofs {
        if counts[p] > 1 {
            missing.insert(k);
        }
    }
    if !missing.is_empty() {
        gaps["checks"] = json!(missing);
    }
    if truth(&units) {
        gaps["units"] = units;
    }
    if restricted.into_iter().any(|p| counts[p] > 1) {
        gaps["private"] = json!(true);
    }
    Ok(gaps)
}
pub fn request(plan: &cutover::Plan, revision: &str, report: &Value, now: i64) -> Result<Action> {
    plan.validate()?;
    let scope = digest(&json!(plan));
    let reviewer = string(&report["reviewer"])?;
    require(
        !truth(&report_gaps(report, revision, now)?)
            && report["scope"] == scope
            && ![&plan.owner, &plan.original, &plan.replacement]
                .iter()
                .any(|s| reviewer == s.as_str()),
    )?;
    Action::new(
        &plan.project,
        "acceptance",
        &plan.kind,
        &digest(report),
        &json!({"scope":scope,"revision":revision,"reviewer":reviewer}).to_string(),
    )
}
