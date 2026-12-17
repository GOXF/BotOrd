mod common;
use botord::*;
use common::Scratch;
use serde_json::{json, Value};
use std::{
    fs,
    io::{BufRead, BufReader, Read, Write},
    net::{SocketAddr, TcpStream},
    process::{Child, Command, Stdio},
    time::Duration,
};

fn request(name: &str) -> String {
    json!({"jsonrpc":"2.0","id":17,"method":"tools/call","params":{"name":name,"arguments":{}}})
        .to_string()
}
#[test]
fn intake_reports_fingerprints_only_and_export_is_exclusive() -> Result<()> {
    let root = rules::root()?;
    let tmp = Scratch::new()?;
    let selected = tmp.0.join("fixture");
    fs::create_dir(&selected)?;
    let private = "synthetic private content, never print this";
    fs::write(selected.join("README.md"), private)?;
    fs::write(selected.join(".git"), "gitdir: unrelated")?;
    let registry = tmp.0.join("projects.json");
    let entry = serde_json::to_string(&selected)?;
    fs::write(&registry, format!(r#"{{"demo":{entry},"Demo":{entry}}}"#))?;
    assert!(onboarding::report(&root, None, Some(&registry)).is_err());
    fs::write(&registry, format!(r#"{{"demo":{entry}}}"#))?;
    assert!(onboarding::report(&root, None, Some(&registry))?.contains("2. demo"));
    let report = onboarding::report(&root, Some("2"), Some(&registry))?;
    assert_eq!(
        report,
        onboarding::report(&root, Some("Demo"), Some(&registry))?
    );
    assert!(
        report.contains(&sha(private)[..12])
            && report.contains("Git 未核")
            && !report.contains(private)
    );
    assert_eq!(fs::read_dir(&selected)?.count(), 2);
    let dest = tmp.0.join("export");
    assert!(onboarding::export(&root, &root.join("invalid")).is_err());
    onboarding::export(&root, &dest)?;
    for (rel, body) in rules::opening(&rules::snapshot(&root)?)? {
        assert_eq!(fs::read_to_string(dest.join(rel))?, body);
    }
    assert!(onboarding::export(&root, &dest).is_err());
    Ok(())
}
#[test]
fn published_mcp_reads_one_authorized_snapshot_and_never_falls_back() -> Result<()> {
    let root = rules::root()?;
    let temp = Scratch::new()?;
    let db_path = temp.0.join("rules.db");
    let db = store::open(&db_path)?;
    db.execute_batch(releases::SCHEMA)?;
    let body = rules::package(&root, 1)?;
    releases::append(&db, &body)?;
    releases::register(&db, "fixture", "p", "managed")?;
    let c = mcp::Catalog {
        root,
        managed: Some((db_path.clone(), "fixture".into())),
        local_skill: false,
    };
    let rpc = |cmd: &str| c.rpc(request(cmd).as_bytes()).unwrap();
    assert_eq!(rpc("fingerprint")["error"]["code"], -32602);
    let load = |files: Value| -> Result<Value> {
        let mut observed = json!({});
        for (k, v) in object(&files)? {
            observed[k] = json!(sha(string(v)?));
        }
        Ok(observed)
    };
    let mut loaders = releases::Loaders::new();
    loaders.insert("fixture", &load);
    let first = releases::after_pull(&db_path, 1000, &loaders)?;
    assert_eq!(list(&first["fixture"])?.len(), 27);
    assert_eq!(
        db.query_row("SELECT verified FROM endpoints", [], |r| r.get::<_, i64>(0))?,
        1
    );
    assert_eq!(rpc("fingerprint")["result"]["isError"], false);
    assert_eq!(rpc("ref_search")["result"]["isError"], true);
    releases::disable(&db, "workflow")?;
    let reply = rpc("list_rules");
    let entries = parse_json(string(&reply["result"]["content"][0]["text"])?.as_bytes())?;
    assert_eq!(list(&entries)?.len(), 26);
    assert!(list(&entries)?.iter().all(|v| v["name"] != "workflow"));
    releases::revoke(&db, "fixture")?;
    assert_eq!(rpc("list_rules")["error"]["code"], -32602);
    assert_eq!(releases::after_pull(&db_path, 1001, &loaders)?, json!({}));
    Ok(())
}
fn server() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_botord"));
    for var in [
        "BOTORD_ROOT",
        "BOTORD_RULE_ENDPOINT",
        "BOTORD_RULE_LEDGER",
        "BOTORD_MCP_TOKEN",
        "RUNNORM_ROOT",
        "RUNNORM_RULE_ENDPOINT",
        "RUNNORM_RULE_LEDGER",
        "RUNNORM_MCP_TOKEN",
    ] {
        cmd.env_remove(var);
    }
    cmd.arg("mcp-rules")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    cmd
}
#[test]
fn incomplete_managed_configuration_does_not_serve_local_rules() -> Result<()> {
    for name in [
        "BOTORD_RULE_LEDGER",
        "BOTORD_RULE_ENDPOINT",
        "RUNNORM_RULE_LEDGER",
        "RUNNORM_RULE_ENDPOINT",
    ] {
        let out = server()
            .env(name, "not-a-real-endpoint")
            .arg("--check")
            .output()?;
        assert!(!out.status.success() && out.stdout.is_empty());
    }
    let mixed = server()
        .env("BOTORD_RULE_ENDPOINT", "fixture")
        .env("RUNNORM_RULE_LEDGER", "without-a-partner")
        .arg("--check")
        .output()?;
    assert!(!mixed.status.success() && mixed.stdout.is_empty());
    let missing = server().args(["--http", "127.0.0.1", "0"]).output()?;
    assert!(!missing.status.success() && missing.stdout.is_empty());
    assert!(String::from_utf8_lossy(&missing.stderr).contains("BOTORD_MCP_TOKEN"));
    Ok(())
}

#[test]
fn stdio_preserves_json_lines_rejects_duplicates_and_never_exposes_execution() -> Result<()> {
    let mut proc = server().spawn()?;
    let mut stream = proc.stdin.take().unwrap();
    writeln!(
        stream,
        "{}",
        json!({"jsonrpc":"2.0","method":"notifications/initialized"})
    )?;
    writeln!(
        stream,
        "{}",
        json!({"jsonrpc":"2.0","id":1,"method":"tools/list"})
    )?;
    writeln!(stream, "{}", request("fingerprint"))?;
    writeln!(stream, "{}", request("task_return"))?;
    writeln!(
        stream,
        "{}",
        request("get_rule").replace(
            r#""arguments":{}"#,
            r#""arguments":{"name":"workflow","name":"agents"}"#
        )
    )?;
    drop(stream);
    let out = proc.wait_with_output()?;
    assert!(out.status.success() && out.stderr.is_empty());
    let rows = out
        .stdout
        .lines()
        .map(|line| parse_json(line?.as_bytes()))
        .collect::<Result<Vec<_>>>()?;
    assert_eq!(rows.len(), 4);
    let tools = list(&rows[0]["result"]["tools"])?;
    assert_eq!(tools.len(), 4);
    assert!(tools
        .iter()
        .all(|v| v["annotations"]["readOnlyHint"] == true));
    assert_eq!(rows[1]["result"]["isError"], false);
    assert_eq!(rows[2]["result"]["isError"], true);
    assert_eq!(rows[3]["error"]["code"], -32700);
    Ok(())
}
struct Local(Child);
impl Drop for Local {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}
#[test]
fn explicit_loopback_mcp_checks_host_origin_bearer_and_type() -> Result<()> {
    let token = id()?;
    let mut proc = Local(
        server()
            .args(["--http", "127.0.0.1", "0"])
            .env("BOTORD_MCP_TOKEN", &token)
            .spawn()?,
    );
    let mut line = String::new();
    BufReader::new(proc.0.stderr.take().unwrap()).read_line(&mut line)?;
    let addr = line
        .trim()
        .split_once("http://")
        .unwrap()
        .1
        .strip_suffix("/mcp")
        .unwrap()
        .parse::<SocketAddr>()
        .unwrap();
    assert!(addr.ip().is_loopback());
    let send = |host: &str, headers: &str, format: &str| -> Result<String> {
        let payload = request("list_rules");
        let mut io = TcpStream::connect_timeout(&addr, Duration::from_secs(5))?;
        io.set_read_timeout(Some(Duration::from_secs(10)))?;
        write!(io,"POST /mcp HTTP/1.1\r\nHost: {host}\r\n{headers}Content-Type: {format}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{payload}",payload.len())?;
        let mut body = String::new();
        io.read_to_string(&mut body)?;
        Ok(body)
    };
    let host = addr.to_string();
    let ok = format!("Authorization: Bearer {token}\r\n");
    assert!(send(&host, "", "application/json")?.starts_with("HTTP/1.1 401"));
    assert!(send("other.invalid", &ok, "application/json")?.starts_with("HTTP/1.1 403"));
    assert!(send(
        &host,
        &format!("{ok}Origin: https://other.invalid\r\n"),
        "application/json"
    )?
    .starts_with("HTTP/1.1 403"));
    assert!(send(&host, &ok, "text/plain")?.starts_with("HTTP/1.1 415"));
    let reply = send(&host, &ok, "application/json")?;
    assert!(
        reply.starts_with("HTTP/1.1 200")
            && reply.contains("no-store")
            && reply.contains("WORKFLOW.md")
            && !reply.contains(&token)
    );
    Ok(())
}

#[test]
#[ignore = "build --release -p botord-core first; runs only a temporary verified copy"]
fn verified_agent_resumes_from_durable_cursor_and_uninstalls_after_drain() -> Result<()> {
    use std::env::consts::{ARCH, EXE_SUFFIX, OS};
    let src = rules::root()?
        .join("target/release")
        .join(format!("botord-core{EXE_SUFFIX}"));
    let tmp = Scratch::new()?;
    let folder = tmp.0.join("agent");
    let hash = sha(fs::read(src)?);
    assert!(agent::install(&folder, "wrong").is_err() && !folder.exists());
    let target = agent::install(&folder, &hash)?;
    let arch = scheduling::norm(ARCH);
    let mut inventory =
        [json!({"name":"test","os":OS,"arch":arch,"kind":"ci","tools":["synthetic"]})];
    let labels = json!(["self-hosted", OS, arch, "synthetic"]);
    let probe = json!({"READY":1,"BASH":1,"tmp_mb":128});
    let facts = json!({"authorized":true,"active":true,"owner":true,"verified":true,"required":"v2","supplied":"v2","closed":false,"write":false});
    let path = tmp.0.join("offset.db");
    {
        let db = store::open(&path)?;
        let mut a = agent::Agent::new(&db, "test", &target, &hash)?;
        assert!(a.step(1, &labels, &facts, &inventory, &probe).is_err());
        assert_eq!(a.resume(&inventory, &labels, &probe)?, ("eligible", 0));
        assert_eq!(a.step(1, &labels, &facts, &inventory, &probe)?, "ack");
        a.disconnect()?;
        assert!(a.step(2, &labels, &facts, &inventory, &probe).is_err());
    }
    let db = store::open(&path)?;
    let mut a = agent::Agent::new(&db, "test", &target, &hash)?;
    assert_eq!(a.resume(&inventory, &labels, &probe)?, ("eligible", 1));
    assert_eq!(a.step(1, &labels, &facts, &inventory, &probe)?, "duplicate");
    assert!(a.step(3, &labels, &facts, &inventory, &probe).is_err());
    inventory[0]["can_run"] = json!(false);
    assert!(a.step(2, &labels, &facts, &inventory, &probe).is_err());
    inventory[0]["can_run"] = json!(true);
    let mut stale = facts.clone();
    stale["authorized"] = json!(false);
    assert!(a.step(2, &labels, &stale, &inventory, &probe).is_err());
    assert_eq!(a.step(2, &labels, &facts, &inventory, &probe)?, "ack");
    assert!(a.uninstall().is_err());
    a.drain()?;
    assert_eq!(a.resume(&inventory, &labels, &probe)?, ("drained", 2));
    a.uninstall()?;
    assert!(!folder.exists());
    assert_eq!(a.status()?["serial"], 2);
    Ok(())
}

#[test]
fn local_claim_requires_task_holder_and_current_generation_and_never_lists_receipts() -> Result<()>
{
    let dir = Scratch::new()?;
    let run = |args: &[&str], code: i32| -> Result<String> {
        let output = Command::new(env!("CARGO_BIN_EXE_botord"))
            .env("BOTORD_CLAIM_DIR", &dir.0)
            .arg("claim")
            .args(args)
            .output()?;
        assert_eq!(
            output.status.code(),
            Some(code),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        Ok(String::from_utf8(output.stdout).unwrap())
    };
    let new = || run(&["-", "demo-key", "--who", "holder", "--task", "demo-5"], 0);
    run(&["example/demo", "key", "--who", "holder"], 1)?;
    assert!(!dir.0.join("locks").exists());
    let output = new()?;
    let name = output.split_whitespace().nth(2).unwrap();
    let token = output.split_whitespace().last().unwrap();
    let path = dir.0.join("locks").join(name);
    let listing = run(&["--list"], 0)?;
    assert!(listing.contains(name) && !listing.contains(token) && !listing.contains(&sha(token)));
    run(&["-", "demo-key", "--who", "second"], 1)?;
    let amend = |action: &str, file: &str, who: &str, task: &str, nonce: &str, code: i32| {
        run(
            &[
                action,
                file,
                "--who",
                who,
                "--task",
                task,
                "--generation",
                nonce,
            ],
            code,
        )
    };
    amend("--renew", name, "holder", "demo-5", token, 0)?;
    amend("--release", name, "holder", "demo-5", token, 0)?;
    assert!(!path.exists());
    let next = new()?;
    let fresh = next.split_whitespace().last().unwrap();
    assert_ne!(fresh, token);
    let before = fs::read(&path)?;
    let stamp = path.metadata()?.modified()?;
    for action in ["--renew", "--release"] {
        amend(action, name, "other", "demo-5", fresh, 1)?;
        amend(action, name, "holder", "other", fresh, 1)?;
        amend(action, name, "holder", "demo-5", token, 1)?;
        amend(action, &format!("../{name}"), "holder", "demo-5", fresh, 1)?;
        assert_eq!(fs::read(&path)?, before);
        assert_eq!(path.metadata()?.modified()?, stamp);
    }
    amend("--release", name, "holder", "demo-5", fresh, 0)?;
    Ok(())
}

#[test]
fn rule_preview_keeps_customizations_and_rejects_lost_anchors_stale_files_and_escape() -> Result<()>
{
    let repo = rules::root()?;
    let inventory = rule_preview::inventory(&repo)?;
    assert_eq!(inventory["workflow"]["old_path"], "WORKFLOW.md");
    assert_eq!(inventory["private:auth.json"]["inputs"], json!([]));
    assert_eq!(
        inventory["history.lessons"]["requirements"],
        json!(["R.lessons"])
    );
    let tmp = Scratch::new()?;
    let new = tmp.0.join("new");
    let project = tmp.0.join("project");
    let out = tmp.0.join("preview");
    for &[_, path, ..] in rules::catalog() {
        for dir in [&new, &project] {
            let dest = dir.join(path);
            fs::create_dir_all(dest.parent().unwrap())?;
            fs::copy(repo.join(path), dest)?;
        }
    }
    let original = fs::read_to_string(new.join("skills.md"))?;
    let render = || rule_preview::preview(&repo, &new, &project, &out);
    fs::write(new.join("skills.md"), "lost headings")?;
    assert!(render().is_err() && !out.exists());
    fs::write(
        new.join("skills.md"),
        format!("{original}\n[bad](../outside.md)"),
    )?;
    assert!(render().is_err() && !out.exists());
    fs::write(new.join("skills.md"), format!("{original}\nnew version\n"))?;
    let custom = fs::read_to_string(project.join("WORKFLOW.md"))? + "\ndownstream-only\n";
    fs::write(project.join("WORKFLOW.md"), &custom)?;
    assert!(rule_preview::preview(&repo, &new, &project, &project.join("preview")).is_err());
    let plan = render()?;
    assert_eq!(list(&plan["plan"])?.len(), 27);
    assert!(render().is_err());
    assert_eq!(fs::read_to_string(out.join("legacy/WORKFLOW.md"))?, custom);
    assert!(fs::read_to_string(out.join("review/WORKFLOW.md.diff"))?.contains("-downstream-only"));
    let dest = tmp.0.join("restored");
    let hash = string(&plan["manifest"])?;
    assert!(rule_preview::restore(&out, "wrong", &dest).is_err() && !dest.exists());
    assert_eq!(rule_preview::restore(&out, hash, &dest)?["restored"], 27);
    for &[_, path, ..] in rules::catalog() {
        assert_eq!(fs::read(dest.join(path))?, fs::read(project.join(path))?);
    }
    fs::write(out.join("legacy/skills.md"), "late edit")?;
    assert!(rule_preview::restore(&out, hash, &tmp.0.join("reject")).is_err());
    Ok(())
}
