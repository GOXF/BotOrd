//! Public catalog shared by intake, audit, the read-only MCP adapter and immutable rule releases.
use crate::*;
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::Read,
    path::{Component, Path, PathBuf},
    sync::OnceLock,
};

pub type Member = [&'static str; 5];
pub const LEGACY: [&str; 7] = [
    "global-rules",
    "onboarding",
    "workflow",
    "standard",
    "skills-guide",
    "lessons",
    "reply-template",
];
pub fn catalog() -> &'static [Member] {
    static RULES: OnceLock<Vec<Member>> = OnceLock::new();
    RULES.get_or_init(|| {
        serde_json::from_str(include_str!("../rules/catalog.json")).expect("public catalog")
    })
}
pub fn entry(name: &str) -> Result<&'static Member> {
    catalog()
        .iter()
        .find(|m| m[0] == name || m[1] == name)
        .ok_or(Error::Message("未登记、不可用或受限的规则"))
}
pub fn validate_path(path: &Path) -> Result<()> {
    let s = path.to_string_lossy();
    require(path.is_absolute() && !s.starts_with(r"\\") && !s.starts_with("//"))?;
    for c in path.components() {
        match c {
            Component::ParentDir | Component::CurDir => return Err(Error::Invalid),
            Component::Normal(part) => require(!part.to_string_lossy().contains(':'))?,
            _ => (),
        }
    }
    Ok(())
}
pub fn unlinked(path: &Path) -> Result<()> {
    validate_path(path)?;
    for ancestor in path.ancestors() {
        match ancestor.symlink_metadata() {
            Ok(m) => {
                require(!m.is_symlink())?;
                #[cfg(windows)]
                {
                    use std::os::windows::fs::MetadataExt;
                    require(m.file_attributes() & 0x400 == 0)?;
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
    }
    Ok(())
}
pub fn read_file(path: &Path) -> Result<Vec<u8>> {
    unlinked(path)?;
    require(store::regular(path)?)?;
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(1024 * 1024 + 1)
        .read_to_end(&mut bytes)?;
    require(bytes.len() <= 1024 * 1024 && std::str::from_utf8(&bytes).is_ok())?;
    Ok(bytes)
}
pub fn root() -> Result<PathBuf> {
    let cwd = std::env::current_dir()?;
    let exe = std::env::current_exe()?;
    let project = exe
        .ancestors()
        .skip(1)
        .find(|d| d.join("GLOBAL-RULES.md").is_file() && d.join("app/Cargo.toml").is_file())
        .unwrap_or(&cwd);
    unlinked(project)?;
    Ok(project.to_owned())
}
pub fn applicable_text(entries: &Value) -> Result<String> {
    let mut summary = include_str!("../rules/relations.json").to_owned();
    let sorted: BTreeMap<_, _> = catalog().iter().map(|m| (m[0], m[1])).collect();
    for (k, path) in sorted {
        let hash = string(&entries[k]["sha256"])?;
        summary.push_str(&format!("{k} {path} (True, True) {hash}\n"));
    }
    Ok(sha(summary))
}
fn scan(dir: &Path) -> Result<Value> {
    let mut entries = json!({});
    for sub in ["docs", "templates"] {
        let folder = dir.join(sub);
        unlinked(&folder)?;
        for item in fs::read_dir(folder)? {
            let name = item?
                .file_name()
                .into_string()
                .map_err(|_| Error::Invalid)?;
            if name.ends_with(".md") && (sub == "docs" || name.starts_with("OPENING")) {
                entry(&format!("{sub}/{name}"))?;
            }
        }
    }
    for &[k, rel, ..] in catalog() {
        let bytes = read_file(&dir.join(rel))?;
        let text = std::str::from_utf8(&bytes).map_err(|_| Error::Invalid)?;
        require(!text.trim_start_matches('\u{feff}').trim().is_empty())?;
        entries[k] = json!({"path":rel,"sha256":sha(&bytes),"visibility":"public","text":text});
    }
    Ok(entries)
}
pub fn snapshot(dir: &Path) -> Result<Value> {
    let entries = scan(dir)?;
    let applicable = applicable_text(&entries)?;
    if scan(dir)? != entries {
        return Err(Error::Message("核对时规则变化，请重新运行"));
    }
    Ok(json!({"entries":entries,"applicable":applicable}))
}
pub fn package(dir: &Path, seq: i64) -> Result<Value> {
    require(seq > 0)?;
    let mut body = snapshot(dir)?;
    body["seq"] = json!(seq);
    let workflow = string(&body["entries"]["workflow"]["text"])?;
    let mut global = string(&body["entries"]["global-rules"]["text"])?.to_string();
    global.push_str(&format!(
        "\n<!-- WORKFLOW.md sha256: {} -->\n",
        sha(workflow)
    ));
    if workflow.contains("每 30 分钟的进度定时任务") {
        global.push_str("长任务等待子代理：每 30 分钟报进度，完成后取消。详见 WORKFLOW.md ③5。\n");
    }
    body["entries"]["global-rules"]["sha256"] = json!(sha(&global));
    body["entries"]["global-rules"]["text"] = json!(global);
    Ok(body)
}
pub fn checked(body: &Value, checksum: &str) -> Result<()> {
    require(digest(body) == checksum)?;
    keys(body, &["seq", "applicable", "entries"], &[])?;
    require(num(&body["seq"])? > 0 && object(&body["entries"])?.len() == catalog().len())?;
    let fp = string(&body["applicable"])?;
    require(fp.len() == 64 && fp.bytes().all(|b| b.is_ascii_hexdigit()))?;
    for &[k, rel, ..] in catalog() {
        let v = &body["entries"][k];
        keys(v, &["path", "sha256", "visibility", "text"], &[])?;
        require(
            v["visibility"] == "public"
                && v["path"] == rel
                && v["sha256"] == sha(string(&v["text"])?),
        )?;
    }
    Ok(())
}
pub fn projection(body: &Value, scope: &[String]) -> Result<String> {
    require(!scope.is_empty())?;
    let mut out = json!({});
    for k in scope {
        out[k] = json!(string(&body["entries"][k]["sha256"])?);
    }
    Ok(digest(&out))
}
pub fn pairs(body: &Value) -> Result<Vec<(String, String)>> {
    let mut pairs = Vec::new();
    for &[name, rel, ..] in catalog() {
        if let Some(item) = body["entries"].get(name) {
            let path = if rel.starts_with("docs/") || rel.starts_with("templates/OPENING") {
                rel.replace('/', std::path::MAIN_SEPARATOR_STR)
            } else {
                rel.to_string()
            };
            let fp = string(&item["sha256"])?.get(..12).ok_or(Error::Damaged)?;
            pairs.push((path, fp.into()));
        }
    }
    Ok(pairs)
}
pub fn total(body: &Value) -> Result<String> {
    let listing = pairs(body)?
        .into_iter()
        .map(|(path, hash)| format!("{path} {hash}\n"))
        .collect::<String>();
    Ok(sha(listing)[..12].to_owned())
}
pub fn audit(body: &Value, details: bool) -> Result<String> {
    let list = pairs(body)?;
    let mut out = format!(
        "规则总指纹 {}（{} 份本机规则与文档）\n指纹 ",
        total(body)?,
        list.len()
    );
    let mut labels = Vec::new();
    for label in ["GLOBAL-RULES", "onboarding", "WORKFLOW"] {
        let pair = list
            .iter()
            .find(|(name, _)| name == &format!("{label}.md"))
            .ok_or(Error::Damaged)?;
        labels.push(format!("{label} {}", pair.1));
    }
    out.push_str(&labels.join(" · "));
    if details {
        for (name, fp) in list {
            out.push_str(&format!("\n{name} {fp}"));
        }
    }
    Ok(out)
}
pub fn opening(body: &Value) -> Result<[(&'static str, String); 3]> {
    let get = |name: &str| string(&body["entries"][name]["text"]);
    let (main, short, head) = (
        get("opening")?,
        get("opening-short")?,
        get("opening-skill")?,
    );
    let parts = main
        .lines()
        .filter_map(|s| {
            s.as_bytes()
                .get(1)
                .filter(|c| **c == b'.')
                .map(|_| s.as_bytes()[0])
        })
        .filter(|c| (b'0'..=b'5').contains(c))
        .collect::<Vec<_>>();
    require(
        parts == b"012345"
            && head.starts_with("---\nname: runnorm-init\n")
            && head.trim_end().ends_with("\n---")
            && short.contains("runnorm-init"),
    )?;
    Ok([
        ("OPENING-SHORT.md", short.into()),
        ("init.txt", main.into()),
        (
            "skills/runnorm-init/SKILL.md",
            format!("{}\n\n{main}", head.trim_end()),
        ),
    ])
}
pub fn validate_catalog() -> Result<()> {
    let mut files = BTreeSet::new();
    let mut names = BTreeSet::new();
    for &[k, path, kind, owner, usage] in catalog() {
        require(
            !k.is_empty()
                && names.insert(k)
                && files.insert(path.to_lowercase())
                && !kind.is_empty()
                && !owner.is_empty()
                && !usage.is_empty()
                && !path.contains(['\\', ':'])
                && path.split('/').all(|part| !matches!(part, "" | "." | "..")),
        )?;
    }
    require(names.len() == 27 && LEGACY.iter().all(|k| names.contains(k)))?;
    validate_relations(
        &names,
        &parse_json(include_bytes!("../rules/relations.json"))?,
    )
}
fn validate_relations<'a>(names: &BTreeSet<&'a str>, rel: &'a Value) -> Result<()> {
    require(list(rel)?.len() == 2)?;
    let mut graph: BTreeMap<_, BTreeSet<&str>> =
        names.iter().map(|k| (*k, BTreeSet::new())).collect();
    for view in [
        "history.lessons",
        "page.workflow",
        "page.ci",
        "chart.workflow",
    ] {
        require(graph.insert(view, BTreeSet::new()).is_none())?;
    }
    let mut ids = BTreeSet::new();
    for group in list(&rel[0])? {
        require(
            list(group)?.len() == 3
                && ids.insert(text(&group[0], 128)?)
                && names.contains(string(&group[1])?),
        )?;
        for child in list(&group[2])? {
            graph
                .get_mut(string(child)?)
                .ok_or(Error::Invalid)?
                .insert(string(&group[1])?);
        }
    }
    for link in list(&rel[1])? {
        require(
            list(link)?.len() == 3
                && !string(&link[1])?.trim().is_empty()
                && graph.contains_key(string(&link[2])?),
        )?;
        graph
            .get_mut(string(&link[0])?)
            .ok_or(Error::Invalid)?
            .insert(string(&link[2])?);
    }
    while !graph.is_empty() {
        let root = *graph
            .iter()
            .find(|(_, parents)| parents.is_empty())
            .ok_or(Error::Invalid)?
            .0;
        graph.remove(root);
        for parents in graph.values_mut() {
            parents.remove(root);
        }
    }
    Ok(())
}

#[test]
fn relations_reject_cycles_and_unknown_views() {
    let names = BTreeSet::from(["one", "two"]);
    for bad in [
        json!([[["A", "one", ["two"]]], [["one", "覆盖", "two"]]]),
        json!([[["A", "one", ["page.missing"]]], []]),
        json!([[], [["one", "覆盖", "lost"]]]),
    ] {
        assert!(validate_relations(&names, &bad).is_err());
    }
}
