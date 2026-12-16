//! Read-only fragments for the original console. Inputs must be scoped by the host;
//! a receipt or a refresh never grants authority to the local desktop.
use crate::*;
use rusqlite::Connection;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

fn progress(db: &Connection, p: &str) -> Result<BTreeMap<(String, String), String>> {
    let mut out = BTreeMap::new();
    let tables: i64 = db.query_row(
        "SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN ('work','reports')",
        [],
        |r| r.get(0),
    )?;
    if tables != 2 {
        return Ok(out);
    }
    let mut query=db.prepare("SELECT w.endpoint,w.task,w.active,coalesce(w.channel,'')<>'',
        count(*) FILTER(WHERE r.state='queued' AND r.attempt=w.attempt),
        count(*) FILTER(WHERE r.state='delivered' AND r.attempt=w.attempt),
        count(*) FILTER(WHERE r.state='blocked' AND r.attempt=w.attempt),
        count(*) FILTER(WHERE r.state='unknown')
        FROM work w LEFT JOIN reports r USING(project,task) WHERE w.project=? GROUP BY w.project,w.task")?;
    let mut rows = query.query([p])?;
    while let Some(r) = rows.next()? {
        let mut labels = Vec::new();
        if !r.get::<_, bool>(2)? {
            labels.push("进度已停止".into())
        } else if !r.get::<_, bool>(3)? {
            labels.push("无通道 · 进度未安排".into())
        }
        for (idx, label) in ["待发", "已送达", "拦截", "待核"].iter().enumerate() {
            let n = r.get::<_, i64>(idx + 4)?;
            if n > 0 {
                labels.push(format!(
                    "进度{label} {n}{}",
                    if idx == 3 { "（含历史）" } else { "" }
                ));
            }
        }
        if !labels.is_empty() {
            out.insert((r.get(0)?, r.get(1)?), labels.join(" / "));
        }
    }
    Ok(out)
}
pub fn receipts(db: &Connection, p: &str, expected: &[&str]) -> Result<Vec<Value>> {
    let tx = db.unchecked_transaction()?;
    let tip = releases::get(&tx, None);
    let empty = matches!(tip, Err(Error::Db(rusqlite::Error::QueryReturnedNoRows)));
    let tip = tip.ok().and_then(|v| v["seq"].as_i64());
    let progress = progress(&tx, p)?;
    let endpoints=tx.prepare("SELECT name,mode,allowed,received,loaded,verified,last_seen,error FROM endpoints WHERE project=?")?
        .query_map([p],|r|Ok((r.get::<_,String>(0)?,json!({"mode":r.get::<_,String>(1)?,"allowed":r.get::<_,bool>(2)?,
        "received":r.get::<_,Option<i64>>(3)?,"loaded":r.get::<_,Option<i64>>(4)?,"verified":r.get::<_,Option<i64>>(5)?,
        "last_seen":r.get::<_,Option<i64>>(6)?,"error":r.get::<_,Option<String>>(7)?}))))?.collect::<rusqlite::Result<BTreeMap<_,_>>>()?;
    let denied = tx
        .prepare("SELECT name FROM denied")?
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<BTreeSet<_>>>()?;
    let mut output = Vec::new();
    for name in expected
        .iter()
        .copied()
        .chain(endpoints.keys().map(String::as_str))
        .collect::<BTreeSet<_>>()
    {
        let endpoint = endpoints.get(name).unwrap_or(&Value::Null);
        let mut tasks = Vec::new();
        let mut reports = json!({});
        let mut blocked = 0;
        let mut q = tx.prepare(
            "SELECT task,scope FROM assignments WHERE project=? AND endpoint=? ORDER BY task",
        )?;
        let mut rows = q.query((p, name))?;
        while let Some(r) = rows.next()? {
            let task: String = r.get(0)?;
            let scope: Vec<String> = serde_json::from_str(&r.get::<_, String>(1)?)?;
            if scope.iter().any(|k| denied.contains(k)) {
                blocked += 1
            }
            if let Some(label) = progress.get(&(name.to_owned(), task.clone())) {
                reports[&task] = json!(label);
            }
            tasks.push(task);
        }
        let (reason, action): (&str, String) = if endpoint.is_null() {
            ("未登记", "核对归属后登记".into())
        } else if endpoint["allowed"] != true {
            ("已撤权", "停止派发，核对在途动作".into())
        } else if blocked > 0 {
            (
                "适用规则已停用",
                format!("暂停受影响的 {blocked} 项任务，重新核验范围"),
            )
        } else if endpoint["error"] == releases::PENDING {
            ("加载待核", "等待回执；中断后先回读实际版本".into())
        } else if endpoint["error"] == "reload failed" {
            ("未发布到服务", "修复加载并取回执".into())
        } else if truth(&endpoint["error"]) {
            ("验证失败", "核对实际加载摘要".into())
        } else if empty {
            ("尚未发布规则", "等待首次发布".into())
        } else if tip.is_none() {
            ("发布版本未知", "核对发布记录和摘要".into())
        } else if endpoint["mode"] == "chat" {
            let ok = if tasks.is_empty() {
                0
            } else {
                handoff::reviewed_tasks(&tx, p, name)?.len()
            };
            (
                "封闭端 · 加载未知",
                if ok > 0 {
                    format!("按现行版本复核交付 {ok}/{}，不授写权", tasks.len())
                } else {
                    "只核验交付".into()
                },
            )
        } else if endpoint["received"].is_null() {
            ("已登记 · 无回执", "检查通道".into())
        } else if endpoint["received"].as_i64() != tip {
            ("待补齐", "恢复后补扫".into())
        } else if endpoint["loaded"].as_i64() != tip {
            ("已送达 · 加载未知", "等待加载回执".into())
        } else if endpoint["verified"].as_i64() != tip {
            ("已加载 · 待验证", "核对摘要".into())
        } else {
            ("验证通过", "无需操作".into())
        };
        output.push(json!({"project":p,"endpoint":name,"expected":tip,"received":endpoint["received"],"loaded":endpoint["loaded"],
            "verified":endpoint["verified"],"last_seen":endpoint["last_seen"],"tasks":tasks,"reason":reason,"next":action,"progress":reports}));
    }
    tx.commit()?;
    Ok(output)
}

fn time(t: &Value) -> String {
    t.as_i64()
        .and_then(|n| stamp(n).ok())
        .map_or_else(|| "无回执".into(), |s| format!("{s} 北京"))
}
fn label(v: &Value) -> String {
    match v {
        Value::String(s) if !s.is_empty() => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => "—".into(),
    }
}
fn table(id: &str, title: &str, note: &str, headers: &[&str], rows: Vec<String>) -> String {
    let heads = headers
        .iter()
        .map(|h| format!("<th scope='col'>{h}</th>"))
        .collect::<String>();
    let body = if rows.is_empty() {
        format!(
            "<tr><td colspan=\"{}\">{}</td></tr>",
            headers.len(),
            if id == "rn-sync" {
                "未接入规则账本 · 实际版本未知"
            } else {
                "暂无记录"
            }
        )
    } else {
        rows.concat()
    };
    format!("<article class=\"rn\" id=\"{id}\"><h3>{title}</h3><p>{}</p><div class=\"rn-scroll\" role=\"region\" aria-label=\"{title}\" tabindex=\"0\"><table><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div></article>",ui::escape(note))
}
fn cells(values: &[String]) -> String {
    values
        .iter()
        .map(|s| format!("<td>{}</td>", ui::escape(s)))
        .collect()
}
pub fn receipt_panel(rows: &[Value]) -> Result<String> {
    let mut body = Vec::new();
    for r in rows {
        let tone = if r["reason"] == "验证通过" {
            "ok"
        } else {
            "warn"
        };
        let mut values = ["expected", "received", "loaded", "verified"]
            .map(|k| {
                r[k].as_i64()
                    .map_or_else(|| "未知".into(), |n| format!("v{n}"))
            })
            .to_vec();
        let mut tasks = Vec::new();
        for t in list(&r["tasks"])? {
            let name = string(t)?;
            tasks.push(
                r["progress"][name]
                    .as_str()
                    .map_or_else(|| name.into(), |s| format!("{name} · {s}")),
            );
        }
        values.extend([
            if tasks.is_empty() {
                "—".into()
            } else {
                tasks.join("、")
            },
            time(&r["last_seen"]),
            label(&r["next"]),
        ]);
        body.push(format!(
            "<tr><td>{} / {}</td><td class=\"{tone}\">{}</td>{}</tr>",
            ui::escape(string(&r["project"])?),
            ui::escape(string(&r["endpoint"])?),
            ui::escape(string(&r["reason"])?),
            cells(&values)
        ));
    }
    Ok(table(
        "rn-sync",
        "规则同步回执",
        "只读 · 页面刷新不代表执行端生效。",
        &[
            "项目 / 执行端",
            "状态",
            "期望",
            "送达",
            "已加载",
            "已验证",
            "任务",
            "最后回执",
            "下一步",
        ],
        body,
    ))
}
pub fn health_panel(health: &[Value]) -> String {
    let mut rows = Vec::new();
    for r in health {
        let (reason, advice) = health::labels(r["reason"].as_str().unwrap_or(""));
        let mut note = advice.to_owned();
        if let Some(what) = r["approval"].as_str() {
            let at = r.get("remind").unwrap_or(&r["next"]);
            let next = if at.as_i64() > r["checked"].as_i64() {
                "下次提醒"
            } else {
                "提醒已到期"
            };
            note.push_str(&format!(" · {what} · {next} {}", time(at)));
        }
        let source = if r["direct_loop"] == true {
            "独立读取"
        } else {
            "随采集"
        };
        let data = cells(&[
            label(&r["worker"]),
            reason.into(),
            time(&r["collected"]),
            format!("{} · {source}", time(&r["loop_step"])),
            time(&r["executor"]),
            time(&r["progress"]),
            if r["alert"] == true {
                "告警".into()
            } else {
                "观察".into()
            },
            time(&r["next"]),
            note,
        ]);
        rows.push(format!("<tr>{data}</tr>"));
    }
    table(
        "rn-health",
        "独立巡检",
        "页面变化不代表任务进展。只读，不自动终止。",
        &[
            "机器",
            "判断",
            "采集",
            "主循环",
            "执行端",
            "进展",
            "告警",
            "下次检查",
            "建议",
        ],
        rows,
    )
}
pub fn shadow_panel(view: &Value) -> Result<String> {
    let mut rows = Vec::new();
    for r in list(&view["choices"])? {
        let mut reasons = Vec::new();
        if let Some(s) = r["reason"].as_str() {
            reasons.push(s.into());
        }
        if let Some(at) = r.get("decided") {
            reasons.push(format!("排队采集 {}", time(at)));
        }
        for (k, v) in r["reasons"].as_object().into_iter().flatten() {
            reasons.push(format!("{k}：{}", label(v)));
        }
        let page = r["page"]
            .as_array()
            .into_iter()
            .flatten()
            .map(label)
            .collect::<Vec<_>>()
            .join("、");
        let choice = if truth(&r["suggested"]) {
            &r["suggested"]
        } else {
            &r["reserved"]
        };
        let data = cells(&[
            format!("{} / {}", label(&r["repo"]), label(&r["job"])),
            page,
            label(&r["current"]),
            label(choice),
            label(&r["actual"]),
            label(&r["generation"]),
            reasons.join("；"),
        ]);
        rows.push(format!("<tr>{data}</tr>"));
    }
    let prefix = if view["state"] == "observed" {
        "只读模拟，不派单"
    } else {
        "数据未知，暂停建议"
    };
    let note = format!(
        "{prefix} · {} · {}",
        view["source"].as_str().unwrap_or("无来源"),
        time(&view["at"])
    );
    Ok(table(
        "rn-shadow",
        "调度对照",
        &note,
        &[
            "作业",
            "页面",
            "原选择器",
            "建议",
            "接单回执",
            "预留代次",
            "依据",
        ],
        rows,
    ))
}
pub fn run_panel(records: &[Value]) -> String {
    let mut rows = Vec::new();
    for r in records {
        let mut job = ui::escape(&format!(
            "{} / {} · 尝试 {} / 代次 {}",
            label(&r["project"]),
            label(&r["job"]),
            label(&r["attempt"]),
            label(&r["generation"])
        ));
        if let Some(url) = r["url"].as_str().filter(|s| execution::evidence_link(s)) {
            job = format!("<a href=\"{}\">{job}</a>", ui::escape(url));
        }
        let hold = if r["released"].is_null() {
            "保留"
        } else if truth(&r["exit_proof"]) {
            "已释放"
        } else {
            "已释放（退出凭据未知）"
        };
        let terminal = if execution::terminal(&r["state"]) {
            label(&r["state"])
        } else {
            "未核实".into()
        };
        let data = cells(&[
            label(&r["worker"]),
            time(&r["queued"]),
            time(&r["eta"]),
            label(&r["state"]),
            time(&r["observed"]),
            terminal,
            hold.into(),
        ]);
        rows.push(format!("<tr><td>{job}</td>{data}</tr>"));
    }
    table(
        "rn-runs",
        "执行与回收",
        "只读 · 取消请求不代表资源已释放。",
        &[
            "作业",
            "机器",
            "排队",
            "预计结束",
            "最近状态",
            "证据时间",
            "终态",
            "占位",
        ],
        rows,
    )
}
