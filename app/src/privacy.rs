//! Offline heuristic only. Report locations, never matching text or credential values.
use crate::*;
use regex::{Regex, RegexSet};
use serde_json::json;
use std::{fs, path::Path, sync::OnceLock};

pub fn findings(name: &str, bytes: &[u8]) -> Result<Vec<Value>> {
    if bytes.starts_with(b"wOF2") && name.ends_with(".woff2") {
        return Ok(Vec::new());
    }
    let content = std::str::from_utf8(bytes).map_err(|_| Error::Message("无法核对非文本文件。"))?;
    static PATTERNS: OnceLock<RegexSet> = OnceLock::new();
    static IP: OnceLock<Regex> = OnceLock::new();
    let patterns = PATTERNS.get_or_init(|| {
        RegexSet::new([
            r"(?-u:\b)(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
            r"(?-u:\b)(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})(?-u:\b)",
            r"(?i-u:c:[\\/]users[\\/])[^\\/< \t\r\n]+",
        ])
        .expect("privacy patterns")
    });
    let ip = IP.get_or_init(|| {
        Regex::new(r"(?-u:\b)(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?-u:\b)").expect("IP pattern")
    });
    let mut out = Vec::new();
    for (index, line) in content.lines().enumerate() {
        let mut report = |kind: &str| out.push(json!({"path":name,"line":index+1,"kind":kind}));
        for i in patterns.matches(line).iter() {
            report(["GitHub 令牌", "私钥", "API 密钥", "用户目录"][i]);
        }
        if ip.find_iter(line).any(|hit| {
            let s = hit.as_str();
            !matches!(s, "127.0.0.1" | "0.0.0.0")
                && !["192.0.2.", "198.51.100.", "203.0.113."]
                    .iter()
                    .any(|p| s.starts_with(p))
        }) {
            report("IP 地址");
        }
    }
    Ok(out)
}
pub fn audit(dir: &Path) -> Result<Value> {
    fn visit(root: &Path, path: &Path, results: &mut Vec<Value>) -> Result<()> {
        rules::unlinked(path)?;
        for item in fs::read_dir(path)? {
            let entry = item?;
            let child = entry.path();
            let ty = entry.file_type()?;
            if ty.is_dir() {
                if !matches!(
                    entry.file_name().to_str(),
                    Some(".git" | "target" | "node_modules")
                ) {
                    visit(root, &child, results)?;
                }
                continue;
            }
            rules::unlinked(&child)?;
            require(
                ty.is_file()
                    && store::regular(&child)?
                    && entry.metadata()?.len() <= 16 * 1024 * 1024,
            )?;
            let name = child
                .strip_prefix(root)
                .map_err(|_| Error::Invalid)?
                .to_str()
                .ok_or(Error::Invalid)?
                .replace('\\', "/");
            results.extend(findings(&name, &fs::read(&child)?)?);
        }
        Ok(())
    }
    let path = std::path::absolute(dir)?;
    let mut results = Vec::new();
    visit(&path, &path, &mut results)?;
    results.sort_by_cached_key(|v| (v["path"].to_string(), v["line"].as_u64()));
    Ok(json!({"count":results.len(),"findings":results}))
}
#[test]
fn distinguishes_documentation_from_private_literals_without_echoing_them() {
    let prefix = ["gh", "p_"].concat();
    let fake = format!("{}{}", prefix, "a".repeat(23));
    let line = format!(
        "127.0.0.1 192.0.2.4 198.51.100.9 203.0.113.1\n{fake}\n{}\n{}{}",
        ["10", "2", "3", "4"].join("."),
        "C:",
        r"\Users\example"
    );
    let v = findings("sample", line.as_bytes()).unwrap();
    assert_eq!(v.len(), 3);
    assert!(!json!(v).to_string().contains(&fake));
}
