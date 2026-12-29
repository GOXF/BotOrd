//! Native application and the offline workflow adapters. No interpreter, child core or external service.
pub mod ability;
pub mod access;
pub mod actions;
pub mod agent;
pub mod book;
pub mod cli;
pub mod demo;
pub mod desk;
pub mod execution;
pub mod gap;
pub mod handoff;
pub mod health;
pub mod mcp;
pub mod notes;
pub mod notifications;
pub mod onboarding;
pub mod overview;
pub mod plan;
pub mod reflection;
pub mod releases;
pub mod reminders;
pub mod rows;
pub mod rules;
pub mod sched;
pub mod scheduling;
pub mod server;
pub mod sources;
pub mod store;
pub mod ui;
pub mod work;
pub fn truth(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::String(s) => !s.is_empty(),
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}
pub fn observed(v: &Value, now: i64) -> Option<i64> {
    v.as_i64().filter(|t| (0..=now).contains(t))
}
pub fn decide(request: &Value) -> Result<Value> {
    let result = botord_core::line(&request.to_string());
    require(result.get("error").is_none())?;
    Ok(result)
}
pub mod acceptance;
pub mod ci;
pub mod claim;
pub mod compat;
pub mod console;
pub mod cutover;
pub mod knowledge;
pub mod legacy;
pub mod merge_review;
pub mod privacy;
pub mod repair;
pub mod retirement;
pub mod routing;
pub mod rule_preview;
pub mod shared;
mod strict;
pub mod vault;
pub mod writeback;
pub use strict::parse_json;

use jiff::{
    civil::{Date, DateTime},
    tz::TimeZone,
    Timestamp, Zoned,
};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;

pub const PROJECT: &str = "本机";
pub const ZONE: &str = "Asia/Shanghai";
pub const ZONES: [&str; 6] = [
    ZONE,
    "Asia/Tokyo",
    "Europe/London",
    "America/New_York",
    "America/Los_Angeles",
    "UTC",
];
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug, Error)]
pub enum Error {
    #[error("请检查任务内容、日期、分组或提醒时间。")]
    Invalid,
    #[error("任务重名或已完成，请核对原任务。")]
    Review,
    #[error("其他窗口已保存，请先复制改动，再刷新核对。")]
    Stale,
    #[error("{0}")]
    Message(&'static str),
    #[error("本机账本读取失败，未重建或清空。")]
    Damaged,
    #[error("无法安全访问本机文件。")]
    Io(#[from] std::io::Error),
    #[error("本机写入失败，请检查磁盘和程序，原记录保留。")]
    Db(#[from] rusqlite::Error),
    #[error("内容格式有误。")]
    Json(#[from] serde_json::Error),
    #[error("时间超出范围。")]
    Time(#[from] jiff::Error),
    #[error("无法生成本机随机标识。")]
    Random,
}

pub fn require(ok: bool) -> Result<()> {
    ok.then_some(()).ok_or(Error::Invalid)
}
pub fn object(v: &Value) -> Result<&Map<String, Value>> {
    v.as_object().ok_or(Error::Invalid)
}
pub fn list(v: &Value) -> Result<&Vec<Value>> {
    v.as_array().ok_or(Error::Invalid)
}
pub fn string(v: &Value) -> Result<&str> {
    v.as_str().ok_or(Error::Invalid)
}
pub fn num(v: &Value) -> Result<i64> {
    v.as_i64().ok_or(Error::Invalid)
}
pub fn range(v: &Value, min: i64, max: i64) -> Result<i64> {
    let n = num(v)?;
    require((min..=max).contains(&n))?;
    Ok(n)
}
pub fn keys(v: &Value, required: &[&str], optional: &[&str]) -> Result<()> {
    let m = object(v)?;
    require(
        required.iter().all(|k| m.contains_key(*k))
            && m.keys()
                .all(|k| required.contains(&k.as_str()) || optional.contains(&k.as_str())),
    )
}
pub fn text(v: &Value, max: usize) -> Result<&str> {
    let s = string(v)?;
    require(!s.trim().is_empty() && !s.contains('\0') && s.chars().count() <= max)?;
    Ok(s.trim())
}
pub fn day(v: &Value) -> Result<&str> {
    let s = string(v)?;
    if !s.is_empty() {
        require(
            s.len() == 10
                && s.parse::<Date>()
                    .is_ok_and(|d| d.year() > 0 && d.to_string() == s),
        )?;
    }
    Ok(s)
}
pub fn minute(v: &Value) -> Result<&str> {
    let s = string(v)?;
    require(
        s.len() == 16
            && s.parse::<DateTime>()
                .is_ok_and(|d| d.year() > 0 && d.strftime("%Y-%m-%dT%H:%M").to_string() == s),
    )?;
    Ok(s)
}
pub fn local(at: i64) -> Result<Zoned> {
    Ok(Timestamp::from_second(at)?.to_zoned(TimeZone::get(ZONE)?))
}
pub fn stamp(at: i64) -> Result<String> {
    Ok(local(at)?.strftime("%Y-%m-%d %H:%M").to_string())
}
pub fn sha(data: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(data))
}
fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut hex = String::with_capacity(2 * bytes.len());
    for byte in bytes {
        write!(hex, "{byte:02x}").expect("writing to String");
    }
    hex
}
pub fn digest(value: &Value) -> String {
    sha(value.to_string())
}
// Accept the old settings during upgrades, but never silently override conflicting values.
pub(crate) fn config_value(key: &str) -> Result<Option<std::ffi::OsString>> {
    let value =
        |prefix: &str| std::env::var_os(format!("{prefix}_{key}")).filter(|v| !v.is_empty());
    let (current, legacy) = (value("BOTORD"), value("RUNNORM"));
    if current.is_some() && legacy.is_some() && current != legacy {
        return Err(Error::Message("新旧配置不一致，请仅保留一套设置。"));
    }
    Ok(current.or(legacy))
}
pub fn random<const N: usize>() -> Result<[u8; N]> {
    let mut bytes = [0; N];
    getrandom::fill(&mut bytes).map_err(|_| Error::Random)?;
    Ok(bytes)
}
pub fn id() -> Result<String> {
    let mut bytes = random::<16>()?;
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    Ok(format!("{:032x}", u128::from_be_bytes(bytes)))
}
