// Operator-only tests are gated on the `ops` feature; slim builds keep the shared helpers.
#![cfg_attr(not(feature = "ops"), allow(dead_code, unused_imports))]
//! Synthetic contracts for isolated ports. No CLI for vault access or write approval.
use runnorm::actions::{Action, Authority, Port};
use runnorm::*;
use serde_json::{json, Value};
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
};
mod common;
use common::Scratch;
const NOW: i64 = 1_767_403_800;
struct Host {
    now: Cell<i64>,
    tickets: RefCell<BTreeMap<String, Value>>,
    revoked: Cell<bool>,
}
#[cfg(feature = "ops")]
impl Host {
    fn new() -> Self {
        Self {
            now: Cell::new(NOW),
            tickets: RefCell::new(BTreeMap::new()),
            revoked: Cell::new(false),
        }
    }
    fn approve(&self, ticket: &str, actor: &str, action: &Action) {
        let mut r = action.expected(actor);
        r["expires"] = json!(self.now.get() + 90 * cutover::DAY);
        self.tickets.borrow_mut().insert(ticket.into(), r);
    }
}
impl Authority for Host {
    fn clock(&self) -> i64 {
        self.now.get()
    }
    fn allowed(&self, actor: &str, p: &str, kind: &str) -> bool {
        p == "p"
            && !self.revoked.get()
            && matches!(
                (actor, kind),
                (
                    "owner",
                    "read" | "cutover" | "notify" | "repair" | "publish_rule"
                ) | ("reviewer", "review" | "acceptance")
                    | ("issuer", "grant")
                    | ("consumer" | "other", "receive")
                    | ("catalog", "catalog")
                    | ("writer", "rotate" | "write")
            )
    }
    fn approval(&self, ticket: &str) -> Option<Value> {
        self.tickets.borrow().get(ticket).cloned()
    }
}
#[derive(Default)]
struct Sink(usize);
impl Port for Sink {
    fn apply(&mut self, key: &str, _: &Action) -> Result<Value> {
        self.0 += 1;
        Ok(json!({"key":key,"state":"confirmed","proof":"fixture"}))
    }
    fn lookup(&mut self, key: &str) -> Result<Value> {
        Ok(json!({"key":key,"state":"absent"}))
    }
}
#[cfg(feature = "ops")]
#[derive(Default)]
struct FakeVault {
    row: RefCell<Option<vault::Item>>,
    value: RefCell<Vec<u8>>,
    changed: Cell<bool>,
}
#[cfg(feature = "ops")]
impl vault::Backend for FakeVault {
    fn metadata(&self, _: &str) -> vault::Outcome<Vec<vault::Item>> {
        Ok(self.row.borrow().clone().into_iter().collect())
    }
    fn store(
        &self,
        _: &str,
        name: &str,
        value: &[u8],
        old: Option<&vault::Item>,
    ) -> vault::Outcome<()> {
        if self.row.borrow().as_ref() != old {
            return Err(vault::Failure::Drift);
        }
        self.row.replace(Some(vault::Item {
            id: "fixture".into(),
            name: name.into(),
            kind: 1,
            revision: if old.is_some() { "r2" } else { "r1" }.into(),
            attachments: vec![("A".into(), "example.bin".into())],
        }));
        self.value.replace(value.to_vec());
        Ok(())
    }
    fn read(&self, _: &str, _: &vault::Item, attachment: Option<&str>) -> vault::Outcome<Vec<u8>> {
        if self.changed.get() {
            self.row.borrow_mut().as_mut().unwrap().revision = "changed".into();
        }
        if attachment == Some("A") {
            Ok(vec![4, 3, 2, 1])
        } else {
            Ok(self.value.borrow().clone())
        }
    }
}
#[cfg(feature = "ops")]
#[test]
fn catalog_redacts_and_redemption_binds_actor_revision_attachment_and_time() -> Result<()> {
    use vault::{Delivery, Failure::*, Vault};
    let db = store::memory()?;
    db.execute_batch(vault::SCHEMA)?;
    let host = Host::new();
    let backend = FakeVault::default();
    let v = Vault {
        db: &db,
        auth: &host,
        backend: &backend,
        project: "p",
    };
    let name = "p/demo.invalid/test";
    let data = random::<24>()?;
    assert_eq!(
        v.write("consumer", "demo.invalid", "test", &data),
        Err(Denied)
    );
    v.write("writer", "https://www.demo.invalid:443/x", "test", &data)
        .unwrap();
    assert_eq!(
        v.write("writer", "demo.invalid", "test", &data),
        Err(Exists)
    );
    let catalog = v.catalog("catalog", None).unwrap();
    assert!(!catalog.to_string().contains("demo.invalid"));
    assert_eq!(v.catalog("catalog", Some("old")), Err(Drift));
    let mut d = Delivery {
        name,
        issuer: "issuer",
        recipient: "consumer",
        attachment: None,
    };
    assert_eq!(v.grant(&d, 301), Err(Usage));
    let token = v.grant(&d, 300).unwrap();
    assert_ne!(
        db.query_row("SELECT token FROM deliveries", [], |r| r
            .get::<_, String>(0))?,
        token
    );
    d.recipient = "other";
    assert_eq!(v.receive(&d, &token), Err(Missing));
    d.recipient = "consumer";
    host.revoked.set(true);
    assert_eq!(v.receive(&d, &token), Err(Denied));
    host.revoked.set(false);
    assert_eq!(v.receive(&d, &token).unwrap(), data);
    assert_eq!(v.receive(&d, &token), Err(Missing));
    let token = v.grant(&d, 300).unwrap();
    host.now.set(NOW + 300);
    assert_eq!(v.receive(&d, &token), Err(Missing));
    let token = v.grant(&d, 300).unwrap();
    v.rotate("writer", name, string(&catalog[0][3])?).unwrap();
    assert_eq!(
        v.rotate("writer", name, string(&catalog[0][3])?),
        Err(Drift)
    );
    assert_eq!(v.receive(&d, &token), Err(Missing));
    d.attachment = Some("example.bin");
    let token = v.grant(&d, 300).unwrap();
    backend.changed.set(true);
    assert_eq!(v.receive(&d, &token), Err(Missing));
    assert_eq!(
        db.query_row(
            "SELECT count(*) FROM deliveries WHERE spent IS NOT NULL",
            [],
            |r| r.get::<_, usize>(0)
        )?,
        1
    );
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn repair_reproduces_confines_and_stops_on_recurrence() -> Result<()> {
    let db = store::memory()?;
    db.execute_batch(actions::SCHEMA)?;
    db.execute_batch(repair::SCHEMA)?;
    let host = Host::new();
    let mut port = Sink::default();
    let r = repair::Repairs {
        db: &db,
        project: "p",
        auth: &host,
    };
    let path = "src/selector.rs";
    assert!(r
        .failure("bad", "../other", "fault", "proof", "owner")
        .is_err());
    let f = |event| r.failure(event, path, "fault", "proof", "owner");
    let sig = f("1")?;
    assert_eq!(f("1")?, sig);
    let source = "if known { allow() }\n";
    let probe = |s: &str| {
        if s == source {
            sig.clone()
        } else {
            "pass".into()
        }
    };
    assert!(r.draft(&sig, source, "known", "valid", probe).is_err());
    f("2")?;
    let draft = r.draft(&sig, source, "known", "valid", probe)?.unwrap();
    assert_eq!(draft.patch().matches("@@").count(), 2);
    assert!(r.review(&sig, &draft, "owner", probe).is_err());
    assert!(r.review(&sig, &draft, "reviewer", probe)?);
    let base = |_: &str, _: &str| Ok(digest(&json!(source)));
    assert_eq!(r.authorize(&sig, &draft, "bad", &mut port, base)?, "denied");
    host.approve("checked", "owner", &draft.action("p")?);
    assert_eq!(
        r.authorize(&sig, &draft, "checked", &mut port, base)?,
        "confirmed"
    );
    f("3")?;
    assert_eq!(r.record(&sig)?["state"], "recurrence");
    assert_eq!(
        r.authorize(&sig, &draft, "checked", &mut port, base)?,
        "stopped"
    );
    assert_eq!(port.0, 1);
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn explicit_activation_comparable_opportunities_and_independent_publication() -> Result<()> {
    let leads =
        knowledge::candidates("## 2026-01-01 合成记录\n- [x] 示例 → 规则：WORKFLOW.md「同步」")?;
    assert!(leads[0]["effective"].is_null() && truth(&leads[0]["candidates"]));
    let change = json!({"rule":"R.sync","kind":"rule","version":"v2","condition":"cold","project":"p","effective":NOW,"coverage":true,"lesson":"L1","fix":"F1","synonyms":["未及时同步"]});
    let good = json!({"rule":"R.sync","kind":"rule","version":"v2","condition":"cold","project":"p","at":NOW,"id":"o1","visible":true,"recurred":false,"proof":"receipt"});
    assert_eq!(knowledge::evaluate(&change, &[], NOW)?["status"], "零样本");
    assert_eq!(
        knowledge::evaluate(&change, &[good.clone(), good.clone()], NOW)?["cases"],
        1
    );
    let mut other = good.clone();
    other["recurred"] = json!(true);
    assert!(knowledge::evaluate(&change, &[good.clone(), other.clone()], NOW).is_err());
    other["id"] = json!("o2");
    other["rule"] = Value::Null;
    other["phrase"] = json!("未及时同步");
    assert_eq!(
        knowledge::evaluate(&change, &[other.clone()], NOW)?["status"],
        "待核"
    );
    other["reviewed"] = json!(true);
    let stats = knowledge::evaluate(&change, &[good, other], NOW)?;
    assert_eq!(stats["rate"], 0.5);
    assert_eq!(stats["counterexamples"], json!(["o2"]));
    let root = rules::root()?;
    let host = Host::new();
    let db = store::memory()?;
    db.execute_batch(actions::SCHEMA)?;
    db.execute_batch(releases::SCHEMA)?;
    let ops = actions::Ops {
        db: &db,
        auth: &host,
        actor: "owner",
        ticket: "publish",
    };
    let publish = || knowledge::publish_reviewed(&ops, "p", "R.sync", &root, 1);
    assert!(publish().is_err());
    host.approve(
        "publish",
        "owner",
        &knowledge::publication("p", "R.sync", &root, 1)?.0,
    );
    assert_eq!(publish()?, digest(&releases::get(&db, None)?));
    assert!(publish().is_err());
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn route_uses_matching_cases_known_cost_and_a_single_budget_hold() -> Result<()> {
    let db = store::memory()?;
    db.execute_batch(routing::SCHEMA)?;
    let r = routing::Routing {
        db: &db,
        project: "p",
        period: "month",
        allowed: &|p, b, k| p == "p" && b == "local" && k != "private",
    };
    r.budget("unit", 9)?;
    let mut samples = Vec::new();
    let mut costs = json!({});
    for k in ["fixed", "new", "private", "partial", "expensive", "unknown"] {
        costs[k] = json!({"unit":"unit","ceiling":if k=="expensive"{10}else{8}});
        for i in 0..3 {
            if k == "partial" && i == 2 {
                continue;
            }
            samples.push(json!({"project":"p","model":k,"kind":"check","difficulty":"high","boundary":"local","case":i.to_string(),"fixture":format!("case-{i}"),
                "correct":i>0||k!="fixed","latency_ms":100+i,"rework":usize::from(k=="fixed"),"cost":if k=="unknown"{None}else{Some(2)},"unit":"unit"}));
        }
    }
    let request = json!({"samples":samples,"costs":costs,"fixed":"fixed","kind":"check","difficulty":"high","boundary":"local"});
    let result = r.compare(&request)?;
    assert_eq!(result["ranking"], json!(["new", "fixed"]));
    assert_eq!(result["reasons"]["unknown"], "unknown-cost");
    assert_eq!(r.reserve("one", &request)?, "new");
    assert_eq!(r.reserve("one", &request)?, "already-reserved");
    assert_eq!(r.reserve("two", &request)?, "manual");
    assert_eq!(r.remaining()?.1, 1);
    Ok(())
}
#[cfg(feature = "ops")]
fn plan() -> cutover::Plan {
    cutover::Plan {
        project: "p".into(),
        repository: "example/demo".into(),
        kind: "notify".into(),
        source: "fixture".into(),
        original: "old".into(),
        replacement: "new".into(),
        owner: "owner".into(),
        recovery: "freeze and compare".into(),
    }
}
#[cfg(feature = "ops")]
fn report(plan: &cutover::Plan) -> Result<Value> {
    let root = rules::root()?;
    let mut units = compat::audit(&root)?["units"].take();
    for (name, u) in units.as_object_mut().unwrap() {
        let (base, suffix) = name.split_once('.').unwrap();
        u["proof"] = json!(sha(name));
        u["active"] = json!(true);
        u["activation"] = json!(sha(base));
        u["running"] = u["rendered"].clone();
        u["loaded"] = u["rendered"].clone();
        u[if suffix == "timer" {
            "last_trigger"
        } else {
            "last_success"
        }] = json!(NOW - 1);
    }
    let mut checks = json!({});
    for k in acceptance::CHECKS {
        checks[k] = json!({"passed":true,"proof":sha(k)});
    }
    let answers = (0..10)
        .map(|i| json!([i, 6000, 1, i, i]))
        .collect::<Vec<_>>();
    let mut inventory = json!({});
    let mut results = json!({});
    for k in ["downstream", "backups", "extensions"] {
        let id = sha(k);
        inventory[k] = json!([id]);
        results[k] = json!({});
        results[k][&id] =
            json!({"verified":true,"proof":sha(&id),"backup":sha("copy"),"restored":sha("copy")});
    }
    Ok(
        json!({"mode":"observed","scope":digest(&json!(plan)),"at":NOW,"revision":"rev","reviewer":"reviewer","checks":checks,"units":units,"inventory":inventory,"results":results,"complete":true,
        "trial":{"independent":true,"page":ui::TRIAL_ID,"result":{"page":ui::TRIAL_ID,"answers":answers}}}),
    )
}
#[cfg(feature = "ops")]
#[test]
fn unobserved_forms_reject_signoff_and_cross_reused_proofs_are_redacted() -> Result<()> {
    let p = plan();
    let root = rules::root()?;
    let rev = "a".repeat(40);
    let (blank, legacy) = compat::blank(&root, &rev)?;
    assert_eq!(object(&blank["units"])?.len(), 15);
    assert_eq!(object(&legacy["history"])?.len(), 64);
    assert_eq!(
        object(&acceptance::report_gaps(&blank, &rev, NOW)?)?.len(),
        5
    );
    let missing = retirement::diagnostics(&legacy)?;
    assert_eq!(missing["gaps"]["G6"], 2);
    assert_eq!(missing["gaps"]["G3"], 64);
    let mut r = report(&p)?;
    assert_eq!(acceptance::report_gaps(&r, "rev", NOW)?, json!({}));
    assert!(acceptance::request(&p, "rev", &r, NOW).is_ok());
    r["units"]["ci-state.timer"]["last_trigger"] = json!(NOW - 121);
    r["checks"]["http"]["proof"] = r["checks"]["cli"]["proof"].clone();
    r["units"]["private-canary.service"] = json!({});
    let gaps = acceptance::report_gaps(&r, "rev", NOW)?;
    assert!(!gaps.to_string().contains("private-canary"));
    assert_eq!(gaps["checks"], json!(["cli", "http"]));
    assert_eq!(gaps["units"]["ci-state.timer"], json!(["overdue"]));
    assert!(acceptance::request(&p, "rev", &r, NOW).is_err());
    let scratch = Scratch::new()?;
    let dest = scratch.0.join("blank");
    let written = compat::pending(&root, &rev, &dest)?;
    assert_eq!(object(&written["sha256"])?.len(), 2);
    assert!(compat::pending(&root, &rev, &dest).is_err());
    Ok(())
}
#[cfg(feature = "ops")]
#[test]
fn pilot_freezes_without_proof_and_cannot_mix_rehearsal_with_observed_history() -> Result<()> {
    use cutover::{Pilot, DAY};
    for synthetic in [true, false] {
        let dir = Scratch::new()?;
        let db = store::open(&dir.0.join("pilot.db"))?;
        let host = Host::new();
        let p = plan();
        let signed = report(&p)?;
        let writers = RefCell::new(json!(["old"]));
        let missing = Cell::new(false);
        let observe = |plan: &cutover::Plan, epoch: i64| {
            let now = host.clock();
            Ok(
                json!({"mode":"observed","scope":digest(&json!(plan)),"epoch":epoch,"writers":writers.borrow().clone(),"sensitive":false,"at":now,"original":"ok","candidate":"ok",
                "rendered":"rev","loaded":"rev","running":"rev","inflight":0,"acceptance":signed,"review_ticket":"review",
                "interval":{"start":now-DAY,"stop":now,"executions":1,"receipts":i32::from(!missing.get()),"single":true,"authorized":true,"proof":format!("day-{now}")}}),
            )
        };
        let pilot = Pilot::new(&db, &host, &observe, synthetic)?;
        pilot.register("owner", &p)?;
        assert!(Pilot::new(&db, &host, &observe, !synthetic)?
            .state()
            .is_err());
        let old = pilot.writer("old", 0)?;
        assert!(old.allowed("owner", "p", "notify"));
        assert!(pilot.drain("owner").is_err());
        assert!(pilot.freeze("owner", 0)?);
        assert!(!old.allowed("owner", "p", "notify"));
        assert!(pilot.drain("owner").is_err());
        writers.replace(json!([]));
        assert!(pilot.drain("owner")?.is_empty());
        assert!(pilot.transfer("owner", "new", "missing").is_err());
        if !synthetic {
            assert!(pilot.request("new").is_err());
            host.approve(
                "review",
                "reviewer",
                &acceptance::request(&p, "rev", &signed, NOW)?,
            );
        }
        host.approve("flip", "owner", &pilot.request("new")?);
        assert!(pilot.transfer("owner", "old", "flip").is_err());
        assert_eq!(pilot.transfer("owner", "new", "flip")?.epoch, 3);
        writers.replace(json!(["new"]));
        for n in 1..=7 {
            host.now.set(NOW + n * DAY);
            pilot.observe_day()?;
            pilot.observe_day()?;
        }
        assert_eq!(pilot.week()?["ready"], !synthetic);
        assert_eq!(pilot.signoff().is_ok(), !synthetic);
        missing.set(true);
        host.now.set(NOW + 8 * DAY);
        assert!(pilot.observe_day().is_err());
        assert_eq!(pilot.state()?.phase, "frozen");
        assert!(pilot.signoff().is_err());
    }
    Ok(())
}
