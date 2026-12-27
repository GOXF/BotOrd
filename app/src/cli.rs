use crate::*;
use serde_json::json;
use std::{io::Read, path::Path};
const HELP: &str = "BotOrd · 有序（Rust 本机版）\n\
  local                              打开 BotOrd 工作台，仅本机保存\n\
  serve 地址:端口                      固定地址共享访问（局域网或服务器），需要访问密码\n\
  passwd [--stdin]                     设置 serve 的访问密码，默认随机生成并只显示一次\n\
  init [项目名或编号] [--projects 文件]  只读接入，空项目先列清单\n\
  list-projects [--projects 文件]       列出本机项目\n\
  audit [--fp] [--all] [--brief]       核对本机规则指纹\n\
  rules inventory | preview 前版 新版 项目副本 新目录 | restore 预览目录 清单摘要 新目录\n\
  privacy-check [源码目录]              检查敏感字样，不回显匹配内容\n\
  claim - 关键词 --who 持有人 [--task 任务] [--eta 时间]   仅显式 BOTORD_CLAIM_DIR 目录\n\
  claim --list | --renew 文件名 | --release 文件名   变更须提供 --who、--task、--generation\n\
  init-publish 新目录                   导出开场白，不安装\n\
  mcp-rules [--check | --http 127.0.0.1 端口]  默认只读 stdio\n\
  health 私有数据库绝对路径 [状态文件绝对路径]  从标准输入读取巡检样本\n\
  lesson-effect                        从标准输入核对带生效时间的合成样本\n\
  references [关键词] [标签] | --index   搜索公开参考资料或输出索引\n\
  compat audit | inventory             核对 BotOrd 资源、服务与入口\n\
  compat pending 完整提交号 新目录       生成未填写的 W22 和 W24 核对表\n\
  compat build 新目录 | restore 归档 SHA256 新目录   离线源码归档和还原\n\
  acceptance [--report 版本] | retirement    从标准输入检查证据缺口，不签收\n\
  consumers                           对照项目范围与登记信息，不访问远端\n\
  handoff 账本绝对路径 项目 身份 read|return  已授权私有账本的任务交接\n\
  demo | self-test                     只用合成数据验证\n\
  preview 新文件.html | trial 新文件.html   导出离线页面\n\
  grade 卷号                            从标准输入复算匿名答卷";
