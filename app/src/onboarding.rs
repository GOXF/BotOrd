//! Intake only reads the three selected documents. It never runs a project's code or inherits its Git config.
use crate::*;
use serde::{
    de::{self, MapAccess, Visitor},
    Deserialize, Deserializer,
};
use std::{
    collections::BTreeSet,
    fmt, fs,
    io::Write,
    path::{Path, PathBuf},
};
pub fn external(root: &Path, value: &Path) -> Result<PathBuf> {
    let path = std::path::absolute(value)?;
    rules::unlinked(&path)?;
    let parent = path.parent().ok_or(Error::Invalid)?;
    let base = root.canonicalize()?;
    let folder = parent.canonicalize()?;
    require(
        !folder.starts_with(&base) && (!path.exists() || !path.canonicalize()?.starts_with(&base)),
    )?;
    #[cfg(windows)]
    {
        let root = base.to_string_lossy().to_lowercase();
        let child = folder.to_string_lossy().to_lowercase();
        require(!Path::new(&child).starts_with(&root))?;
    }
    Ok(path)
}
pub fn write_new(dest: &Path, body: &[u8]) -> Result<()> {
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dest)?;
    file.write_all(body)?;
    file.sync_all()?;
    drop(file);
    require(fs::read(dest)? == body)
}
pub fn export(root: &Path, value: &Path) -> Result<String> {
    let dest = external(root, value)?;
    let files = rules::opening(&rules::snapshot(root)?)?;
    fs::create_dir(&dest)?;
    fs::create_dir_all(dest.join("skills/botord-init"))?;
    let mut msg = "已导出到新目录，未安装、未上传：".to_owned();
    for (name, text) in files {
        write_new(&dest.join(name), text.as_bytes())?;
        msg.push('\n');
        msg.push_str(name);
    }
    Ok(msg)
}
struct Registry(Vec<(String, PathBuf)>);
impl<'de> Deserialize<'de> for Registry {
    fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Entries;
        impl<'de> Visitor<'de> for Entries {
            type Value = Registry;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("映射：本机项目名到绝对路径")
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut input: A,
            ) -> std::result::Result<Self::Value, A::Error> {
                let mut names = BTreeSet::from(["botord".to_owned(), "runnorm".to_owned()]);
                let mut items = Vec::new();
                while let Some((name, value)) = input.next_entry::<String, String>()? {
                    let root = PathBuf::from(value);
                    if !names.insert(name.to_lowercase())
                        || name.trim() != name
                        || name.chars().count() > 80
                        || name.chars().all(char::is_numeric)
                        || !name.starts_with(|c: char| c.is_alphanumeric() || c == '_')
                        || !name
                            .chars()
                            .all(|c| c.is_alphanumeric() || "_. -".contains(c))
                        || rules::validate_path(&root).is_err()
                    {
                        return Err(de::Error::custom("请检查项目名或路径"));
                    }
                    items.push((name, root));
                }
                Ok(Registry(items))
            }
        }
        d.deserialize_map(Entries)
    }
}
fn revision(root: &Path) -> Option<String> {
    let git = root.join(".git");
    let read = |rel: &str| -> Option<String> {
        let path = git.join(rel);
        String::from_utf8(rules::read_file(&path).ok()?)
            .ok()
            .map(|s| s.trim().to_owned())
    };
    let head = read("HEAD")?;
    let hash = if let Some(reference) = head.strip_prefix("ref: ") {
        if !reference.starts_with("refs/heads/")
            || reference.contains("..")
            || reference.contains(['\\', ':'])
        {
            return None;
        }
        read(reference).or_else(|| {
            read("packed-refs")?.lines().find_map(|line| {
                let (sha, name) = line.split_once(' ')?;
                (name == reference).then_some(sha.into())
            })
        })?
    } else {
        head
    };
    (matches!(hash.len(), 40 | 64) && hash.bytes().all(|c| c.is_ascii_hexdigit()))
        .then_some(format!("本地 HEAD {hash}"))
}
pub fn report(root: &Path, name: Option<&str>, registry: Option<&Path>) -> Result<String> {
    let mut items = vec![("BotOrd".to_string(), root.to_owned())];
    if let Some(path) = registry {
        let file = external(root, path)?;
        require(
            file.extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("json")),
        )?;
        let bytes = rules::read_file(&file)?;
        let custom: Registry =
            serde_json::from_slice(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes))?;
        items.extend(custom.0);
    }
    let Some(name) = name.filter(|n| !n.is_empty()) else {
        let mut out = "已登记的本机项目：".to_owned();
        for (i, (label, _)) in items.iter().enumerate() {
            out.push_str(&format!("\n{}. {label}", i + 1));
        }
        out.push_str("\n请回复项目名或编号。");
        return Ok(out);
    };
    let name = if name.eq_ignore_ascii_case("RunNorm") {
        "BotOrd"
    } else {
        name
    };
    let (selected, dir) = items
        .iter()
        .enumerate()
        .find(|(idx, (label, _))| {
            name == (idx + 1).to_string() || name.to_lowercase() == label.to_lowercase()
        })
        .map(|(_, p)| p)
        .ok_or(Error::Message(
            "没有这个项目，请先不带项目名运行 init 查看编号",
        ))?;
    rules::unlinked(dir)?;
    require(dir.is_dir())?;
    let body = rules::snapshot(root)?;
    let mut docs = Vec::new();
    for rel in ["README.md", "AGENTS.md", "handoff/state.md"] {
        let path = dir.join(rel);
        rules::unlinked(&path)?;
        let bytes = if store::regular(&path)? {
            rules::read_file(&path)?
        } else {
            Vec::new()
        };
        let hash = sha(&bytes);
        let fp = if std::str::from_utf8(&bytes)
            .map_err(|_| Error::Invalid)?
            .trim_start_matches('\u{feff}')
            .trim()
            .is_empty()
        {
            "未核"
        } else {
            &hash[..12]
        };
        docs.push(format!("{rel} {fp}"));
    }
    let head = if root == dir { revision(root) } else { None }.unwrap_or_else(|| "Git 未核".into());
    Ok(format!("0. 自检：本机命令可运行。平台与能力档由接手者确认（甲：命令和 Git，乙：仅仓库，丙：仅对话）。\n1. 来源：BotOrd 本机版，只读核对，不连接外部服务。\n2. 项目：{selected} · {head}\n3. 项目资料（仅核文件指纹，正文由接手者阅读）：\n{}\n4. 核验：\n{}\n未核：远端、现场回执及操作权限。指纹不代表已读或已授权。\n5. 按 templates/reply.md 说明已读、未核和交接待办，汇报后等待需求。",docs.join("\n"),rules::audit(&body,false)?))
}
