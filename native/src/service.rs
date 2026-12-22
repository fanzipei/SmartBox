use super::*;
use notify::{RecursiveMode, Watcher};
#[cfg(windows)]
use std::os::windows::{io::AsRawHandle, process::CommandExt};
use std::{
    io::{BufRead, BufReader},
    process::{Child, Command, Stdio},
    sync::mpsc,
    time::SystemTime,
};
#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::{CloseHandle, HANDLE},
    System::JobObjects::*,
};

#[derive(Clone)]
pub struct Session {
    pub url: String,
    pub key: String,
}
impl Session {
    pub fn request(
        &self,
        route: &str,
        data: Option<Value>,
    ) -> Result<ureq::http::Response<ureq::Body>> {
        let addr = format!("{}/api/{}", self.url, route);
        let client: ureq::Agent = ureq::Agent::config_builder()
            .proxy(None)
            .max_redirects(0)
            .timeout_global(Some(Duration::from_secs(if route == "export" {
                300
            } else if route == "runtime" {
                5
            } else {
                30
            })))
            .build()
            .into();
        let auth = format!("Bearer {}", self.key);
        let res = match data {
            Some(v) => client
                .post(&addr)
                .header("Authorization", &auth)
                .header("Content-Type", "application/json")
                .send(v.to_string().as_bytes())?,
            None => client.get(&addr).header("Authorization", &auth).call()?,
        };
        if !res.status().is_success() {
            return Err("服务响应异常".into());
        }
        Ok(res)
    }
    pub fn api(&self, route: &str, data: Option<Value>) -> Result<Value> {
        Ok(serde_json::from_str(
            &self.request(route, data)?.body_mut().read_to_string()?,
        )?)
    }
}

// Only the worker and its descendants belong to this job. Closing it never
// affects documents opened by the user through the desktop shell.
#[cfg(windows)]
struct Job(HANDLE);
#[cfg(windows)]
impl Drop for Job {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
#[cfg(windows)]
impl Job {
    fn attach(c: &Child) -> Result<Self> {
        unsafe {
            let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if h.is_null() {
                return Err(std::io::Error::last_os_error().into());
            }
            let job = Self(h);
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(
                h,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                std::mem::size_of_val(&info) as u32,
            ) == 0
                || AssignProcessToJobObject(h, c.as_raw_handle()) == 0
            {
                return Err(std::io::Error::last_os_error().into());
            }
            Ok(job)
        }
    }
}

#[cfg(unix)]
struct Job;
#[cfg(unix)]
impl Job {
    fn attach(_: &Child) -> Result<Self> {
        Ok(Self)
    }
}
#[cfg(unix)]
impl Drop for Worker {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }
}
struct Worker {
    child: Child,
    _job: Job,
    session: Session,
}
fn start(home: &Path, docs: &Path) -> Result<Worker> {
    #[cfg(target_os = "macos")]
    let dir = std::env::current_exe()?
        .parent()
        .unwrap()
        .join("../Resources/worker");
    #[cfg(windows)]
    let dir = std::env::current_exe()?.parent().unwrap().join("worker");
    let mut entropy = [0u8; 32];
    getrandom::fill(&mut entropy).map_err(|_| "无法创建会话")?;
    let key = entropy
        .iter()
        .map(|n| format!("{n:02x}"))
        .collect::<String>();
    #[cfg(windows)]
    let mut command = Command::new(dir.join("smartbox-service.exe"));
    #[cfg(windows)]
    command.creation_flags(0x08000000);
    #[cfg(target_os = "macos")]
    let mut command = Command::new(dir.join("smartbox-service"));
    #[cfg(target_os = "macos")]
    command.env("SMARTBOX_PARENT", std::process::id().to_string());
    let mut child = command
        .current_dir(&dir)
        .env("SMARTBOX_DESKTOP_KEY", &key)
        .env("PYTHONIOENCODING", "utf-8")
        .arg("--home")
        .arg(home)
        .arg("--default-vault")
        .arg(docs.join("SmartBox"))
        .arg("--documents-root")
        .arg(docs)
        .args(["--port", "0"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let job = Job::attach(&child).inspect_err(|_| {
        let _ = child.kill();
    })?;
    let stdout = child.stdout.take().unwrap();
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(|l| l.ok()) {
            if let Some(port) = line
                .strip_prefix("SmartBox ready: http://127.0.0.1:")
                .and_then(|p| p.parse::<u16>().ok())
            {
                let _ = tx.send(port);
            }
        }
    });
    let port = rx.recv_timeout(Duration::from_secs(60)).inspect_err(|_| {
        let _ = child.kill();
        let _ = child.wait();
    })?;
    Ok(Worker {
        child,
        _job: job,
        session: Session {
            url: format!("http://127.0.0.1:{port}"),
            key,
        },
    })
}

