//! Independent observations never terminate, restart, or transfer work.
use crate::*;
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::json;
use std::path::Path;
pub const SCHEMA: &str = include_str!("health.sql");

pub fn dispatch_limit(
    db: &Connection,
    p: &str,
    worker: &str,
    now: i64,
    reported: Option<&Value>,
) -> Result<Option<i64>> {
    let mut reports = Vec::new();
    if let Some(r) = reported {
        reports.push(r.clone());
    }
    let exists: bool = db.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table' AND name='checks')",
        [],
        |r| r.get(0),
    )?;
    if exists {
        let old: Option<(i64, String)> = db
            .query_row(
                "SELECT checked,snapshot FROM checks WHERE subject=?",
                [digest(&json!([p, worker]))],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        if let Some((checked, s)) = old {
            let Ok(r) = parse_json(s.as_bytes()) else {
                return Ok(Some(0));
            };
            if r["checked"] != checked {
                return Ok(Some(0));
            }
            reports.push(r);
        }
    }
    let mut limit = None;
    for r in reports {
        let Some(checked) = observed(&r["checked"], now) else {
            return Ok(Some(0));
        };
        let Some(n) = r["limit"]
            .as_i64()
            .filter(|v| (1..=i64::from(u32::MAX)).contains(v))
        else {
            return Ok(Some(0));
        };
        if r["project"] != p
            || r["worker"] != worker
            || r["isolated"] != false
            || r["alert"] != false
            || r["stale"] != false
            || !matches!(
                r["reason"].as_str(),
                Some("running" | "computing" | "approval" | "dependency")
            )
            || now - checked >= 120
            || r["next"].as_i64().is_none_or(|t| now >= t)
            || [
                ("collected", 300),
                ("loop_step", 180),
                ("executor", 180),
                ("heartbeat", 180),
            ]
            .into_iter()
            .any(|(k, age)| observed(&r[k], checked).is_none_or(|t| now - t > age))
        {
            return Ok(Some(0));
        }
        limit = Some(limit.unwrap_or(n).min(n));
    }
    Ok(limit)
}
pub fn check(
    db: &Connection,
    p: &str,
    worker: &str,
    ci: &Value,
    signals: &Value,
    now: i64,
    maximum: i64,
) -> Result<Value> {
    require(
        !p.trim().is_empty()
            && !worker.trim().is_empty()
            && now >= 0
            && (1..=i64::from(u32::MAX)).contains(&maximum),
    )?;
    let subject = digest(&json!([p, worker]));
    let fingerprint = digest(&json!([ci, signals, maximum]));
    store::atomic(db, |db| {
        let old: Option<(i64, String, String)> = db
            .query_row(
                "SELECT checked,snapshot,signal FROM checks WHERE subject=?",
                [&subject],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?;
        let prior = if let Some((at, s, fp)) = old {
            let v = parse_json(s.as_bytes())?;
            if at == now && fp == fingerprint {
                return Ok(v);
            }
            require(now > at && v["checked"] == at && v["project"] == p && v["worker"] == worker)?;
            v
        } else {
            Value::Null
        };
        let stamp = |v: &Value| observed(v, now);
        let waiting = signals["approval"]
            .as_str()
            .is_some_and(|s| !s.trim().is_empty())
            && signals["remind"]
                .as_i64()
                .is_some_and(|n| n >= 0 && local(n).is_ok());
        let direct = signals.get("loop_step").is_some();
        let step = stamp(signals.get("loop_step").unwrap_or(&ci["sched"]["at"]));
        let previous = prior["limit"].as_i64().unwrap_or(0);
        let facts = json!({"now":now,"collected":stamp(&ci["at"]),"error":truth(&ci["error"])||truth(&ci["err"]),
            "loop_step":step,"direct_loop":direct,"heartbeat":stamp(&signals["heartbeat"]),"executor":stamp(&signals["executor"]),
            "progress":stamp(&signals["progress"]),"pressure":signals["pressure"].as_bool(),"computing":signals["computing"].as_bool(),
            "approval":waiting,"dependency":truth(&signals["dependency"]),"previous_limit":previous,"max_heavy":maximum});
        let mut report = decide(&json!({"op":"health","facts":facts}))?;
        if prior["isolated"] == true
            && !(signals["fenced"] == true && signals["reconciled"] == true)
        {
            report["isolated"] = json!(true);
            report["alert"] = json!(true);
            report["limit"] = json!(0);
            report["next"] = json!(now.saturating_add(60));
            if !matches!(report["reason"].as_str(), Some("lost" | "loop")) {
                report["reason"] = json!("quarantine");
            }
        }
        if !prior.is_null() && num(&report["limit"])? > previous {
            let due = prior["raise_at"]
                .as_i64()
                .unwrap_or(num(&prior["next"])?.min(num(&prior["checked"])?.saturating_add(120)));
            if now < due || step.unwrap_or(0) <= prior["loop_step"].as_i64().unwrap_or(0) {
                report["limit"] = json!(previous);
                if now < due {
                    report["next"] = json!(num(&report["next"])?.min(due));
                }
            }
        }
        if report["reason"] == "approval" {
            let remind = num(&signals["remind"])?;
            report["approval"] = signals["approval"].clone();
            report["remind"] = json!(remind);
            if now < remind && remind < num(&report["next"])? {
                report["raise_at"] = report["next"].clone();
                report["next"] = json!(remind);
            }
        }
        for k in [
            "collected",
            "loop_step",
            "direct_loop",
            "progress",
            "heartbeat",
            "executor",
        ] {
            report[k] = facts[k].clone();
        }
        report["project"] = json!(p);
        report["worker"] = json!(worker);
        report["checked"] = json!(now);
        report["changed"] = json!(truth(&signals["changed"]));
        if report["alert"] == true || num(&report["limit"])? > 0 {
            let active: Option<String> = db
                .query_row(
                    "SELECT reason FROM alarms WHERE subject=? AND cleared IS NULL",
                    [&subject],
                    |r| r.get(0),
                )
                .optional()?;
            if active.as_deref() != report["reason"].as_str() {
                db.execute(
                    "UPDATE alarms SET cleared=? WHERE subject=? AND cleared IS NULL",
                    (now, &subject),
                )?;
                if report["alert"] == true {
                    db.execute(
                        "INSERT INTO alarms VALUES(?,?,?,NULL)",
                        (&subject, now, string(&report["reason"])?),
                    )?;
                }
            }
        }
        db.execute(
            "INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",
            (&subject, now, report.to_string(), fingerprint),
        )?;
        Ok(report)
    })
}
pub fn inspect(path: &Path, status: Option<&Path>, payload: &Value, now: i64) -> Result<Value> {
    rules::unlinked(path)?;
    onboarding::external(&rules::root()?, path)?;
    let project = text(&payload["project"], 256)?;
    let worker = text(&payload["worker"], 256)?;
    let maximum = payload
        .get("maximum")
        .map(|v| range(v, 1, u32::MAX as i64))
        .transpose()?
        .unwrap_or(1);
    let mut signals = if payload["signals"].is_object() {
        payload["signals"].clone()
    } else {
        json!({})
    };
    if let Some(source) = status {
        rules::validate_path(source)?;
        signals["loop_step"] = rules::read_file(source)
            .and_then(|b| parse_json(&b))
            .ok()
            .map(|v| v["at"].clone())
            .unwrap_or_default();
    }
    store::regular(path)?;
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_CREATE
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA synchronous=FULL;")?;
    let other:bool=db.query_row("SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table') AND NOT EXISTS(SELECT 1 FROM sqlite_schema WHERE name='checks')",[],|r|r.get(0))?;
    require(!other)?;
    db.execute_batch(SCHEMA)?;
    check(&db, project, worker, &payload["ci"], &signals, now, maximum)
}

pub fn labels(reason: &str) -> (&'static str, &'static str) {
    match reason {
        "loop" => ("调度主循环停摆", "停派，独立巡检恢复记录"),
        "lost" => ("执行端失联", "隔离，撤销旧写权并核对在途结果"),
        "quarantine" => ("等待隔离对账", "确认旧写权已撤销、旧实例已对账"),
        "stale" => ("采集已过期", "先恢复采集，不推断空闲"),
        "pressure" => ("磁盘拥塞", "限制新增重任务，恢复后逐级放量"),
        "approval" => ("等待审批", "到时提醒审批人"),
        "dependency" => ("等待依赖", "复核依赖和持有人"),
        "heartbeat" => ("心跳中断", "独立核实服务存活"),
        "computing" => ("静默计算", "继续观察资源与进度"),
        "stalled" => ("疑似停滞", "核实持有人、依赖与进展，不自动终止"),
        "running" => ("正常", "继续观察"),
        _ => ("证据不足", "核实独立信号"),
    }
}
