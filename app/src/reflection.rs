//! Project evidence is opt-in by person, project, purpose, source kind and time zone.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::collections::BTreeSet;
pub struct Review<'a> {
    pub db: &'a Connection,
    pub actor: &'a str,
    pub project: &'a str,
    pub purpose: &'a str,
    pub grant: &'a dyn Fn(&str, &str, &str, &str) -> bool,
}
pub fn marker(s: &str) -> &'static str {
    for (prefix, fact) in [
        ("纠正：", "correction"),
        ("承诺：", "commitment"),
        ("遗漏：", "omission"),
        ("延期：", "deferred"),
    ] {
        if s.trim()
            .strip_prefix(prefix)
            .is_some_and(|v| !v.trim().is_empty())
        {
            return fact;
        }
    }
    "unknown"
}
pub fn proposal(
    db: &Connection,
    p: &str,
    tid: &str,
    date: &str,
    zone: &str,
    facts: &[String],
) -> Result<(Option<String>, Option<String>, bool)> {
    let reasons = ["correction", "omission", "deferred"]
        .into_iter()
        .filter(|s| facts.iter().any(|f| f == s))
        .collect::<Vec<_>>();
    let mut first = None;
    for n in (1..=reasons.len()).rev() {
        for mask in 1u8..(1 << reasons.len()) {
            if mask.count_ones() as usize != n {
                continue;
            }
            let subset = reasons
                .iter()
                .enumerate()
                .filter_map(|(i, r)| (mask & (1 << i) != 0).then_some(*r))
                .collect::<Vec<_>>();
            let key = digest(&json!([p, tid, date, zone, subset]));
            let original = first.get_or_insert_with(|| key.clone());
            if let Some(id) = book::resolve(db, p, &format!("review:{key}"))? {
                return Ok((Some(key.clone()), Some(id), key != *original));
            }
        }
    }
    Ok((first, None, false))
}
impl Review<'_> {
    fn allowed(&self, kind: &str) -> bool {
        !self.actor.is_empty()
            && !self.project.is_empty()
            && matches!(self.purpose, "review" | "handoff")
            && (self.grant)(self.actor, self.project, self.purpose, kind)
    }
    pub fn purge(&self) -> Result<()> {
        self.db.execute_batch("PRAGMA secure_delete=ON")?;
        for k in ["excerpt", "summary", "receipt", "artifact"] {
            if !self.allowed("read") || !self.allowed(k) {
                self.db.execute("DELETE FROM reflection_index WHERE actor=? AND project=? AND purpose=? AND kind=?",(self.actor,self.project,self.purpose,k))?;
            }
        }
        Ok(())
    }
    pub fn capture(
        &self,
        kind: &str,
        event: &str,
        closed: bool,
        personal: bool,
        load: impl FnOnce() -> Result<Value>,
    ) -> Result<String> {
        let receipt = matches!(kind, "receipt" | "artifact");
        require(
            !event.trim().is_empty()
                && !personal
                && (receipt || !closed && matches!(kind, "excerpt" | "summary"))
                && self.allowed("read")
                && self.allowed(kind),
        )?;
        let data = load()?;
        require(
            data["project"] == self.project
                && data["kind"] == kind
                && data.get("personal").is_none_or(|v| v == false),
        )?;
        let tid = string(&data["task"])?;
        let now = num(&data["at"])?;
        let proof = digest(&data["evidence"]);
        require(!string(&data["evidence"])?.trim().is_empty())?;
        let key = digest(&json!(event));
        let fact = if receipt {
            if data["verified"] == true && data["delivered"] == true {
                "delivered"
            } else {
                "unknown"
            }
        } else {
            marker(data["text"].as_str().unwrap_or(""))
        };
        store::atomic(self.db, |db| {
            require(self.allowed("read") && self.allowed(kind))?;
            book::get(db, self.project, tid)?;
            let prev:Option<(String,i64,String,String)>=db.query_row("SELECT task,at,fact,proof FROM reflection_index WHERE actor=? AND project=? AND purpose=? AND kind=? AND event=?",
                (self.actor,self.project,self.purpose,kind,&key),|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?))).optional()?;
            if let Some((id, at, name, hash)) = prev {
                require(id == tid && at == now && name == fact && hash == proof)?;
            }
            db.execute(
                "INSERT OR IGNORE INTO reflection_index VALUES(?,?,?,?,?,?,?,?,?)",
                params![
                    self.actor,
                    self.project,
                    self.purpose,
                    kind,
                    key,
                    tid,
                    now,
                    fact,
                    proof
                ],
            )?;
            Ok(fact.into())
        })
    }
    pub fn recall(&self) -> Result<Vec<Value>> {
        self.purge()?;
        require(self.allowed("read"))?;
        let mut q=self.db.prepare("SELECT task,at,fact,proof,kind FROM reflection_index WHERE actor=? AND project=? AND purpose=? ORDER BY at,event")?;
        let mut rows = q.query((self.actor, self.project, self.purpose))?;
        let mut out = Vec::new();
        while let Some(row) = rows.next()? {
            let kind: String = row.get(4)?;
            if self.allowed(&kind) {
                out.push(json!({"task":row.get::<_,String>(0)?,"at":row.get::<_,i64>(1)?,"fact":row.get::<_,String>(2)?,"proof":row.get::<_,String>(3)?,"kind":kind}));
            }
        }
        Ok(out)
    }
    pub fn day(&self, date: &str, zone: &str) -> Result<Value> {
        require(self.purpose == "review" && self.allowed(&format!("zone:{zone}")))?;
        let start = reminders::occurrence(&format!("{date}T00:00"), zone, "daily", 0)?;
        let end = reminders::occurrence(&format!("{date}T00:00"), zone, "daily", 1)?;
        let evidence = self.recall()?;
        let mut rows = Vec::new();
        for t in book::all(self.db, self.project)? {
            let tid = string(&t["id"])?;
            let planned = t["attrs"]["plan"] == date && t["attrs"]["confirmed"] == true;
            let mut facts = Vec::new();
            let mut known = Vec::new();
            let mut proofs = Vec::new();
            let mut corrections = BTreeSet::new();
            for e in evidence.iter().filter(|e| {
                e["task"] == tid && e["at"].as_i64().is_some_and(|t| (start..end).contains(&t))
            }) {
                let fact = string(&e["fact"])?;
                let proof = string(&e["proof"])?;
                proofs.push(proof);
                if fact == "correction" {
                    corrections.insert(proof);
                }
                if !facts.iter().any(|s| s == fact) {
                    facts.push(fact.to_owned());
                    match fact {
                        "correction" => known.push("已纠正"),
                        "omission" => known.push("有明确遗漏"),
                        "commitment" => known.push("已承诺"),
                        "delivered" => known.push("交付已核验"),
                        "deferred" => known.push("已延期"),
                        "unknown" => (),
                        _ => return Err(Error::Damaged),
                    }
                }
            }
            if !planned && proofs.is_empty() {
                continue;
            }
            let delivered = facts.iter().any(|s| s == "delivered");
            let recurring = corrections.len() >= 2;
            let (suggestion, adopted, new_reasons) =
                proposal(self.db, self.project, tid, date, zone, &facts)?;
            rows.push(json!({"task":tid,"legacy":t["legacy"].as_str().unwrap_or(tid.get(..20).ok_or(Error::Damaged)?),
                "title":book::title(&t),"planned":planned,"delivered":delivered,"facts":known,"recurring":recurring,
                "adopted":adopted,"new_reasons":new_reasons,"proofs":proofs,
                "deferred":if facts.iter().any(|s|s=="deferred"){t["attrs"]["deferral"].clone()}else{Value::Null},
                "inference":if recurring{"疑似重复问题，待核对"}else{""},"unknown":if delivered{""}else{"未核实交付，不判违规"},"suggestion":suggestion}));
        }
        Ok(json!({"project":self.project,"day":date,"zone":zone,"rows":rows}))
    }
    pub fn adopt(
        &self,
        date: &str,
        zone: &str,
        suggestion: &str,
        confirmed: bool,
    ) -> Result<Value> {
        require(confirmed && !suggestion.is_empty() && self.allowed("adopt"))?;
        let apply = |db: &Connection| {
            let view = self.day(date, zone)?;
            let row = list(&view["rows"])?
                .iter()
                .find(|r| r["suggestion"] == suggestion)
                .ok_or(Error::Invalid)?;
            require(self.allowed("adopt"))?;
            if let Some(id) = row["adopted"].as_str() {
                return book::get(db, self.project, id);
            }
            let tomorrow = date.parse::<Date>()?.tomorrow()?.to_string();
            let title = format!("复核改进 · {} · {tomorrow}", string(&row["title"])?);
            let key = format!("review:{suggestion}");
            book::ingest(
                db,
                book::Source {
                    project: self.project,
                    event: &key,
                    source: &key,
                    title: &title,
                    link: None,
                    legacy: None,
                    fields: json!({"plan":tomorrow,"confirmed":true,"evidence":format!("task:{}",string(&row["task"])?)}),
                },
            )
        };
        if self.db.is_autocommit() {
            store::atomic(self.db, apply)
        } else {
            apply(self.db)
        }
    }
}
