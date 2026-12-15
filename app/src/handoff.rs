//! Six transports share one project, access generation, task revision and work lease.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::collections::BTreeSet;
pub const SCHEMA: &str = include_str!("handoff.sql");
pub const KINDS: [&str; 6] = ["chat", "file", "browser", "http", "cli", "mcp"];
pub fn split_packet(packet: &Value, width: usize) -> Result<Vec<Value>> {
    let body = packet.to_string();
    require((16..=4096).contains(&width) && body.len() <= 65536)?;
    let hash = sha(&body);
    let chars = body.chars().collect::<Vec<_>>();
    let count = chars.len().div_ceil(width);
    Ok(chars.chunks(width).enumerate().map(|(index,part)|json!({"index":index,"count":count,"sha256":hash,"part":part.iter().collect::<String>()})).collect())
}
pub fn assemble(parts: &[Value]) -> Result<Value> {
    require((1..=4096).contains(&parts.len()))?;
    let mut ordered = parts.iter().collect::<Vec<_>>();
    ordered.sort_by_key(|p| p["index"].as_i64());
    let hash = string(&ordered[0]["sha256"])?;
    let mut body = String::new();
    for (i, p) in ordered.into_iter().enumerate() {
        let piece = string(&p["part"])?;
        require(
            p["index"] == i
                && p["count"] == parts.len()
                && p["sha256"] == hash
                && piece.chars().count() <= 4096
                && body.len() + piece.len() <= 65536,
        )?;
        body.push_str(piece);
    }
    require(sha(&body) == hash)?;
    parse_json(body.as_bytes())
}
pub fn display(packet: &Value) -> Result<Value> {
    match string(&packet["kind"])?{
        "browser"=>Ok(json!(format!("<form method=\"post\" action=\"/__tasks/handback\"><label>交付凭证 · {}<input name=\"evidence\" required></label><input type=\"hidden\" name=\"packet\" value=\"{}\"><button>交回复核</button></form>",ui::escape(string(&packet["title"])?),ui::escape(&packet.to_string())))),
        "file"=>Ok(Value::Array(split_packet(packet,360)?)),
        kind if KINDS.contains(&kind)=>Ok(json!(packet.to_string())),
        _=>Err(Error::Invalid)
    }
}
fn brief(key: &str, t: &Value, kind: &str, version: &str, expires: i64) -> Value {
    json!({"ref":key,"project":t["project"],"task":t["id"],"rev":t["rev"],"version":version,
        "title":book::title(t),"due":t["attrs"]["due"].as_str().unwrap_or(""),"kind":kind,"expires":expires})
}
pub struct Intake<'a> {
    pub db: &'a Connection,
    pub project: &'a str,
    pub principal: &'a str,
}
impl Intake<'_> {
    pub fn grant(&self, read: bool, export: bool, submit: bool) -> Result<()> {
        require(!self.project.trim().is_empty() && !self.principal.trim().is_empty())?;
        self.db.execute("INSERT INTO access VALUES(?,?,?,?,?,1) ON CONFLICT(project,principal) DO UPDATE SET read_ok=excluded.read_ok,export_ok=excluded.export_ok,return_ok=excluded.return_ok,generation=generation+1",
            (self.project,self.principal,read,export,submit))?;
        Ok(())
    }
    fn access(&self, kind: &str, submit: bool) -> Result<i64> {
        require(KINDS.contains(&kind))?;
        self.db.query_row("SELECT generation FROM access WHERE project=? AND principal=? AND read_ok AND (?!='file' OR export_ok) AND (NOT ? OR return_ok)",
            (self.project,self.principal,kind,submit),|r|r.get(0)).optional()?.ok_or(Error::Message("任务未授权。"))
    }
    fn work<'a>(&'a self, task: &'a str) -> work::Work<'a> {
        work::Work {
            db: self.db,
            project: self.project,
            task,
        }
    }
    pub fn issue(&self, task: &str, kind: &str, now: i64) -> Result<Value> {
        store::atomic(self.db, |db| {
            let access = self.access(kind, false)?;
            let task_row = book::get(db, self.project, task)?;
            require(!book::finished(&task_row) && task_row["visible"] == true)?;
            let work = self.work(task);
            let (version, (attempt, generation)) = work.handoff()?;
            require(!version.is_empty() && work.owner()? == self.principal)?;
            let key = id()?;
            let expires = now.checked_add(86400).ok_or(Error::Invalid)?;
            let packet = brief(&key, &task_row, kind, &version, expires);
            let hash = digest(&json!([packet, attempt, generation]));
            db.execute(
                "INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?)",
                params![
                    key,
                    self.project,
                    self.principal,
                    access,
                    task,
                    num(&task_row["rev"])?,
                    kind,
                    version,
                    expires,
                    hash
                ],
            )?;
            Ok(packet)
        })
    }
    fn validate(&self, packet: &Value, now: i64) -> Result<()> {
        let generation = self.access(string(&packet["kind"])?, true)?;
        let key = string(&packet["ref"])?;
        let task = string(&packet["task"])?;
        let (rev,required,hash):(i64,String,String)=self.db.query_row("SELECT rev,required,issued_hash FROM tickets WHERE ref=? AND project=? AND principal=? AND generation=? AND expires>? AND task=?",
            params![key,self.project,self.principal,generation,now,task],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?;
        let work = self.work(task);
        let (version, (attempt, epoch)) = work.handoff()?;
        require(
            work.owner()? == self.principal
                && version == required
                && hash == digest(&json!([packet, attempt, epoch])),
        )?;
        let t = book::get(self.db, self.project, task)?;
        require(!book::finished(&t) && t["visible"] == true && t["rev"] == rev)
    }
    pub fn submit(&self, packet: &Value, evidence: &str, now: i64) -> Result<Value> {
        require(!evidence.trim().is_empty() && evidence.len() <= 4096)?;
        store::atomic(self.db, |db| {
            self.validate(packet, now)?;
            let key = string(&packet["ref"])?;
            let result = digest(&json!([key, evidence]));
            let old: Option<String> = db
                .query_row("SELECT result FROM handbacks WHERE ref=?", [key], |r| {
                    r.get(0)
                })
                .optional()?;
            require(old.as_ref().is_none_or(|old| *old == result))?;
            db.execute(
                "INSERT OR IGNORE INTO handbacks VALUES(?,?,?,?,NULL,NULL)",
                (key, &result, evidence, now),
            )?;
            Ok(json!({"ref":key,"result":result,"replay":old.is_some()}))
        })
    }
    pub fn review(
        &self,
        packet: &Value,
        reviewer: &str,
        now: i64,
        verify: impl FnOnce(&str, &str, &str) -> bool,
    ) -> Result<bool> {
        require(!reviewer.trim().is_empty() && reviewer.trim() != self.principal)?;
        store::atomic(self.db, |db| {
            self.validate(packet, now)?;
            let key = string(&packet["ref"])?;
            let (prior, evidence): (Option<bool>, String) = db.query_row(
                "SELECT reviewed,evidence FROM handbacks WHERE ref=?",
                [key],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            if let Some(passed) = prior {
                return Ok(passed);
            }
            let passed = verify(
                string(&packet["task"])?,
                &evidence,
                string(&packet["version"])?,
            );
            self.validate(packet, now)?;
            db.execute(
                "UPDATE handbacks SET reviewer=?,reviewed=? WHERE ref=?",
                (reviewer, passed, key),
            )?;
            Ok(passed)
        })
    }
    pub fn routes(
        &self,
        authenticated: bool,
        path: &str,
        method: &str,
        body: &Value,
        now: i64,
    ) -> Option<(u16, Value)> {
        if !matches!(path, "/__tasks/brief" | "/__tasks/handback") {
            return None;
        }
        if !authenticated {
            return Some((401, json!({"error":"login required"})));
        }
        if !matches!(
            (path, method),
            ("/__tasks/brief", "GET") | ("/__tasks/handback", "POST")
        ) {
            return Some((405, json!({"error":"method not allowed"})));
        }
        let reply = || -> Result<Value> {
            match (path, method) {
                ("/__tasks/brief", "GET") => {
                    let kind = body.get("kind").map(string).transpose()?.unwrap_or("http");
                    if !matches!(kind, "http" | "browser") {
                        return Err(Error::Message("交付方式不匹配。"));
                    }
                    display(&self.issue(string(&body["task"])?, kind, now)?)
                }
                ("/__tasks/handback", "POST") => {
                    let packet = if let Some(s) = body["packet"].as_str() {
                        parse_json(s.as_bytes())?
                    } else {
                        body["packet"].clone()
                    };
                    if !matches!(packet["kind"].as_str(), Some("http" | "browser")) {
                        return Err(Error::Message("交付方式不匹配。"));
                    }
                    self.submit(&packet, string(&body["evidence"])?, now)
                }
                _ => Err(Error::Invalid),
            }
        };
        Some(match reply() {
            Ok(v) => (200, v),
            Err(Error::Message("交付方式不匹配。")) => {
                (400, json!({"error":"wrong transport"}))
            }
            Err(Error::Message("任务未授权。")) => (403, json!({"error":"not authorized"})),
            Err(_) => (409, json!({"error":"invalid or stale"})),
        })
    }
    pub fn bound(&self, transport: &str, method: &str, body: &Value, now: i64) -> Result<Value> {
        require(matches!(transport, "cli" | "mcp"))?;
        match method {
            "task_brief" => {
                keys(body, &["task"], &[])?;
                self.issue(string(&body["task"])?, transport, now)
            }
            "task_return" => {
                keys(body, &["packet", "evidence"], &[])?;
                require(body["packet"]["kind"] == transport)?;
                self.submit(&body["packet"], string(&body["evidence"])?, now)
            }
            _ => Err(Error::Invalid),
        }
    }
}
pub fn reviewed_tasks(db: &Connection, p: &str, endpoint: &str) -> Result<BTreeSet<String>> {
    let mut out = BTreeSet::new();
    let mut q=db.prepare("SELECT t.ref,t.task,t.kind,t.required,t.expires,t.issued_hash,w.attempt,w.generation
      FROM tickets t JOIN handbacks h ON h.ref=t.ref AND h.reviewed=1 AND h.reviewer<>t.principal
      JOIN tasks s ON s.project=t.project AND s.task=t.task AND s.rev=t.rev
      JOIN access x ON x.project=t.project AND x.principal=t.principal AND x.generation=t.generation
      JOIN work w ON w.project=t.project AND w.task=t.task AND w.holder=t.principal
      JOIN assignments a ON a.project=t.project AND a.task=t.task AND a.endpoint=w.endpoint
      JOIN endpoints e ON e.name=w.endpoint AND e.allowed
      WHERE t.project=? AND w.endpoint=? AND a.required=t.required AND x.read_ok AND x.return_ok AND (t.kind<>'file' OR x.export_ok)")?;
    let mut rows = q.query((p, endpoint))?;
    while let Some(row) = rows.next()? {
        let tid: String = row.get(1)?;
        let packet = brief(
            &row.get::<_, String>(0)?,
            &book::get(db, p, &tid)?,
            &row.get::<_, String>(2)?,
            &row.get::<_, String>(3)?,
            row.get(4)?,
        );
        if digest(&json!([
            packet,
            row.get::<_, i64>(6)?,
            row.get::<_, i64>(7)?
        ])) == row.get::<_, String>(5)?
        {
            out.insert(tid);
        }
    }
    Ok(out)
}
