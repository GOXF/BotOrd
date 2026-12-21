//! Access password for the shared address (`botord serve`). Only a salted, stretched hash is stored.
use crate::*;
use base64::{
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
    Engine,
};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
};

const ROUNDS: u32 = 200_000;
const MAX_FILE: u64 = 4096;

pub struct Access {
    salt: Vec<u8>,
    hash: [u8; 32],
    rounds: u32,
}

/// `access.json` sits beside the ledger, outside the source tree.
pub fn path(ledger: &Path) -> Result<PathBuf> {
    Ok(ledger.parent().ok_or(Error::Invalid)?.join("access.json"))
}

fn stretch(salt: &[u8], password: &[u8], rounds: u32) -> [u8; 32] {
    let mut h: [u8; 32] = Sha256::new()
        .chain_update(salt)
        .chain_update(password)
        .finalize()
        .into();
    for _ in 0..rounds {
        h = Sha256::new()
            .chain_update(h)
            .chain_update(salt)
            .finalize()
            .into();
    }
    h
}

fn same(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |d, (x, y)| d | (x ^ y)) == 0
}

impl Access {
    pub fn new(password: &str) -> Result<Self> {
        require((12..=256).contains(&password.chars().count()))?;
        let salt = random::<16>()?.to_vec();
        let hash = stretch(&salt, password.as_bytes(), ROUNDS);
        Ok(Self {
            salt,
            hash,
            rounds: ROUNDS,
        })
    }
    pub fn load(file: &Path) -> Result<Self> {
        if !store::regular(file)? {
            return Err(Error::Message("还没有访问密码，请先运行 botord passwd。"));
        }
        require(file.metadata()?.len() <= MAX_FILE)?;
        let v = parse_json(&fs::read(file)?)?;
        let salt = v["salt"].as_str().and_then(|s| STANDARD.decode(s).ok());
        let hash = v["hash"]
            .as_str()
            .and_then(|s| STANDARD.decode(s).ok())
            .and_then(|h| <[u8; 32]>::try_from(h).ok());
        let rounds = v["rounds"].as_u64().and_then(|r| u32::try_from(r).ok());
        match (salt, hash, rounds) {
            (Some(salt), Some(hash), Some(rounds))
                if salt.len() >= 16 && (10_000..=10_000_000).contains(&rounds) =>
            {
                Ok(Self { salt, hash, rounds })
            }
            _ => Err(Error::Damaged),
        }
    }
    pub fn save(&self, file: &Path) -> Result<()> {
        let body = json!({
            "salt": STANDARD.encode(&self.salt),
            "hash": STANDARD.encode(self.hash),
            "rounds": self.rounds,
        })
        .to_string();
        let tmp = file.with_extension("json.tmp");
        {
            let mut opts = fs::OpenOptions::new();
            opts.write(true).create_new(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::OpenOptionsExt;
                opts.mode(0o600);
            }
            let _ = fs::remove_file(&tmp);
            use std::io::Write;
            let mut f = opts.open(&tmp)?;
            f.write_all(body.as_bytes())?;
            f.sync_all()?;
        }
        fs::rename(&tmp, file)?;
        Ok(())
    }
    pub fn check(&self, password: &str) -> bool {
        same(
            &stretch(&self.salt, password.as_bytes(), self.rounds),
            &self.hash,
        )
    }
    /// HTTP Basic: any user name, the access password.
    pub fn allows(&self, authorization: Option<&str>) -> bool {
        authorization
            .and_then(|a| a.strip_prefix("Basic "))
            .filter(|b| b.len() <= 1024)
            .and_then(|b| STANDARD.decode(b.trim()).ok())
            .and_then(|b| String::from_utf8(b).ok())
            .and_then(|s| s.split_once(':').map(|(_, p)| p.to_owned()))
            .is_some_and(|p| self.check(&p))
    }
}

/// A random password for people who do not want to pick one.
pub fn generate() -> Result<String> {
    Ok(URL_SAFE_NO_PAD.encode(random::<18>()?))
}

/// `botord passwd [--stdin]`: set the access password for `botord serve`.
pub fn passwd(args: &[String]) -> Result<()> {
    let password = match args {
        [] => generate()?,
        [flag] if flag == "--stdin" => {
            let mut line = String::new();
            std::io::stdin().read_line(&mut line)?;
            line.trim_end_matches(['\r', '\n']).to_owned()
        }
        _ => return Err(Error::Invalid),
    };
    let access =
        Access::new(&password).map_err(|_| Error::Message("密码长度需为 12 到 256 个字符。"))?;
    let file = path(&store::local_path()?)?;
    access.save(&file)?;
    if args.is_empty() {
        println!("访问密码（只显示这一次，请保存）：{password}");
    }
    println!("已保存到 {}。重启 botord serve 后生效。", file.display());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn password_round_trip_and_basic_header() {
        let a = Access {
            salt: vec![7; 16],
            hash: stretch(&[7; 16], b"correct horse battery", 10_000),
            rounds: 10_000,
        };
        assert!(a.check("correct horse battery"));
        assert!(!a.check("correct horse batterx"));
        let header = format!("Basic {}", STANDARD.encode("any:correct horse battery"));
        assert!(a.allows(Some(&header)));
        assert!(!a.allows(Some("Basic !!!")));
        assert!(!a.allows(Some(&format!("Basic {}", STANDARD.encode("nouser")))));
        assert!(!a.allows(None));
        assert!(Access::new("short").is_err());
    }
}
