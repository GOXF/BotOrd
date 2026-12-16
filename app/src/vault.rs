//! Trusted in-process boundary. No shell, rendered values, secret logs, or production backend.
//! Only a hashed redemption capability and a revision-bound digest enter SQLite.
use crate::{actions::Authority, digest, random, sha};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior};
use serde_json::{json, Value};

pub const SCHEMA:&str="CREATE TABLE IF NOT EXISTS deliveries(token TEXT PRIMARY KEY,binding TEXT,expires INTEGER,spent INTEGER)";
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Failure {
    Usage = 1,
    Missing,
    Ambiguous,
    Exists,
    Denied,
    Verify,
    Unavailable,
    Drift,
}
use Failure::*;
pub type Outcome<T> = std::result::Result<T, Failure>;
impl From<rusqlite::Error> for Failure {
    fn from(_: rusqlite::Error) -> Self {
        Unavailable
    }
}
#[derive(Clone, PartialEq, Eq)]
pub struct Item {
    pub id: String,
    pub name: String,
    pub revision: String,
    pub kind: u32,
    pub attachments: Vec<(String, String)>,
}
pub trait Backend {
    /// Return only the current authorized organization and collection. Never include values.
    fn metadata(&self, project: &str) -> Outcome<Vec<Item>>;
    /// The backend must create atomically; replacement must compare the expected item and revision.
    fn store(
        &self,
        project: &str,
        name: &str,
        value: &[u8],
        expected: Option<&Item>,
    ) -> Outcome<()>;
    fn read(&self, project: &str, item: &Item, attachment: Option<&str>) -> Outcome<Vec<u8>>;
}
pub struct Vault<'a> {
    pub db: &'a Connection,
    pub auth: &'a dyn Authority,
    pub backend: &'a dyn Backend,
    pub project: &'a str,
}
pub struct Delivery<'a> {
    pub name: &'a str,
    pub issuer: &'a str,
    pub recipient: &'a str,
    pub attachment: Option<&'a str>,
}
impl Vault<'_> {
    fn check(&self, actor: &str, purpose: &str) -> Outcome<()> {
        if actor.trim().is_empty()
            || self.project.trim().is_empty()
            || self.project.contains('/')
            || !self.auth.allowed(actor, self.project, purpose)
        {
            return Err(Denied);
        }
        Ok(())
    }
    fn items(&self) -> Outcome<Vec<Item>> {
        Ok(self
            .backend
            .metadata(self.project)?
            .into_iter()
            .filter(|i| {
                let mut parts = i.name.splitn(3, '/');
                parts.next() == Some(self.project)
                    && parts
                        .next()
                        .is_some_and(|s| !s.is_empty() && !s.contains(char::is_whitespace))
                    && parts.next().is_some_and(|s| !s.trim().is_empty())
            })
            .collect())
    }
    fn one(&self, name: &str) -> Outcome<Item> {
        let mut iter = self.items()?.into_iter().filter(|i| i.name == name);
        let item = iter.next().ok_or(Missing)?;
        if iter.next().is_some() {
            return Err(Ambiguous);
        }
        if item.revision.is_empty() || item.id.is_empty() {
            return Err(Verify);
        }
        Ok(item)
    }
    pub fn catalog(&self, actor: &str, expected: Option<&str>) -> Outcome<Value> {
        self.check(actor, "catalog")?;
        let mut entries = self
            .items()?
            .into_iter()
            .map(|i| {
                (
                    digest(&json!([self.project, i.id])),
                    i.kind,
                    i.attachments.len(),
                    digest(&json!(i.revision)),
                )
            })
            .collect::<Vec<_>>();
        entries.sort();
        self.check(actor, "catalog")?;
        let value = json!(entries);
        if expected.is_some_and(|e| e != digest(&value)) {
            return Err(Drift);
        }
        Ok(value)
    }
    fn save(&self, actor: &str, name: &str, value: &[u8], old: Option<&Item>) -> Outcome<()> {
        let purpose = if old.is_some() { "rotate" } else { "write" };
        self.check(actor, purpose)?;
        self.backend.store(self.project, name, value, old)?;
        let item = self.one(name)?;
        if old.is_some_and(|r| item.id != r.id || item.revision == r.revision) {
            return Err(Verify);
        }
        self.check(actor, purpose)?;
        if sha(self.backend.read(self.project, &item, None)?) != sha(value) {
            return Err(Verify);
        }
        Ok(())
    }
    pub fn write(&self, actor: &str, site: &str, account: &str, value: &[u8]) -> Outcome<()> {
        self.check(actor, "write")?;
        let url = site.trim().to_lowercase();
        let host = url
            .split_once("://")
            .map_or(url.as_str(), |p| p.1)
            .split(['/', ':', '?', '#'])
            .next()
            .ok_or(Usage)?;
        let site = host.strip_prefix("www.").unwrap_or(host);
        if site.is_empty()
            || !site
                .chars()
                .all(|c| c.is_alphanumeric() || matches!(c, '-' | '.' | '_'))
            || account.trim().is_empty()
            || value.is_empty()
        {
            return Err(Usage);
        }
        let name = format!("{}/{}/{}", self.project, site, account.trim());
        if self.items()?.iter().any(|i| i.name == name) {
            return Err(Exists);
        }
        self.save(actor, &name, value, None)
    }
    pub fn rotate(&self, actor: &str, name: &str, revision: &str) -> Outcome<()> {
        self.check(actor, "rotate")?;
        let old = self.one(name)?;
        if digest(&json!(old.revision)) != revision {
            return Err(Drift);
        }
        let value = URL_SAFE_NO_PAD.encode(random::<24>().map_err(|_| Unavailable)?);
        self.save(actor, name, value.as_bytes(), Some(&old))
    }
    fn both(&self, d: &Delivery<'_>) -> Outcome<()> {
        self.check(d.issuer, "grant")?;
        self.check(d.recipient, "receive")
    }
    fn bound(&self, d: &Delivery<'_>) -> Outcome<(String, Item, Option<String>)> {
        let row = self.one(d.name)?;
        let id = if let Some(name) = d.attachment {
            let mut ids = row
                .attachments
                .iter()
                .filter(|(id, file)| name == id || name == file);
            let id = ids.next().ok_or(Missing)?.0.clone();
            if ids.next().is_some() || id.is_empty() {
                return Err(Missing);
            }
            Some(id)
        } else {
            None
        };
        Ok((
            digest(&json!([
                d.issuer,
                d.recipient,
                self.project,
                row.id,
                row.revision,
                id
            ])),
            row,
            id,
        ))
    }
    pub fn grant(&self, d: &Delivery<'_>, ttl: i64) -> Outcome<String> {
        self.both(d)?;
        if !(1..=300).contains(&ttl) {
            return Err(Usage);
        }
        let (binding, _, _) = self.bound(d)?;
        let token = URL_SAFE_NO_PAD.encode(random::<32>().map_err(|_| Unavailable)?);
        self.both(d)?;
        let expiry = self.auth.clock().checked_add(ttl).ok_or(Usage)?;
        self.db.execute(
            "INSERT INTO deliveries VALUES(?,?,?,NULL)",
            (digest(&json!(token)), binding, expiry),
        )?;
        Ok(token)
    }
    pub fn receive(&self, d: &Delivery<'_>, token: &str) -> Outcome<Vec<u8>> {
        self.both(d)?;
        let tx = Transaction::new_unchecked(self.db, TransactionBehavior::Immediate)?;
        let key = digest(&json!(token));
        let (saved, expires): (String, i64) = tx
            .query_row(
                "SELECT binding,expires FROM deliveries WHERE token=? AND spent IS NULL",
                [&key],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?
            .ok_or(Missing)?;
        if self.auth.clock() >= expires {
            return Err(Missing);
        }
        let (binding, item, attachment) = self.bound(d)?;
        if binding != saved {
            return Err(Missing);
        }
        self.both(d)?;
        let bytes = self
            .backend
            .read(self.project, &item, attachment.as_deref())?;
        if bytes.is_empty() || self.bound(d)?.0 != binding {
            return Err(Missing);
        }
        self.both(d)?;
        let now = self.auth.clock();
        if now >= expires
            || tx.execute(
                "UPDATE deliveries SET spent=? WHERE token=? AND spent IS NULL",
                (now, key),
            )? != 1
        {
            return Err(Missing);
        }
        tx.commit()?;
        Ok(bytes)
    }
}
