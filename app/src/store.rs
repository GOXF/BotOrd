//! Keep the local ledger outside both the checkout and the public HTML.
use crate::*;
use rusqlite::{Connection, OpenFlags, TransactionBehavior};
use std::{
    env, fs,
    io::ErrorKind,
    path::{Component, Path, PathBuf},
    time::Duration,
};

#[cfg(windows)]
fn single_link(path: &Path) -> Result<bool> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    };
    let file = fs::File::open(path)?;
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: the owned file remains open and the output is a writable struct for this call.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(info.nNumberOfLinks == 1)
}
#[cfg(unix)]
fn single_link(path: &Path) -> Result<bool> {
    use std::os::unix::fs::MetadataExt;
    Ok(fs::metadata(path)?.nlink() == 1)
}
pub fn regular(path: &Path) -> Result<bool> {
    match path.symlink_metadata() {
        Ok(m) => {
            require(m.is_file() && single_link(path)?)?;
            Ok(true)
        }
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}
pub fn local_path() -> Result<PathBuf> {
    let base = env::var_os("LOCALAPPDATA")
        .filter(|p| !p.is_empty())
        .map(PathBuf::from)
        .or_else(|| env::home_dir().map(|p| p.join(".local/share")))
        .ok_or(Error::Invalid)?;
    local_path_in(&base)
}

fn has_ledger(folder: &Path) -> Result<bool> {
    require(
        folder.is_absolute()
            && !folder.to_string_lossy().starts_with(r"\\")
            && !folder.to_string_lossy().starts_with("//")
            && !folder
                .components()
                .any(|c| matches!(c, Component::ParentDir | Component::CurDir)),
    )?;
    for p in folder.ancestors() {
        let m = match p.symlink_metadata() {
            Ok(m) => m,
            Err(e) if e.kind() == ErrorKind::NotFound => continue,
            Err(e) => return Err(e.into()),
        };
        require(m.is_dir() && !m.file_type().is_symlink())?;
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            require(m.file_attributes() & 0x400 == 0)?;
        }
        require(!p.join(".git").try_exists()? && !p.join("Cargo.toml").try_exists()?)?;
    }
    let path = folder.join("local.db");
    let present = regular(&path)?;
    if present && path.metadata()?.len() == 0 {
        return Err(Error::Damaged);
    }
    // Sidecars without a database may be the remains of an interrupted recovery.
    for file in ["local.db-journal", "local.db-wal", "local.db-shm"] {
        if regular(&folder.join(file))? && !present {
            return Err(Error::Damaged);
        }
    }
    Ok(present)
}

fn local_path_in(base: &Path) -> Result<PathBuf> {
    let legacy = base.join("RunNorm");
    let folder = base.join("BotOrd");
    // Check both before creating anything. Never move, merge or pick the newest ledger.
    let old = has_ledger(&legacy)?;
    let current = has_ledger(&folder)?;
    if old && current {
        return Err(Error::Message(
            "RunNorm 和 BotOrd 目录中都有本机账本，请先分别备份并确认要使用哪一份。",
        ));
    }
    if old {
        return Ok(legacy.join("local.db"));
    }
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.recursive(true).create(&folder)?;
    Ok(folder.join("local.db"))
}

pub fn open(path: &Path) -> Result<Connection> {
    let exists = regular(path)?;
    for suffix in ["-journal", "-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(suffix);
        regular(Path::new(&name))?;
    }
    if !exists {
        let mut create = fs::OpenOptions::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            create.mode(0o600);
        }
        create.write(true).create_new(true).open(path)?;
    }
    let db = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_NO_MUTEX
            | OpenFlags::SQLITE_OPEN_NOFOLLOW,
    )?;
    initialize(db)
}
pub fn memory() -> Result<Connection> {
    initialize(Connection::open_in_memory()?)
}
pub fn atomic<T>(db: &Connection, op: impl FnOnce(&Connection) -> Result<T>) -> Result<T> {
    let tx = rusqlite::Transaction::new_unchecked(db, TransactionBehavior::Immediate)?;
    let output = op(&tx)?;
    tx.commit()?;
    Ok(output)
}
fn initialize(mut db: Connection) -> Result<Connection> {
    db.busy_timeout(Duration::from_secs(5))?;
    db.execute_batch(
        "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
    )?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let other:bool=tx.query_row("SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table') AND NOT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table' AND name='local_page')",[],|r|r.get(0))?;
    if other {
        return Err(Error::Message("拒绝将其他数据库当作本机任务账本。"));
    }
    let existing: bool = tx.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE name='local_page')",
        [],
        |r| r.get(0),
    )?;
    if existing {
        let intact:bool=tx.query_row("SELECT (SELECT count(*) FROM local_page WHERE id=1)=1 AND (SELECT count(*) FROM sqlite_schema WHERE type='table' AND name IN ('tasks','task_events','aliases','local_cards','reminders'))=5",[],|r|r.get(0))?;
        if !intact {
            return Err(Error::Damaged);
        }
    }
    tx.execute_batch(include_str!("schema.sql"))?;
    if existing {
        crate::desk::snapshot(&tx, Timestamp::now().as_second())?;
        crate::book::verify(&tx, PROJECT)?;
    }
    tx.commit()?;
    Ok(db)
}

