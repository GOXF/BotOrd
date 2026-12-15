//! Read-only replay against injected observations. There is no network client, merge or deploy call.
use crate::*;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};
pub fn valid_sha(s: &str) -> bool {
    s.len() == 40
        && s.bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f'))
}
pub fn bot(user: &Value) -> bool {
    let who = user["login"].as_str().unwrap_or("").to_lowercase();
    user["type"] == "Bot"
        || user["__typename"] == "Bot"
        || who.ends_with("[bot]")
        || matches!(
            who.as_str(),
            "dependabot" | "app/dependabot" | "github-actions"
        )
}
pub fn owner(body: &str, now: i64) -> Result<Value> {
    let line = body
        .lines()
        .find_map(|s| {
            s.trim_start_matches(|c: char| c.is_whitespace() || ">*_-#\u{60}".contains(c))
                .strip_prefix("负责")?
                .trim_start_matches(|c: char| c.is_whitespace() || "*_ \u{60}".contains(c))
                .strip_prefix([':', '：'])
        })
        .ok_or(Error::Invalid)?
        .replace("**", "")
        .replace('\u{60}', "");
    let line = line.trim();
    if line.starts_with("待认领") || line.starts_with("待项目接手") {
        return Ok(json!({"kind":"pending"}));
    }
    let (who, due) = line.split_once("预计").ok_or(Error::Invalid)?;
    let (tool, account) = who
        .split(['·', '•', '，', ',', '（', '('])
        .next()
        .and_then(|s| s.split_once('/'))
        .ok_or(Error::Invalid)?;
    let tool = tool.trim();
    let account = account.trim();
    require(
        !tool.is_empty()
            && tool.is_ascii()
            && tool.len() <= 30
            && (2..=64).contains(&account.len())
            && account.as_bytes()[0].is_ascii_alphanumeric()
            && account
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._+@-".contains(&b))
            && !account.eq_ignore_ascii_case("goxf")
            && !account.eq_ignore_ascii_case(tool)
            && due.contains("北京"),
    )?;
    let normalized = due.replace('T', " ");
    let mut words = normalized.split_whitespace();
    let date = words.next().ok_or(Error::Invalid)?;
    let (month, day) = date.rsplit_once('-').ok_or(Error::Invalid)?;
    let (year, month) = if let Some((y, m)) = month.split_once('-') {
        (y.parse::<i16>().map_err(|_| Error::Invalid)?, m)
    } else {
        (local(now)?.year(), month)
    };
    let (h, m) = words
        .next()
        .and_then(|s| s.trim_end_matches("北京").split_once(':'))
        .ok_or(Error::Invalid)?;
    require(m.len() == 2)?;
    let number = |s: &str| s.parse::<i8>().map_err(|_| Error::Invalid);
    let eta = DateTime::new(
        year,
        number(month)?,
        number(day)?,
        number(h)?,
        number(m)?,
        0,
        0,
    )?
    .in_tz(ZONE)?
    .timestamp()
    .as_second();
    Ok(json!({"kind":"owner","tool":tool,"account":account,"eta":eta}))
}
pub fn judgment(pr: &Value, now: i64) -> Result<Option<Value>> {
    if bot(&pr["author"]) {
        return Ok(None);
    }
    let mut latest = None;
    for at in [
        &pr["createdAt"],
        &pr["lastEditedAt"],
        &pr["commits"]["nodes"][0]["commit"]["committedDate"],
    ] {
        if at.is_null() {
            continue;
        }
        let ts = string(at)?.parse::<Timestamp>()?.as_second();
        require(ts <= now)?;
        latest = Some(latest.unwrap_or(ts).max(ts));
    }
    let at = latest.ok_or(Error::Invalid)?;
    let Ok(info) = owner(pr["body"].as_str().unwrap_or(""), now) else {
        return Ok(Some(if now - at > 21600 {
            json!(["idle", null, null])
        } else {
            json!(["owner:invalid", "负责行不合格", null])
        }));
    };
    if pr["isDraft"] != true || info["kind"] != "owner" {
        return Ok(None);
    }
    let eta = num(&info["eta"])?;
    let key = if now > eta {
        format!("late:{eta}")
    } else if now - at > 2700 {
        format!("stale:{at}")
    } else {
        return Ok(None);
    };
    let text = format!(
        "超时无进度：{} 负责 {}/{}，预计 {} 北京，最后更新 {} 北京",
        string(&pr["url"])?,
        string(&info["tool"])?,
        string(&info["account"])?,
        stamp(eta)?,
        stamp(at)?
    );
    Ok(Some(json!([key, text, text])))
}
pub fn walkthrough(paths: &[String], body: &str) -> bool {
    let paths = paths
        .iter()
        .map(|p| p.replace('\\', "/").trim_start_matches("./").to_owned())
        .collect::<BTreeSet<_>>();
    let mut old = false;
    let mut walk = false;
    for path in &paths {
        let member = rules::catalog().iter().any(|m| m[1] == path)
            || matches!(
                path.as_str(),
                "bin/rulecatalog.py"
                    | "bin/rulefp.py"
                    | "bin/mcp-rules.py"
                    | "app/src/mcp.rs"
                    | "app/src/rules.rs"
                    | "app/rules/catalog.json"
                    | "app/rules/relations.json"
            );
        old |= member || path.starts_with("templates/") || path.starts_with("docs/");
        walk |= member
            || matches!(
                path.rsplit('/').next(),
                Some(
                    "GLOBAL-RULES.md"
                        | "onboarding.md"
                        | "WORKFLOW.md"
                        | "STANDARD.md"
                        | "CI.md"
                        | "AGENTS.md"
                        | "CLAUDE.md"
                        | "GEMINI.md"
                        | ".cursorrules"
                        | "copilot-instructions.md"
                        | "skills.md"
                )
            )
            || [
                "templates/OPENING",
                "templates/reply.md",
                "skills/",
                ".cursor/rules/",
                ".claude/",
            ]
            .iter()
            .any(|s| path.starts_with(s));
    }
    if old && !paths.contains("GLOBAL-RULES.md") {
        return false;
    }
    if !walk {
        return true;
    }
    let mut rows = body
        .lines()
        .skip_while(|s| !s.starts_with("## 走查") && !s.starts_with("### 走查"))
        .skip(1)
        .take_while(|s| !s.starts_with("# ") && !s.starts_with("## ") && !s.starts_with("### "))
        .filter_map(|l| {
            l.split_once([':', '：'])
                .filter(|(_, v)| !v.trim().is_empty())
                .map(|(k, _)| k)
        })
        .collect::<Vec<_>>();
    for keys in [
        &["MCP"][..],
        &["能 SSH", "SSH 直连"],
        &["代理"],
        &["浏览器"],
        &["聊天"],
    ] {
        let Some(i) = rows
            .iter()
            .position(|k| keys.iter().any(|word| k.contains(word)))
        else {
            return false;
        };
        rows.remove(i);
    }
    true
}
pub type Lookup<'a> = dyn Fn(&str) -> Result<Value> + 'a;
pub struct Review<'a> {
    pub repo: &'a str,
    pub read: &'a Lookup<'a>,
    pub rules: &'a Lookup<'a>,
    pub receipts: &'a Lookup<'a>,
    pub clock: &'a dyn Fn() -> i64,
}
fn quote(s: &str) -> String {
    use std::fmt::Write;
    let mut q = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"_.-~".contains(&b) {
            q.push(char::from(b));
        } else {
            write!(q, "%{b:02X}").expect("string");
        }
    }
    q
}
impl Review<'_> {
    fn get(&self, path: &str) -> Result<Value> {
        (self.read)(&format!("/repos/{}{path}", self.repo))
    }
    pub fn green(
        &self,
        sha: &str,
        event: &str,
        target: &str,
        base: Option<&str>,
        policy: &Value,
    ) -> Result<bool> {
        require(valid_sha(sha) && matches!(event, "pull_request" | "push"))?;
        let mut paths = BTreeSet::new();
        for item in list(&policy[event])? {
            let name = string(item)?;
            require(
                (name.ends_with(".yml") || name.ends_with(".yaml"))
                    && name.len() > 4
                    && name
                        .chars()
                        .all(|c| c.is_alphanumeric() || "._-".contains(c))
                    && paths.insert(format!(".github/workflows/{name}")),
            )?;
        }
        require(!paths.is_empty())?;
        let mut seen = BTreeSet::new();
        let mut total = None;
        let mut latest = BTreeMap::new();
        let number = target.parse::<i64>().ok();
        for page in 1..=10 {
            let data = self.get(&format!(
                "/actions/runs?head_sha={sha}&event={event}&per_page=100&page={page}"
            ))?;
            let n = range(&data["total_count"], 0, 999)? as usize;
            let batch = list(&data["workflow_runs"])?;
            require(
                total.is_none_or(|t| t == n)
                    && seen.len() <= n
                    && batch.len() == 100.min(n - seen.len()),
            )?;
            total = Some(n);
            for run in batch {
                let path = string(&run["path"])?;
                let positive = |k: &str| range(&run[k], 1, i64::MAX);
                let order = (
                    positive("run_number")?,
                    positive("run_attempt")?,
                    positive("id")?,
                );
                require(
                    !path.is_empty()
                        && run["head_sha"] == sha
                        && run["event"] == event
                        && run["repository"]["full_name"] == self.repo
                        && seen.insert(order.2),
                )?;
                if !paths.contains(path) {
                    continue;
                }
                if event == "pull_request" {
                    let links = list(&run["pull_requests"])?;
                    require(
                        number.is_some()
                            && !links.is_empty()
                            && links.iter().all(|p| p["number"].is_i64()),
                    )?;
                    if !links.iter().any(|p| p["number"].as_i64() == number) {
                        continue;
                    }
                } else if text(&run["head_branch"], 512)? != target {
                    continue;
                }
                if latest.get(path).is_none_or(|(old, _)| order > *old) {
                    latest.insert(path.to_owned(), (order, run.clone()));
                }
            }
            if seen.len() == n {
                break;
            }
        }
        if latest.len() != paths.len() {
            return Ok(false);
        }
        for (_, run) in latest.values() {
            if run["status"] != "completed" || run["conclusion"] != "success" {
                return Ok(false);
            }
            if event == "pull_request"
                && !list(&run["pull_requests"])?.iter().any(|p| {
                    p["number"].as_i64() == number
                        && p["head"]["sha"] == sha
                        && base.is_some_and(|v| p["base"]["sha"] == v)
                })
            {
                return Ok(false);
            }
        }
        Ok(true)
    }
    fn contains(&self, tip: &str, sha: &str) -> Result<bool> {
        require(valid_sha(sha))?;
        Ok(matches!(
            self.get(&format!("/compare/{sha}...{tip}"))?["status"].as_str(),
            Some("ahead" | "identical")
        ))
    }
    fn train(&self, pr: &Value, branch: &str, policy: &Value) -> Result<bool> {
        let base = string(&pr["base"]["ref"])?;
        let target = string(&pr["base"]["sha"])?;
        let path = format!("/branches/{}", quote(branch));
        let head = self.get(&path)?;
        let tip = string(&head["commit"]["sha"])?;
        if !self.green(tip, "push", branch, None, policy)?
            || !self.contains(tip, string(&pr["head"]["sha"])?)?
        {
            return Ok(false);
        }
        let cmp = self.get(&format!("/compare/{target}...{tip}"))?;
        let fork = string(&cmp["merge_base_commit"]["sha"])?;
        if !self.green(fork, "push", base, None, policy)? {
            return Ok(false);
        }
        let diff = self.get(&format!("/compare/{fork}...{target}"))?;
        let commits = list(&diff["commits"])?;
        require(
            diff["total_commits"] == commits.len()
                && commits
                    .last()
                    .map_or(fork, |r| r["sha"].as_str().unwrap_or(""))
                    == target,
        )?;
        let mut seen = BTreeSet::new();
        for c in commits {
            let sha = string(&c["sha"])?;
            require(valid_sha(sha) && seen.insert(sha))?;
            let linked = self.get(&format!("/commits/{sha}/pulls?per_page=100"))?;
            let prs = list(&linked)?;
            if prs.is_empty() || prs.len() >= 100 {
                return Ok(false);
            }
            for p in prs {
                if !self.contains(tip, string(&p["head"]["sha"])?)? {
                    return Ok(false);
                }
            }
        }
        Ok(self.get(&path)?["commit"]["sha"] == tip)
    }
    fn files(&self, number: i64, count: usize) -> Result<Vec<String>> {
        let mut names = BTreeSet::new();
        let mut files = Vec::new();
        for offset in (0..count.max(1)).step_by(100) {
            let data = self.get(&format!(
                "/pulls/{number}/files?per_page=100&page={}",
                offset / 100 + 1
            ))?;
            let rows = list(&data)?;
            require(rows.len() == 100.min(count - offset))?;
            for row in rows {
                let name = text(&row["filename"], 4096)?;
                require(
                    names.insert(name.to_owned())
                        && matches!(
                            string(&row["status"])?,
                            "added"
                                | "removed"
                                | "modified"
                                | "renamed"
                                | "copied"
                                | "changed"
                                | "unchanged"
                        ),
                )?;
                files.push(name.into());
                if row["status"] == "renamed" || row.get("previous_filename").is_some() {
                    files.push(text(&row["previous_filename"], 4096)?.into());
                }
            }
        }
        Ok(files)
    }
    fn check(&self, number: i64, pr: &Value, policy: &Value, train: Option<&str>) -> Result<bool> {
        let head = string(&pr["head"]["sha"])?;
        let base = string(&pr["base"]["sha"])?;
        let branch = text(&pr["base"]["ref"], 512)?;
        let body = pr["body"].as_str().unwrap_or("");
        if pr["number"] != number
            || pr["base"]["repo"]["full_name"] != self.repo
            || pr["state"] != "open"
            || pr["draft"] != false
            || pr["mergeable"] != true
            || !bot(&pr["user"]) && owner(body, (self.clock)()).is_err()
        {
            return Ok(false);
        }
        let files = self.files(number, range(&pr["changed_files"], 0, 3000)? as usize)?;
        if !walkthrough(&files, body)
            || !self.green(
                head,
                "pull_request",
                &number.to_string(),
                Some(base),
                policy,
            )?
            || !self.green(base, "push", branch, None, policy)?
        {
            return Ok(false);
        }
        if let Some(train) = train {
            if string(&pr["title"])?.contains("修主线")
                || body.lines().any(|s| s.trim_start().starts_with("修主线"))
                || !self.train(pr, train, policy)?
            {
                return Ok(false);
            }
        }
        Ok(
            self.get(&format!("/branches/{}", quote(branch)))?["commit"]["sha"] == base
                && self.get(&format!("/pulls/{number}"))? == *pr,
        )
    }
    fn preflight(
        &self,
        number: i64,
        method: &str,
        ticket: &str,
        train: Option<&str>,
    ) -> Result<Option<&'static str>> {
        if !self.repo.is_ascii()
            || !sources::repo_name(self.repo)
            || number < 1
            || !matches!(method, "merge" | "squash")
            || !(1..=94).contains(&ticket.len())
            || !ticket
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
            || train.is_some_and(|s| s.trim().is_empty())
        {
            return Ok(Some("subject"));
        }
        let path = format!("/pulls/{number}");
        let mut prior = None;
        for _ in 0..2 {
            let pr = self.get(&path)?;
            let policy = (self.rules)(self.repo)?;
            require(policy["repo"] == self.repo)?;
            let signature = digest(&json!([pr, policy]));
            if prior.as_ref().is_some_and(|v| *v != signature) {
                return Ok(Some("changed"));
            }
            prior = Some(signature);
            if !self.check(number, &pr, &policy, train)? {
                return Ok(Some("checks"));
            }
            let mut expected = json!({"repo":self.repo,"pr":number,"sha":pr["head"]["sha"],"base":pr["base"]["ref"],"base_sha":pr["base"]["sha"],"method":method});
            for (name, action, gap) in [
                (
                    format!("fence-{ticket}"),
                    "isolate_deployment",
                    "deployment-fence",
                ),
                (ticket.into(), "merge", "merge-receipt"),
            ] {
                expected["action"] = json!(action);
                if !actions::permit(&(self.receipts)(&name)?, &expected, (self.clock)()) {
                    return Ok(Some(gap));
                }
            }
        }
        let signature = digest(&json!([self.get(&path)?, (self.rules)(self.repo)?]));
        Ok((Some(signature) != prior).then_some("changed"))
    }
    pub fn review(&self, number: i64, method: &str, ticket: &str, train: Option<&str>) -> Value {
        let gaps = self
            .preflight(number, method, ticket, train)
            .unwrap_or(Some("unverified"))
            .into_iter()
            .collect::<Vec<_>>();
        json!({"approved":false,"mode":"read-only","gaps":gaps})
    }
}
