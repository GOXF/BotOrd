//! Project-scoped source identities, public references, and verified merge readback.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
};
pub const SCHEMA: &str = include_str!("sources.sql");

pub fn repo_name(s: &str) -> bool {
    let Some((owner, name)) = s.split_once('/') else {
        return false;
    };
    let valid = |c: char| c.is_alphanumeric() || matches!(c, '_' | '-');
    !owner.is_empty()
        && !name.is_empty()
        && !matches!(name, "." | "..")
        && owner.chars().all(valid)
        && name.chars().all(|c| valid(c) || c == '.')
}
pub fn consumer_report(projects: &[String], registered: &Value, observed: &Value) -> Result<Value> {
    let fields = [
        ("repo", "A06"),
        ("version", "A07"),
        ("scope", "A08"),
        ("customization", "A09"),
        ("owner", "A10"),
    ];
    let scope = projects.iter().collect::<BTreeSet<_>>();
    require(
        scope.len() == projects.len() && projects.iter().all(|p| !p.is_empty() && p.trim() == p),
    )?;
    let mut extra = BTreeSet::new();
    let mut duplicates = BTreeSet::new();
    for rows in [registered, observed] {
        let mut seen = BTreeMap::new();
        for (p, row) in object(rows)? {
            if !scope.contains(p) {
                extra.insert(p);
                continue;
            }
            keys(row, &[], &fields.map(|(k, _)| k))?;
            if let Some(repo) = row["repo"].as_str().filter(|s| repo_name(s)) {
                if let Some(prior) = seen.insert(repo.to_lowercase(), p) {
                    duplicates.insert(prior);
                    duplicates.insert(p);
                }
            }
        }
    }
    let mut gaps = BTreeMap::new();
    if projects.is_empty() {
        gaps.insert("A01", 1);
    }
    if !extra.is_empty() {
        gaps.insert("A04", extra.len());
    }
    let mut matched = 0;
    for p in projects {
        let mut bad = Vec::new();
        if registered.get(p).is_none() {
            bad.push("A02");
        }
        if observed.get(p).is_none() {
            bad.push("A03");
        }
        if duplicates.contains(p) {
            bad.push("A05");
        }
        if registered.get(p).is_some() && observed.get(p).is_some() {
            for (k, code) in fields {
                if registered[p][k] != observed[p][k]
                    || !registered[p][k].as_str().is_some_and(|s| {
                        (!s.trim().is_empty() || k == "customization" && s.is_empty())
                            && (k != "repo" || repo_name(s))
                    })
                {
                    bad.push(code);
                }
            }
        }
        matched += usize::from(bad.is_empty());
        for code in bad {
            *gaps.entry(code).or_default() += 1;
        }
    }
    Ok(json!({"projects":projects.len(),"matched":matched,"gaps":gaps,"approved":false}))
}
/// The offline directory is built from this release's public catalog, never from a user checkout.
pub fn historical() -> Result<Value> {
    let mut items = json!({});
    for &[slug, path, kind, topic, summary] in rules::catalog() {
        items[slug] = json!({"title":summary,"type":kind,"tags":[topic,kind],"file":path,
            "license":"","version":path,"revision":digest(&json!([slug,path,kind,topic,summary]))});
    }
    let mut item = reference(
        "teamai-cli",
        include_str!("../../references/items/teamai-cli.md"),
    )?;
    item["revision"] = json!(digest(&item));
    item["version"] = item["snapshot"].clone();
    items["teamai-cli"] = item;
    Ok(items)
}
const STATUSES: [&str; 4] = ["借鉴", "参考", "备用", "弃用"];
const BEGIN: &str = "<!-- 索引开始：由 runnorm references --index 生成，勿手改 -->";
const END: &str = "<!-- 索引结束 -->";
fn reference(slug: &str, content: &str) -> Result<Value> {
    require(
        (2..=61).contains(&slug.len())
            && !slug.starts_with('-')
            && slug
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-'),
    )?;
    let (head, body) = content
        .strip_prefix("---\n")
        .and_then(|s| s.split_once("\n---\n"))
        .ok_or(Error::Invalid)?;
    let body = body.trim_start_matches('\n');
    let mut item = json!({});
    for line in head.lines().filter(|s| !s.trim_start().starts_with('#')) {
        let (key, value) = line.split_once(':').ok_or(Error::Invalid)?;
        let k = key.trim();
        require(item.get(k).is_none())?;
        let v = value.trim().trim_matches(['\'', '"']);
        item[k] = if k == "tags" {
            json!(v
                .trim_matches(['[', ']'])
                .split(',')
                .map(|s| s.trim().trim_matches(['\'', '"']))
                .filter(|s| !s.is_empty())
                .collect::<Vec<_>>())
        } else {
            json!(v)
        };
    }
    keys(
        &item,
        &["title", "url", "type", "seen", "tags", "status"],
        &["license", "snapshot"],
    )?;
    for k in ["license", "snapshot"] {
        if item.get(k).is_none() {
            item[k] = json!("");
        }
    }
    let seen = string(&item["seen"])?;
    let valid_date = if seen.len() == 7 {
        day(&json!(format!("{seen}-01"))).is_ok()
    } else {
        !day(&item["seen"])?.is_empty()
    };
    let url = |s: &str| s.starts_with("https://") || s.starts_with("http://");
    let snapshot = string(&item["snapshot"])?;
    require(
        !string(&item["title"])?.trim().is_empty()
            && !list(&item["tags"])?.is_empty()
            && valid_date
            && matches!(string(&item["type"])?, "项目" | "文章" | "工具")
            && STATUSES.contains(&string(&item["status"])?)
            && url(string(&item["url"])?)
            && (snapshot.is_empty() || url(snapshot) || snapshot.starts_with("server:")),
    )?;
    let mut sections = BTreeMap::<&str, Vec<&str>>::new();
    let mut section = None;
    for line in body.lines() {
        if let Some(t) = line.strip_prefix("## ") {
            section = Some(t.trim());
        } else if let Some(name) = section {
            sections.entry(name).or_default().push(line);
        }
    }
    item["sections"] = json!({});
    for (name, lines) in sections {
        item["sections"][name] = json!(lines.join("\n").trim());
    }
    for name in ["摘要", "借鉴了", "没借鉴"] {
        require(!string(&item["sections"][name])?.is_empty())?;
    }
    require(
        string(&item["sections"]["摘要"])?
            .lines()
            .filter(|line| !line.trim().is_empty())
            .count()
            <= 3,
    )?;
    item["body"] = json!(body);
    item["file"] = json!(format!("references/items/{slug}.md"));
    item["slug"] = json!(slug);
    item["extra"] = json!([]);
    Ok(item)
}
fn catalog(root: &Path) -> Result<Value> {
    let folder = root.join("references/items");
    rules::unlinked(&folder)?;
    let mut out = json!({});
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.extension().is_none_or(|x| x != "md") {
            continue;
        }
        let slug = path
            .file_stem()
            .and_then(|s| s.to_str())
            .ok_or(Error::Invalid)?;
        let raw = String::from_utf8(rules::read_file(&path)?).map_err(|_| Error::Invalid)?;
        out[slug] = reference(slug, &raw.replace("\r\n", "\n"))?;
    }
    Ok(out)
}
pub fn index(root: &Path) -> Result<String> {
    render_index(&catalog(root)?)
}
fn render_index(items: &Value) -> Result<String> {
    let mut rows = object(items)?.iter().collect::<Vec<_>>();
    rows.sort_by_key(|(_, it)| STATUSES.iter().position(|k| it["status"] == *k));
    let mut out=format!("{BEGIN}\n共 {} 条。\n\n| 短名 | 标题 | 类型 | 状态 | 标签 | 看的日期 |\n|---|---|---|---|---|---|",rows.len());
    for (slug, it) in rows {
        let tags = list(&it["tags"])?
            .iter()
            .map(string)
            .collect::<Result<Vec<_>>>()?
            .join("、");
        out.push_str(&format!(
            "\n| [{slug}](items/{slug}.md) | [{}]({}) | {} | {} | {tags} | {} |",
            string(&it["title"])?.replace('|', "\\|"),
            string(&it["url"])?,
            string(&it["type"])?,
            string(&it["status"])?,
            string(&it["seen"])?
        ));
    }
    Ok(format!("{out}\n{END}"))
}
pub fn library(root: &Path) -> Result<Value> {
    let items = catalog(root)?;
    let index = String::from_utf8(rules::read_file(&root.join("references/README.md"))?)
        .map_err(|_| Error::Invalid)?
        .replace("\r\n", "\n");
    require(
        index.matches(BEGIN).count() == 1
            && index.matches(END).count() == 1
            && index.contains(&render_index(&items)?),
    )?;
    Ok(items)
}
pub fn search(root: &Path, query: &str, tag: &str, limit: i64) -> Result<Value> {
    let query = query.to_lowercase();
    let tag = tag.trim().to_lowercase();
    let mut hits = Vec::new();
    for (slug, v) in object(&library(root)?)? {
        let tags = list(&v["tags"])?
            .iter()
            .map(|s| string(s).map(str::to_lowercase))
            .collect::<Result<Vec<_>>>()?;
        if !tag.is_empty() && !tags.contains(&tag) {
            continue;
        }
        let summary = string(&v["sections"]["摘要"])?
            .lines()
            .filter(|s| !s.trim().is_empty())
            .map(|s| s.trim_matches(['-', '•', ' ']).trim())
            .collect::<Vec<_>>()
            .join("；");
        let body = string(&v["body"])?.to_lowercase();
        let mut score = if query.trim().is_empty() { 10 } else { 0 };
        for w in query.split_whitespace() {
            let points = 5 * usize::from(string(&v["title"])?.to_lowercase().contains(w))
                + 4 * usize::from(tags.join(" ").contains(w))
                + 3 * usize::from(slug.contains(w))
                + 3 * usize::from(summary.to_lowercase().contains(w))
                + usize::from(body.contains(w));
            if points == 0 {
                score = 0;
                break;
            }
            score += points * 10 + body.matches(w).count().min(5);
        }
        if score == 0 {
            continue;
        }
        let mut item = v.clone();
        let m = item.as_object_mut().ok_or(Error::Invalid)?;
        for k in ["extra", "sections", "body"] {
            m.remove(k);
        }
        item["summary"] = json!(summary);
        item["score"] = json!(score as f64 / 10.0);
        hits.push((
            std::cmp::Reverse(score),
            std::cmp::Reverse(string(&v["seen"])?.to_owned()),
            slug.clone(),
            item,
        ));
    }
    hits.sort_by(|a, b| (&a.0, &a.1, &a.2).cmp(&(&b.0, &b.1, &b.2)));
    let count = if limit == 0 { 10 } else { limit.clamp(1, 50) };
    Ok(Value::Array(
        hits.into_iter().take(count as usize).map(|v| v.3).collect(),
    ))
}
pub fn register(
    db: &Connection,
    p: &str,
    repo: &str,
    version: &str,
    scope: &str,
    custom: &str,
) -> Result<()> {
    require(!p.trim().is_empty() && repo_name(repo) && !version.is_empty() && !scope.is_empty())?;
    db.execute(
        "INSERT INTO consumers VALUES(?,?,?,?,?)",
        (p, repo, version, scope, custom),
    )?;
    Ok(())
}
pub fn audit_consumers(
    db: &Connection,
    scope: &[String],
    owners: &Value,
    observed: &Value,
) -> Result<Value> {
    require(
        object(owners)?
            .keys()
            .chain(object(observed)?.keys())
            .all(|p| scope.contains(p)),
    )?;
    let tx = db.unchecked_transaction()?;
    let mut registered = json!({});
    for p in scope {
        let item=tx.query_row("SELECT repo,version,scope,customization FROM consumers WHERE project=?",[p],|r|Ok(json!({
            "repo":r.get::<_,String>(0)?,"version":r.get::<_,String>(1)?,"scope":r.get::<_,String>(2)?,"customization":r.get::<_,String>(3)?,"owner":owners[p]
        }))).optional()?;
        if let Some(row) = item {
            registered[p] = row;
        }
    }
    tx.commit()?;
    consumer_report(scope, &registered, observed)
}
pub fn adopt(
    db: &Connection,
    root: &Path,
    p: &str,
    event: &str,
    request: &Value,
    historical_only: bool,
) -> Result<bool> {
    keys(
        request,
        &["ref", "point", "ticket", "pr", "test", "omitted"],
        &[],
    )?;
    for k in ["ref", "point", "ticket", "pr"] {
        text(&request[k], 1000)?;
    }
    let slug = string(&request["ref"])?;
    let point = string(&request["point"])?;
    require(
        !event.trim().is_empty()
            && (!string(&request["test"])?.trim().is_empty()
                || !string(&request["omitted"])?.trim().is_empty()),
    )?;
    store::atomic(db, |db| {
        require(db.query_row(
            "SELECT EXISTS(SELECT 1 FROM consumers WHERE project=?)",
            [p],
            |r| r.get(0),
        )?)?;
        let old: Option<String> = db
            .query_row(
                "SELECT record FROM adoption_events WHERE project=? AND event=?",
                (p, event),
                |r| r.get(0),
            )
            .optional()?;
        if let Some(bytes) = old {
            let v = parse_json(bytes.as_bytes())?;
            require(
                v["historical"].as_bool().unwrap_or(false) == historical_only
                    && object(request)?.iter().all(|(k, x)| v[k] == *x),
            )?;
            return Ok(false);
        }
        let mut record = request.clone();
        let all = library(root)?;
        if historical_only {
            let exists: bool = db.query_row(
                "SELECT EXISTS(SELECT 1 FROM adoption WHERE project=? AND ref=? AND point=?)",
                (p, slug, point),
                |r| r.get(0),
            )?;
            require(!exists)?;
            let history = historical()?;
            let row = history.get(slug).ok_or(Error::Review)?;
            record["historical"] = json!(true);
            for k in ["revision", "license", "version"] {
                record[k] = row[k].clone();
            }
        } else {
            let row = all.get(slug).ok_or(Error::Review)?;
            record["version"] = row["snapshot"].clone();
            record["license"] = row["license"].clone();
            record["revision"] = json!(digest(row));
        }
        db.execute(
            "INSERT INTO adoption_events VALUES(?,?,?,?)",
            (p, slug, event, record.to_string()),
        )?;
        db.execute(
            "INSERT OR REPLACE INTO adoption VALUES(?,?,?,?)",
            (p, slug, point, record.to_string()),
        )?;
        Ok(true)
    })
}
pub fn adoption_status(db: &Connection, root: &Path, project: &str) -> Result<Vec<Value>> {
    let live = library(root).ok();
    let mut out = Vec::new();
    let mut q = db.prepare("SELECT ref,record FROM adoption WHERE project=? ORDER BY ref,point")?;
    let mut rows = q.query([project])?;
    while let Some(r) = rows.next()? {
        let slug: String = r.get(0)?;
        let mut item = parse_json(r.get::<_, String>(1)?.as_bytes())?;
        let state = match &live {
            None => "unknown",
            Some(v) if v.get(&slug).is_some() => {
                if digest(&v[&slug]) == item["revision"] {
                    "current"
                } else {
                    "changed"
                }
            }
            _ if item["historical"] == true => "unknown",
            _ => "withdrawn",
        };
        item["project"] = json!(project);
        item["state"] = json!(state);
        item["review"] = json!(item["omitted"] == "" && state != "current");
        out.push(item);
    }
    Ok(out)
}
pub fn keywords(body: &str) -> Vec<&str> {
    let mut output = Vec::new();
    let mut fenced = false;
    for line in body.lines().map(str::trim) {
        if line.starts_with("\u{60}\u{60}\u{60}") {
            fenced = !fenced;
            continue;
        }
        if fenced {
            continue;
        }
        let line = line
            .strip_prefix(['-', '*'])
            .filter(|s| s.starts_with(char::is_whitespace))
            .unwrap_or(line)
            .trim_start();
        if let Some(rest) = line
            .strip_prefix("关闭待办")
            .and_then(|s| s.trim_start().strip_prefix(['：', ':']))
        {
            let key = rest
                .trim()
                .trim_matches(['\u{60}', '「', '」', '"', '“', '”'])
                .trim();
            if !key.is_empty() && !output.contains(&key) {
                output.push(key);
            }
        }
    }
    output
}
pub fn merge(db: &Connection, p: &str, payload: &Value) -> Result<Option<(String, String)>> {
    let target: Option<String> = db
        .query_row("SELECT repo FROM consumers WHERE project=?", [p], |r| {
            r.get(0)
        })
        .optional()?;
    let Some(repo) = target else { return Ok(None) };
    let pr = &payload["pull_request"];
    let Some(n) = pr["number"].as_i64().filter(|n| *n > 0) else {
        return Ok(None);
    };
    let sha = pr["merge_commit_sha"].as_str().unwrap_or("");
    if payload["action"] != "closed"
        || pr["merged"] != true
        || payload.get("number").is_some_and(|v| v != n)
        || sha.len() != 40
        || !sha
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        || payload["repository"]["full_name"] != repo
        || pr["base"]["repo"]["full_name"] != repo
    {
        return Ok(None);
    }
    let source = format!("pr:{repo}#{n}");
    Ok(Some((source.clone(), format!("settle:{source}:{sha}"))))
}
pub(crate) fn candidate(db: &Connection, p: &str, source: &str, name: &str) -> Result<Value> {
    let id = book::resolve(db, p, source)?.ok_or(Error::Review)?;
    let mut candidates = book::all(db, p)?.into_iter().filter(|t| {
        t["visible"] == true
            && !book::finished(t)
            && t["title"].as_str().is_some_and(|s| s.contains(name))
    });
    let t = candidates.next().ok_or(Error::Review)?;
    if candidates.next().is_some() || t["id"] != id || t["state"]["phase"] != "open" {
        return Err(Error::Review);
    }
    Ok(t)
}
pub(crate) fn finish(db: &Connection, t: &Value, event: &str, now: i64) -> Result<()> {
    let (source, sha) = event
        .strip_prefix("settle:")
        .and_then(|s| s.rsplit_once(':'))
        .ok_or(Error::Invalid)?;
    book::apply(
        db,
        t,
        book::Change {
            event,
            action: "finish",
            actor: "verified-merge",
            now,
            until: None,
            confirm: false,
            changes: Value::Null,
            evidence: Some(&format!("{source}@{sha}")),
            keep_previews: false,
        },
    )?;
    Ok(())
}
pub fn settle(
    db: &Connection,
    p: &str,
    payload: &Value,
    verified: bool,
    now: i64,
) -> Result<&'static str> {
    if !verified {
        return Ok("read-only");
    }
    store::atomic(db, |db| {
        let Some((source, event)) = merge(db, p, payload)? else {
            return Ok("read-only");
        };
        if db.query_row(
            "SELECT EXISTS(SELECT 1 FROM task_events WHERE project=? AND event=?)",
            (p, &event),
            |r| r.get(0),
        )? {
            return Ok("already-settled");
        }
        let names = keywords(payload["pull_request"]["body"].as_str().unwrap_or(""));
        if names.len() != 1 {
            return Ok("review");
        }
        let t = match candidate(db, p, &source, names[0]) {
            Ok(v) => v,
            Err(Error::Review) => return Ok("review"),
            Err(e) => return Err(e),
        };
        finish(db, &t, &event, now)?;
        Ok("settled")
    })
}
pub fn record_external(db: &Connection, p: &str, k: &str, status: &str, proof: &str) -> Result<()> {
    require(
        matches!(status, "unknown" | "failed" | "confirmed")
            && (status != "confirmed" || !proof.trim().is_empty()),
    )?;
    db.execute("INSERT INTO source_checks VALUES(?,?,?,?) ON CONFLICT(project,source) DO UPDATE SET status=excluded.status,proof=excluded.proof WHERE source_checks.status!='confirmed'",params![p,k,status,proof])?;
    Ok(())
}

