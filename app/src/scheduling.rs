//! W14: shadow comparison only. The dashboard flag, prior selector and verified receipt are distinct.
use crate::*;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet, VecDeque};
pub const SCHEMA: &str = include_str!("scheduling.sql");
pub fn norm(s: &str) -> String {
    match s.trim().to_lowercase().as_str() {
        "aarch64" => "arm64",
        "x86_64" | "amd64" => "x64",
        "darwin" => "macos",
        s => s,
    }
    .to_owned()
}
fn strval(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn values(v: &Value) -> Vec<String> {
    if let Some(s) = v.as_str() {
        vec![norm(s)]
    } else {
        v.as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(norm)
            .filter(|s| !s.is_empty())
            .collect()
    }
}
fn enabled(m: &Value) -> bool {
    m.get("can_run").is_none_or(|v| v == true)
        && m.get("enabled").is_none_or(|v| v == true)
        && m.get("disabled").is_none_or(|v| v == false)
}
pub fn identity<'a>(inventory: &'a [Value], name: &str) -> Option<&'a Value> {
    let name = norm(name);
    let mut matches = inventory
        .iter()
        .filter(|m| norm(strval(&m["name"])) == name);
    let m = matches.next()?;
    (!name.is_empty()
        && matches.next().is_none()
        && enabled(m)
        && matches!(
            strval(&m["kind"]),
            "ci" | "server" | "dev" | "local" | "prod"
        )
        && !strval(&m["os"]).trim().is_empty())
    .then_some(m)
}
pub fn supported(os: &str, arch: &str) -> bool {
    matches!((os, arch), ("linux", "x64" | "arm64") | ("windows", "x64"))
}
pub fn capable(m: &Value, labels: &Value, policy: &Value) -> bool {
    let labels = values(labels);
    if !labels.iter().any(|s| s == "self-hosted") {
        return false;
    }
    let mut have = BTreeSet::new();
    let os = norm(strval(&m["os"]));
    let arch = norm(strval(&m["arch"]));
    have.insert(if arch.is_empty() && os == "windows" {
        "x64".to_string()
    } else {
        arch
    });
    have.insert(os);
    for k in ["tools", "labels"] {
        have.extend(values(&m[k]));
    }
    let mut needs = BTreeSet::new();
    for label in labels {
        if matches!(
            label.as_str(),
            "self-hosted" | "goxf-any" | "light" | "ci-pick"
        ) {
            continue;
        }
        if let Some(v) = policy["label_needs"]
            .as_object()
            .and_then(|map| map.iter().find(|(k, _)| norm(k) == label).map(|(_, v)| v))
        {
            let mapped = values(v);
            if mapped.is_empty() {
                return false;
            }
            needs.extend(mapped);
        } else if policy["dev_runners"].as_object().is_some_and(|m| {
            m.values()
                .any(|v| norm(strval(v.get("label").unwrap_or(v))) == label)
        }) {
            needs.insert("windows".into());
        } else {
            match label.as_str() {
                "goxf-server" => needs.extend(["linux".into(), "x64".into()]),
                "goxf-a1" => {
                    needs.insert("linux".into());
                }
                "goxf-win" => {
                    needs.insert("windows".into());
                }
                _ => {
                    needs.insert(label);
                }
            }
        }
    }
    needs.is_subset(&have)
}
fn number(v: &Value) -> Option<f64> {
    v.as_f64()
        .filter(|n| n.is_finite() && (0.0..9007199254740992.0).contains(n))
}
fn metric(v: &Value, k: &str) -> f64 {
    number(&v[k]).unwrap_or(0.0)
}
pub fn fresh(v: &Value, now: i64) -> bool {
    observed(&v["at"], now).is_some_and(|at| now - at <= 300)
        && !truth(&v["err"])
        && !truth(&v["error"])
        && !strval(&v["source"]).trim().is_empty()
}
fn quiet(m: &Value, now: i64) -> bool {
    let Some(value) = m.get("quiet").filter(|s| truth(s)) else {
        return false;
    };
    let Some((a, b)) = strval(value).split_once('-') else {
        return true;
    };
    let valid = |s: &str| {
        s.len() == 5
            && s.as_bytes()[2] == b':'
            && s.bytes()
                .enumerate()
                .all(|(i, c)| i == 2 || c.is_ascii_digit())
            && &s[..2] < "24"
            && &s[3..] < "60"
    };
    if !valid(a) || !valid(b) {
        return true;
    }
    let Ok(at) = local(now) else { return true };
    let hhmm = at.strftime("%H:%M").to_string();
    let t = hhmm.as_str();
    if a <= b {
        a <= t && t < b
    } else {
        a <= t || t < b
    }
}
fn job_id(url: &str) -> Option<i64> {
    let path = url
        .strip_prefix("https://")?
        .split(['?', '#'])
        .next()?
        .trim_end_matches('/');
    let (root, n) = path.rsplit_once("/job/")?;
    if root.is_empty()
        || root.contains(char::is_whitespace)
        || n.len() > 16
        || !n.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    n.parse().ok()
}
pub fn collect(raw: &Value, probes: &Value) -> Value {
    let mut snap = if raw.is_object() {
        raw.clone()
    } else {
        json!({})
    };
    snap["source"] = json!("ci-state");
    snap["jobs"] = json!([]);
    snap["machines"] = json!([]);
    let failure = |s: &str| {
        let mut bad = snap.clone();
        bad["err"] = json!(s);
        bad
    };
    let (Some(repos), Some(jobs), Some(machines)) = (
        raw["repos"].as_array(),
        raw["jobs"].as_array(),
        raw["machines"].as_array(),
    ) else {
        return failure("missing collection");
    };
    if repos.is_empty()
        || repos.iter().any(|r| strval(r).trim().is_empty())
        || jobs.iter().chain(machines).any(|v| !v.is_object())
    {
        return failure("missing collection");
    }
    let mut all = Vec::new();
    let mut seen = BTreeMap::new();
    for job in jobs {
        let repo = &job["repo"];
        if !repos.contains(repo) || job.get("url").is_some_and(|u| !u.is_string()) {
            return failure("missing job identity");
        }
        let url = strval(&job["url"]);
        let linked = job_id(url);
        let id = match job.get("id") {
            Some(v) => v.as_i64(),
            None => linked,
        };
        if !id.is_some_and(|n| n > 0 && n < 1 << 53)
            || (!url.is_empty() && linked != id)
            || !job["created"].is_i64()
            || !job["labels"]
                .as_array()
                .is_some_and(|a| a.iter().all(Value::is_string))
            || !matches!(
                strval(&job["status"]),
                "queued" | "in_progress" | "waiting" | "pending"
            )
            || ["mem", "disk", "tmp"]
                .iter()
                .any(|k| job.get(k).is_some_and(|v| number(v).is_none()))
        {
            return failure("invalid job observation");
        }
        let mut v = job.clone();
        v["id"] = json!(id);
        if let Some(previous) = seen.insert((strval(repo), id), v.clone()) {
            if previous != v {
                return failure("inconsistent job observations");
            }
        } else {
            all.push(v);
        }
    }
    let mut observed = Vec::new();
    for entry in machines {
        let name = strval(&entry["name"]);
        if name.trim().is_empty() || !entry["ok"].is_boolean() || probes[name]["name"] != name {
            return failure("missing machine observation");
        }
        let mut row = probes[name].clone();
        row["ok"] = entry["ok"].clone();
        if let Some(map) = row.as_object_mut() {
            for key in ["MEM", "BUSY", "CORES", "LOAD", "DISK", "TMP"] {
                if map.get(key).and_then(number).is_none() {
                    map.remove(key);
                }
            }
        }
        observed.push(row);
    }
    snap["jobs"] = json!(all);
    snap["machines"] = json!(observed);
    snap
}
pub fn fair(jobs: &[Value]) -> Vec<&Value> {
    let mut sorted = jobs
        .iter()
        .filter(|j| j["status"] == "queued")
        .collect::<Vec<_>>();
    sorted.sort_by_key(|j| (j["created"].as_i64(), strval(&j["repo"]), j["id"].as_i64()));
    let mut q = VecDeque::new();
    let mut groups = BTreeMap::<_, VecDeque<_>>::new();
    for j in sorted {
        let name = strval(&j["repo"]);
        if !groups.contains_key(name) {
            q.push_back(name);
        }
        groups.entry(name).or_default().push_back(j);
    }
    let mut result = Vec::new();
    while let Some(name) = q.pop_front() {
        if let Some(v) = groups.get_mut(name) {
            if let Some(job) = v.pop_front() {
                result.push(job);
            }
            if !v.is_empty() {
                q.push_back(name);
            }
        }
    }
    result
}
fn cap(m: &Value, s: &Value) -> i64 {
    if m["max_heavy"] == "auto" {
        (metric(s, "CORES") as i64 - 1).max(1)
    } else {
        m.get("max_heavy").map_or(1, |v| v.as_i64().unwrap_or(0))
    }
}
fn legacy(m: &Value, s: &Value, job: &Value, now: i64) -> bool {
    enabled(m)
        && (!truth(&job["os"]) || job["os"] == m["os"])
        && (!truth(&job["arch"]) || job["arch"] == *s.get("ARCH").unwrap_or(&m["arch"]))
        && truth(&s["ONLINE"])
        && !quiet(m, now)
        && metric(s, "BUSY") < (cap(m, s) as f64)
        && (metric(m, "mem_per_heavy") == 0.0
            || metric(s, "BUSY") == 0.0
            || s.get("MEM").is_none()
            || metric(s, "MEM") - m["mem_reserve"].as_f64().unwrap_or(1.0)
                >= metric(m, "mem_per_heavy"))
        && (metric(s, "CORES") == 0.0 || metric(s, "LOAD") < metric(s, "CORES"))
        && s.get("MEM")
            .is_none_or(|v| number(v).unwrap_or(0.0) >= metric(job, "mem"))
        && s.get("DISK")
            .is_none_or(|v| number(v).unwrap_or(0.0) >= metric(job, "disk"))
        && !(m["kind"] == "github" && truth(&m["paid"]))
}
fn rank(m: &Value, s: &Value) -> (u8, bool, u64, u64) {
    let risk = match strval(&m["kind"]) {
        "sandbox" | "github" => 0,
        "ci" => 1,
        "server" => 2,
        "dev" => 3,
        "local" => 4,
        "prod" => 5,
        _ => 9,
    };
    (
        risk,
        truth(&m["paid"]),
        u64::MAX - metric(s, "CORES").to_bits(),
        metric(s, "LOAD").to_bits(),
    )
}
pub(crate) fn production_gate(m: &Value) -> f64 {
    m.get("gate")
        .map_or(80.0, |v| number(v).filter(|n| *n <= 80.0).unwrap_or(0.0))
}
fn budget(
    m: &Value,
    s: &Value,
    job: &Value,
    policy: &Value,
    now: i64,
    held: (f64, f64, f64, i64),
    limit: Option<i64>,
) -> Value {
    let os = norm(strval(&m["os"]));
    let arch = norm(strval(&m["arch"]));
    let suitable = supported(&os, &arch)
        && capable(m, &job["labels"], policy)
        && (!truth(&job["os"]) || norm(strval(&job["os"])) == os)
        && (!truth(&job["arch"]) || norm(strval(&job["arch"])) == arch)
        && m["projects"]
            .as_array()
            .is_some_and(|v| v.contains(&job["repo"]))
        && !truth(&m["paid"])
        && norm(strval(&s["ARCH"])) == arch
        && !quiet(m, now)
        && ["memory", "reserve", "peak", "disk", "tmp"]
            .iter()
            .all(|k| number(&policy[k]).is_some());
    let slots = cap(m, s)
        .min(limit.unwrap_or(i64::MAX))
        .clamp(0, u32::MAX as i64);
    json!({"suitable":suitable,"production":m["kind"]=="prod","fresh":fresh(s,now),"ready":s["ONLINE"]==1 && (os!="windows"||s["BASH"]==1||s["BASH"]==2),
        "busy":s["BUSY"].as_u64().and_then(|n|u32::try_from(n).ok()),"slots":slots,"cores":number(&s["CORES"]),"load":number(&s["LOAD"]),
        "memory":number(&s["MEM"]),"disk":number(&s["DISK"]),"temporary":number(&s["TMP"]),
        "default_mem":metric(policy,"memory").max(metric(m,"mem_per_heavy")),"requested_mem":metric(job,"mem"),
        "reserve":metric(policy,"reserve").max(metric(m,"mem_reserve")),"peak":metric(policy,"peak"),
        "need_disk":metric(job,"disk").max(metric(policy,"disk")),"need_tmp":metric(job,"tmp").max(metric(policy,"tmp")),
        "held_mem":held.0,"held_disk":held.1,"held_tmp":held.2,"held_slots":held.3,"cpu_pct":number(&s["CPU"]),"mem_pct":number(&s["MEM_PCT"]),
        "cpu_start":number(&m["peak_cpu_pct"]),"mem_start":number(&m["peak_mem_pct"]),"gate":production_gate(m)})
}
fn reason(s: &str) -> &'static str {
    match s {
        "eligible" => "满足",
        "policy" => "身份、项目、时段或能力不符",
        "stale" => "采集过期",
        "unavailable" => "探测失败",
        "capacity" => "并发已满",
        "load" => "负载过高",
        "memory" => "内存或预留不足",
        "storage" => "磁盘或临时空间不足",
        "production" => "生产峰值超限",
        _ => "指标未知",
    }
}
pub fn release(db: &Connection, repo: &str, job: i64, generation: i64) -> Result<bool> {
    Ok(db.execute(
        "UPDATE shadow_holds SET expires=0 WHERE repo=? AND job=? AND generation=? AND expires>0",
        (repo, job, generation),
    )? == 1)
}
pub fn compare(
    db: &Connection,
    snap: &Value,
    inventory: &[Value],
    policies: &Value,
    now: i64,
    receipts: &BTreeMap<(String, i64), String>,
) -> Result<Value> {
    let unknown = json!({"source":snap["source"],"at":observed(&snap["at"],now),"state":"unknown","choices":[]});
    let (Some(machines), Some(jobs)) = (snap["machines"].as_array(), snap["jobs"].as_array())
    else {
        return Ok(unknown);
    };
    if !fresh(snap, now)
        || inventory.is_empty()
        || machines.is_empty()
        || jobs.iter().any(|j| observed(&j["created"], now).is_none())
    {
        return Ok(unknown);
    }
    let by_name = machines
        .iter()
        .map(|s| (strval(&s["name"]), s))
        .collect::<BTreeMap<_, _>>();
    if by_name.len() != machines.len()
        || inventory.iter().any(|m| {
            by_name
                .get(strval(&m["name"]))
                .is_none_or(|v| !fresh(v, now))
        })
    {
        return Ok(unknown);
    }
    let mut queue = fair(jobs);
    queue.extend(jobs.iter().filter(|j| j["status"] != "queued"));
    let choices = store::atomic(db, |db| {
        let mut out = Vec::new();
        for job in queue {
            let repo = string(&job["repo"])?;
            let jid = num(&job["id"])?;
            let policy = &policies[repo];
            if !policy.is_object()
                || job["private"] != true
                || !list(&snap["repos"])?.contains(&job["repo"])
            {
                out.push(json!({"repo":repo,"job":jid,"reason":"项目或采集未知"}));
                continue;
            }
            let old: Option<(i64, i64, String)> = db
                .query_row(
                    "SELECT generation,expires,worker FROM shadow_holds WHERE repo=? AND job=?",
                    (repo, jid),
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .optional()?;
            let saved: Option<String> = db
                .query_row(
                    "SELECT decision FROM shadow_choices WHERE repo=? AND job=?",
                    (repo, jid),
                    |r| r.get(0),
                )
                .optional()?;
            let actual = receipts
                .get(&(repo.to_owned(), jid))
                .filter(|s| !s.trim().is_empty());
            let held = old.as_ref().is_some_and(|v| v.1 > now);
            let state = match strval(&job["status"]) {
                "in_progress" => "已在运行",
                "waiting" => "等待中",
                "pending" => "待就绪",
                "queued" if held => "已有预留",
                "queued"
                    if actual.is_some()
                        && saved.is_some()
                        && old.as_ref().is_none_or(|v| v.1 != 0) =>
                {
                    "接单回执已到"
                }
                "queued" => "",
                _ => return Err(Error::Invalid),
            };
            let mut row = json!({"repo":repo,"job":jid,"actual":actual});
            if !state.is_empty() {
                row["reason"] = json!(state);
                if let Some(s) = saved {
                    row.as_object_mut()
                        .ok_or(Error::Damaged)?
                        .extend(object(&parse_json(s.as_bytes())?)?.clone());
                } else if let Some((generation, _, worker)) = old {
                    row["generation"] = json!(generation);
                    row["reserved"] = json!(worker);
                }
                out.push(row);
                continue;
            }
            let mut current = None;
            let mut selected = None;
            let mut page = Vec::new();
            let mut why = json!({});
            for m in inventory {
                let name = string(&m["name"])?;
                let s = by_name[name];
                let holds=db.query_row("SELECT coalesce(sum(memory),0),coalesce(sum(disk),0),coalesce(sum(temporary),0),count(*) FROM shadow_holds WHERE worker=? AND expires>?",(name,now),|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?)))?;
                let limit = health::dispatch_limit(db, repo, name, now, s.get("health"))?;
                let mut req = budget(m, s, job, policy, now, holds, limit);
                if identity(inventory, name).is_none() {
                    req["suitable"] = json!(false);
                }
                let score = rank(m, s);
                if legacy(m, s, job, now) && current.as_ref().is_none_or(|(rank, _)| score < *rank)
                {
                    current = Some((score, name));
                }
                if s["ok"] == true {
                    page.push(name);
                }
                let answer = decide(&json!({"op":"capacity","budgets":[req]}))?;
                let choice = &answer["choices"][0];
                why[name] = json!(if limit == Some(0) {
                    "巡检停派或证据失效"
                } else {
                    reason(string(&choice["reason"])?)
                });
                if choice["allow"] == true
                    && selected.as_ref().is_none_or(|(rank, _, _)| score < *rank)
                {
                    selected = Some((
                        score,
                        name,
                        [
                            metric(choice, "memory"),
                            metric(&req, "need_disk"),
                            metric(&req, "need_tmp"),
                        ],
                    ));
                }
            }
            row["current"] = json!(current.map(|v| v.1));
            row["page"] = json!(page);
            row["reasons"] = why;
            row["suggested"] = Value::Null;
            if let Some((_, name, [memory, disk, tmp])) = selected {
                let generation = old
                    .map_or(0, |v| v.0)
                    .checked_add(1)
                    .ok_or(Error::Damaged)?;
                db.execute(
                    "INSERT OR REPLACE INTO shadow_holds VALUES(?,?,?,?,?,?,?,?)",
                    params![
                        repo,
                        jid,
                        name,
                        generation,
                        now.checked_add(60).ok_or(Error::Invalid)?,
                        memory,
                        disk,
                        tmp
                    ],
                )?;
                row["suggested"] = json!(name);
                row["generation"] = json!(generation);
            }
            let decision = json!({"current":row["current"],"page":row["page"],"reasons":row["reasons"],"reserved":row["suggested"],"generation":row["generation"],"decided":snap["at"]});
            db.execute(
                "INSERT OR REPLACE INTO shadow_choices VALUES(?,?,?)",
                (repo, jid, decision.to_string()),
            )?;
            out.push(row);
        }
        Ok(out)
    })?;
    Ok(json!({"source":snap["source"],"at":snap["at"],"state":"observed","choices":choices}))
}
pub fn metrics(samples: &[Value], elapsed: f64, pending: usize) -> Result<Value> {
    require(elapsed.is_finite() && elapsed > 0.0)?;
    let mut waits = Vec::new();
    let mut cost = Some(0.0);
    let mut wrong = 0;
    for s in samples {
        if s["done"] == true {
            waits.push(number(&s["wait"]).ok_or(Error::Invalid)?);
        }
        cost = cost.zip(number(&s["cost"])).map(|(total, n)| total + n);
        wrong += usize::from(s["wrong"] == true);
    }
    waits.sort_by(f64::total_cmp);
    let n = waits.len();
    Ok(
        json!({"completed":n,"throughput":n as f64/elapsed,"p95":if n==0{None}else{Some(waits[(n*95).div_ceil(100)-1])},"cost":cost,"wrong":wrong,"pending":pending}),
    )
}