pub enum Action {
    Show,
    Hide,
    Change,
    Quit,
}
pub fn manage(
    home: PathBuf,
    docs: PathBuf,
    proxy: Proxy,
    tx: mpsc::Sender<Action>,
    rx: mpsc::Receiver<Action>,
) {
    let mut watch = None;
    let mut watching = None;
    let mut visible = false;
    let since = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    let mut sent = std::collections::HashSet::new();
    let mut failures = 0;
    let mut last_change = Instant::now();
    let mut worker: Option<Worker> = None;
    let mut wake = true;
    let mut prompted = false;
    let mut dirty = true;
    use std::sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    };
    let pending = Arc::new(AtomicBool::new(false));
    let mut check = Instant::now();
    let mut rescue = Instant::now();
    let mut notify_until = Instant::now();
    loop {
        match rx.recv_timeout(Duration::from_millis(250)) {
            Ok(Action::Quit) | Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Ok(Action::Show) => {
                visible = true;
                wake = true;
                last_change = Instant::now();
                check = last_change;
            }
            Ok(Action::Hide) => {
                visible = false;
                last_change = Instant::now();
            }
            Ok(Action::Change) => {
                pending.store(false, Ordering::Release);
                dirty = true;
                wake = true;
                last_change = Instant::now();
            }
            Err(_) => {}
        }
        if worker.is_none() && (wake || visible || Instant::now() >= rescue) {
            match start(&home, &docs) {
                Ok(w) => {
                    worker = Some(w);
                    check = Instant::now();
                    last_change = check;
                    failures = 0;
                }
                Err(e) => {
                    let _ = proxy.send_event(Ev::Problem(format!("处理服务启动失败：{e}")));
                    thread::sleep(Duration::from_secs(5));
                    continue;
                }
            }
        }
        let Some(w) = worker.as_mut() else { continue };
        if Instant::now() < check {
            continue;
        }
        check = Instant::now() + Duration::from_secs(2);
        let sleep = !visible
            && watch.is_some()
            && last_change.elapsed() > Duration::from_secs(24)
            && Instant::now() > notify_until;
        let status = w.session.api(
            "runtime",
            Some(json!({"since":since,"sleep":sleep,
                "watch":watch.is_some(),"scan":dirty})),
        );
        let Ok(v) = status else {
            failures += 1;
            if failures >= 4 || matches!(w.child.try_wait(), Ok(Some(_))) {
                worker = None;
                wake = true;
                let _ = proxy.send_event(Ev::Offline);
            }
            continue;
        };
        failures = 0;
        dirty = false;
        if v["sleep"] == true {
            let _ = w.child.wait();
            worker = None;
            wake = false;
            rescue = Instant::now() + Duration::from_secs(900);
            let _ = proxy.send_event(Ev::Offline);
            continue;
        }
        let needs_setup = v["setup"] == true;
        if needs_setup && !prompted && !visible {
            let _ = proxy.send_event(Ev::Show);
        }
        prompted = needs_setup;
        if v["busy"] == true {
            last_change = Instant::now();
        }
        let roots = (
            PathBuf::from(v["vault"].as_str().unwrap_or_default()),
            v["documents"] == true,
        );
        if watching.as_ref() != Some(&roots) {
            let sender = tx.clone();
            let queued = pending.clone();
            let document_root = docs.clone();
            let mut watcher =
                notify::recommended_watcher(move |e: notify::Result<notify::Event>| {
                    if let Ok(e) = e {
                        if e.kind.is_access()
                            || e.paths
                                .iter()
                                .all(|p| p.parent() == Some(&document_root) && p.is_dir())
                        {
                            return;
                        }
                    }
                    if !queued.swap(true, Ordering::AcqRel) {
                        let _ = sender.send(Action::Change);
                    }
                });
            watch = watcher
                .as_mut()
                .ok()
                .and_then(|n| {
                    n.watch(&roots.0, RecursiveMode::Recursive).ok()?;
                    if roots.1 {
                        n.watch(&docs, RecursiveMode::NonRecursive).ok()?
                    }
                    Some(())
                })
                .and_then(|_| watcher.ok());
            watching = watch.as_ref().map(|_| roots);
            dirty = true; // Reconcile changes during watcher registration.
        }
        if let Some(moves) = v["moves"].as_array() {
            for m in moves {
                if sent.insert(m["id"].clone()) {
                    notify_until = notify_until.max(Instant::now()) + Duration::from_secs(25);
                    let _ = proxy.send_event(Ev::Move(w.session.clone(), m.clone()));
                }
            }
        }
        if visible && wake {
            let _ = proxy.send_event(Ev::Ready(w.session.clone()));
        }
        wake = false;
    }
}
