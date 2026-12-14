//! W14: every job, including the very first heavy one, pays its peak up front.
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Budget {
    pub ready: bool,
    pub fresh: bool,
    pub suitable: bool,
    pub production: bool,
    pub busy: Option<u32>,
    pub slots: u32,
    pub cores: Option<f64>,
    pub load: Option<f64>,
    pub memory: Option<f64>,
    pub disk: Option<f64>,
    pub temporary: Option<f64>,
    pub default_mem: f64,
    pub requested_mem: f64,
    pub reserve: f64,
    pub peak: f64,
    pub need_disk: f64,
    pub need_tmp: f64,
    pub held_mem: f64,
    pub held_disk: f64,
    pub held_tmp: f64,
    pub held_slots: u32,
    pub cpu_pct: Option<f64>,
    pub mem_pct: Option<f64>,
    pub cpu_start: Option<f64>,
    pub mem_start: Option<f64>,
    pub gate: f64,
}

impl Budget {
    fn reason(&self, charge: f64) -> &'static str {
        if !self.suitable {
            return "policy";
        }
        if !self.fresh {
            return "stale";
        }
        if !self.ready {
            return "unavailable";
        }
        let (Some(busy), Some(cores), Some(load), Some(mem), Some(disk), Some(tmp)) = (
            self.busy,
            self.cores,
            self.load,
            self.memory,
            self.disk,
            self.temporary,
        ) else {
            return "unknown";
        };
        if [
            cores,
            load,
            mem,
            disk,
            tmp,
            self.default_mem,
            self.requested_mem,
            self.reserve,
            self.peak,
            self.need_disk,
            self.need_tmp,
            self.held_mem,
            self.held_disk,
            self.held_tmp,
        ]
        .iter()
        .any(|v| !v.is_finite() || *v < 0.0)
            || charge <= 0.0
            || cores <= 0.0
            || tmp <= 0.0
            || self.slots == 0
        {
            return "unknown";
        }
        if busy.saturating_add(self.held_slots) >= self.slots {
            return "capacity";
        }
        if load >= cores {
            return "load";
        }
        if mem < charge + self.reserve + self.held_mem {
            return "memory";
        }
        if disk < self.need_disk + self.held_disk || tmp < self.need_tmp + self.held_tmp {
            return "storage";
        }
        if self.production {
            let (Some(cpu), Some(ram), Some(dc), Some(dm)) =
                (self.cpu_pct, self.mem_pct, self.cpu_start, self.mem_start)
            else {
                return "unknown";
            };
            let count = f64::from(self.held_slots) + 1.0;
            if cpu < 0.0
                || ram < 0.0
                || dc <= 0.0
                || dm <= 0.0
                || self.gate > 80.0
                || cpu + dc * count >= self.gate
                || ram + dm * count >= self.gate
            {
                return "production";
            }
        }
        "eligible"
    }

    pub fn evaluate(&self) -> Value {
        let charge = self.default_mem.max(self.requested_mem) + self.peak;
        let reason = self.reason(charge);
        json!({"reason": reason, "allow":reason == "eligible", "memory":charge})
    }
}
