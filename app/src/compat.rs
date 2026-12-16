//! Offline resource integrity and recovery. No service definitions are executed or installed.
use crate::*;
use serde_json::json;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::{Cursor, Read, Write},
    path::Path,
    process::Command,
};
use zip::{write::SimpleFileOptions, CompressionMethod, ZipArchive, ZipWriter};
pub const REVISION: &str = "ffa678825136c920172b64400a51b9eb573a90abd666cba65c67115106e13286";
const UNITS_SHA: &str = "ecc264dfe3e28807aec9872d7c980d5176e8b35f28189f420c83d06da6570453";
type Files = BTreeMap<String, Vec<u8>>;
use crate::merge_review::valid_sha as valid;
fn hashes(files: &Files) -> Value {
    json!(files
        .iter()
        .map(|(k, b)| (k, sha(b)))
        .collect::<BTreeMap<_, _>>())
}
pub fn audit(root: &Path) -> Result<Value> {
    // No unlisted files, links or nested packages in the offline resource directory.
    fn check_dir(root: &Path, dir: &Path) -> Result<()> {
        rules::unlinked(dir)?;
        for item in fs::read_dir(dir)? {
            let path = item?.path();
            rules::unlinked(&path)?;
            let name = path
                .strip_prefix(root)
                .map_err(|_| Error::Invalid)?
                .to_str()
                .ok_or(Error::Invalid)?
                .replace('\\', "/");
            if path.is_dir() {
                require(matches!(
                    name.as_str(),
                    "compat/pulse" | "compat/pulse/fonts"
                ))?;
                check_dir(root, &path)?;
            } else {
                require(
                    include_str!("../rules/public-files.txt")
                        .lines()
                        .any(|p| name == p)
                        && store::regular(&path)?,
                )?;
            }
        }
        Ok(())
    }
    check_dir(root, &root.join("compat"))?;
    // A stale binary must not certify a different checkout's embedded resources.
    let assets: &[(&str, &[u8])] = &[
        (
            "app/ui/sections.html",
            include_bytes!("../ui/sections.html"),
        ),
        (
            "app/ui/materials.html",
            include_bytes!("../ui/materials.html"),
        ),
        ("app/ui/local.html", include_bytes!("../ui/local.html")),
        ("app/ui/preview.html", include_bytes!("../ui/preview.html")),
        (
            "references/items/teamai-cli.md",
            include_bytes!("../../references/items/teamai-cli.md"),
        ),
        (
            "templates/OPENING.md",
            include_bytes!("../../templates/OPENING.md"),
        ),
        (
            "templates/OPENING-SHORT.md",
            include_bytes!("../../templates/OPENING-SHORT.md"),
        ),
        ("runnorm/local.js", include_bytes!("../../runnorm/local.js")),
        ("runnorm/desk.js", include_bytes!("../../runnorm/desk.js")),
        (
            "runnorm/direction.js",
            include_bytes!("../../runnorm/direction.js"),
        ),
        (
            "runnorm/local_plan.js",
            include_bytes!("../../runnorm/local_plan.js"),
        ),
        (
            "runnorm/notifications.html",
            include_bytes!("../../runnorm/notifications.html"),
        ),
        ("app/ui/pulse.css", include_bytes!("../ui/pulse.css")),
        (
            "app/ui/trial-board.html",
            include_bytes!("../ui/trial-board.html"),
        ),
        (
            "runnorm/trial.html",
            include_bytes!("../../runnorm/trial.html"),
        ),
        (
            "compat/pulse/fonts/inter.woff2",
            include_bytes!("../../compat/pulse/fonts/inter.woff2"),
        ),
        (
            "compat/pulse/fonts/space.woff2",
            include_bytes!("../../compat/pulse/fonts/space.woff2"),
        ),
        (
            "compat/units.json",
            include_bytes!("../../compat/units.json"),
        ),
        (
            "compat/routes.json",
            include_bytes!("../../compat/routes.json"),
        ),
        (
            "app/rules/catalog.json",
            include_bytes!("../rules/catalog.json"),
        ),
        (
            "app/rules/relations.json",
            include_bytes!("../rules/relations.json"),
        ),
        (
            "app/rules/public-files.txt",
            include_bytes!("../rules/public-files.txt"),
        ),
    ];
    for &(name, expected) in assets {
        let path = root.join(name);
        rules::unlinked(&path)?;
        require(
            store::regular(&path)?
                && path.metadata()?.len() == expected.len() as u64
                && fs::read(path)? == expected,
        )?;
    }
    ui::preview()?;
    ui::trial()?;
    let references = sources::historical()?;
    let raw = include_bytes!("../../compat/units.json");
    require(sha(raw) == UNITS_SHA)?;
    let mut units = parse_json(raw)?;
    let expected = acceptance::units();
    require(object(&units)?.keys().eq(expected.keys()))?;
    let mut sources = json!({});
    for (name, period) in expected {
        let row = &mut units[&name];
        require(acceptance::hash(&row["rendered"]).is_some())?;
        if let Some(seconds) = period {
            require(
                row["period"] == seconds
                    && !list(&row["calendar"])?.is_empty()
                    && row["persistent"].is_boolean(),
            )?;
        }
        sources[&name] = row["source"].clone();
        // A fingerprint identifies a contract, not an observation on a machine.
        for field in ["loaded", "running", "active"] {
            row[field] = Value::Null;
        }
    }
    require(digest(&sources) == acceptance::TEMPLATES)?;
    let routes = retirement::inventory()?;
    Ok(
        json!({"revision":REVISION,"inputs":assets.len(),"units":units,"routes":object(&routes)?.len(),
            "references":object(&references)?.len(),"style":ui::STYLE_ID,
            "installed":false,"observed":false}),
    )
}
pub fn blank(root: &Path, revision: &str) -> Result<(Value, Value)> {
    require(valid(revision))?;
    let audited = audit(root)?;
    let mut units = json!({});
    for (name, timer) in acceptance::units() {
        let mut row = json!({"source":audited["units"][&name]["source"],"rendered":null,"loaded":null,"running":null,"proof":null});
        if timer.is_some() {
            row["active"] = Value::Null;
            row["last_trigger"] = Value::Null;
            row["activation"] = Value::Null;
        } else if acceptance::DAEMONS.contains(&name.trim_end_matches(".service")) {
            row["active"] = Value::Null;
        } else {
            row["last_success"] = Value::Null;
            row["activation"] = Value::Null;
        }
        units[&name] = row;
    }
    let private = json!({"extensions":null,"downstream":null,"backups":null});
    let mut checks = json!({});
    for k in acceptance::CHECKS {
        checks[k] = json!({"passed":null,"proof":null});
    }
    let report = json!({"mode":"pending","at":null,"scope":null,"revision":revision,"reviewer":null,"complete":false,
        "checks":checks,"trial":{"independent":null,"page":ui::TRIAL_ID,"result":null},"inventory":private,"results":private,"units":units});
    let entries = retirement::inventory()?;
    let mut history = json!({});
    for (k, e) in object(&entries)? {
        if e["unregistered"] == true {
            continue;
        }
        let mut row = json!({"owner":null,"period":null,"restore":null,"recovery_proof":null,"complete":null,"intervals":[]});
        if e["channel"] == "page" {
            row["section"] = Value::Null;
            row["panel"] = Value::Null;
        }
        if e["channel"] == "timer"
            || acceptance::DAEMONS
                .iter()
                .any(|n| k == &format!("service:{n}.service"))
        {
            row["active"] = Value::Null;
        }
        history[k] = row;
    }
    Ok((
        report,
        json!({"at":null,"entries":entries,"clients":{"downstream":{},"dormant":{}},"history":history}),
    ))
}
pub(crate) fn write_files(root: &Path, dir: &Path, files: &Files) -> Result<Value> {
    let dir = onboarding::external(root, dir)?;
    fs::create_dir(&dir)?;
    for (name, data) in files {
        let dest = dir.join(name);
        let parent = dest.parent().ok_or(Error::Invalid)?;
        rules::unlinked(parent)?;
        fs::create_dir_all(parent)?;
        rules::unlinked(&dest)?;
        onboarding::write_new(&dest, data)?;
    }
    Ok(hashes(files))
}
pub fn pending(root: &Path, revision: &str, dir: &Path) -> Result<Value> {
    let (w22, w24) = blank(root, revision)?;
    let mut files = Files::new();
    for (kind, value) in [("W22", w22), ("W24", w24)] {
        files.insert(
            format!("RunNorm-{kind}-pending.json"),
            format!("{}\n", serde_json::to_string_pretty(&value)?).into_bytes(),
        );
    }
    Ok(json!({"revision":revision,"sha256":write_files(root,dir,&files)?}))
}
fn valid_part(part: &str) -> bool {
    let reserved = part.split('.').next().unwrap_or("").to_ascii_uppercase();
    !part.is_empty()
        && !part.ends_with('.')
        && part
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '_' | '-' | '.'))
        && !matches!(reserved.as_str(), "CON" | "NUL" | "AUX" | "PRN")
        && !["COM", "LPT"].iter().any(|p| {
            reserved.strip_prefix(p).is_some_and(|s| {
                matches!(s, "¹" | "²" | "³") || s.len() == 1 && s.as_bytes()[0].is_ascii_digit()
            })
        })
}
const MAX: u64 = 64 * 1024 * 1024;
fn unpack(bytes: &[u8], source: bool) -> Result<Files> {
    require(bytes.len() <= MAX as usize)?;
    let mut archive = ZipArchive::new(Cursor::new(bytes)).map_err(|_| Error::Invalid)?;
    require(archive.len() <= 2048)?;
    archive
        .validate_header_consistency()
        .map_err(|_| Error::Invalid)?;
    let mut files = Files::new();
    let mut seen = BTreeSet::new();
    let mut left = MAX;
    for i in 0..archive.len() {
        let item = archive.by_index(i).map_err(|_| Error::Invalid)?;
        if source && item.is_dir() {
            continue;
        }
        let name = item.name().map_err(|_| Error::Invalid)?.into_owned();
        require(
            item.is_file()
                && !item.is_symlink()
                && item.enclosed_name().is_some()
                && name.len() <= 512
                && name.split('/').all(valid_part)
                && name.split('/').all(|s| !s.eq_ignore_ascii_case(".git"))
                && seen.insert(name.to_lowercase())
                && item.size() <= left,
        )?;
        let mut data = Vec::new();
        item.take(left + 1).read_to_end(&mut data)?;
        left = left.checked_sub(data.len() as u64).ok_or(Error::Invalid)?;
        files.insert(name, data);
    }
    for name in &seen {
        for (i, _) in name.match_indices('/') {
            require(!seen.contains(&name[..i]))?;
        }
    }
    Ok(files)
}
fn pack(files: &Files) -> Result<Vec<u8>> {
    let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
    let options = SimpleFileOptions::default()
        .compression_method(CompressionMethod::Stored)
        .unix_permissions(0o644);
    for (name, data) in files {
        zip.start_file(name.as_str(), options)
            .map_err(|_| Error::Invalid)?;
        zip.write_all(data)?;
    }
    Ok(zip.finish().map_err(|_| Error::Invalid)?.into_inner())
}
pub fn restore(root: &Path, source: &Path, expected: &str, target: &Path) -> Result<Value> {
    let input = onboarding::external(root, source)?;
    require(store::regular(&input)? && input.metadata()?.len() <= MAX)?;
    let data = fs::read(&input)?;
    require(sha(&data) == expected)?;
    let mut files = unpack(&data, false)?;
    if let Some(inner) = files.get("compatibility.zip") {
        require(
            files.len() == 4
                && (files.contains_key("restore.py") || files.contains_key("RESTORE.md"))
                && files.contains_key("UPGRADE.md")
                && files
                    .get("compatibility.sha256")
                    .is_some_and(|h| *h == sha(inner).as_bytes()),
        )?;
        files = unpack(inner, false)?;
    }
    let manifest = parse_json(&files.remove("MANIFEST.json").ok_or(Error::Invalid)?)?;
    require(
        matches!(
            manifest["format"].as_str(),
            Some("runnorm-compat-v1" | "runnorm-compat-v2")
        ) && valid(string(&manifest["revision"])?)
            && (manifest["console"] == REVISION
                // Older RunNorm recovery bundles used a different fixed manifest identity.
                || sha(string(&manifest["console"])?) == "66dfa7e689de3a2ae0647af16e461067026c5f3fd2fd6ca4032ec596567de237")
            && !files.is_empty()
            && hashes(&files) == manifest["files"],
    )?;
    write_files(root, target, &files)?;
    Ok(
        json!({"verified":files.len(),"revision":manifest["revision"],"mode":"offline","started":false}),
    )
}
pub fn build(root: &Path, dir: &Path) -> Result<Value> {
    audit(root)?;
    let git = |args: &[&str]| -> Result<Vec<u8>> {
        let out = Command::new("git")
            .current_dir(root)
            .env("GIT_ALLOW_PROTOCOL", "")
            .env("GIT_NO_LAZY_FETCH", "1")
            .args([
                "--no-replace-objects",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.fsmonitor=false",
            ])
            .args(args)
            .output()?;
        require(out.status.success())?;
        Ok(out.stdout)
    };
    let revision = String::from_utf8(git(&["rev-parse", "HEAD"])?)
        .map_err(|_| Error::Invalid)?
        .trim()
        .to_owned();
    require(valid(&revision) && git(&["status", "--porcelain"])?.is_empty())?;
    let archive = git(&["archive", "--format=zip", "-0", &revision])?;
    let mut files = unpack(&archive, true)?;
    let approved = include_str!("../rules/public-files.txt")
        .lines()
        .collect::<BTreeSet<_>>();
    require(files.keys().map(String::as_str).eq(approved))?;
    for (name, bytes) in &files {
        let path = root.join(name);
        rules::unlinked(&path)?;
        require(
            store::regular(&path)?
                && path.metadata()?.len() == bytes.len() as u64
                && fs::read(path)? == *bytes,
        )?;
        if !privacy::findings(name, bytes)?.is_empty() {
            return Err(Error::Message("请先运行 privacy-check，未写入归档。"));
        }
    }
    files.insert(
        "ENTRIES.json".into(),
        retirement::inventory()?.to_string().into_bytes(),
    );
    let manifest = json!({"format":"runnorm-compat-v2","revision":revision,"console":REVISION,"files":hashes(&files)});
    files.insert("MANIFEST.json".into(), manifest.to_string().into_bytes());
    let inner = pack(&files)?;
    let mut recovery = Files::new();
    recovery.insert("compatibility.sha256".into(), sha(&inner).into_bytes());
    recovery.insert("compatibility.zip".into(), inner);
    recovery.insert("UPGRADE.md".into(), files["runnorm/UPGRADE.md"].clone());
    recovery.insert("RESTORE.md".into(),b"Run a trusted RunNorm binary: runnorm compat restore ARCHIVE SEPARATE_SHA256 NEW_DIRECTORY\n".to_vec());
    let outer = pack(&recovery)?;
    recovery.insert("recovery.zip".into(), outer);
    recovery.insert("ENTRIES.json".into(), files["ENTRIES.json"].clone());
    Ok(json!({"revision":revision,"console":REVISION,"sha256":write_files(root,dir,&recovery)?}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unsafe_or_ambiguous_zip_paths_never_reach_disk() -> Result<()> {
        for path in [
            "../escape",
            "C:/outside",
            "aux.txt",
            "d/.GIT/config",
            "x.",
            "a\\b",
            "COM¹.log",
            "/root",
        ] {
            let raw = Files::from([(path.to_owned(), vec![1])]);
            assert!(
                pack(&raw).and_then(|b| unpack(&b, false)).is_err(),
                "{path}"
            );
        }
        for names in [["a", "A"], ["folder", "FOLDER/file"]] {
            let raw = names.into_iter().map(|n| (n.into(), vec![1])).collect();
            assert!(unpack(&pack(&raw)?, false).is_err());
        }
        Ok(())
    }

    #[test]
    fn restore_requires_independent_hash_matching_manifest_and_empty_destination() -> Result<()> {
        let root = rules::root()?;
        let tmp = std::env::temp_dir().join(format!("runnorm-restore-{}", id()?));
        fs::create_dir(&tmp)?;
        let archive = tmp.join("source.zip");
        let out = tmp.join("out");
        let mut files = Files::from([("docs/合成.md".into(), b"original".to_vec())]);
        let manifest = json!({"format":"runnorm-compat-v2","revision":"a".repeat(40),"console":REVISION,"files":hashes(&files)});
        files.insert("MANIFEST.json".into(), manifest.to_string().into_bytes());
        let raw = pack(&files)?;
        files.insert("docs/合成.md".into(), b"changed".to_vec());
        let corrupt = pack(&files)?;
        fs::write(&archive, &corrupt)?;
        assert!(restore(&root, &archive, &sha(&corrupt), &out).is_err());
        fs::write(&archive, &raw)?;
        assert!(restore(&root, &archive, &sha(&corrupt), &out).is_err());
        assert!(!out.exists());
        assert!(restore(&root, &archive, &sha(&raw), &root.join("target/denied")).is_err());
        let report = restore(&root, &archive, &sha(&raw), &out)?;
        assert_eq!(report["verified"], 1);
        assert_eq!(report["started"], false);
        assert!(restore(&root, &archive, &sha(&raw), &out).is_err());
        assert_eq!(fs::read(out.join("docs/合成.md"))?, b"original");
        fs::remove_dir_all(tmp)?;
        Ok(())
    }
}
