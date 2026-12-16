//! Explicit local RUNNORM_CLAIM_DIR directory only. A stale generation can never release a replacement.
use crate::*;
use serde_json::json;
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    time::SystemTime,
};
const DENIED: Error = Error::Message("占位或代次无法核实，保留原状态。");
fn filename(s: &str) -> bool {
    s.strip_suffix(".txt").is_some_and(|slug| {
        !slug.is_empty()
            && slug
                .chars()
                .all(|c| c.is_alphanumeric() || matches!(c, '_' | '-'))
    })
}
fn read(path: &Path) -> Result<Value> {
    let data = parse_json(&rules::read_file(path)?)?;
    object(&data)?;
    Ok(data)
}
pub fn run(args: &[String]) -> Result<String> {
    let root = PathBuf::from(std::env::var_os("RUNNORM_CLAIM_DIR").ok_or(Error::Message(
        "请显式指定仓库外的 RUNNORM_CLAIM_DIR 绝对路径。",
    ))?);
    require(root.is_absolute())?;
    let mut flags = BTreeMap::new();
    let mut pos = Vec::new();
    let mut it = args.iter().map(String::as_str);
    while let Some(key) = it.next() {
        if !key.starts_with("--") {
            pos.push(key);
            continue;
        }
        require(matches!(
            key,
            "--list" | "--renew" | "--release" | "--who" | "--generation" | "--eta" | "--task"
        ))?;
        let value = if key == "--list" {
            ""
        } else {
            it.next().ok_or(Error::Invalid)?
        };
        require(
            flags.insert(key, value).is_none()
                && value.len() <= 1024
                && !value.contains(char::is_control),
        )?;
    }
    let get = |k: &str| flags.get(k).copied().unwrap_or("");
    let amend = flags.contains_key("--release") || flags.contains_key("--renew");
    let list = flags.contains_key("--list");
    if list {
        require(pos.is_empty() && flags.len() == 1)?;
    } else if amend {
        require(
            pos.is_empty()
                && !(flags.contains_key("--release") && flags.contains_key("--renew"))
                && !flags.contains_key("--eta"),
        )?;
        if ["--who", "--task", "--generation"]
            .iter()
            .any(|k| get(k).trim().is_empty())
        {
            return Err(DENIED);
        }
    } else {
        if pos.first() != Some(&"-") {
            return Err(Error::Message("仅本地认领，仓库位置只接受 -。"));
        }
        require(
            pos.len() == 2
                && !pos[1].trim().is_empty()
                && pos[1].len() <= 1024
                && !get("--who").trim().is_empty()
                && !flags.contains_key("--generation"),
        )?;
    }
    rules::unlinked(&root)?;
    let locks = onboarding::external(&rules::root()?, &root.join("locks"))?;
    require(root.is_dir())?;
    if !locks.exists() {
        fs::create_dir(&locks)?;
    }
    let _guard = actions::file_lock(&locks.join(".claim.guard"))?;
    if amend {
        let release = flags.contains_key("--release");
        let file = if release {
            get("--release")
        } else {
            get("--renew")
        };
        if !filename(file) {
            return Err(DENIED);
        }
        let path = locks.join(file);
        let entry = read(&path).map_err(|_| DENIED)?;
        if entry["task"] != get("--task")
            || entry["who"] != get("--who")
            || entry["generation"] != sha(get("--generation"))
        {
            return Err(DENIED);
        }
        if release {
            fs::remove_file(path)?;
            return Ok(format!("已释放 {file}"));
        }
        fs::OpenOptions::new()
            .write(true)
            .open(path)?
            .set_modified(SystemTime::now())?;
        return Ok(format!("已续期 {file}"));
    }
    let mut files = Vec::new();
    for entry in fs::read_dir(&locks)? {
        let name = entry?.file_name().into_string().map_err(|_| DENIED)?;
        if name.ends_with(".txt") {
            files.push(name);
        }
    }
    files.sort();
    if list {
        let mut lines = Vec::new();
        for file in files {
            let path = locks.join(&file);
            let row = read(&path).map_err(|_| DENIED)?;
            let age = path.metadata()?.modified()?.elapsed().map_err(|_| DENIED)?;
            let summary =
                json!({"task":row["task"],"who":row["who"],"eta":row["eta"],"at":row["at"]});
            lines.push(format!(
                "{file} {summary}{}",
                if age.as_secs() > 3600 {
                    " 已过期"
                } else {
                    ""
                }
            ));
        }
        return Ok(lines.join("\n"));
    }
    let words = pos[1].to_lowercase();
    let parts = words.split_whitespace().collect::<Vec<_>>();
    let mut slug = "local__".to_owned();
    let mut last = false;
    for c in parts.join("-").chars() {
        if c.is_alphanumeric() || matches!(c, '_' | '-') {
            slug.push(c);
            last = false;
        } else if !last {
            slug.push('-');
            last = true;
        }
    }
    let slug = slug.chars().take(80).collect::<String>();
    let task = if get("--task").is_empty() {
        &slug
    } else {
        get("--task")
    };
    require(!task.trim().is_empty())?;
    let name = format!("{slug}.txt");
    for file in files {
        let other = locks.join(&file);
        let bytes = rules::read_file(&other).map_err(|_| DENIED)?;
        let raw = std::str::from_utf8(&bytes).map_err(|_| DENIED)?;
        let haystack = format!("{file}{raw}").to_lowercase();
        if file == name
            || parse_json(&bytes).is_ok_and(|v| v["task"] == task)
            || parts.iter().any(|word| haystack.contains(word))
        {
            return Err(Error::Message("可能重复认领，请先查 claim --list。"));
        }
    }
    let generation = id()?;
    let data = json!({"task":task,"who":get("--who"),"eta":get("--eta"),"at":Timestamp::now().as_second(),"generation":sha(&generation)});
    onboarding::write_new(&locks.join(&name), data.to_string().as_bytes())?;
    Ok(format!(
        "✔ 已占位 {name} --task {task} --generation {generation}"
    ))
}
