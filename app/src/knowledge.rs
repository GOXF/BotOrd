//! Count comparable opportunities after activation, not elapsed days.
use crate::*;
use actions::{Action, Ops};
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
};
fn requirements() -> Result<Value> {
    Ok(parse_json(include_bytes!("../rules/relations.json"))?[0].take())
}
fn source(rule: &str) -> Result<String> {
    list(&requirements()?)?
        .iter()
        .find(|r| r[0] == rule)
        .map(|r| string(&r[1]).map(str::to_owned))
        .ok_or(Error::Invalid)?
}
pub fn candidates(archive: &str) -> Result<Vec<Value>> {
    let relations = requirements()?;
    let mut date = None;
    let mut leads = Vec::new();
    for line in archive.lines() {
        if line.starts_with('#') {
            date = line
                .split_whitespace()
                .find(|d| d.starts_with("20") && day(&json!(d)).is_ok());
        }
        let Some((_, rest)) = line.split_once('→') else {
            continue;
        };
        for target in rest
            .split(['；', ';'])
            .filter_map(|s| s.split_once("规则：").map(|p| p.1.trim()))
        {
            let Some(member) = rules::catalog()
                .iter()
                .filter(|m| target.contains(m[1].trim_end_matches(".md")))
                .min_by_key(|m| target.find(m[1].trim_end_matches(".md")))
            else {
                continue;
            };
            let sections = target
                .split('「')
                .skip(1)
                .filter_map(|s| s.split_once('」').map(|p| p.0))
                .collect::<Vec<_>>();
            let rules = list(&relations)?
                .iter()
                .filter(|r| r[1] == member[0])
                .map(|r| &r[0])
                .collect::<Vec<_>>();
            leads.push(json!({"archive_date":date,"source":member[0],"sections":sections,"target":digest(&json!(target)),"candidates":rules,"effective":null}));
        }
    }
    Ok(leads)
}
pub fn evaluate(change: &Value, samples: &[Value], now: i64) -> Result<Value> {
    let rule = string(&change["rule"])?;
    source(rule)?;
    require(now >= 0 && matches!(string(&change["kind"])?, "rule" | "script" | "config"))?;
    for k in ["project", "version", "condition", "lesson", "fix"] {
        text(&change[k], 4096)?;
    }
    let start = observed(&change["effective"], now);
    let mut seen = BTreeMap::new();
    let mut pending = BTreeSet::new();
    let mut hidden = BTreeSet::new();
    for s in samples {
        if ["project", "kind", "version", "condition"]
            .iter()
            .any(|k| s[k] != change[k])
        {
            continue;
        }
        let key = text(&s["id"], 1024)?;
        let direct = s["rule"] == rule;
        let synonym = truth(&s["phrase"])
            && change["synonyms"]
                .as_array()
                .is_some_and(|a| a.contains(&s["phrase"]));
        if !direct && (truth(&s["rule"]) || s["candidate"] != rule && !synonym) {
            continue;
        }
        let (Some(at), Some(begins)) = (s["at"].as_i64(), start) else {
            pending.insert(key);
            continue;
        };
        if !(begins..=now).contains(&at) {
            continue;
        }
        if !direct && s["reviewed"] != true {
            pending.insert(key);
            continue;
        }
        if s["visible"] != true
            || !s["recurred"].is_boolean()
            || !s["proof"].as_str().is_some_and(|s| !s.trim().is_empty())
        {
            hidden.insert(key);
            continue;
        }
        let value = (at, s["recurred"] == true, digest(&s["proof"]));
        require(
            seen.insert(key, value.clone())
                .is_none_or(|old| old == value),
        )?;
    }
    let faults = seen
        .iter()
        .filter_map(|(k, (_, bad, _))| bad.then_some(*k))
        .collect::<Vec<_>>();
    let status = if start.is_none() {
        "生效时间待核"
    } else if !faults.is_empty() {
        "复发"
    } else if !pending.is_empty() {
        "待核"
    } else if !hidden.is_empty() || change["coverage"] != true {
        "不可见"
    } else if seen.is_empty() {
        "零样本"
    } else {
        "已验证"
    };
    let rate = (!seen.is_empty()).then(|| faults.len() as f64 / seen.len() as f64);
    Ok(
        json!({"rule":rule,"kind":change["kind"],"version":change["version"],"effective":change["effective"],"lesson":change["lesson"],"fix":change["fix"],
        "status":status,"cases":seen.len(),"recurrence":faults.len(),"counterexamples":faults,"rate":rate,"pending":pending.len(),"hidden":hidden.len()}),
    )
}
pub fn publication(project: &str, rule: &str, root: &Path, seq: i64) -> Result<(Action, Value)> {
    let source = source(rule)?;
    let body = rules::package(root, seq)?;
    let action = Action::new(
        project,
        "publish_rule",
        rule,
        &seq.to_string(),
        &json!({"checksum":digest(&body),"source":source}).to_string(),
    )?;
    Ok((action, body))
}
pub fn publish_reviewed(
    ops: &Ops<'_>,
    project: &str,
    rule: &str,
    root: &Path,
    seq: i64,
) -> Result<String> {
    let (action, body) = publication(project, rule, root, seq)?;
    require(ops.permitted(&action)?)?;
    releases::append(ops.db, &body)
}
