//! Decision-only local bridge: no shell commands, SSH connections or background service.
use crate::*;
use rusqlite::Connection;
use scheduling::{capable, identity, norm, supported};
use serde_json::json;
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};
pub const SCHEMA:&str="CREATE TABLE IF NOT EXISTS agent_offsets(name TEXT PRIMARY KEY,serial INTEGER,payload TEXT,state TEXT);";
fn source() -> Result<PathBuf> {
    let name = if cfg!(windows) {
        "runnorm-core.exe"
    } else {
        "runnorm-core"
    };
    Ok(rules::root()?.join("target/release").join(name))
}
pub fn install(dir: &Path, expected: &str) -> Result<PathBuf> {
    rules::unlinked(dir)?;
    let source = source()?;
    rules::unlinked(&source)?;
    // Cargo hard-links its own release artifact to deps; only the installed copy must be single-link.
    require(source.is_file())?;
    let image = fs::read(&source)?;
    require(sha(&image) == expected)?;
    let target = dir.join(source.file_name().ok_or(Error::Invalid)?);
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().mode(0o700).create(dir)?;
    }
    #[cfg(windows)]
    fs::create_dir(dir)?;
    onboarding::write_new(&target, &image)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&target, fs::Permissions::from_mode(0o700))?;
    }
    onboarding::write_new(&dir.join(".runnorm-release"), expected.as_bytes())?;
    verify(&target, expected)?;
    Ok(target)
}
fn request(binary: &Path, payload: &Value) -> Result<Value> {
    // Only small identity/gate messages are valid here; neither pipe needs an unbounded buffer.
    let input = payload.to_string();
    require(input.len() <= 2048)?;
    let mut proc = Command::new(binary)
        .env_clear()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let start = Instant::now();
    let result = (|| -> Result<Value> {
        writeln!(proc.stdin.take().ok_or(Error::Invalid)?, "{input}")?;
        loop {
            if let Some(status) = proc.try_wait()? {
                require(status.success())?;
                break;
            }
            if start.elapsed() >= Duration::from_secs(10) {
                return Err(Error::Message("执行端未及时回应。"));
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let mut bytes = Vec::new();
        proc.stdout
            .take()
            .ok_or(Error::Invalid)?
            .take(2049)
            .read_to_end(&mut bytes)?;
        require(bytes.len() <= 2048)?;
        parse_json(&bytes)
    })();
    if result.is_err() {
        let _ = proc.kill();
        let _ = proc.wait();
    }
    result
}
pub fn verify(target: &Path, expected: &str) -> Result<(String, String)> {
    let src = source()?;
    let marker = target
        .parent()
        .ok_or(Error::Invalid)?
        .join(".runnorm-release");
    rules::unlinked(target)?;
    rules::unlinked(&marker)?;
    rules::unlinked(&src)?;
    require(
        src.is_file()
            && sha(fs::read(&src)?) == expected
            && store::regular(target)?
            && store::regular(&marker)?
            && target.file_name() == src.file_name()
            && target.canonicalize()? != src.canonicalize()?
            && fs::read_to_string(&marker)? == expected
            && sha(fs::read(target)?) == expected,
    )?;
    let ident = request(target, &json!({"op":"identity"}))?;
    let (os, arch) = (norm(string(&ident["os"])?), norm(string(&ident["arch"])?));
    require(
        ident["protocol"] == 1
            && supported(&os, &arch)
            && os == std::env::consts::OS
            && arch == norm(std::env::consts::ARCH),
    )?;
    Ok((os, arch))
}
pub fn eligibility(
    inventory: &[Value],
    name: &str,
    platform: (&str, &str),
    labels: &Value,
    probe: &Value,
) -> &'static str {
    let Some(m) = identity(inventory, name) else {
        return "disabled-or-unknown";
    };
    let (os, arch) = platform;
    if !supported(os, arch)
        || m["os"].as_str().map(norm).as_deref() != Some(os)
        || m["arch"].as_str().map(norm).as_deref() != Some(arch)
    {
        return "platform-mismatch";
    }
    if !capable(m, labels, &Value::Null) {
        return "missing-capability";
    }
    if probe["READY"] != 1 {
        return "probe-failed";
    }
    if probe["tmp_mb"].as_i64().is_none_or(|n| n <= 0) {
        return "temporary-space-unknown";
    }
    if os == "windows" && !matches!(probe["BASH"].as_i64(), Some(1 | 2)) {
        return "bash-unavailable";
    }
    if m["kind"] == "prod" {
        let gate = scheduling::production_gate(m);
        let capacity = m.get("max").map_or(1, |n| n.as_i64().unwrap_or(0));
        if os != "windows"
            || probe["RUNNERS"]
                .as_i64()
                .is_none_or(|n| n < 0 || n >= capacity)
            || [("CPU", "peak_cpu_pct"), ("MEM", "peak_mem_pct")]
                .iter()
                .any(|(metric, peak)| {
                    !probe[*metric]
                        .as_f64()
                        .zip(m[*peak].as_f64())
                        .is_some_and(|(n, p)| n >= 0.0 && p > 0.0 && n + p < gate)
                })
        {
            return "production-budget";
        }
    }
    "eligible"
}
pub struct Agent<'a> {
    db: &'a Connection,
    name: &'a str,
    target: &'a Path,
    expected: &'a str,
    platform: (String, String),
    connected: bool,
}
impl<'a> Agent<'a> {
    pub fn new(
        db: &'a Connection,
        name: &'a str,
        target: &'a Path,
        expected: &'a str,
    ) -> Result<Self> {
        require(!name.trim().is_empty())?;
        let platform = verify(target, expected)?;
        db.execute_batch(SCHEMA)?;
        db.execute(
            "INSERT OR IGNORE INTO agent_offsets VALUES(?,0,NULL,'offline')",
            [name],
        )?;
        Ok(Self {
            db,
            name,
            target,
            expected,
            platform,
            connected: false,
        })
    }
    pub fn status(&self) -> Result<Value> {
        Ok(self.db.query_row("SELECT serial,payload,state FROM agent_offsets WHERE name=?",[self.name],|r|Ok(json!({"name":self.name,"serial":r.get::<_,i64>(0)?,"payload":r.get::<_,Option<String>>(1)?,"state":r.get::<_,String>(2)?})))?)
    }
    pub fn disconnect(&mut self) -> Result<()> {
        self.connected = false;
        self.db.execute(
            "UPDATE agent_offsets SET state='offline' WHERE name=? AND state='ready'",
            [self.name],
        )?;
        Ok(())
    }
    pub fn check(
        &self,
        inventory: &[Value],
        labels: &Value,
        probe: &Value,
    ) -> Result<&'static str> {
        if self.status()?["state"] == "drained" {
            return Ok("drained");
        }
        Ok(eligibility(
            inventory,
            self.name,
            (&self.platform.0, &self.platform.1),
            labels,
            probe,
        ))
    }
    pub fn resume(
        &mut self,
        inventory: &[Value],
        labels: &Value,
        probe: &Value,
    ) -> Result<(&'static str, i64)> {
        self.connected = false;
        verify(self.target, self.expected)?;
        let (reason, seq) = store::atomic(self.db, |db| {
            let reason = self.check(inventory, labels, probe)?;
            if reason == "eligible" {
                db.execute(
                    "UPDATE agent_offsets SET state='ready' WHERE name=?",
                    [self.name],
                )?;
            }
            Ok((reason, num(&self.status()?["serial"])?))
        })?;
        self.connected = reason == "eligible";
        Ok((reason, seq))
    }
    pub fn step(
        &self,
        seq: i64,
        labels: &Value,
        facts: &Value,
        inventory: &[Value],
        probe: &Value,
    ) -> Result<&'static str> {
        store::atomic(self.db, |db| {
            let prev = self.status()?;
            require(
                self.connected
                    && prev["state"] == "ready"
                    && self.check(inventory, labels, probe)? == "eligible",
            )?;
            let hash = digest(&json!([labels, facts]));
            if prev["serial"] == seq && prev["payload"] == hash {
                return Ok("duplicate");
            }
            require(num(&prev["serial"])?.checked_add(1) == Some(seq))?;
            verify(self.target, self.expected)?;
            keys(
                facts,
                &[
                    "required",
                    "supplied",
                    "owner",
                    "authorized",
                    "active",
                    "verified",
                    "closed",
                    "write",
                ],
                &[],
            )?;
            let mut input = facts.clone();
            input["op"] = json!("gate");
            require(request(self.target, &input)?["ok"] == true)?;
            db.execute(
                "UPDATE agent_offsets SET serial=?,payload=? WHERE name=?",
                (seq, hash, self.name),
            )?;
            Ok("ack")
        })
    }
    pub fn drain(&mut self) -> Result<()> {
        self.db.execute(
            "UPDATE agent_offsets SET state='drained' WHERE name=?",
            [self.name],
        )?;
        self.connected = false;
        Ok(())
    }
    pub fn uninstall(&self) -> Result<()> {
        require(self.status()?["state"] == "drained")?;
        verify(self.target, self.expected)?;
        let folder = self.target.parent().ok_or(Error::Invalid)?;
        fs::remove_file(self.target)?;
        fs::remove_file(folder.join(".runnorm-release"))?;
        if fs::read_dir(folder)?.next().is_none() {
            fs::remove_dir(folder)?;
        }
        Ok(())
    }
}
