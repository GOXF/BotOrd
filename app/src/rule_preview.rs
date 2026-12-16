//! Three-way local preview. Only catalog members travel; never write to a source checkout.
use crate::*;
use regex::Regex;
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    path::{Path, PathBuf},
    sync::OnceLock,
};
type Files = BTreeMap<String, Vec<u8>>;
pub fn inventory(root: &Path) -> Result<Value> {
    rules::validate_catalog()?;
    let relations = parse_json(include_bytes!("../rules/relations.json"))?;
    let mut rows = json!({});
    let mut paths = BTreeSet::new();
    let mut add = |k: &str,
                   path: &str,
                   kind: &str,
                   owner: &str,
                   inputs: Value,
                   scope: &str|
     -> Result<()> {
        require(rows.get(k).is_none() && paths.insert(path.to_string()))?;
        let deps = list(&relations[0])?
            .iter()
            .filter(|r| r[1] == k || r[2].as_array().is_some_and(|a| a.contains(&json!(k))))
            .map(|r| &r[0])
            .collect::<Vec<_>>();
        rows[k] = json!({"old_path":path,"kind":kind,"owner":owner,"inputs":inputs,"visibility":scope,"requirements":deps});
        Ok(())
    };
    for &[k, path, kind, owner, _] in rules::catalog() {
        add(k, path, kind, owner, json!([path]), "公开目录；独立版正文")?;
    }
    add(
        "history.lessons",
        "lessons/archive.md",
        "历史",
        "复盘",
        json!([]),
        "旧仓只读，不随包",
    )?;
    for name in compat::fixtures(root)?.keys() {
        let template = name.starts_with("console/src/") || name.starts_with("console/systemd/");
        if template {
            let rel = name
                .strip_prefix("console/src/")
                .or_else(|| name.strip_prefix("console/"))
                .ok_or(Error::Invalid)?;
            add(
                &format!("generated:{rel}"),
                &format!("runtime/{rel}"),
                "生成物",
                "控制台",
                json!([name, "console/render.py", "runtime/console.vars.json"]),
                "运行侧",
            )?;
        }
        let (prefix, kind) = if template || name == "console/vars.example.json" {
            ("template", "模板")
        } else {
            ("code", "实现或检查")
        };
        add(
            &format!("{prefix}:{name}"),
            name,
            kind,
            if name.starts_with("console/") {
                "控制台"
            } else {
                "工程"
            },
            json!([name]),
            "公开",
        )?;
    }
    for (k, section, mut inputs) in [
        (
            "page.workflow",
            "wfrules",
            vec!["WORKFLOW.md", "console/src/wfgen.py"],
        ),
        ("page.ci", "wfci", vec!["CI.md", "console/src/wfgen.py"]),
        (
            "chart.workflow",
            "wfflow",
            vec![
                "WORKFLOW.md",
                "workflow-flow.json",
                "console/src/flowgen.py",
            ],
        ),
    ] {
        inputs.extend(["console/src/gen.py", "console/src/template.html"]);
        add(
            k,
            &format!("runtime/out.html#{section}"),
            "生成物",
            "控制台",
            json!(inputs),
            "运行侧",
        )?;
    }
    for file in [
        "console.vars.json",
        "auth.json",
        "groups-state.json",
        "ops-tasks.json",
        "life/",
    ] {
        add(
            &format!("private:{file}"),
            &format!("runtime/{file}"),
            "人工状态或配置",
            "运行方",
            json!([]),
            "受限，不可生成",
        )?;
    }
    add(
        "board",
        "runtime/board.json",
        "生成物",
        "控制台",
        json!(["console/src/gen.py", "运行侧状态"]),
        "运行侧",
    )?;
    Ok(rows)
}
fn anchors(s: &str) -> BTreeSet<String> {
    static ATTR: OnceLock<Regex> = OnceLock::new();
    let re = ATTR
        .get_or_init(|| Regex::new(r#"(?:id|name)=["']([^"']+)["']"#).expect("attribute pattern"));
    let mut ids = re
        .captures_iter(s)
        .map(|v| v[1].to_owned())
        .collect::<BTreeSet<_>>();
    // shortcut: catalog documents use ATX headings and explicit ids; review other Markdown extensions manually.
    for line in s.lines() {
        let rest = line.trim_start_matches('#');
        if !(1..=6).contains(&(line.len() - rest.len())) || !rest.starts_with([' ', '\t']) {
            continue;
        }
        let slug = rest
            .trim()
            .to_lowercase()
            .chars()
            .filter(|c| c.is_alphanumeric() || " _-".contains(*c))
            .collect::<String>()
            .replace(' ', "-");
        let mut candidate = slug.clone();
        let mut n = 0;
        while !ids.insert(candidate) {
            n += 1;
            candidate = format!("{slug}-{n}");
        }
    }
    ids
}
fn links(files: &Files) -> Result<()> {
    let re = Regex::new(r"\]\(([^ )\t\r\n]+)\)").expect("inline links");
    for (name, body) in files {
        for capture in re.captures_iter(std::str::from_utf8(body).map_err(|_| Error::Invalid)?) {
            let raw = &capture[1];
            if ["https://", "http://", "mailto:"]
                .iter()
                .any(|s| raw.starts_with(s))
            {
                continue;
            }
            let decode = |s: &str| {
                percent_encoding::percent_decode_str(s)
                    .decode_utf8()
                    .map(|s| s.into_owned())
                    .map_err(|_| Error::Invalid)
            };
            let (path, anchor) = raw.split_once('#').unwrap_or((raw, ""));
            let relative = decode(path)?;
            let mut parts = name.split('/').collect::<Vec<_>>();
            if !relative.is_empty() {
                parts.pop();
                for part in relative.split('/') {
                    match part {
                        "." => (),
                        ".." => {
                            parts.pop().ok_or(Error::Invalid)?;
                        }
                        s => {
                            require(!s.is_empty() && !s.contains(['\\', ':']))?;
                            parts.push(s);
                        }
                    }
                }
            }
            let target = files.get(&parts.join("/")).ok_or(Error::Invalid)?;
            if !anchor.is_empty() {
                require(
                    anchors(std::str::from_utf8(target).map_err(|_| Error::Invalid)?)
                        .contains(&decode(anchor)?),
                )?;
            }
        }
    }
    Ok(())
}
fn diff(path: &str, before: &str, after: &str) -> String {
    let mut text = format!(
        "--- project/{path}\n+++ proposal/{path}\n@@ -1,{} +1,{} @@\n",
        before.lines().count(),
        after.lines().count()
    );
    for (prefix, source) in [('-', before), ('+', after)] {
        for line in source.split_inclusive('\n') {
            text.push(prefix);
            text.push_str(line);
        }
        if !source.is_empty() && !source.ends_with('\n') {
            text.push_str("\n\\ No newline at end of file\n");
        }
    }
    text
}
fn absolute(p: &Path) -> Result<PathBuf> {
    let p = std::path::absolute(p)?;
    rules::unlinked(&p)?;
    Ok(p)
}
pub fn preview(previous: &Path, source: &Path, project: &Path, dest: &Path) -> Result<Value> {
    let (previous, source, project) = (absolute(previous)?, absolute(source)?, absolute(project)?);
    for dir in [&previous, &source, &project] {
        onboarding::external(dir, dest)?;
    }
    let new = rules::snapshot(&source)?;
    let mut plan = Vec::new();
    let mut legacy = Files::new();
    let mut outputs = Files::new();
    for &[k, path, ..] in rules::catalog() {
        let before = rules::read_file(&previous.join(path))?;
        let local = rules::read_file(&project.join(path))?;
        let next = string(&new["entries"][k]["text"])?;
        let old = std::str::from_utf8(&before).map_err(|_| Error::Invalid)?;
        require(anchors(old).is_subset(&anchors(next)))?;
        let conflict = local != before && local != next.as_bytes();
        let data = if conflict {
            local.clone()
        } else {
            next.as_bytes().to_vec()
        };
        let backup = format!("before/{path}");
        let status = if conflict {
            "保留定制"
        } else if data == local {
            "不变"
        } else {
            "可更新"
        };
        let mut row = json!({"path":path,"source":k,"before":sha(&local),"after":sha(&data),"proposed":sha(next),"status":status,"backup":backup});
        if conflict {
            let review = format!("review/{path}.diff");
            row["review"] = json!(review);
            outputs.insert(
                review,
                diff(
                    path,
                    std::str::from_utf8(&local).map_err(|_| Error::Invalid)?,
                    next,
                )
                .into_bytes(),
            );
        }
        legacy.insert(path.to_string(), data.clone());
        outputs.insert(backup, local);
        outputs.insert(format!("legacy/{path}"), data);
        plan.push(row);
    }
    links(&legacy)?;
    let proposed = rules::catalog()
        .iter()
        .map(|&[k, path, ..]| {
            Ok((
                path.to_string(),
                string(&new["entries"][k]["text"])?.as_bytes().to_vec(),
            ))
        })
        .collect::<Result<Files>>()?;
    links(&proposed)?;
    require(rules::snapshot(&source)? == new)?;
    let manifest = serde_json::to_vec_pretty(&plan)?;
    let checksum = sha(&manifest);
    outputs.insert("restore.json".into(), manifest);
    compat::write_files(&source, dest, &outputs)?;
    Ok(json!({"applicable":new["applicable"],"manifest":checksum,"plan":plan}))
}
/// Restore to a new directory instead of overwriting even the preview.
pub fn restore(output: &Path, checksum: &str, dest: &Path) -> Result<Value> {
    let output = absolute(output)?;
    let raw = rules::read_file(&output.join("restore.json"))?;
    require(sha(&raw) == checksum)?;
    let rows = parse_json(&raw)?;
    require(list(&rows)?.len() == rules::catalog().len())?;
    let mut files = Files::new();
    for (row, &[k, path, ..]) in list(&rows)?.iter().zip(rules::catalog()) {
        require(row["path"] == path && row["source"] == k)?;
        let before = rules::read_file(&output.join("before").join(path))?;
        let after = rules::read_file(&output.join("legacy").join(path))?;
        require(sha(&before) == row["before"] && sha(after) == row["after"])?;
        files.insert(path.into(), before);
    }
    compat::write_files(&output, dest, &files)?;
    Ok(json!({"restored":files.len(),"activated":false}))
}
