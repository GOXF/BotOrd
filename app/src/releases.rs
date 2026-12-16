//! Rule notifications trigger a read of the trusted head; they cannot introduce content.
use crate::*;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde_json::json;
use std::{collections::BTreeSet, path::Path};
pub const SCHEMA: &str = include_str!("releases.sql");
pub(crate) const PENDING: &str = "reload pending";
pub fn get(db: &Connection, seq: Option<i64>) -> Result<Value> {
    let (n,checksum,row):(i64,String,String)=db.query_row("SELECT seq,checksum,body FROM releases WHERE ?1 IS NULL OR seq=?1 ORDER BY seq DESC LIMIT 1",[seq],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?;
    let data = parse_json(row.as_bytes())?;
    rules::checked(&data, &checksum)?;
    require(data["seq"] == n)?;
    Ok(data)
}
pub fn append(db: &Connection, body: &Value) -> Result<String> {
    let checksum = digest(body);
    rules::checked(body, &checksum)?;
    store::atomic(db, |db| {
        let current: i64 = db.query_row("SELECT coalesce(max(seq),0) FROM releases", [], |r| {
            r.get(0)
        })?;
        let seq = num(&body["seq"])?;
        require(current.checked_add(1) == Some(seq))?;
        db.execute(
            "INSERT INTO releases VALUES(?,?,?)",
            (seq, &checksum, body.to_string()),
        )?;
        let mut query = db.prepare(
            "SELECT rowid,scope FROM assignments WHERE phase IN ('queued','offline','running')",
        )?;
        let rows = query
            .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (row, scope) in rows {
            let names: Vec<String> = serde_json::from_str(&scope)?;
            db.execute(
                "UPDATE assignments SET required=? WHERE rowid=?",
                (rules::projection(body, &names)?, row),
            )?;
        }
        Ok(checksum)
    })
}
pub fn restore(db: &Connection, good: i64, next: i64) -> Result<String> {
    require(next > good)?;
    let mut body = get(db, Some(good))?;
    body["seq"] = json!(next);
    append(db, &body)
}
pub fn register(db: &Connection, name: &str, project: &str, mode: &str) -> Result<()> {
    require(
        matches!(mode, "managed" | "offline" | "chat")
            && !name.trim().is_empty()
            && !project.trim().is_empty(),
    )?;
    db.execute(
        "INSERT INTO endpoints(name,project,mode,allowed) VALUES(?,?,?,1)",
        (name, project, mode),
    )?;
    Ok(())
}
pub fn revoke(db: &Connection, name: &str) -> Result<()> {
    require(
        db.execute(
            "UPDATE endpoints SET allowed=0,error='revoked' WHERE name=?",
            [name],
        )? == 1,
    )
}
pub fn disable(db: &Connection, key: &str) -> Result<()> {
    db.execute(
        "INSERT OR IGNORE INTO denied VALUES(?)",
        [rules::entry(key)?[0]],
    )?;
    Ok(())
}
fn endpoint(db: &Connection, name: &str) -> Result<Value> {
    db.query_row("SELECT project,mode,received,loaded,verified,last_seen,error FROM endpoints WHERE name=? AND allowed=1",[name],|r|Ok(json!({
        "project":r.get::<_,String>(0)?,"mode":r.get::<_,String>(1)?,"received":r.get::<_,Option<i64>>(2)?,
        "loaded":r.get::<_,Option<i64>>(3)?,"verified":r.get::<_,Option<i64>>(4)?,"last_seen":r.get::<_,Option<i64>>(5)?,"error":r.get::<_,Option<String>>(6)?
    }))).optional()?.ok_or(Error::Message("端点未登记或已撤权。"))
}
pub fn assign(
    db: &Connection,
    name: &str,
    task: &str,
    scope: &[String],
    phase: &str,
) -> Result<()> {
    require(!task.trim().is_empty() && matches!(phase, "queued" | "offline" | "running"))?;
    store::atomic(db, |db| {
        let ep = endpoint(db, name)?;
        let version = rules::projection(&get(db, None)?, scope)?;
        let names: BTreeSet<_> = scope.iter().collect();
        db.execute(
            "INSERT INTO assignments VALUES(?,?,?,?,?,?)",
            params![
                string(&ep["project"])?,
                task,
                name,
                json!(names).to_string(),
                phase,
                version
            ],
        )?;
        Ok(())
    })
}
pub fn sync(
    db: &Connection,
    name: &str,
    now: i64,
    signal: &str,
    fetch: impl FnOnce(&Value) -> Result<Value>,
) -> Result<Vec<String>> {
    require(matches!(signal, "push" | "poll" | "resume") && endpoint(db, name)?["mode"] != "chat")?;
    let tip = get(db, None)?;
    let data = fetch(&tip)?;
    rules::checked(&data, &digest(&tip))?;
    store::atomic(db, |db| {
        let ep = endpoint(db, name)?;
        let seq = num(&data["seq"])?;
        require(ep["mode"] != "chat" && get(db, None)? == data)?;
        let prior = ep["received"].as_i64().unwrap_or(0);
        if prior == seq {
            return Ok(Vec::new());
        }
        require(prior >= 0 && prior < seq)?;
        let mut changed = BTreeSet::new();
        if prior == 0 {
            changed.extend(object(&data["entries"])?.keys().cloned());
        }
        for n in prior.max(1)..seq {
            let old = get(db, Some(n))?;
            for (k, v) in object(&old["entries"])? {
                if *v != data["entries"][k] {
                    changed.insert(k.clone());
                }
            }
        }
        db.execute(
            "INSERT INTO changes VALUES(?,?,?,?)",
            (name, seq, json!(changed).to_string(), now),
        )?;
        db.execute("UPDATE endpoints SET received=?,last_seen=?,error=CASE WHEN error=? THEN error END WHERE name=?",(seq,now,PENDING,name))?;
        Ok(changed.into_iter().collect())
    })
}
pub fn sweep(db: &Connection, now: i64) -> Result<Value> {
    sweep_load(db, now, &std::collections::BTreeMap::new())
}
pub type Loaders<'a> = std::collections::BTreeMap<&'a str, &'a dyn Fn(Value) -> Result<Value>>;
pub fn after_pull(path: &Path, now: i64, loaders: &Loaders<'_>) -> Result<Value> {
    rules::unlinked(path)?;
    onboarding::external(&rules::root()?, path)?;
    require(store::regular(path)?)?;
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.execute_batch(
        "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
    )?;
    sweep_load(&db, now, loaders)
}
fn sweep_load(db: &Connection, now: i64, loaders: &Loaders<'_>) -> Result<Value> {
    let mut q =
        db.prepare("SELECT name FROM endpoints WHERE allowed=1 AND mode='managed' ORDER BY name")?;
    let names = q
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut changed = json!({});
    for name in names {
        let diff = sync(db, &name, now, "poll", |head| Ok(head.clone()))?;
        if let Some(loader) = loaders.get(name.as_str()) {
            load_and_verify(db, &name, now, true, *loader)?;
        }
        changed[&name] = json!(diff);
    }
    Ok(changed)
}
fn allowed(db: &Connection, seq: i64) -> Result<Value> {
    let mut body = get(db, Some(seq))?;
    let entries = body["entries"].as_object_mut().ok_or(Error::Damaged)?;
    let mut q = db.prepare("SELECT name FROM denied")?;
    for key in q.query_map([], |r| r.get::<_, String>(0))? {
        entries.remove(&key?);
    }
    require(!entries.is_empty())?;
    Ok(body)
}
pub fn read(db: &Connection, name: &str) -> Result<Value> {
    let ep = endpoint(db, name)?;
    require(ep["mode"] != "chat")?;
    allowed(db, num(&ep["received"])?)
}
pub fn published(path: &Path, name: &str) -> Result<Value> {
    rules::unlinked(path)?;
    require(store::regular(path)?)?;
    let mut db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA query_only=ON;")?;
    let tx = db.transaction()?;
    let snapshot = read(&tx, name)?;
    tx.commit()?;
    Ok(snapshot)
}
pub fn acknowledge(
    db: &Connection,
    name: &str,
    seq: i64,
    stage: &str,
    now: i64,
    failed: bool,
) -> Result<()> {
    store::atomic(db, |db| {
        let ep = endpoint(db, name)?;
        require(
            ep["received"] == seq
                && ep["last_seen"].as_i64().unwrap_or(0) <= now
                && (stage == "loaded" || stage == "verified" && ep["loaded"] == seq),
        )?;
        let loaded = if failed && stage == "loaded" {
            None
        } else {
            Some(seq)
        };
        let verified = (stage == "verified" && !failed).then_some(seq);
        let error = failed.then_some(if stage == "loaded" {
            "reload failed"
        } else {
            "verification failed"
        });
        db.execute(
            "UPDATE endpoints SET loaded=?,verified=?,last_seen=?,error=? WHERE name=?",
            (loaded, verified, now, error, name),
        )?;
        Ok(())
    })
}
pub fn load_and_verify(
    db: &Connection,
    name: &str,
    now: i64,
    automatic: bool,
    loader: impl FnOnce(Value) -> Result<Value>,
) -> Result<bool> {
    let claim = store::atomic(db, |db| {
        let ep = endpoint(db, name)?;
        let seq = num(&ep["received"])?;
        let last = num(&ep["last_seen"])?;
        require(ep["mode"] != "chat")?;
        if automatic
            && (!ep["error"].is_null()
                || ep["verified"] == seq
                || now < last
                || get(db, None)?["seq"] != seq)
        {
            return Ok(None);
        }
        require(now >= last)?;
        let body = allowed(db, seq)?;
        let mut files = json!({});
        let mut expected = json!({});
        for (k, v) in object(&body["entries"])? {
            files[k] = v["text"].clone();
            expected[k] = v["sha256"].clone();
        }
        let generation:i64=db.query_row("INSERT INTO reloads VALUES(?,1) ON CONFLICT(endpoint) DO UPDATE SET generation=generation+1 RETURNING generation",[name],|r|r.get(0))?;
        db.execute(
            "UPDATE endpoints SET loaded=NULL,verified=NULL,last_seen=?,error=? WHERE name=?",
            (now, PENDING, name),
        )?;
        Ok(Some((generation, seq, files, expected)))
    })?;
    let Some((generation, seq, files, expected)) = claim else {
        return Ok(false);
    };
    let result = loader(files);
    store::atomic(db, |db| {
        let Ok(ep) = endpoint(db, name) else {
            return Ok(false);
        };
        let current: i64 = db.query_row(
            "SELECT generation FROM reloads WHERE endpoint=?",
            [name],
            |r| r.get(0),
        )?;
        if current != generation || ep["error"] != PENDING {
            return Ok(false);
        }
        let matches = result.as_ref().is_ok_and(|v| *v == expected);
        if ep["received"] != seq {
            if matches {
                db.execute("UPDATE endpoints SET error=NULL WHERE name=?", [name])?;
            }
            return Ok(false);
        }
        if num(&ep["last_seen"])? > now {
            return Ok(false);
        }
        let grants = allowed(db, seq).and_then(|v| {
            Ok(object(&v["entries"])?
                .keys()
                .cloned()
                .collect::<BTreeSet<_>>())
        });
        let original = object(&expected)?.keys().cloned().collect::<BTreeSet<_>>();
        if !matches || !grants.is_ok_and(|v| v == original) {
            let reason = if result.is_err() {
                "reload failed"
            } else {
                "verification failed"
            };
            db.execute("UPDATE endpoints SET error=? WHERE name=?", (reason, name))?;
            return Ok(false);
        }
        db.execute(
            "UPDATE endpoints SET loaded=?,verified=?,last_seen=?,error=NULL WHERE name=?",
            (seq, seq, now, name),
        )?;
        Ok(true)
    })
}
