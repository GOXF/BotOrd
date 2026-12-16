use runnorm::{id, Result};
use std::{fs, path::PathBuf};
pub struct Scratch(pub PathBuf);
impl Scratch {
    pub fn new() -> Result<Self> {
        let path = std::env::temp_dir().join(format!("runnorm-check-{}", id()?));
        fs::create_dir(&path)?;
        Ok(Self(path))
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
