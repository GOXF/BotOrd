//! Compile the BotOrd workbench into the executable. Never load a live host template.
use crate::*;
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::json;
use std::collections::BTreeSet;

pub const TRIAL_ID: &str = "62fbac7a8656a6e5d631bb89a6cd25ec1cada21d826f7ff9b9c43088b9db3e4f";
pub const STYLE_ID: &str = "7ec9ec634515140cf234949a37f80133d15275d98587544e37234b4236e81c36";
const SOURCE: &str = include_str!("../ui/sections.html");
const OPENING: &str = include_str!("../../templates/OPENING.md");
const SHORT: &str = include_str!("../../templates/OPENING-SHORT.md");

pub fn escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}
fn sections(body: &str) -> Result<String> {
    let mut page = body.to_owned();
    for name in [
        "sites", "overview", "cloud", "local", "projects", "repos", "kb", "backups", "daily",
        "hotspots", "vault",
    ] {
        let tag = format!("<section id=\"{name}\">");
        let (_, after) = SOURCE.split_once(&tag).ok_or(Error::Damaged)?;
        let (inner, _) = after.split_once("</section>").ok_or(Error::Damaged)?;
        let section = format!("{tag}{inner}</section>");
        require(!section.contains("@@") && !section.contains(" href=\"http"))?;
        page = page.replace(&format!("@@SECTION:{name}@@"), &section);
    }
    Ok(page)
}
fn theme() -> Result<String> {
    let css = include_str!("../ui/pulse.css")
        .replace(
            "@@INTER@@",
            &STANDARD.encode(include_bytes!("../../compat/pulse/fonts/inter.woff2")),
        )
        .replace(
            "@@SPACE@@",
            &STANDARD.encode(include_bytes!("../../compat/pulse/fonts/space.woff2")),
        );
    if sha(&css) != STYLE_ID {
        return Err(Error::Damaged);
    }
    Ok(css)
}
fn materials() -> Result<String> {
    let entries = sources::historical()?;
    let items = object(&entries)?;
    let mut cards = String::new();
    for (slug, item) in items {
        let title = escape(string(&item["title"])?);
        let kind = escape(string(&item["type"])?);
        let path = escape(string(&item["file"])?);
        let tags = list(&item["tags"])?
            .iter()
            .map(|v| string(v).map(escape))
            .collect::<Result<Vec<_>>>()?
            .join("、");
        let key = escape(slug);
        let license = escape(string(&item["license"])?);
        let license = if license.is_empty() {
            String::new()
        } else {
            format!("<dt>许可</dt><dd>{license}</dd>")
        };
        cards.push_str(&format!(r#"<details class="rm" data-ref="{key}"><summary><span class="rmn" style="overflow-wrap:anywhere">{title}</span>
<span class="rmf">{kind}</span></summary><dl><dt>标签</dt><dd>{tags}</dd>
<dt>项目文件</dt><dd><code style="overflow-wrap:anywhere">{path}</code></dd>{license}</dl></details>"#));
    }
    Ok(include_str!("../ui/materials.html")
        .replace("@@COUNT@@", &items.len().to_string())
        .replace("@@CARDS@@", &cards))
}
fn surface(template: &str) -> Result<String> {
    Ok(sections(template)?
        .replace("@@THEME@@", &theme()?)
        .replace("@@SHORT@@", &escape(SHORT.trim()))
        .replace("@@OPENING@@", &escape(OPENING.trim()))
        .replace("@@MATERIALS@@", &materials()?))
}
fn notices() -> String {
    include_str!("../../botord/notifications.html")
        .replace("@@EVENTS@@",r#"{"task": "任务提醒", "progress": "进度汇报", "expiry": "续费到期", "reflect": "自问提醒", "pr": "PR 动态", "ci": "CI 状态"}"#)
        .replace("@@CHANNELS@@",r#"{"default": "沿用原通道", "wx": "微信机器人", "ntfy": "ntfy", "sct": "Server酱", "off": "关闭"}"#)
        .replace("@@REQUEST@@","fetch('__tasks/notifications',cfg ? {method:'POST',headers:{'Content-Type':'application/json'},\n         body:JSON.stringify(cfg)} : {cache:'no-store'})")
        .replace("@@EXAMPLE@@","null").replace("项目设置","本机偏好")
        .replace("结束后仅发送仍有效且获准的通知。","本机不推送，不隐藏日程。")
        .replace("沿用原通道会保留原发送顺序；指定渠道不可用时不转发。","只保存偏好，不接通渠道，不发送。")
}
pub fn template() -> Result<String> {
    let html = surface(include_str!("../ui/local.html"))?
        .replace("@@LOCAL@@", include_str!("../../botord/local.js"))
        .replace("@@LOCAL_PLAN@@", include_str!("../../botord/local_plan.js"))
        .replace("@@NOTICES@@", &notices());
    require(html.matches("@@SNAPSHOT@@").count() == 1)?;
    Ok(html)
}
/// The seven-centre workbench, the main page; the original page moves to `classic`. Same ledger, same APIs.
pub fn console() -> Result<String> {
    let html = include_str!("../ui/console.html").replace(
        "@@OVERVIEW@@",
        concat!(
            include_str!("../ui/overview.js"),
            include_str!("../ui/overview2.js"),
            include_str!("../ui/centers.js"),
            include_str!("../ui/sched.js"),
            include_str!("../ui/ability.js")
        ),
    );
    require(html.matches("@@SNAPSHOT@@").count() == 1 && html.matches("@@").count() == 2)?;
    Ok(html)
}
pub fn render(template: &str, snapshot: &Value, now: i64) -> Result<String> {
    let date = local(now)?;
    Ok(template
        .replace("@@TIME@@", &date.strftime("%Y-%m-%d %H:%M").to_string())
        .replace("@@DAY@@", &date.date().to_string())
        .replace(
            "@@SNAPSHOT@@",
            &snapshot.to_string().replace('<', r"\u003c"),
        ))
}
pub fn preview() -> Result<String> {
    surface(include_str!("../ui/preview.html"))
}
pub fn trial() -> Result<String> {
    let board = sections(include_str!("../ui/trial-board.html"))?;
    let sheet = include_str!("../../botord/trial.html").replace("@@DASHBOARD@@", &escape(&board));
    if sha(&sheet) != TRIAL_ID {
        return Err(Error::Message(
            "独立盲测卷已变化，请先复核新卷，不得混用旧答卷",
        ));
    }
    Ok(sheet.replace("@@PAGE@@", TRIAL_ID))
}
pub fn grade(result: &Value, page: &str) -> Result<Value> {
    keys(result, &["page", "answers"], &[])?;
    let answers = list(&result["answers"])?;
    require(page == TRIAL_ID && result["page"] == page && answers.len() == 10)?;
    let mut seen = BTreeSet::new();
    let mut passed = 0;
    for row in answers {
        let cols = list(row)?;
        require(cols.len() == 5)?;
        let task = range(&cols[0], 0, 9)?;
        require(seen.insert(task))?;
        let clicks = range(&cols[2], 0, i64::MAX)?;
        if cols[3].is_null() && cols[4].is_null() && (cols[1].is_null() || num(&cols[1])? >= 0) {
            continue;
        }
        let ms = range(&cols[1], 0, i64::MAX)?;
        let wait = range(&cols[3], 0, 9)?;
        let proof = range(&cols[4], 0, 9)?;
        require(clicks >= 1)?;
        passed += i32::from(ms <= 10000 && clicks <= 2 && task == wait && task == proof);
    }
    Ok(json!({"passed":passed,"threshold":passed>=9,"independent_review":"required"}))
}
