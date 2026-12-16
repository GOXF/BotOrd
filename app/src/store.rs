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
    let folder = base.join("RunNorm");
    require(
        folder.is_absolute()
            && !folder.to_string_lossy().starts_with(r"\\")
            && !folder.to_string_lossy().starts_with("//")
            && !folder
                .components()
                .any(|c| matches!(c, Component::ParentDir | Component::CurDir)),
    )?;
    for p in folder.ancestors() {
        if let Ok(m) = p.symlink_metadata() {
            require(!m.file_type().is_symlink())?;
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                require(m.file_attributes() & 0x400 == 0)?;
            }
        }
        require(!p.join(".git").exists() && !p.join("Cargo.toml").is_file())?;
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
