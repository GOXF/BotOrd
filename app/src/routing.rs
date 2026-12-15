//! Paired offline trials only; a recommendation never spends a model budget.
use crate::*;
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;
use std::collections::BTreeMap;
pub const SCHEMA: &str = include_str!("routing.sql");
pub struct Routing<'a> {
    pub db: &'a Connection,
    pub project: &'a str,
    pub period: &'a str,
    pub allowed: &'a dyn Fn(&str, &str, &str) -> bool,
}
fn amount(v: &Value) -> Option<i64> {
    v.as_i64().filter(|v| *v >= 0)
}
fn cohort(group: &BTreeMap<&str, &Value>) -> Value {
    Value::Array(
        group
            .iter()
            .map(|(case, s)| json!([case, s["fixture"]]))
            .collect(),
    )
}
impl Routing<'_> {
    pub fn budget(&self, unit: &str, limit: i64) -> Result<()> {
        require(
            limit >= 0
                && [unit, self.project, self.period]
                    .iter()
                    .all(|v| !v.trim().is_empty()),
        )?;
        self.db.execute(
            "INSERT INTO model_budget VALUES(?,?,?,?)",
            (self.project, self.period, unit, limit),
        )?;
        Ok(())
    }
    pub fn remaining(&self) -> Result<(String, i64)> {
        Ok(self.db.query_row("SELECT unit,amount-(SELECT coalesce(sum(amount),0) FROM model_holds WHERE project=?1 AND period=?2) FROM model_budget WHERE project=?1 AND period=?2",(self.project,self.period),|r|Ok((r.get(0)?,r.get(1)?)))?)
    }
    pub fn compare(&self, request: &Value) -> Result<Value> {
        keys(
            request,
            &[
                "boundary",
                "kind",
                "difficulty",
                "fixed",
                "costs",
                "samples",
            ],
            &["minimum"],
        )?;
        let (unit, available) = self.remaining()?;
        let boundary = text(&request["boundary"], 256)?;
        let fixed = text(&request["fixed"], 256)?;
        for k in ["kind", "difficulty"] {
            text(&request[k], 256)?;
        }
        let minimum = request
            .get("minimum")
            .map(|v| range(v, 2, u32::MAX.into()))
            .transpose()?
            .unwrap_or(3);
        let costs = object(&request["costs"])?;
        let mut trials: BTreeMap<_, BTreeMap<&str, &Value>> = costs
            .keys()
            .map(|k| (k.as_str(), BTreeMap::new()))
            .collect();
        for s in list(&request["samples"])? {
            if s["project"] != self.project
                || ["kind", "difficulty", "boundary"]
                    .iter()
                    .any(|k| s[k] != request[k])
            {
                continue;
            }
            let Some(group) = s["model"].as_str().and_then(|name| trials.get_mut(name)) else {
                continue;
            };
            let case = text(&s["case"], 1024)?;
            text(&s["fixture"], 4096)?;
            require(
                s["correct"].is_boolean()
                    && amount(&s["latency_ms"]).is_some()
                    && amount(&s["rework"]).is_some(),
            )?;
            require(group.insert(case, s).is_none_or(|old| old == s))?;
        }
        let reference = cohort(trials.get(fixed).ok_or(Error::Invalid)?);
        let mut options = Vec::new();
        for (name, group) in trials {
            let mut latency = Vec::new();
            let mut cost = if group.is_empty() { None } else { Some(0i64) };
            let mut correct = 0usize;
            let mut rework = 0i64;
            for s in group.values() {
                latency.push(num(&s["latency_ms"])?);
                correct += usize::from(s["correct"] == true);
                rework = rework
                    .checked_add(num(&s["rework"])?)
                    .ok_or(Error::Invalid)?;
                cost = cost
                    .filter(|_| s["unit"] == unit)
                    .and_then(|n| n.checked_add(amount(&s["cost"])?));
            }
            latency.sort_unstable();
            let n = latency.len();
            let quote = &costs[name];
            let ceiling = amount(&quote["ceiling"]).filter(|_| quote["unit"] == unit);
            options.push(json!({"name":name,"matched":cohort(&group)==reference,"allowed":(self.allowed)(self.project,boundary,name),
                "cost":cost,"ceiling":ceiling,"count":n,"correct":correct,"rework":rework,"p95_ms":if n==0{0}else{latency[(95*n).div_ceil(100)-1]}}));
        }
        let mut result = decide(
            &json!({"op":"route","fixed":fixed,"budget":available,"minimum":minimum,"options":options}),
        )?;
        for row in &mut options {
            let count = num(&row["count"])?;
            if count > 0 {
                row["accuracy"] = json!(num(&row["correct"])? as f64 / count as f64);
            } else {
                row["accuracy"] = Value::Null;
                row["p95_ms"] = Value::Null;
            }
        }
        let scope = digest(&json!([
            self.project,
            self.period,
            boundary,
            request["kind"],
            request["difficulty"],
            reference
        ]));
        result.as_object_mut().ok_or(Error::Invalid)?.extend(object(&json!({"fixed":fixed,"available":available,"unit":unit,"samples":options,"priority":["accuracy","rework","cost","p95_ms","fixed"],"scope":scope}))?.clone());
        Ok(result)
    }
    pub fn reserve(&self, event: &str, request: &Value) -> Result<String> {
        require(!event.trim().is_empty())?;
        store::atomic(self.db, |db| {
            let signature = digest(request);
            let old: Option<String> = db
                .query_row(
                    "SELECT comparison FROM model_holds WHERE project=? AND period=? AND event=?",
                    (self.project, self.period, event),
                    |r| r.get(0),
                )
                .optional()?;
            if let Some(old) = old {
                require(old == signature)?;
                return Ok("already-reserved".into());
            }
            let result = self.compare(request)?;
            let Some(name) = result["selected"].as_str() else {
                return Ok("manual".into());
            };
            if !(self.allowed)(self.project, string(&request["boundary"])?, name) {
                return Ok("manual".into());
            }
            let reserve = range(&result["reserve"], 0, num(&result["available"])?)?;
            db.execute(
                "INSERT INTO model_holds VALUES(?,?,?,?,?,?)",
                (self.project, self.period, event, name, reserve, signature),
            )?;
            Ok(name.into())
        })
    }
}
