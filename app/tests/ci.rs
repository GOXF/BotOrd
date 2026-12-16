#![cfg(feature = "ops")]
//! Simulate all writes in memory; never connect to a remote CI or GitHub account.
use runnorm::{
    ci::{Journal, Observer, Recovery},
    *,
};
use serde_json::{json, Value};
use std::cell::{Cell, RefCell};
struct Lab {
    data: RefCell<Value>,
    run: RefCell<Value>,
    clock: Cell<i64>,
    actions: RefCell<Vec<&'static str>>,
    receipts: Cell<usize>,
    case: &'static str,
    private: Cell<bool>,
}
impl Lab {
    fn new(case: &'static str) -> Self {
        Self {
            case,
            clock: Cell::new(1000),
            data: RefCell::new(json!({})),
            receipts: Cell::new(0),
            actions: RefCell::default(),
            private: Cell::new(false),
            run: RefCell::new(
                json!({"id":12,"run_attempt":1,"head_sha":"a".repeat(40),"status":"queued","created_at":"1970-01-01T00:00:01Z"}),
            ),
        }
    }
}
impl Journal for Lab {
    fn read(&self) -> Result<Value> {
        Ok(self.data.borrow().clone())
    }
    fn save(&self, previous: &Value, next: &Value) -> Result<()> {
        require(self.case != "disk" && *self.data.borrow() == *previous)?;
        self.data.replace(next.clone());
        Ok(())
    }
}
impl Observer for Lab {
    fn now(&self) -> i64 {
        self.clock.get()
    }
    fn run(&self, repo: &str, id: i64) -> Result<Value> {
        assert_eq!((repo, id), ("O/r", 12));
        Ok(self.run.borrow().clone())
    }
    fn receipt(&self, key: &str) -> Result<Value> {
        assert_eq!(key, "cancel-12-1");
        let n = self.receipts.get() + 1;
        self.receipts.set(n);
        if self.case == "late-green" && n == 2 {
            self.run.borrow_mut()["conclusion"] = json!("success");
        }
        Ok(
            json!({"action":"confirm_cancel","repo":"O/r","run":12,"attempt":1,"sha":"a".repeat(40),
            "request_id":if self.case=="wrong"{"other"}else{"fixture"},"expires":if self.case=="expired"{999}else{2100},"revoked":self.case=="withdrawn"&&n==2}),
        )
    }
    fn repository(&self, repo: &str) -> Result<Value> {
        let private = self.private.get();
        Ok(
            json!({"full_name":if self.case=="wrong"{"O/other"}else{repo},"private":private,"id":if private&&self.case=="recreated"{43}else{42}}),
        )
    }
}
impl Recovery for Lab {
    fn cancel(&self, _: &str, _: i64, _: &str, _: i64) -> Result<Value> {
        assert_eq!(self.read()?["12"]["stage"], "cancel_intent");
        self.actions.borrow_mut().push("cancel");
        if self.case == "crash-cancel" {
            return Err(Error::Stale);
        }
        Ok(
            json!({"accepted":self.case!="ambiguous","request_id":if self.case=="blank"{" "}else{"fixture"}}),
        )
    }
    fn rerun(&self, _: &str, _: i64, _: &str, _: i64) -> Result<()> {
        assert_eq!(self.read()?["12"]["stage"], "rerun_intent");
        self.actions.borrow_mut().push("rerun");
        require(self.case != "crash-rerun")
    }
    fn restore_private(&self, repo: &str, id: i64) -> Result<()> {
        assert_eq!((repo, id), ("O/r", 42));
        assert_eq!(self.read()?["state"]["r"]["restore_attempts"], 1);
        self.actions.borrow_mut().push("private");
        self.private.set(self.case != "no-change");
        require(self.case != "timeout")
    }
}
#[test]
fn queued_recovery_is_once_even_after_crash_retry_and_late_revocation() -> Result<()> {
    for case in [
        "confirmed",
        "disk",
        "wrong",
        "withdrawn",
        "expired",
        "late-green",
        "ambiguous",
        "blank",
        "crash-cancel",
        "crash-rerun",
        "changed",
        "success",
    ] {
        let lab = Lab::new(case);
        let run = lab.run.borrow().clone();
        let check = || ci::stuck(&lab, &lab, "O/r", &run, false);
        lab.clock.set(550);
        assert_eq!(check()?, "skip");
        lab.clock.set(670);
        assert_eq!(check()?, "alert");
        lab.clock.set(1000);
        assert_eq!(ci::stuck(&lab, &lab, "O/r", &run, true)?, "skip");
        if case == "disk" {
            assert!(check().is_err() && lab.actions.borrow().is_empty());
            continue;
        }
        assert_eq!(check().is_err(), case == "crash-cancel");
        check()?;
        lab.run.borrow_mut()["status"] = json!("completed");
        lab.run.borrow_mut()["conclusion"] = json!(if case == "success" {
            "success"
        } else {
            "cancelled"
        });
        if case == "changed" {
            lab.run.borrow_mut()["run_attempt"] = json!(2);
        }
        assert_eq!(check().is_err(), case == "crash-rerun");
        check()?;
        let expected = if matches!(case, "confirmed" | "crash-rerun") {
            vec!["cancel", "rerun"]
        } else {
            vec!["cancel"]
        };
        assert_eq!(*lab.actions.borrow(), expected, "{case}");
    }
    Ok(())
}
#[test]
fn legacy_visibility_recovery_requires_a_record_and_exact_readback_and_never_opens_a_repository(
) -> Result<()> {
    for case in [
        "already",
        "recover",
        "timeout",
        "wrong",
        "no-change",
        "recreated",
        "disk",
    ] {
        let lab = Lab::new(case);
        let recover = || ci::recover_visibility(&lab, &lab, "O/r");
        assert!(recover().is_err() && lab.actions.borrow().is_empty());
        lab.data
            .replace(json!({"version":1,"state":{"r":{"since":1,"runs":[10]}}}));
        lab.private.set(case == "already");
        let ok = recover().unwrap_or(false);
        assert_eq!(ok, matches!(case, "already" | "recover" | "timeout"));
        assert_eq!(lab.read()?["version"], 1);
        assert_eq!(lab.read()?["state"].get("r").is_none(), ok);
        assert!(!recover().unwrap_or(false));
        assert_eq!(
            lab.actions.borrow().len(),
            usize::from(!matches!(case, "already" | "wrong" | "disk"))
        );
    }
    for at in [Value::Null, json!(true), json!(981), json!(1)] {
        let lab = Lab::new("partial");
        let old = json!({"state":{"r":{"repo_id":42,"since":20,"runs":[7],"restore_at":at,"restore_attempts":1}}});
        lab.data.replace(old.clone());
        assert!(ci::recover_visibility(&lab, &lab, "O/r").is_err());
        assert!(lab.actions.borrow().is_empty());
        assert_eq!(lab.read()?, old);
    }
    Ok(())
}
#[test]
fn a_foreign_or_unverified_runner_is_not_capacity() {
    let job = json!({"runner_name":"a","status":"completed","conclusion":"failure","completed_at":"1970-01-01T00:05:00Z"});
    assert_eq!(ci::reap_advice(&job, "a", 10, 389, None), "hold");
    assert_eq!(ci::reap_advice(&job, "a", 10, 390, None), "verify-exit");
    assert_eq!(ci::reap_advice(&job, "b", 10, 390, None), "hold");
    assert_eq!(
        ci::reap_advice(&job, "b", 10, 390, Some(false)),
        "inspect-idle"
    );
}
