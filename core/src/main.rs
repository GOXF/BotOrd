use runnorm_core::line;
use std::io::{self, BufRead, Write};

fn main() -> io::Result<()> {
    let mut out = io::stdout().lock();
    for input in io::stdin().lock().lines() {
        writeln!(out, "{}", line(&input?))?;
        out.flush()?;
    }
    Ok(())
}