pub fn rebuild(db: &Connection, p: &str) -> Result<()> {
    store::atomic(db, |db| {
        require(db.query_row(
            "SELECT EXISTS(SELECT 1 FROM consumers WHERE project=?)",
            [p],
            |r| r.get(0),
        )?)?;
        db.execute("DELETE FROM adoption WHERE project=?", [p])?;
        let mut q =
            db.prepare("SELECT ref,record FROM adoption_events WHERE project=? ORDER BY rowid")?;
        let mut rows = q.query([p])?;
        while let Some(row) = rows.next()? {
            let (slug, record) = (row.get::<_, String>(0)?, row.get::<_, String>(1)?);
            let value = parse_json(record.as_bytes())?;
            require(value["ref"] == slug)?;
            db.execute(
                "INSERT OR REPLACE INTO adoption VALUES(?,?,?,?)",
                (p, slug, string(&value["point"])?, record),
            )?;
        }
        Ok(())
    })
}
pub fn ingest(db: &Connection, source: book::Source<'_>) -> Result<Value> {
    let (kind, subject) = source.source.split_once(':').ok_or(Error::Invalid)?;
    require(
        matches!(
            kind,
            "todo" | "issue" | "pr" | "audit" | "promise" | "split"
        ) && !subject.is_empty()
            && !subject.contains(char::is_whitespace),
    )?;
    let target: String = db.query_row(
        "SELECT repo FROM consumers WHERE project=?",
        [source.project],
        |r| r.get(0),
    )?;
    if kind == "pr" {
        require(
            subject
                .strip_prefix(&format!("{target}#"))
                .and_then(|s| s.parse::<u64>().ok())
                .is_some_and(|n| n > 0),
        )?;
    }
    store::atomic(db, |db| book::ingest(db, source))
}
pub fn split(
    db: &Connection,
    p: &str,
    task: &str,
    event: &str,
    part: &str,
    title: &str,
) -> Result<Value> {
    require(!part.trim().is_empty() && !part.contains(char::is_whitespace))?;
    store::atomic(db, |db| {
        let parent = book::get(db, p, task)?;
        require(parent["visible"] == true && !book::finished(&parent))?;
        book::ingest(
            db,
            book::Source {
                project: p,
                event,
                source: &format!("split:{task}:{part}"),
                title,
                link: None,
                legacy: None,
                fields: json!({"commitment":task,"owner":parent["attrs"]["owner"].as_str().unwrap_or("")}),
            },
        )
    })
}
