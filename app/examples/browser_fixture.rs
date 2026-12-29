//! Synthetic data for the BotOrd browser checks. Does not open a user ledger or socket.
use botord::*;
use serde_json::json;
fn main() -> Result<()> {
    let kind = std::env::args().nth(1).ok_or(Error::Invalid)?;
    // The old local page (and its clock check) was removed in BotRows stage 0; only the offline preview remains.
    require(kind == "links")?;
    println!("{}", json!({"preview":ui::preview()?}));
    Ok(())
}
