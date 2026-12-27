use anyhow::{Context, Result, anyhow, bail, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use paths::{hash_file, linked, skip};
use regex::Regex;
use rusqlite::{Connection as Db, OptionalExtension, params};
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{HashMap, HashSet},
    fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
mod actions;
mod exports;
mod flows;
mod http;
mod jobs;
mod library;
mod matcher;
mod operations;
mod parser;
mod paths;
mod secrets;
mod settings;
type Rows = Vec<V>;
fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}
fn uid() -> String {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).expect("系统随机数不可用");
    format!("{:032x}", u128::from_le_bytes(bytes))
}
fn digest(b: impl AsRef<[u8]>) -> String {
    Sha256::digest(b)
        .iter()
        .map(|n| format!("{n:02x}"))
        .collect()
}
trait Val {
    fn s(&self, k: &str) -> &str;
    fn n(&self, k: &str) -> f64;
    fn list(&self) -> &[V];
    fn strings(&self) -> Vec<String>;
    fn decode(&self, k: &str) -> V;
}
impl Val for V {
    fn s(&self, k: &str) -> &str {
        self[k].as_str().unwrap_or("")
    }
    fn n(&self, k: &str) -> f64 {
        self[k].as_f64().unwrap_or_default()
    }
    fn list(&self) -> &[V] {
        self.as_array().map(Vec::as_slice).unwrap_or_default()
    }
    fn strings(&self) -> Vec<String> {
        self.list()
            .iter()
            .filter_map(|v| v.as_str().map(String::from))
            .collect()
    }
    fn decode(&self, k: &str) -> V {
        parse(self.s(k))
    }
}
fn parse(s: &str) -> V {
    serde_json::from_str(s).unwrap_or(V::Null)
}
fn cut(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}
fn basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or_default()
}
fn folder(path: &str) -> &str {
    path.split_once('/').map(|p| p.0).unwrap_or("")
}
fn ext(p: &str) -> String {
    Path::new(p)
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase()
}
fn rows(db: &Db, sql: &str, p: impl rusqlite::Params) -> Result<Rows> {
    let mut q = db.prepare_cached(sql)?;
    let keys = q
        .column_names()
        .into_iter()
        .map(String::from)
        .collect::<Vec<_>>();
    let mut cursor = q.query(p)?;
    let mut items = vec![];
    while let Some(row) = cursor.next()? {
        let mut obj = json!({});
        for (i, k) in keys.iter().enumerate() {
            use rusqlite::types::ValueRef::*;
            obj[k] = match row.get_ref(i)? {
                Text(t) => json!(std::str::from_utf8(t)?),
                Real(v) => json!(v),
                Integer(v) => json!(v),
                Null => V::Null,
                Blob(_) => bail!("无效数据类型"),
            };
        }
        items.push(obj)
    }
    Ok(items)
}
fn one(db: &Db, sql: &str, p: impl rusqlite::Params) -> Result<V> {
    Ok(rows(db, sql, p)?.into_iter().next().unwrap_or(V::Null))
}
fn setting(db: &Db, key: &str) -> Result<V> {
    let raw: Option<String> = db
        .query_row("SELECT value FROM settings WHERE key=?", [key], |r| {
            r.get(0)
        })
        .optional()?;
    Ok(parse(&raw.unwrap_or_default()))
}
fn event(db: &Db, kind: &str, path: &str, detail: &str) -> Result<()> {
    db.execute(
        "INSERT INTO events(at,kind,path,detail) VALUES(?,?,?,?)",
        params![now(), kind, path, detail],
    )?;
    db.execute(
        "INSERT OR IGNORE INTO event_workspaces VALUES(?,?)",
        params![db.last_insert_rowid(), folder(path)],
    )?;
    Ok(())
}
fn valid_part(s: &str) -> bool {
    !s.is_empty()
        && !s.ends_with([' ', '.'])
        && !s
            .chars()
            .any(|c| c.is_control() || "<>:\"/\\|?*".contains(c))
        && !matches!(
            s.split('.')
                .next()
                .unwrap_or_default()
                .to_ascii_lowercase()
                .as_str(),
            "con"
                | "aux"
                | "nul"
                | "prn"
                | "com1"
                | "com2"
                | "com3"
                | "com4"
                | "com5"
                | "com6"
                | "com7"
                | "com8"
                | "com9"
                | "lpt1"
                | "lpt2"
                | "lpt3"
                | "lpt4"
                | "lpt5"
                | "lpt6"
                | "lpt7"
                | "lpt8"
                | "lpt9"
        )
}
fn visible(p: &str) -> bool {
    let mut parts = p.split('/').enumerate().peekable();
    while let Some((i, name)) = parts.next() {
        if !valid_part(name) || skip(name, i == 0, parts.peek().is_some()) {
            return false;
        }
    }
    true
}
fn safe(root: &Path, rel: &str) -> Result<PathBuf> {
    ensure!(visible(rel), "路径不可用");
    let mut p = root.to_owned();
    for c in rel.split('/') {
        p.push(c);
        let m = p.symlink_metadata()?;
        ensure!(!linked(&m), "不允许链接")
    }
    ensure!(
        p.is_file() && fs::canonicalize(&p)?.starts_with(fs::canonicalize(root)?),
        "文件路径已变化"
    );
    Ok(p)
}
enum Output {
    Json(V),
    Bytes(&'static str, Vec<u8>),
    Archive(fs::File, usize),
}
struct App {
    home: PathBuf,
    documents: Option<PathBuf>,
    stop: AtomicBool,
    busy: AtomicBool,
    model_busy: AtomicBool,
    models: Mutex<Option<thread::Thread>>,
    idle: Mutex<Vec<Db>>,
    rescan: AtomicBool,
    ocr_frames: Mutex<std::collections::VecDeque<(String, String)>>,
    intake_seen: Mutex<HashMap<PathBuf, (u64, SystemTime, String)>>,
    fs_lock: Mutex<()>,
    previews: Mutex<()>,
    status: Mutex<V>,
    wake: Mutex<Option<thread::Thread>>,
}
impl App {
    fn db(&self) -> Result<Db> {
        let db = Db::open(self.home.join("index.sqlite3"))?;
        db.busy_timeout(Duration::from_secs(8))?;
        db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA cache_size=-1024;")?;
        Ok(db)
    }
    // Return the connection even after a request error. Never share a transaction
    // or hold the pool lock while a handler is waiting on disk or a model.
    fn with_db<T>(&self, f: impl FnOnce(&mut Db) -> Result<T>) -> Result<T> {
        let cached = self.idle.lock().unwrap().pop();
        let mut db = match cached {
            Some(db) => db,
            None => self.db()?,
        };
        let result = f(&mut db);
        if db.is_autocommit() {
            let mut idle = self.idle.lock().unwrap();
            if idle.is_empty() {
                idle.push(db)
            }
        }
        result
    }
    fn wake_models(&self) {
        if let Some(t) = self.models.lock().unwrap().as_ref() {
            t.unpark()
        }
    }
    fn notify(&self) {
        self.rescan.store(true, Ordering::Release);
        if let Some(t) = self.wake.lock().unwrap().as_ref() {
            t.unpark()
        }
    }
    fn request(&self, method: &str, path: &str, body: &[u8]) -> Result<Output> {
        let (route, args) = path.split_once('?').unwrap_or((path, ""));
        let route = route.strip_prefix("/api/").context("未找到")?;
        let get = method == "GET";
        let obj: V = if get {
            json!(
                url::form_urlencoded::parse(args.as_bytes())
                    .into_owned()
                    .collect::<HashMap<_, _>>()
            )
        } else {
            serde_json::from_slice(body)?
        };
        ensure!(obj.is_object(), "无效请求");
        self.with_db(|db| self.dispatch(db, get, route, obj))
    }
    fn dispatch(&self, db: &mut Db, get: bool, route: &str, obj: V) -> Result<Output> {
        let cfg = settings::load(db)?;
        let vault = Path::new(cfg.s("vault"));
        let ws = obj.s("workspace");
        let out = match (get, route) {
            (true, "settings") => settings::public(&cfg),
            (false, "settings" | "vault") => {
                let _guard = self.fs_lock.lock().unwrap();
                settings::save(self, db, &obj, route == "vault")?;
                self.notify();
                json!({"ok":true})
            }
            (false, "list-models") => settings::models(&cfg, &obj)?,
            (false, "test-ai") => settings::test(&cfg, &obj)?,
            (false, "runtime") => {
                if obj["scan"] == true {
                    self.notify()
                }
                let busy = self.busy.load(Ordering::Acquire)
                    || self.rescan.load(Ordering::Acquire)
                    || self.model_busy.load(Ordering::Acquire);
                let moves = actions::notifications(db, &cfg, &obj)?;
                let sleep = obj["sleep"] == true
                    && !busy
                    && self.status.lock().unwrap().s("scan_error").is_empty();
                if sleep {
                    self.stop.store(true, Ordering::Release)
                }
                json!({"setup":!settings::setup(&cfg).is_empty(),"vault":vault,"documents":cfg["documents_intake"],"busy":busy,"sleep":sleep,"moves":moves})
            }
            (true, "state") if !settings::setup(&cfg).is_empty() => {
                json!({"setup":settings::setup(&cfg),"vault":vault})
            }
            (true, "state") => {
                let tx = db.transaction()?;
                library::state(self, &tx, vault, ws)?
            }
            (true, "processing") => library::processing(self, db, &cfg, ws)?,
            (true, "workspace") => settings::workspace(vault, ws)?,
            (false, "workspace") => {
                let _guard = self.fs_lock.lock().unwrap();
                settings::configure(vault, &obj)?
            }
            (false, "scan") => {
                jobs::scan(self, db, vault)?;
                self.notify();
                json!({"ok":true})
            }
            (false, "search" | "ask" | "ask/preview" | "hashtags/recommend") => {
                library::search(db, &cfg, &obj, route)?
            }
            (false, "workflows") => {
                let out = flows::command(db, &cfg, &obj)?;
                if !matches!(
                    obj.s("action"),
                    "list" | "proof" | "export" | "coverage" | "draft"
                ) {
                    self.notify()
                }
                out
            }
            _ => return actions::perform(self, db, &cfg, get, route, &obj),
        };
        Ok(Output::Json(out))
    }
}
fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    let arg = |k: &str| args.windows(2).find(|a| a[0] == k).map(|a| a[1].clone());
    let key = std::env::var("SMARTBOX_DESKTOP_KEY")?;
    ensure!(key.len() >= 16, "缺少会话密钥");
    let home = PathBuf::from(arg("--home").context("未设置数据目录")?);
    fs::create_dir_all(&home)?;
    let app = Arc::new(App {
        home,
        documents: arg("--documents-root").map(PathBuf::from),
        stop: false.into(),
        busy: false.into(),
        model_busy: false.into(),
        models: Mutex::new(None),
        idle: Mutex::new(Vec::new()),
        rescan: true.into(),
        ocr_frames: Mutex::new(Default::default()),
        intake_seen: Mutex::new(HashMap::new()),
        fs_lock: Mutex::new(()),
        previews: Mutex::new(()),
        wake: Mutex::new(None),
        status: Mutex::new(
            json!({"scanning":false,"scan_error":"","last_scan":0,"reading":"","ai_running":"","worker_error":"","discovered":0}),
        ),
    });
    settings::init(
        &mut app.db()?,
        &arg("--default-vault").context("未设置默认路径")?,
    )?;
    #[cfg(unix)]
    if let Ok(pid) = std::env::var("SMARTBOX_PARENT") {
        let pid = pid.parse::<u32>()?;
        thread::spawn(move || {
            loop {
                thread::sleep(Duration::from_secs(3));
                if !std::process::Command::new("/bin/kill")
                    .arg("-0")
                    .arg(pid.to_string())
                    .status()
                    .is_ok_and(|s| s.success())
                {
                    std::process::exit(0)
                }
            }
        });
    }
    let service = app.clone();
    thread::spawn(move || jobs::run(service));
    let models = app.clone();
    thread::spawn(move || jobs::run_models(models));
    http::serve(
        app,
        key,
        arg("--port").unwrap_or_default().parse().unwrap_or(0),
    )?;
    Ok(())
}
