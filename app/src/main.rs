use runnorm::*;
use serde_json::json;

fn selftest() -> Result<()> {
    let mut db = store::memory()?;
    let now = reminders::occurrence("2026-01-03T09:30", ZONE, "once", 0)?;
    let task =
        json!({"text":"合成自检","group":"","q":1,"due":"2026-01-04","remind":"2026-01-03T09:45"});
    desk::post(&mut db, "__tasks/add", &task, Some(0), now)?;
    let state = desk::read(&mut db, "__tasks/state", now)?;
    let page = ui::render(&ui::template()?, &state, now)?;
    require(
        state["revision"] == 1
            && list(&state["tasks"])?.len() == 1
            && page.contains("合成自检")
            && page.matches("<section id=\"").count() == 17
            && page.matches("data-ref=").count() == 28,
    )?;
    println!("RunNorm Rust self-test: OK (memory only; 1 task, 17 sections, 28 references)");
    Ok(())
}
#[tokio::main]
async fn main() -> std::process::ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = match args.first().map(String::as_str) {
        #[cfg(feature = "ops")]
        Some("claim") => match claim::run(&args[1..]) {
            Ok(line) => {
                println!("{line}");
                Ok(())
            }
            Err(Error::Invalid) => Err(Error::Message(
                "请核对认领参数，运行 runnorm --help 查看用法。",
            )),
            Err(e) => {
                eprintln!("{e}");
                return std::process::ExitCode::FAILURE;
            }
        },
        Some(cmd @ ("health" | "acceptance" | "retirement" | "consumers" | "privacy-check")) => {
            match match cmd {
                "health" => cli::inspect(&args[1..]),
                "privacy-check" => cli::privacy_check(&args[1..]),
                #[cfg(feature = "ops")]
                _ => cli::diagnostics(&args),
                #[cfg(not(feature = "ops"))]
                _ => Err(Error::Message("此命令需要以 --features ops 构建。")),
            } {
                Ok(true) => return std::process::ExitCode::FAILURE,
                Ok(false) => Ok(()),
                Err(e) => Err(e),
            }
        }
        Some("self-test") if args.len() == 1 => selftest(),
        _ => cli::run(&args).await,
    };
    match result {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            std::process::ExitCode::from(2)
        }
    }
}
