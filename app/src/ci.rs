//! Compatibility guards for existing, privately held CI records. Only an injected
//! host can read or act; the desktop has no provider, scheduler, runner or GitHub token.
use crate::*;
use serde_json::json;
const KEEP: i64 = 7 * 86400;
pub trait Journal {
    /// The host must serialize the whole operation. A missing/invalid ledger is an error.
    fn read(&self) -> Result<Value>;
    /// Durable compare-and-swap. Never recreate a lost ledger from a cached copy.
    fn save(&self, previous: &Value, next: &Value) -> Result<()>;
}
pub trait Observer {
    fn now(&self) -> i64;
    fn run(&self, repo: &str, id: i64) -> Result<Value>;
    fn receipt(&self, key: &str) -> Result<Value>;
    fn repository(&self, repo: &str) -> Result<Value>;
}
pub trait Recovery: Observer {
    fn cancel(&self, repo: &str, id: i64, sha: &str, attempt: i64) -> Result<Value>;
    fn rerun(&self, repo: &str, id: i64, sha: &str, attempt: i64) -> Result<()>;
    fn restore_private(&self, repo: &str, id: i64) -> Result<()>;
}
fn stamp(v: &Value) -> Option<i64> {
    let s = v.as_str()?;
    (s.len() == 20 && s.ends_with('Z'))
        .then(|| s.parse::<Timestamp>().ok().map(|t| t.as_second()))?
}
fn age(run: &Value, now: i64) -> i64 {
    stamp(if truth(&run["run_started_at"]) {
        &run["run_started_at"]
    } else {
        &run["created_at"]
    })
    .map_or(0, |at| now.saturating_sub(at))
}
fn same(run: &Value, id: i64, sha: &str) -> bool {
    run["id"] == id && run["head_sha"] == sha && run["run_attempt"] == 1
}
fn queued(run: &Value, now: i64) -> bool {
    run["status"] == "queued" && run["conclusion"].is_null() && (901..KEEP).contains(&age(run, now))
}
fn cancelled(run: &Value) -> bool {
    run["status"] == "completed" && run["conclusion"] == "cancelled"
}
fn stage(
    log: &dyn Journal,
    prior: &mut Value,
    key: &str,
    mut row: Value,
    state: &str,
    at: i64,
) -> Result<()> {
    row["stage"] = json!(state);
    row["at"] = json!(at);
    let mut next = prior.clone();
    next[key] = row;
    log.save(prior, &next)?;
    *prior = next;
    Ok(())
}
/// Require a fresh observation before cancel, and a separately bound proof before one retry.
pub fn stuck(
    log: &dyn Journal,
    host: &dyn Recovery,
    repo: &str,
    run: &Value,
    known: bool,
) -> Result<&'static str> {
    require(repo.is_ascii() && sources::repo_name(repo))?;
    let id = range(&run["id"], 1, i64::MAX)?;
    let key = id.to_string();
    let now = host.now();
    let mut data = log.read()?;
    for (k, v) in object(&data)? {
        require(
            k.parse::<i64>().is_ok_and(|i| i > 0 && i.to_string() == *k) && v["stage"].is_string(),
        )?;
    }
    let name = repo.split_once('/').ok_or(Error::Invalid)?.1;
    if let Some(saved) = data.get(&key).cloned() {
        if !matches!(
            saved["stage"].as_str(),
            Some("accepted" | "cancel_intent" | "rerun_intent")
        ) {
            return Ok("held");
        }
        let sha = string(&saved["sha"])?;
        require(saved["repo"] == name && saved["attempt"] == 1 && merge_review::valid_sha(sha))?;
        if saved.get("repository").is_some_and(|r| r != repo) {
            return Err(Error::Review);
        }
        let latest = host.run(repo, id)?;
        let update = |data: &mut Value, state: &'static str| -> Result<&'static str> {
            stage(log, data, &key, saved.clone(), state, host.now())?;
            Ok(state)
        };
        if !same(&latest, id, sha) {
            return update(&mut data, "changed");
        }
        if latest["status"] != "completed" {
            return Ok("pending");
        }
        if !cancelled(&latest) {
            return update(&mut data, "finished");
        }
        if known || saved["stage"] != "accepted" {
            return Ok("review");
        }
        let at = range(&saved["at"], 0, now)?;
        let request = text(&saved["request_id"], 512)?;
        let proof = json!({"action":"confirm_cancel","repo":repo,"run":id,"attempt":1,"sha":sha,"request_id":request});
        let permits = || -> Result<bool> {
            let ticket = host.receipt(&format!("cancel-{id}-1"))?;
            let clock = host.now();
            Ok((at..at.saturating_add(KEEP)).contains(&clock)
                && actions::permit(&ticket, &proof, clock))
        };
        if !permits()? {
            return Ok("review");
        }
        update(&mut data, "rerun_intent")?;
        if !permits()? {
            return Ok("review");
        }
        let current = host.run(repo, id)?;
        if !same(&current, id, sha)
            || !cancelled(&current)
            || !(at..at.saturating_add(KEEP)).contains(&host.now())
        {
            return update(&mut data, "changed");
        }
        host.rerun(repo, id, sha, 1)?;
        return update(&mut data, "rerun");
    }
    if known || run["status"] != "queued" || age(run, now) <= 600 {
        return Ok("skip");
    }
    if !queued(run, now) || run["run_attempt"] != 1 {
        return Ok("alert");
    }
    let sha = string(&run["head_sha"])?;
    require(merge_review::valid_sha(sha))?;
    let current = host.run(repo, id)?;
    if !same(&current, id, sha) || !queued(&current, host.now()) {
        return Ok("changed");
    }
    let mut row = json!({"repo":name,"repository":repo,"sha":sha,"attempt":1});
    stage(
        log,
        &mut data,
        &key,
        row.clone(),
        "cancel_intent",
        host.now(),
    )?;
    let receipt = host.cancel(repo, id, sha, 1)?;
    if receipt["accepted"] != true || text(&receipt["request_id"], 512).is_err() {
        return Ok("review");
    }
    row["request_id"] = receipt["request_id"].clone();
    stage(log, &mut data, &key, row, "accepted", host.now())?;
    Ok("accepted")
}
fn inspect(host: &dyn Observer, repo: &str, expected: Option<i64>) -> Result<(i64, bool)> {
    let info = host.repository(repo)?;
    let private = info["private"].as_bool().ok_or(Error::Invalid)?;
    let id = range(&info["id"], 1, i64::MAX)?;
    require(
        info["full_name"] == repo
            && expected.is_none_or(|n| n == id)
            && info
                .get("visibility")
                .is_none_or(|v| v == if private { "private" } else { "public" }),
    )?;
    Ok((id, private))
}
/// No new exposure path. Recover only one previously recorded entry, never a fresh repository.
pub fn recover_visibility(log: &dyn Journal, host: &dyn Recovery, repo: &str) -> Result<bool> {
    require(repo.is_ascii() && sources::repo_name(repo))?;
    let name = repo.split_once('/').ok_or(Error::Invalid)?.1;
    let mut data = log.read()?;
    require(data.get("cool").is_none_or(Value::is_object))?;
    let row = object(&data["state"])?.get(name).ok_or(Error::Review)?;
    let now = host.now();
    let since = row["since"]
        .as_f64()
        .filter(|s| (0.0..=now as f64).contains(s))
        .ok_or(Error::Invalid)?;
    require(
        list(&row["runs"])?
            .iter()
            .all(|r| r.as_i64().is_some_and(|n| n > 0)),
    )?;
    let pinned = row.get("repo_id").map(num).transpose()?;
    let (id, private) = inspect(host, repo, pinned)?;
    if !private {
        let attempts = match (row.get("restore_attempts"), row.get("restore_at")) {
            (None, None) => 0,
            (Some(n), Some(t))
                if pinned.is_some()
                    && t.as_f64()
                        .is_some_and(|x| (since..=(now - 60) as f64).contains(&x)) =>
            {
                range(n, 1, 2)?
            }
            _ => return Err(Error::Review),
        };
        let mut next = data.clone();
        let record = &mut next["state"][name];
        record["repo_id"] = json!(id);
        record["restore_attempts"] = json!(attempts + 1);
        record["restore_at"] = json!(now);
        log.save(&data, &next)?;
        data = next;
        // Even a timeout can mean that the update succeeded; only direct readback decides.
        let _ = host.restore_private(repo, id);
        if !inspect(host, repo, Some(id))?.1 {
            return Ok(false);
        }
    }
    let mut next = data.clone();
    next["state"]
        .as_object_mut()
        .ok_or(Error::Invalid)?
        .remove(name);
    next["cool"][name] = json!(host.now());
    log.save(&data, &next)?;
    Ok(true)
}
/// Advisory only: never terminate a process. Execution release still requires independent exit proof.
pub fn reap_advice(
    job: &Value,
    runner: &str,
    started: i64,
    now: i64,
    busy: Option<bool>,
) -> &'static str {
    if runner.is_empty() || started < 0 || now < started {
        return "hold";
    }
    let done = job["status"] == "completed";
    if job["runner_name"] != runner {
        if (done
            || job["runner_name"]
                .as_str()
                .is_some_and(|s| !s.trim().is_empty()))
            && now - started >= 180
            && busy == Some(false)
        {
            return "inspect-idle";
        }
    } else if done
        && truth(&job["conclusion"])
        && stamp(&job["completed_at"]).is_some_and(|at| at >= started && now - at >= 90)
    {
        return "verify-exit";
    }
    "hold"
}
