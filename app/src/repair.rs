//! One bounded edit, with separate reproduction, review and conditional approval.
use crate::*;
use actions::{Action, Ops, Port};
use rusqlite::{Connection, OptionalExtension};
use serde_json::json;
pub const SCHEMA: &str = include_str!("repair.sql");

pub struct Draft {
    pub file: String,
    pub before: String,
    pub after: String,
}
impl Draft {
    pub fn patch(&self) -> String {
        let old = self.before.split_inclusive('\n').collect::<Vec<_>>();
        let new = self.after.split_inclusive('\n').collect::<Vec<_>>();
        let same = old.iter().zip(&new).take_while(|(a, b)| a == b).count();
        let tail = old[same..]
            .iter()
            .rev()
            .zip(new[same..].iter().rev())
            .take_while(|(a, b)| a == b)
            .count();
        let begin = same.saturating_sub(3);
        let span = |n: usize| {
            let count = n - begin - tail.saturating_sub(3);
            format!("{},{}", begin + usize::from(count != 0), count)
        };
        let mut patch = format!(
            "--- a/{}\n+++ b/{}\n@@ -{} +{} @@\n",
            self.file,
            self.file,
            span(old.len()),
            span(new.len())
        );
        for (prefix, lines) in [
            (' ', &old[begin..same]),
            ('-', &old[same..old.len() - tail]),
            ('+', &new[same..new.len() - tail]),
            (
                ' ',
                &old[old.len() - tail..old.len() - tail.saturating_sub(3)],
            ),
        ] {
            for line in lines {
                patch.push(prefix);
                patch.push_str(line);
                if !line.ends_with('\n') {
                    patch.push_str("\n\\ No newline at end of file\n");
                }
            }
        }
        patch
    }
    pub fn action(&self, p: &str) -> Result<Action> {
        Action::new(
            p,
            "repair",
            &self.file,
            &digest(&json!(self.before)),
            &self.patch(),
        )
    }
}
pub struct Repairs<'a> {
    pub db: &'a Connection,
    pub project: &'a str,
    pub auth: &'a dyn actions::Authority,
}
impl Repairs<'_> {
    pub fn record(&self, sig: &str) -> Result<Value> {
        Ok(self.db.query_row("SELECT file,author,state,original,candidate,patch,reviewer,outcome FROM diagnoses WHERE project=? AND signature=?",(self.project,sig),|r|{
            let mut row=json!({});
            for (i,k) in ["file","author","state","original","candidate","patch","reviewer","outcome"].iter().enumerate(){row[k]=json!(r.get::<_,Option<String>>(i)?);}
            Ok(row)
        })?)
    }
    fn set(&self, sig: &str, state: &str, outcome: &str) -> Result<()> {
        require(
            self.db.execute(
                "UPDATE diagnoses SET state=?,outcome=? WHERE project=? AND signature=?",
                (state, outcome, self.project, sig),
            )? == 1,
        )
    }
    pub fn failure(
        &self,
        event: &str,
        path: &str,
        error: &str,
        evidence: &str,
        author: &str,
    ) -> Result<String> {
        require(
            [self.project, event, path, error, evidence, author]
                .iter()
                .all(|s| !s.trim().is_empty())
                && path
                    .chars()
                    .all(|c| c.is_alphanumeric() || matches!(c, '_' | '-' | '.' | '/'))
                && !path.split('/').any(|s| matches!(s, "" | "." | "..")),
        )?;
        let sig = digest(&json!([path, error]));
        let proof = digest(&json!(evidence));
        store::atomic(self.db, |db| {
            let prev: Option<(String, String)> = db
                .query_row(
                    "SELECT signature,evidence FROM failures WHERE project=? AND event=?",
                    (self.project, event),
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            if let Some((prior, saved)) = prev {
                require(sig == prior && saved == proof)?;
                return Ok(sig);
            }
            db.execute(
                "INSERT INTO failures VALUES(?,?,?,?,?)",
                (self.project, event, &sig, self.auth.clock(), proof),
            )?;
            if db.execute(
                "INSERT OR IGNORE INTO diagnoses VALUES(?,?,?,?,'seen',NULL,NULL,NULL,NULL,NULL)",
                (self.project, &sig, path, author),
            )? == 0
            {
                match string(&self.record(&sig)?["state"])? {
                    "seen" => self.set(&sig, "halted", "repeated fault")?,
                    "confirmed" | "reviewed" | "draft" | "pending" => {
                        self.set(&sig, "recurrence", "stop expansion")?
                    }
                    _ => (),
                }
            }
            Ok(sig)
        })
    }
    pub fn draft(
        &self,
        sig: &str,
        source: &str,
        old: &str,
        new: &str,
        probe: impl Fn(&str) -> String,
    ) -> Result<Option<Draft>> {
        let row = self.record(sig)?;
        require(
            row["state"] == "halted"
                && !old.is_empty()
                && old != new
                && source.matches(old).count() == 1
                && old.lines().count().max(new.lines().count()) <= 10
                && probe(source) == sig,
        )?;
        let draft = Draft {
            file: string(&row["file"])?.into(),
            before: source.into(),
            after: source.replacen(old, new, 1),
        };
        let passed = probe(&draft.after) == "pass";
        store::atomic(self.db, |db| {
            require(row == self.record(sig)?)?;
            db.execute("UPDATE diagnoses SET original=?,candidate=?,patch=? WHERE project=? AND signature=?",
                (digest(&json!(source)),digest(&json!(draft.after)),digest(&json!(draft.patch())),self.project,sig))?;
            if !passed {
                self.set(sig, "stopped", "candidate failed; retain baseline")?;
                return Ok(None);
            }
            self.set(sig, "draft", "reproduced then passed locally")?;
            Ok(Some(draft))
        })
    }
    fn matching(&self, sig: &str, d: &Draft) -> Result<Value> {
        let row = self.record(sig)?;
        require(
            row["file"] == d.file
                && row["original"] == digest(&json!(d.before))
                && row["candidate"] == digest(&json!(d.after))
                && row["patch"] == digest(&json!(d.patch())),
        )?;
        Ok(row)
    }
    pub fn review(
        &self,
        sig: &str,
        d: &Draft,
        reviewer: &str,
        verify: impl Fn(&str) -> String,
    ) -> Result<bool> {
        let row = self.matching(sig, d)?;
        let allowed = || self.auth.allowed(reviewer, self.project, "review");
        require(
            row["state"] == "draft"
                && !reviewer.trim().is_empty()
                && reviewer.trim() != row["author"]
                && allowed(),
        )?;
        let passed = verify(&d.before) == sig && verify(&d.after) == "pass";
        store::atomic(self.db, |db| {
            require(row == self.record(sig)? && allowed())?;
            db.execute(
                "UPDATE diagnoses SET reviewer=? WHERE project=? AND signature=?",
                (reviewer, self.project, sig),
            )?;
            if passed {
                self.set(sig, "reviewed", "independent pass, draft only")?;
            } else {
                self.set(sig, "stopped", "review failed; retain baseline")?;
            }
            Ok(passed)
        })
    }
    pub fn authorize(
        &self,
        sig: &str,
        d: &Draft,
        ticket: &str,
        port: &mut dyn Port,
        baseline: impl Fn(&str, &str) -> Result<String>,
    ) -> Result<String> {
        let row = self.matching(sig, d)?;
        if !matches!(row["state"].as_str(), Some("reviewed" | "pending")) {
            return Ok("stopped".into());
        }
        let ops = Ops {
            db: self.db,
            auth: self.auth,
            actor: string(&row["author"])?,
            ticket,
        };
        let current = |_: &Connection, _| {
            Ok(baseline(self.project, &d.file)? == row["original"]
                && self.record(sig)?["state"] == "reviewed"
                && self
                    .auth
                    .allowed(string(&row["reviewer"])?, self.project, "review"))
        };
        let status = ops.run(&d.action(self.project)?, port, &|_, _| Ok(true), &current)?;
        if status != "denied" {
            store::atomic(self.db, |_| {
                if matches!(
                    self.record(sig)?["state"].as_str(),
                    Some("reviewed" | "pending")
                ) {
                    self.set(
                        sig,
                        match status.as_str() {
                            "confirmed" => "confirmed",
                            "queued" | "unknown" => "pending",
                            _ => "stopped",
                        },
                        &status,
                    )?;
                }
                Ok(())
            })?;
        }
        Ok(status)
    }
}