#[cfg(test)]
mod path_tests {
    use super::*;

    struct Scratch(PathBuf);
    impl Scratch {
        fn new() -> Result<Self> {
            let base = env::temp_dir();
            #[cfg(unix)]
            let base = base.canonicalize()?;
            let path = base.join(format!("botord-path-{}", id()?));
            fs::create_dir(&path)?;
            Ok(Self(path))
        }
    }
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn new_ledger_uses_botord_even_with_an_empty_old_directory() -> Result<()> {
        let tmp = Scratch::new()?;
        let base = &tmp.0;
        let path = base.join("BotOrd/local.db");
        assert_eq!(local_path_in(base)?, path);
        assert!(!base.join("RunNorm").exists());
        fs::create_dir(base.join("RunNorm"))?;
        assert_eq!(local_path_in(base)?, path);
        drop(open(&path)?);
        assert_eq!(local_path_in(base)?, path);
        Ok(())
    }

    #[test]
    fn legacy_ledger_stays_in_place_and_two_ledgers_are_ambiguous() -> Result<()> {
        let tmp = Scratch::new()?;
        let base = &tmp.0;
        let old = base.join("RunNorm/local.db");
        let new = base.join("BotOrd/local.db");
        fs::create_dir(base.join("RunNorm"))?;
        drop(open(&old)?);
        let original = fs::read(&old)?;
        assert_eq!(local_path_in(base)?, old);
        assert!(!base.join("BotOrd").exists());
        fs::create_dir(base.join("BotOrd"))?;
        assert_eq!(local_path_in(base)?, old);
        drop(open(&new)?);
        let other = fs::read(&new)?;
        assert!(matches!(local_path_in(base), Err(Error::Message(_))));
        assert_eq!(fs::read(old)?, original);
        assert_eq!(fs::read(new)?, other);
        Ok(())
    }

    #[test]
    fn broken_legacy_layout_never_falls_back_to_a_blank_ledger() -> Result<()> {
        let tmp = Scratch::new()?;
        let base = &tmp.0;
        let old = base.join("RunNorm");
        fs::write(&old, b"not a directory")?;
        assert!(local_path_in(base).is_err());
        fs::remove_file(&old)?;
        fs::create_dir(&old)?;
        fs::write(old.join("local.db-wal"), b"orphan")?;
        assert!(local_path_in(base).is_err());
        fs::remove_file(old.join("local.db-wal"))?;
        let path = old.join("local.db");
        fs::write(&path, b"")?;
        assert!(local_path_in(base).is_err());
        fs::write(&path, b"damaged")?;
        assert!(open(&local_path_in(base)?).is_err());
        fs::hard_link(&path, base.join("duplicate"))?;
        assert!(local_path_in(base).is_err());
        assert!(!base.join("BotOrd").exists());
        Ok(())
    }

    #[cfg(unix)]
    #[test]
    fn dangling_legacy_link_is_not_an_absent_directory() -> Result<()> {
        let tmp = Scratch::new()?;
        std::os::unix::fs::symlink(tmp.0.join("missing"), tmp.0.join("RunNorm"))?;
        assert!(local_path_in(&tmp.0).is_err());
        assert!(!tmp.0.join("BotOrd").exists());
        Ok(())
    }
}
