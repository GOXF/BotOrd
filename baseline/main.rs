//! W01: 只回放 #199 task_remind 的选择和排序，不接入发送端。
use std::io::{self, BufRead, Write};

const NOW: i64 = 3450; // 合成北京时间 2026-01-03 09:30，按 1 月 1 日零点起的分钟数计。

fn fixture() -> Vec<(i64, &'static str, bool)> {
    include_str!("reminders.tsv")
        .lines()
        .skip(1)
        .map(|line| {
            let mut fields = line.split('\t');
            let id = fields.next().unwrap();
            let minute = fields.next().unwrap().parse().expect("minute");
            let sent = fields.next().unwrap();
            assert!(matches!(sent, "0" | "1") && fields.next().is_none());
            (minute, id, sent == "1")
        })
        .collect()
}

fn replay(now: i64, reminders: &[(i64, &str, bool)]) -> String {
    let mut mock_outbox: Vec<_> = reminders
        .iter()
        .filter(|(due, _, sent)| !sent && *due <= now && now.abs_diff(*due) < 48 * 60)
        .collect();
    mock_outbox.sort_unstable();
    mock_outbox
        .into_iter()
        .map(|(due, id, _)| format!("{id}@{due}"))
        .collect::<Vec<_>>()
        .join(",")
}

fn main() -> io::Result<()> {
    let reminders = fixture();
    match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => println!("W01 clock={NOW} mock={}", replay(NOW, &reminders)),
        [mode] if mode == "--stream" => {
            let mut out = io::stdout().lock();
            for line in io::stdin().lock().lines() {
                let now = line?
                    .parse()
                    .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
                writeln!(out, "{}", replay(now, &reminders))?;
                out.flush()?;
            }
        }
        _ => {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "usage: runnorm-baseline [--stream]",
            ))
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_legacy_selection_not_completion_policy() {
        // #199 对已完成任务不作过滤。保留观察结果，不替 W07 定策略。
        let rows = fixture();
        assert_eq!(
            replay(NOW, &rows),
            "inside@571,twice@3449,done@3450,same@3450,twice@3450"
        );
        assert_eq!(
            replay(NOW + 1, &rows),
            "twice@3449,done@3450,same@3450,twice@3450,new@3451"
        );
    }

    #[test]
    fn excludes_future_sent_and_exactly_two_days_old() {
        let rows = fixture();
        assert_eq!(replay(570, &rows), "old@569,edge@570");
        assert!(replay(568, &rows).is_empty());
        assert!(replay(3451 + 2880, &rows).is_empty());
        assert!(replay(i64::MAX, &rows).is_empty());
    }
}
