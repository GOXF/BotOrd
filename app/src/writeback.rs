//! Verified merge readback with a single conditional Markdown edit. No remote or filesystem port.
use crate::*;
use actions::{Action, Ops, Port};
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;
pub trait Markdown {
    fn replace(&mut self, key: &str, p: &str, before: &[u8], after: &[u8]) -> Result<Value>;
    fn lookup(&mut self, key: &str) -> Result<Value>;
}
#[derive(PartialEq, Eq)]
struct Proposal {
    action: Action,
    before: Vec<u8>,
    after: Vec<u8>,
}
struct Guard<'a> {
    port: &'a mut dyn Markdown,
    action: &'a Action,
    change: Option<&'a Proposal>,
}
impl Guard<'_> {
    fn checked(&self, reply: Value) -> Result<Value> {
        if reply["state"] == "confirmed" {
            let detail = parse_json(self.action.detail.as_bytes())?;
            if reply["backup"] != detail["before"]
                || reply["updated"] != detail["after"]
                || !reply["proof"]
                    .as_str()
                    .is_some_and(|s| !s.trim().is_empty())
            {
                return Ok(Value::Null);
            }
        }
        Ok(reply)
    }
}
impl Port for Guard<'_> {
    fn apply(&mut self, key: &str, action: &Action) -> Result<Value> {
        let proposal = self.change.ok_or(Error::Invalid)?;
        require(action == self.action && action == &proposal.action && key == action.key())?;
        let reply = self
            .port
            .replace(key, &action.project, &proposal.before, &proposal.after)?;
        self.checked(reply)
    }
    fn lookup(&mut self, key: &str) -> Result<Value> {
        let reply = self.port.lookup(key)?;
        self.checked(reply)
    }
}
/// SHA-1 is only the ten-character compatibility display alias, not approval or data integrity.
pub fn alias(project: &str, line: &str) -> String {
    let hash = sha1::Sha1::digest(format!("{project}|{}", line.trim()));
    hex(&hash[..5])
}
fn opened(line: &str) -> Option<(&str, &str)> {
    let tail = line.trim_start().strip_prefix(['-', '*'])?;
    if !tail.starts_with(char::is_whitespace) {
        return None;
    }
    let (before, body) = line.split_once("[ ]")?;
    tail.trim_start()
        .starts_with("[ ]")
        .then_some((before, body))
}
pub type Read<'a> = dyn Fn(&str, i64) -> Result<(Value, Vec<u8>)> + 'a;
pub struct TodoClose<'a> {
    pub ops: &'a Ops<'a>,
    pub project: &'a str,
    pub read: &'a Read<'a>,
}
impl TodoClose<'_> {
    fn proposal(&self, payload: &Value, merge: &(String, String)) -> Result<Proposal> {
        let db = self.ops.db;
        let p = self.project;
        let pr = &payload["pull_request"];
        let number = num(&pr["number"])?;
        let words = sources::keywords(string(&pr["body"])?);
        require(words.len() == 1 && book::resolve(db, p, &merge.0)?.is_some())?;
        let (fresh, before) = (self.read)(string(&payload["repository"]["full_name"])?, number)?;
        require(
            sources::merge(db, p, &fresh)?.as_ref() == Some(merge)
                && ["body", "merged_at"]
                    .iter()
                    .all(|k| fresh["pull_request"][k] == pr[k]),
        )?;
        let row = sources::candidate(db, p, &merge.0, words[0])?;
        let stamp = string(&pr["merged_at"])?;
        require(stamp.len() == 20 && stamp.ends_with('Z'))?;
        let time = stamp.parse::<Timestamp>()?;
        require(time.to_string() == stamp)?;
        let day = local(time.as_second())?.date();
        let body = std::str::from_utf8(&before).map_err(|_| Error::Review)?;
        let mut after = String::with_capacity(body.len() + 64);
        let mut changed = false;
        for line in body.split_inclusive('\n') {
            let raw = line.trim_end_matches(['\r', '\n']);
            if let Some((prefix, text)) = opened(raw).filter(|_| raw.contains(words[0])) {
                require(
                    !changed
                        && list(&row["sources"])?
                            .contains(&json!(format!("legacy:{}", alias(p, text)))),
                )?;
                changed = true;
                after.push_str(&format!(
                    "{prefix}[x]{}（{day} 北京 · PR #{number} 合并）{}",
                    text.trim_end(),
                    &line[raw.len()..]
                ));
            } else {
                after.push_str(line);
            }
        }
        require(changed)?;
        let detail = json!({"rev":row["rev"],"before":sha(&before),"after":sha(&after)});
        let action = Action::new(
            p,
            "writeback",
            &format!("todo-close:{}", string(&row["id"])?),
            &merge.1,
            &detail.to_string(),
        )?;
        Ok(Proposal {
            action,
            before,
            after: after.into_bytes(),
        })
    }
    fn stored(&self, event: &str) -> Result<Option<(Action, String)>> {
        let existing:Option<(String,String,String)>=self.ops.db.query_row("SELECT i.task,i.detail,c.status FROM todo_intents i JOIN source_checks c ON c.project=i.project AND c.source=i.id WHERE i.project=? AND i.event=?",(self.project,event),|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional()?;
        existing
            .map(|(tid, detail, state)| {
                Ok((
                    Action::new(
                        self.project,
                        "writeback",
                        &format!("todo-close:{tid}"),
                        event,
                        &detail,
                    )?,
                    state,
                ))
            })
            .transpose()
    }
    fn project_result(&self, a: &Action, status: &str) -> Result<String> {
        if !matches!(status, "confirmed" | "blocked") {
            return Ok(status.into());
        }
        store::atomic(self.ops.db, |db| {
            let Some((old, state)) = self.stored(&a.version)? else {
                return Ok("review".into());
            };
            if old != *a {
                return Ok("review".into());
            }
            if state == "confirmed" {
                return Ok(state);
            }
            let p = self.project;
            if status == "blocked" {
                sources::record_external(db, p, &a.key(), "failed", "")?;
                return Ok(status.into());
            }
            let t = book::get(
                db,
                p,
                a.object.strip_prefix("todo-close:").ok_or(Error::Invalid)?,
            )?;
            if t["rev"] != parse_json(a.detail.as_bytes())?["rev"]
                || book::finished(&t)
                || t["visible"] != true
            {
                return Ok("review".into());
            }
            sources::finish(db, &t, &a.version, self.ops.auth.clock())?;
            let proof = actions::record(db, a)?
                .and_then(|r| r.proof)
                .ok_or(Error::Damaged)?;
            sources::record_external(db, p, &a.key(), "confirmed", &proof)?;
            Ok(status.into())
        })
    }
    fn recover(&self, action: &Action, port: &mut dyn Markdown) -> Result<String> {
        let reader = Ops {
            ticket: "",
            ..*self.ops
        };
        let receipt = reader.recover(
            action,
            &mut Guard {
                port,
                action,
                change: None,
            },
            &|_, _| Ok(false),
        )?;
        self.project_result(action, &receipt)
    }
    pub fn reconcile(&self, port: &mut dyn Markdown) -> Result<Value> {
        require(self.ops.auth.allowed(self.ops.actor, self.project, "read"))?;
        let mut q=self.ops.db.prepare("SELECT i.event FROM todo_intents i JOIN source_checks c ON c.project=i.project AND c.source=i.id WHERE i.project=? AND c.status='unknown'")?;
        let events = q
            .query_map([self.project], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let mut out = json!({});
        for event in events {
            let (action, _) = self.stored(&event)?.ok_or(Error::Damaged)?;
            out[action.key()] = json!(self.recover(&action, port)?);
        }
        Ok(out)
    }
    pub fn handle(&self, payload: &Value, dry: bool, port: &mut dyn Markdown) -> Result<Value> {
        let ops = self.ops;
        let p = self.project;
        if !ops.auth.allowed(ops.actor, p, "read") {
            return Ok(json!("denied"));
        }
        let Some(merge) = sources::merge(ops.db, p, payload)? else {
            return Ok(json!("read-only"));
        };
        if let Some((action, status)) = self.stored(&merge.1)? {
            return Ok(json!(if !dry && status == "unknown" {
                self.recover(&action, port)?
            } else {
                status
            }));
        }
        let done: bool = ops.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM task_events WHERE project=? AND event=?)",
            (p, &merge.1),
            |r| r.get(0),
        )?;
        if done {
            return Ok(json!("already-settled"));
        }
        let Ok(proposal) = self.proposal(payload, &merge) else {
            return Ok(json!("review"));
        };
        let action = &proposal.action;
        if dry {
            let mut preview = ops.preview(action)?;
            preview["approval"] = action.expected(ops.actor);
            return Ok(preview);
        }
        if ops.auth.writer().is_none() {
            return Ok(json!("denied"));
        }
        let key = action.key();
        let writer = Ops {
            ticket: &key,
            ..*ops
        };
        let prepare = |db: &Connection, _| {
            db.execute(
                "INSERT INTO todo_intents VALUES(?,?,?,?,?)",
                (
                    p,
                    &action.version,
                    &key,
                    action
                        .object
                        .strip_prefix("todo-close:")
                        .ok_or(Error::Invalid)?,
                    &action.detail,
                ),
            )?;
            sources::record_external(db, p, &key, "unknown", "")?;
            Ok(true)
        };
        let current = |_: &Connection, _| {
            Ok(ops.auth.allowed(ops.actor, p, "read")
                && self.proposal(payload, &merge).is_ok_and(|v| v == proposal))
        };
        let status = writer.run(
            action,
            &mut Guard {
                port,
                action,
                change: Some(&proposal),
            },
            &prepare,
            &current,
        )?;
        Ok(json!(self.project_result(action, &status)?))
    }
}
