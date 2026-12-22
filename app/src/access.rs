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
        require((8..=256).contains(&password.chars().count()))?;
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
        Access::new(&password).map_err(|_| Error::Message("密码长度需为 8 到 256 个字符。"))?;
    let file = path(&store::local_path()?)?;
    access.save(&file)?;
    // A new password signs every browser out.
    let sessions = sessions_path(&store::local_path()?)?;
    if store::regular(&sessions)? {
        fs::remove_file(&sessions)?;
    }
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
        assert!(Access::new("Abc12345").is_ok());
    }
}

/// Signed-in browsers. Only a hash of each token is kept, in `sessions.json` beside the ledger,
/// so a restart keeps everyone signed in and the file alone cannot sign anyone in.
pub struct Sessions {
    map: std::sync::Mutex<std::collections::HashMap<String, i64>>,
    file: Option<PathBuf>,
}
pub const COOKIE: &str = "botord_session";
const SESSION_DAYS: i64 = 365;

impl Default for Sessions {
    fn default() -> Self {
        Self {
            map: std::sync::Mutex::new(std::collections::HashMap::new()),
            file: None,
        }
    }
}
fn token_hash(token: &str) -> String {
    sha(token)
}
impl Sessions {
    /// Sessions saved beside the ledger; a missing or unreadable file starts empty.
    pub fn stored(file: PathBuf) -> Self {
        let map = fs::read(&file)
            .ok()
            .filter(|b| b.len() <= 1_000_000)
            .and_then(|b| serde_json::from_slice::<std::collections::HashMap<String, i64>>(&b).ok())
            .unwrap_or_default();
        Self {
            map: std::sync::Mutex::new(map),
            file: Some(file),
        }
    }
    fn persist(&self, map: &std::collections::HashMap<String, i64>) -> Result<()> {
        let Some(file) = &self.file else {
            return Ok(());
        };
        let tmp = file.with_extension("json.tmp");
        let _ = fs::remove_file(&tmp);
        let mut opts = fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        use std::io::Write;
        let mut f = opts.open(&tmp)?;
        f.write_all(
            serde_json::to_string(map)
                .map_err(|_| Error::Invalid)?
                .as_bytes(),
        )?;
        f.sync_all()?;
        fs::rename(&tmp, file)?;
        Ok(())
    }
    pub fn open(&self, now: i64) -> Result<String> {
        let token = URL_SAFE_NO_PAD.encode(random::<32>()?);
        let mut map = self.map.lock().map_err(|_| Error::Damaged)?;
        map.retain(|_, until| *until > now);
        require(map.len() < 1000)?;
        map.insert(token_hash(&token), now + SESSION_DAYS * 86_400);
        self.persist(&map)?;
        Ok(token)
    }
    pub fn valid(&self, cookie_header: Option<&str>, now: i64) -> bool {
        let Some(token) = cookie(cookie_header) else {
            return false;
        };
        self.map
            .lock()
            .map(|map| {
                map.get(&token_hash(token))
                    .is_some_and(|until| *until > now)
            })
            .unwrap_or(false)
    }
    pub fn close(&self, cookie_header: Option<&str>) {
        if let (Some(token), Ok(mut map)) = (cookie(cookie_header), self.map.lock()) {
            if map.remove(&token_hash(token)).is_some() {
                let _ = self.persist(&map);
            }
        }
    }
}
/// `sessions.json` sits beside the ledger.
pub fn sessions_path(ledger: &Path) -> Result<PathBuf> {
    Ok(ledger.parent().ok_or(Error::Invalid)?.join("sessions.json"))
}
fn cookie(header: Option<&str>) -> Option<&str> {
    header?
        .split(';')
        .filter_map(|kv| kv.trim().split_once('='))
        .find(|(k, _)| *k == COOKIE)
        .map(|(_, v)| v)
        .filter(|v| v.len() == 43)
}
pub fn set_cookie(token: &str, secure: bool) -> String {
    format!(
        "{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={}{}",
        SESSION_DAYS * 86_400,
        if secure { "; Secure" } else { "" }
    )
}
pub fn clear_cookie(secure: bool) -> String {
    format!(
        "{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{}",
        if secure { "; Secure" } else { "" }
    )
}
/// The password from a `password=...` form body.
pub fn form_password(body: &[u8]) -> Option<String> {
    let text = std::str::from_utf8(body).ok()?;
    text.split('&')
        .filter_map(|kv| kv.split_once('='))
        .find(|(k, _)| *k == "password")
        .map(|(_, v)| v.replace('+', " "))
        .and_then(|v| {
            percent_encoding::percent_decode_str(&v)
                .decode_utf8()
                .ok()
                .map(|s| s.into_owned())
        })
}
pub const LOGIN_CSP: &str = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; style-src 'unsafe-inline'";
pub fn login_page(failed: bool) -> String {
    format!(
        r#"<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>登录 · BotOrd</title><style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0d1117;color:#e6edf3;font:16px/1.5 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}}
form{{width:min(340px,88vw);padding:32px 28px;border:1px solid #30363d;border-radius:14px;background:#161b22}}
h1{{margin:0 0 4px;font-size:22px}}p{{margin:0 0 20px;color:#8b949e;font-size:14px}}
label{{display:block;font-size:14px;margin-bottom:6px}}
input{{box-sizing:border-box;width:100%;padding:11px 12px;border:1px solid #30363d;border-radius:8px;background:#0d1117;color:#e6edf3;font-size:16px}}
button{{margin-top:18px;width:100%;padding:11px;border:0;border-radius:8px;background:#2f81f7;color:#fff;font-size:16px;cursor:pointer}}
.err{{color:#f85149;font-size:14px;margin:10px 0 0}}</style></head><body>
<form method="post" action="__login"><h1>BotOrd · 有序</h1><p>输入访问密码进入工作台</p>
<input name="username" type="text" value="botord" autocomplete="username" hidden><label for="pw">密码</label><input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>{}
<button type="submit">登录</button></form></body></html>"#,
        if failed {
            r#"<div class="err">密码不对，请再试一次。</div>"#
        } else {
            ""
        }
    )
}

#[cfg(test)]
mod session_tests {
    use super::*;
    #[test]
    fn sessions_and_form() {
        let dir = std::env::temp_dir().join(format!("botord-sess-{}", id().unwrap()));
        fs::create_dir_all(&dir).unwrap();
        let s = Sessions::stored(dir.join("sessions.json"));
        let t = s.open(100).unwrap();
        let header = format!("a=b; {COOKIE}={t}");
        assert!(s.valid(Some(&header), 101));
        assert!(!s.valid(Some(&header), 100 + SESSION_DAYS * 86_400 + 1));
        // A restart reads the saved hashes back; the file never holds the token itself.
        let again = Sessions::stored(dir.join("sessions.json"));
        assert!(again.valid(Some(&header), 101));
        assert!(!fs::read_to_string(dir.join("sessions.json"))
            .unwrap()
            .contains(&t));
        s.close(Some(&header));
        assert!(!s.valid(Some(&header), 101));
        assert!(!Sessions::stored(dir.join("sessions.json")).valid(Some(&header), 101));
        let _ = fs::remove_dir_all(&dir);
        assert_eq!(
            form_password(b"password=a%2Bb+c%E4%BD%A0"),
            Some("a+b c你".into())
        );
        assert_eq!(form_password(b"x=1"), None);
    }
}