pub fn input() -> Result<Value> {
    let mut bytes = Vec::new();
    std::io::stdin().take(2_000_001).read_to_end(&mut bytes)?;
    require(bytes.len() <= 2_000_000)?;
    parse_json(&bytes)
}
pub fn inspect(args: &[String]) -> Result<bool> {
    require((1..=2).contains(&args.len()))?;
    let report = health::inspect(
        Path::new(&args[0]),
        args.get(1).map(Path::new),
        &input()?,
        jiff::Timestamp::now().as_second(),
    )?;
    println!("{report}");
    Ok(report["alert"] == true)
}
pub fn privacy_check(args: &[String]) -> Result<bool> {
    require(args.len() <= 1)?;
    let root = match args.first() {
        Some(p) => std::path::PathBuf::from(p),
        None => rules::root()?,
    };
    let report = privacy::audit(&root)?;
    println!("{report}");
    Ok(report["count"] != 0)
}
pub fn diagnostics(args: &[String]) -> Result<bool> {
    let report = input()?;
    let (reply, failed) = match args {
        [cmd] if cmd == "consumers" => {
            keys(&report, &["projects", "registered", "observed"], &[])?;
            let projects: Vec<String> = serde_json::from_value(report["projects"].clone())?;
            let result =
                sources::consumer_report(&projects, &report["registered"], &report["observed"])?;
            let failed = truth(&result["gaps"]);
            (result, failed)
        }
        [cmd] if cmd == "retirement" => {
            let result = retirement::diagnostics(&report)?;
            let failed = truth(&result["gaps"]) || truth(&result["used"]);
            (result, failed)
        }
        [cmd, rest @ ..] if cmd == "acceptance" => {
            object(&report["units"])?;
            let (mode, gaps) = match rest {
                [] => (
                    "unit-diagnostics",
                    acceptance::unit_gaps(&report["units"], report["at"].as_i64()),
                ),
                [flag, version] if flag == "--report" => (
                    "report-diagnostics",
                    acceptance::report_gaps(&report, version, jiff::Timestamp::now().as_second())?,
                ),
                _ => return Err(Error::Invalid),
            };
            (
                json!({"mode":mode,"approved":false,"gaps":gaps}),
                truth(&gaps),
            )
        }
        _ => return Err(Error::Invalid),
    };
    println!("{reply}");
    Ok(failed)
}
fn compatibility(args: &[String]) -> Result<Value> {
    let root = rules::root()?;
    match args {
        [mode] if mode == "inventory" => retirement::inventory(),
        [mode] if mode == "audit" => compat::audit(&root),
        [mode, rev, dir] if mode == "pending" => compat::pending(&root, rev, Path::new(dir)),
        [mode, dir] if mode == "build" => compat::build(&root, Path::new(dir)),
        [mode, file, hash, dir] if mode == "restore" => {
            compat::restore(&root, Path::new(file), hash, Path::new(dir))
        }
        _ => Err(Error::Invalid),
    }
}
pub async fn run(args: &[String]) -> Result<()> {
    let Some((cmd, rest)) = args.split_first() else {
        return server::run().await;
    };
    let out = match cmd.as_str() {
        "-h" | "--help" | "help" => HELP.to_owned(),
        "-V" | "--version" => format!("botord {}", env!("CARGO_PKG_VERSION")),
        "local" if rest.is_empty() => return server::run().await,
        "serve" if rest.len() == 1 => return server::shared_run(&rest[0]).await,
        "passwd" => return access::passwd(rest),
        "init" | "list-projects" => {
            let mut registry = None;
            let mut project = None;
            let mut iter = rest.iter();
            while let Some(arg) = iter.next() {
                match arg.as_str() {
                    "--projects" if registry.is_none() => {
                        registry = Some(Path::new(iter.next().ok_or(Error::Invalid)?))
                    }
                    "-h" | "--help" => {
                        println!("{HELP}");
                        return Ok(());
                    }
                    s if !s.starts_with('-') && cmd == "init" && project.is_none() => {
                        project = Some(s)
                    }
                    _ => {
                        return Err(Error::Message(
                            "用法：BotOrd.cmd init [项目] [--projects 文件]",
                        ))
                    }
                }
            }
            onboarding::report(&rules::root()?, project, registry)?
        }
        "init-publish" if rest.len() == 1 => {
            onboarding::export(&rules::root()?, Path::new(&rest[0]))?
        }
        "audit" => {
            require(
                rest.iter()
                    .all(|s| matches!(s.as_str(), "--all" | "--brief" | "--fp")),
            )?;
            let flag = |name: &str| rest.iter().any(|s| s == name);
            let mut msg = rules::audit(&rules::snapshot(&rules::root()?)?, flag("--all"))?;
            if !flag("--fp") {
                msg.push_str("\n仅核本机规则目录；远端、机器与回执未核。");
                if !flag("--brief") {
                    msg.push_str("\n加 --fp --all 查看每份文件的指纹。");
                }
            }
            msg
        }
        "mcp-rules" => return mcp::run(rest).await,
        "rules" => match rest {
            [op] if op == "inventory" => rule_preview::inventory(&rules::root()?)?,
            [op, old, new, custom, out] if op == "preview" => rule_preview::preview(
                Path::new(old),
                Path::new(new),
                Path::new(custom),
                Path::new(out),
            )?,
            [op, dir, checksum, out] if op == "restore" => {
                rule_preview::restore(Path::new(dir), checksum, Path::new(out))?
            }
            _ => return Err(Error::Invalid),
        }
        .to_string(),
        "compat" => compatibility(rest)?.to_string(),
        "handoff" => shared::cli(rest, &input()?, jiff::Timestamp::now().as_second())?.to_string(),
        "references" if rest == ["--index"] => sources::index(&rules::root()?)?,
        "references" if rest.len() <= 2 => sources::search(
            &rules::root()?,
            rest.first().map_or("", String::as_str),
            rest.get(1).map_or("", String::as_str),
            50,
        )?
        .to_string(),
        "lesson-effect" if rest.is_empty() => {
            let data = input()?;
            let samples = list(&data["samples"])?;
            let now = num(&data["now"])?;
            let rows = list(&data["changes"])?
                .iter()
                .map(|c| knowledge::evaluate(c, samples, now))
                .collect::<Result<Vec<_>>>()?;
            Value::Array(rows).to_string()
        }
        "demo" if rest.is_empty() => demo::replay()?.to_string(),
        "grade" if rest.len() == 1 => ui::grade(&input()?, &rest[0])?.to_string(),
        "preview" | "trial" if rest.len() == 1 => {
            let path = onboarding::external(&rules::root()?, Path::new(&rest[0]))?;
            if !path
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("html"))
                || path.exists()
            {
                return Err(Error::Message("只写新的 HTML，不覆盖已有文件"));
            }
            let (mut report, body) = if cmd == "trial" {
                (
                    json!({"mode":"synthetic","questions":10,"page":ui::TRIAL_ID}),
                    ui::trial()?,
                )
            } else {
                (demo::replay()?, ui::preview()?)
            };
            onboarding::write_new(&path, body.as_bytes())?;
            report["preview"] = json!(path);
            report["sha256"] = json!(sha(body));
            report.to_string()
        }
        _ => {
            return Err(Error::Message(
                "请使用 BotOrd.cmd --help 查看命令。preview / trial 需要一个新的 HTML 路径。",
            ))
        }
    };
    // Recorded Windows CLI transcripts use CRLF; MCP JSON lines use their own framing.
    #[cfg(windows)]
    print!("{}\r\n", out.replace('\n', "\r\n"));
    #[cfg(not(windows))]
    println!("{out}");
    Ok(())
}
