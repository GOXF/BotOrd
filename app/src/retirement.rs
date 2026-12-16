//! Read-only W24 coverage: unknown clients or any recent call keep the old entry.
use crate::*;
use actions::Action;
use cutover::{Pilot, DAY};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};
const PUBLIC_ROUTES: &str = "eefe27cad7d3f1e9ad2a6c0b9ce63d0df8aa429eca26843ca0faeb0c45b531e8";
const CLIENTS: [&str; 2] = ["downstream", "dormant"];
const CHANNELS: [&str; 8] = [
    "page",
    "browser",
    "callback",
    "command",
    "timer",
    "service",
    "downstream",
    "dormant",
];
pub fn inventory() -> Result<Value> {
    let entries = parse_json(include_bytes!("../../compat/routes-199.json"))?;
    public(&entries)?;
    Ok(entries)
}
fn public(entries: &Value) -> Result<Value> {
    let mut routes = json!({});
    let mut hashes = json!({});
    for (k, r) in object(entries)? {
        if CLIENTS.contains(&string(&r["channel"])?) {
            continue;
        }
        hashes[k] = json!([
            r["channel"],
            r["group"],
            r["minimum"],
            r["restore"],
            r["source"]
        ]);
        routes[k] = r.clone();
    }
    require(digest(&hashes) == PUBLIC_ROUTES)?;
    Ok(routes)
}
fn named(v: &Value) -> bool {
    v.as_str().is_some_and(|s| !s.trim().is_empty())
}
fn positive(v: &Value) -> Option<i64> {
    v.as_i64().filter(|n| *n > 0)
}
fn valid_client(key: &str, info: &Value, period: &Value) -> bool {
    !key.trim().is_empty()
        && positive(period).is_some()
        && named(&info["owner"])
        && named(&info["restore"])
}
pub fn register_clients(entries: &Value, clients: &Value) -> Result<Value> {
    let mut scoped = public(entries)?;
    keys(clients, &CLIENTS, &[])?;
    for channel in CLIENTS {
        let rows = object(&clients[channel])?;
        require(!rows.is_empty())?;
        for (k, info) in rows {
            require(valid_client(k, info, &info["period"]))?;
            scoped[format!("{channel}:{k}")] = json!({"channel":channel,"group":"all","minimum":info["period"],"owner":info["owner"],"restore":info["restore"]});
        }
    }
    Ok(scoped)
}
fn landing(name: &str, row: &Value) -> bool {
    let route = name.strip_prefix("page:#").unwrap_or(name);
    if matches!(route, "reflect" | "expiry" | "ag-reflect" | "ag-expiry") {
        return row["section"] == "home"
            && row["panel"] == format!("ag-{}", route.trim_start_matches("ag-"));
    }
    if route == "direction" {
        return row["section"] == "tasks" && row["panel"] == "direction";
    }
    if let Some(label) = route
        .strip_prefix("workflow [")
        .and_then(|s| s.strip_suffix(']'))
    {
        return row["section"] == "workflow" && row["panel"] == label;
    }
    row["section"] == route
}
fn window(data: &Value, at: i64, longest: i64) -> (bool, bool) {
    let Some(segments) = data.as_array() else {
        return (false, false);
    };
    let (mut cursor, mut complete, mut used) = (at, true, false);
    let mut seen = BTreeSet::new();
    for segment in segments.iter().rev() {
        let Some((start, stop)) = segment["start"]
            .as_i64()
            .zip(segment["stop"].as_i64())
            .filter(|(a, b)| *a >= 0 && a < b && *b <= at)
        else {
            complete = false;
            continue;
        };
        if stop <= at - longest {
            if stop > cursor {
                complete = false;
            }
            continue;
        }
        let calls = segment["calls"].as_i64();
        used |= calls.is_some_and(|n| n > 0);
        if stop != cursor
            || calls.is_none_or(|n| n < 0)
            || segment["complete"] != true
            || !segment["proof"]
                .as_str()
                .is_some_and(|s| !s.is_empty() && s.trim() == s && seen.insert(s))
        {
            complete = false;
        }
        cursor = start;
    }
    (complete && cursor <= at - longest, used)
}
pub fn entry_report(
    entries: &Value,
    at: Option<i64>,
    history: &Value,
    floor: i64,
) -> Result<Value> {
    let entries = object(entries)?;
    let history = object(history)?;
    require(at.is_none_or(|n| n > 0))?;
    let mut gaps = BTreeMap::<&str, usize>::new();
    let mut longest = (30 * DAY).max(floor);
    let mut used = 0;
    let channels = entries
        .values()
        .map(|r| string(&r["channel"]))
        .collect::<Result<BTreeSet<_>>>()?;
    require(
        CHANNELS[..6].iter().all(|k| channels.contains(k))
            && channels.iter().all(|k| CHANNELS.contains(k)),
    )?;
    let mut unknown = CLIENTS
        .into_iter()
        .filter(|c| !channels.contains(c))
        .collect::<BTreeSet<_>>();
    let mut unmatched = BTreeSet::new();
    for (name, row) in history
        .iter()
        .filter(|(name, _)| !entries.contains_key(*name))
    {
        *gaps.entry("G3").or_default() += 1;
        if let Some((channel, _)) = name
            .split_once(':')
            .filter(|(c, s)| CHANNELS.contains(c) && !s.trim().is_empty())
        {
            unmatched.insert(name);
            if CLIENTS.contains(&channel) {
                unknown.insert(channel);
            }
            if let Some(period) = positive(&row["period"]) {
                longest = longest.max(period);
            } else {
                *gaps.entry("G2").or_default() += 1;
            }
        }
    }
    for (name, entry) in entries {
        let channel = string(&entry["channel"])?;
        if entry["unregistered"] == true {
            unknown.insert(channel);
            continue;
        }
        let minimum = &entry["minimum"];
        if CLIENTS.contains(&channel)
            && !valid_client(name.split_once(':').map_or("", |v| v.1), entry, minimum)
        {
            *gaps.entry("G6").or_default() += 1;
        }
        if let Some(period) = minimum.as_i64() {
            longest = longest.max(period);
        }
        let Some(row) = history.get(name).filter(|v| v.is_object()) else {
            *gaps.entry("G2").or_default() += 1;
            *gaps.entry("G3").or_default() += 1;
            continue;
        };
        if !named(&row["owner"]) || truth(&entry["owner"]) && entry["owner"] != row["owner"] {
            *gaps.entry("G1").or_default() += 1;
        }
        if let Some(period) = positive(&row["period"])
            .filter(|n| minimum.is_null() || minimum.as_i64().is_some_and(|m| *n >= m))
        {
            longest = longest.max(period);
        } else {
            *gaps.entry("G2").or_default() += 1;
        }
        if !named(&row["recovery_proof"]) || row["restore"] != entry["restore"] {
            *gaps.entry("G4").or_default() += 1;
        }
        if channel == "page" && !landing(name, row) {
            *gaps.entry("G5").or_default() += 1;
        }
        if (channel == "timer"
            || acceptance::DAEMONS
                .iter()
                .any(|base| name == &format!("service:{base}.service")))
            && row["active"] != true
        {
            *gaps.entry("G7").or_default() += 1;
        }
    }
    if !unknown.is_empty() {
        *gaps.entry("G6").or_default() += unknown.len();
    }
    for (name, row) in history {
        if !row.is_object() {
            continue;
        }
        if unmatched.contains(name) {
            if let Some(at) = at {
                used += usize::from(window(&row["intervals"], at, longest).1);
            }
            continue;
        }
        if entries.get(name).is_none_or(|e| e["unregistered"] == true) {
            continue;
        }
        let Some(at) = at else {
            *gaps.entry("G3").or_default() += 1;
            continue;
        };
        let (covered, called) = window(&row["intervals"], at, longest);
        if row["complete"] != true || !covered {
            *gaps.entry("G3").or_default() += 1;
        }
        used += usize::from(called);
    }
    let seconds = at
        .filter(|_| !gaps.contains_key("G2") && !gaps.contains_key("G6"))
        .map(|_| longest);
    Ok(
        json!({"approved":false,"entries":entries.len()+unmatched.len(),"gaps":gaps,"used":at.map(|_|used),"seconds":seconds}),
    )
}
pub fn diagnostics(data: &Value) -> Result<Value> {
    keys(data, &["entries", "clients", "history", "at"], &[])?;
    let public = public(&data["entries"])?;
    let at = if data["at"].is_null() {
        None
    } else {
        Some(num(&data["at"])?)
    };
    let (entries, floor) = match register_clients(&public, &data["clients"]) {
        Ok(entries) => (entries, 0),
        Err(_) => {
            let floor = CLIENTS
                .iter()
                .filter_map(|k| data["clients"][k].as_object())
                .flat_map(|m| m.values())
                .filter_map(|v| positive(&v["period"]))
                .max()
                .unwrap_or(0);
            (public, floor)
        }
    };
    entry_report(&entries, at, &data["history"], floor)
}
pub struct Review<'a> {
    pub pilot: &'a Pilot<'a>,
    pub entries: &'a Value,
    pub observe: &'a dyn Fn(&str) -> Result<Value>,
}
impl Review<'_> {
    pub fn request(&self, name: &str, week_ticket: &str) -> Result<Action> {
        let plan = self.pilot.state()?.plan;
        public(self.entries)?;
        let entries = object(self.entries)?;
        let entry = entries.get(name).ok_or(Error::Invalid)?;
        require(entries.values().all(|row| {
            !CLIENTS.contains(&row["channel"].as_str().unwrap_or("")) || row["group"] == "all"
        }))?;
        let week = self.pilot.signoff()?;
        require(self.pilot.permitted(&plan.owner, week_ticket, &week)?)?;
        let scope = digest(&json!([plan, self.entries]));
        let sample = (self.observe)(&scope)?;
        let now = self.pilot.auth.clock();
        let at = observed(&sample["at"], now).ok_or(Error::Invalid)?;
        let history = &sample["history"];
        require(
            sample["mode"] == "observed"
                && sample["scope"] == scope
                && sample["complete"] == true
                && now - at <= 60
                && object(history)?.keys().eq(entries.keys()),
        )?;
        let mut related = json!({});
        let mut selected = json!({});
        for (k, v) in entries {
            if entry["group"] == "all" || v["group"] == "all" || v["group"] == entry["group"] {
                related[k] = v.clone();
                selected[k] = history[k].clone();
            }
        }
        let report = entry_report(&related, Some(at), &selected, 0)?;
        require(!truth(&report["gaps"]) && report["used"] == 0)?;
        let detail = json!({"scope":scope,"evidence":digest(&sample),"owner":history[name]["owner"],"recover":entry["restore"],"period":num(&report["seconds"])?,"week":digest(&json!(week.detail))});
        Action::new(
            &plan.project,
            "retire",
            name,
            &digest(&detail),
            &detail.to_string(),
        )
    }
    pub fn decide(&self, name: &str, week_ticket: &str, approval: &str) -> Value {
        let review = || -> Result<Value> {
            let action = self.request(name, week_ticket)?;
            let detail = parse_json(action.detail.as_bytes())?;
            require(
                !approval.is_empty()
                    && approval != week_ticket
                    && self
                        .pilot
                        .permitted(string(&detail["owner"])?, approval, &action)?
                    && self.request(name, week_ticket)? == action,
            )?;
            Ok(
                json!({"entry":name,"recommendation":"eligible for controlled retirement","proof":action.version}),
            )
        };
        review().unwrap_or_else(|_|json!({"entry":name,"recommendation":"keep","reason":"incomplete or unapproved evidence"}))
    }
}
