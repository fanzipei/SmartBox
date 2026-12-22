#![cfg_attr(windows, windows_subsystem = "windows")]
#[cfg(windows)]
use tao::platform::windows::{IconExtWindows, WindowBuilderExtWindows};
mod bridge;
mod service;
use global_hotkey::{GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState, hotkey::HotKey};
use serde_json::{Value, json};
use service::{Action, Session};
use std::{
    collections::VecDeque,
    fs,
    path::{Path, PathBuf},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use tao::{
    dpi::LogicalSize,
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopProxy, EventLoopWindowTarget},
    window::{Window, WindowBuilder},
};
use tray_icon::{
    MouseButton, TrayIconBuilder, TrayIconEvent,
    menu::{Menu, MenuEvent, MenuItem},
};
use wry::{WebContext, WebView, WebViewBuilder};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
type Proxy = EventLoopProxy<Ev>;
enum Ev {
    Show,
    Exit,
    Ready(Session),
    Offline,
    Move(Session, Value),
    Problem(String),
    Call(u64, Value),
    Reply(u64, u64, Value, String),
    Toast(String, bool),
}
struct Panel {
    view: WebView,
    window: Window,
    _ctx: WebContext,
    session: Session,
    serial: u64,
}
#[cfg(windows)]
fn icon() -> PathBuf {
    std::env::current_exe()
        .unwrap()
        .with_file_name("smartbox.ico")
}
fn panel(
    target: &EventLoopWindowTarget<Ev>,
    proxy: Proxy,
    session: Session,
    home: &Path,
    serial: u64,
    toast: Option<&Value>,
) -> Result<Panel> {
    let small = toast.is_some();
    let mut wb = WindowBuilder::new()
        .with_title(if small {
            "SmartBox 文件归档"
        } else {
            "SmartBox"
        })
        .with_visible(false);
    #[cfg(windows)]
    {
        wb = wb
            .with_window_icon(tao::window::Icon::from_path(icon(), None).ok())
            .with_skip_taskbar(small);
    }
    if small {
        wb = wb
            .with_decorations(false)
            .with_always_on_top(true)
            .with_resizable(false)
            .with_focused(false)
            .with_inner_size(LogicalSize::new(338., 151.));
        if let Some(m) = target.primary_monitor() {
            let p = m.position();
            let s = m.size();
            let d = m.scale_factor();
            wb = wb.with_position(tao::dpi::PhysicalPosition::new(
                p.x + s.width as i32 - (355. * d) as i32,
                p.y + s.height as i32 - (231. * d) as i32,
            ));
        }
    } else {
        wb = wb
            .with_inner_size(LogicalSize::new(1280., 840.))
            .with_min_inner_size(LogicalSize::new(940., 650.));
    }
    let window = wb.build(target)?;
    let mut ctx = WebContext::new(Some(home.join(if small {
        "ToastView"
    } else {
        "DesktopView"
    })));
    let mut builder = WebViewBuilder::new_with_web_context(&mut ctx)
        .with_devtools(false)
        .with_new_window_req_handler(|_, _| wry::NewWindowResponse::Deny);
    if let Some(item) = toast {
        let id = item["id"].as_str().unwrap_or_default().to_string();
        let init = format!(
            "window.intakeToast={{listen:f=>f({item}),action:(_,a)=>window.ipc.postMessage(a)}}"
        );
        builder = builder
            .with_html(include_str!("../../desktop/intake-toast.html"))
            .with_initialization_script(init)
            .with_ipc_handler(move |req| {
                let _ = proxy.send_event(Ev::Toast(id.clone(), req.body() == "undo"));
            });
    } else {
        let addr = session.url.clone() + "/";
        let init = include_str!("bridge.js")
            .replace("__ORIGIN__", &json!(session.url).to_string())
            .replace("__SECRET__", &json!(session.key).to_string());
        builder = builder
            .with_url(&addr)
            .with_initialization_script(init)
            .with_navigation_handler(move |u| u == addr)
            .with_ipc_handler(move |req| {
                if req.body().len() <= 1_000_000 {
                    if let Ok(msg) = serde_json::from_str(req.body()) {
                        let _ = proxy.send_event(Ev::Call(serial, msg));
                    }
                }
            });
    }
    #[cfg(target_os = "linux")]
    let view = {
        use tao::platform::unix::WindowExtUnix;
        use wry::WebViewBuilderExtUnix;
        builder.build_gtk(window.default_vbox().ok_or("无法创建 GTK 容器")?)?
    };
    #[cfg(not(target_os = "linux"))]
    let view = builder.build(&window)?;
    window.set_visible(true);
    if !small {
        window.set_focus();
    }
    Ok(Panel {
        view,
        window,
        _ctx: ctx,
        session,
        serial,
    })
}
fn shortcut(
    manager: &GlobalHotKeyManager,
    home: &Path,
    old: &mut String,
    active: &mut bool,
    next: &str,
) -> Result<()> {
    if next == old && *active {
        return Ok(());
    }
    let parts: Vec<_> = next.split('+').collect();
    if parts.len() < 2
        || parts.len() > 5
        || parts[..parts.len() - 1].iter().any(|s| {
            !matches!(*s, "Ctrl" | "Shift" | "Alt" | "Super")
                || parts.iter().filter(|x| *x == s).count() > 1
        })
    {
        return Err("快捷键格式错误".into());
    }
    let key = parts.last().unwrap();
    if !(key.len() == 1 && key.as_bytes()[0].is_ascii_alphanumeric()
        || key
            .strip_prefix('F')
            .and_then(|n| n.parse::<u8>().ok())
            .is_some_and(|n| (1..=24).contains(&n)))
    {
        return Err("需要字母、数字或功能键".into());
    }
    let hot = next.parse::<HotKey>()?;
    manager.register(hot).map_err(|_| "快捷键已占用")?;
    if let Err(e) = (|| -> Result<()> {
        use std::io::Write;
        let mut f = tempfile::NamedTempFile::new_in(home)?;
        f.write_all(next.as_bytes())?;
        f.persist(home.join("shortcut.txt"))?;
        Ok(())
    })() {
        let _ = manager.unregister(hot);
        return Err(e);
    }
    if *active {
        if let Ok(k) = old.parse() {
            let _ = manager.unregister(k);
        }
    }
    *old = next.into();
    *active = true;
    Ok(())
}
fn message(text: &str) {
    rfd::MessageDialog::new()
        .set_title("SmartBox")
        .set_description(text)
        .show();
}
#[cfg(windows)]
fn documents() -> Result<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use windows_sys::Win32::{
        System::Com::CoTaskMemFree,
        UI::Shell::{FOLDERID_Documents, SHGetKnownFolderPath},
    };
    unsafe {
        let mut p = std::ptr::null_mut();
        if SHGetKnownFolderPath(&FOLDERID_Documents, 0, std::ptr::null_mut(), &mut p) != 0 {
            return Err("文档目录不可用".into());
        }
        let mut n = 0;
        while *p.add(n) != 0 {
            n += 1
        }
        let s = std::ffi::OsString::from_wide(std::slice::from_raw_parts(p, n));
        CoTaskMemFree(p.cast());
        Ok(s.into())
    }
}
#[cfg(target_os = "linux")]
fn documents() -> Result<PathBuf> {
    let home = PathBuf::from(std::env::var_os("HOME").ok_or("HOME")?);
    if let Ok(out) = std::process::Command::new("/usr/bin/xdg-user-dir").arg("DOCUMENTS").output() {
        if out.status.success() {
            let path = PathBuf::from(String::from_utf8(out.stdout)?.trim_end_matches('\n'));
            if path.is_absolute() && path != home && path != Path::new("/") {
                return Ok(path)
            }
        }
    }
    Ok(home.join("Documents"))
}
#[cfg(target_os = "macos")]
fn documents() -> Result<PathBuf> {
    Ok(PathBuf::from(std::env::var_os("HOME").ok_or("HOME")?).join("Documents"))
}
#[cfg(target_os = "macos")]
fn mac_menu() -> Result<Menu> {
    use tray_icon::menu::{PredefinedMenuItem as Item, Submenu};
    let root = Menu::new();
    let app = Submenu::new("SmartBox", true);
    app.append_items(&[
        &Item::hide(Some("隐藏 SmartBox")),
        &Item::separator(),
        &Item::quit(Some("退出 SmartBox")),
    ])?;
    let edit = Submenu::new("编辑", true);
    edit.append_items(&[
        &Item::undo(Some("撤销")),
        &Item::redo(Some("重做")),
        &Item::separator(),
        &Item::cut(Some("剪切")),
        &Item::copy(Some("复制")),
        &Item::paste(Some("粘贴")),
        &Item::select_all(Some("全选")),
    ])?;
    let window = Submenu::new("窗口", true);
    window.append_items(&[
        &Item::minimize(Some("最小化")),
        &Item::close_window(Some("关闭窗口")),
    ])?;
    root.append_items(&[&app, &edit, &window])?;
    root.init_for_nsapp();
    Ok(root)
}
fn main() {
    if let Err(e) = run() {
        message(&e.to_string())
    }
}
fn run() -> Result<()> {
    let test = std::env::var_os("SMARTBOX_DATA_DIR").map(PathBuf::from);
    let docs = if let Some(root) = test.as_ref() {
        root.join("Documents")
    } else {
        documents()?
    };
    #[cfg(target_os = "macos")]
    let home = test.unwrap_or(
        PathBuf::from(std::env::var_os("HOME").ok_or("HOME")?)
            .join("Library/Application Support/SmartBox"),
    );
    #[cfg(target_os = "linux")]
    let home = match test {
        Some(dir) => dir,
        None => std::env::var_os("XDG_DATA_HOME").map(PathBuf::from)
            .filter(|p| p.is_absolute())
            .unwrap_or(PathBuf::from(std::env::var_os("HOME").ok_or("HOME")?).join(".local/share"))
            .join("smartbox"),
    };
    #[cfg(windows)]
    let home = test
        .unwrap_or(PathBuf::from(std::env::var_os("APPDATA").ok_or("APPDATA")?).join("SmartBox"));
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().recursive(true).mode(0o700).create(&home)?;
    }
    #[cfg(not(target_os = "linux"))]
    fs::create_dir_all(&home)?;
    let background = std::env::args().any(|a| a == "--background");
    let lock = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(home.join("desktop.lock"))?;
    let signal = home.join("show.request");
    #[cfg(target_os = "linux")]
    let quit_signal = home.join("quit.request");
    #[cfg(target_os = "linux")]
    let quit_requested = std::env::args().any(|a| a == "--quit");
    if lock.try_lock().is_err() {
        #[cfg(target_os = "linux")]
        if quit_requested {
            let _ = fs::File::create_new(quit_signal);
            return Ok(());
        }
        if !background {
            let _ = fs::File::create_new(signal);
        }
        return Ok(());
    }
    #[cfg(target_os = "linux")]
    {
        let _ = fs::remove_file(&quit_signal);
        if quit_requested {
            return Ok(());
        }
    }
    let _ = fs::remove_file(&signal);
    #[cfg(windows)]
    {
        let appid = "com.smartbox.desktop\0".encode_utf16().collect::<Vec<_>>();
        unsafe {
            windows_sys::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID(appid.as_ptr());
        }
    }
    let event_loop = tao::event_loop::EventLoopBuilder::<Ev>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let menu = Menu::new();
    let show = MenuItem::new("打开 SmartBox", true, None);
    let quit = MenuItem::new("退出 SmartBox", true, None);
    menu.append_items(&[&show, &quit])?;
    #[cfg(windows)]
    let menu_icon = tray_icon::Icon::from_path(icon(), None)?;
    #[cfg(unix)]
    let menu_icon = tray_icon::Icon::from_rgba(
        include_bytes!("../../desktop/menubar.rgba").to_vec(),
        36,
        36,
    )?;
    let builder = TrayIconBuilder::new()
        .with_tooltip("SmartBox")
        .with_icon(menu_icon)
        .with_menu(Box::new(menu))
        .with_menu_on_left_click(cfg!(target_os = "macos"));
    #[cfg(windows)]
    let tray = builder.build()?;
    #[cfg(target_os = "linux")]
    let tray = builder.build().ok();
    #[cfg(target_os = "macos")]
    let (mut pending_tray, mut tray, mut menubar) = (Some(builder), None, None);
    let p = proxy.clone();
    TrayIconEvent::set_event_handler(Some(move |e| {
        if matches!(
            e,
            TrayIconEvent::DoubleClick {
                button: MouseButton::Left,
                ..
            }
        ) {
            let _ = p.send_event(Ev::Show);
        }
    }));
    let p = proxy.clone();
    let quit_id = quit.id().clone();
    MenuEvent::set_event_handler(Some(move |e: MenuEvent| {
        let _ = p.send_event(if e.id == quit_id { Ev::Exit } else { Ev::Show });
    }));
    let manager = GlobalHotKeyManager::new()?;
    let mut combo = fs::read_to_string(home.join("shortcut.txt"))
        .unwrap_or_else(|_| "Ctrl+Shift+Alt+B".into())
        .trim()
        .to_string();
    #[cfg(target_os = "linux")]
    let supports_hotkeys = std::env::var_os("WAYLAND_DISPLAY").is_none() && std::env::var_os("DISPLAY").is_some();
    #[cfg(not(target_os = "linux"))]
    let supports_hotkeys = true;
    let mut active = supports_hotkeys && combo
        .parse::<HotKey>()
        .is_ok_and(|k| manager.register(k).is_ok());
    let p = proxy.clone();
    GlobalHotKeyEvent::set_event_handler(Some(move |e: GlobalHotKeyEvent| {
        if e.state == HotKeyState::Pressed {
            let _ = p.send_event(Ev::Show);
        }
    }));
    let (tx, rx) = mpsc::channel();
    let p = proxy.clone();
    let worker_tx = tx.clone();
    let data = home.clone();
    thread::spawn(move || service::manage(data, docs, p, worker_tx, rx));
    let mut main: Option<Panel> = None;
    let mut toast: Option<(Panel, String, Instant)> = None;
    let mut queue: VecDeque<(Session, Value)> = VecDeque::new();
    let mut visible = !background;
    if visible {
        tx.send(Action::Show)?;
    }
    let mut serial = 0;
    let mut issue = false;
    #[cfg(unix)]
    let smoke = std::env::var_os("SMARTBOX_SMOKE").is_some()
        && std::env::var_os("SMARTBOX_DATA_DIR").is_some();
    event_loop.run(move |event, target, flow| {
        #[cfg(target_os="macos")]
        if matches!(&event,Event::NewEvents(tao::event::StartCause::Init)){
            if let Some(builder)=pending_tray.take(){
                match builder.build(){
                    Ok(icon)=>tray=Some(icon),
                    Err(err)=>message(&err.to_string())
                }
                match mac_menu(){
                    Ok(menu)=>menubar=Some(menu),
                    Err(err)=>message(&err.to_string())
                }
            }
        }
        #[cfg(target_os="macos")]
        let _menu=&menubar;
        let _keep = (&lock, &tray, &show, &quit);
        *flow = ControlFlow::WaitUntil(Instant::now() + Duration::from_millis(700));
        match event {
            #[cfg(target_os = "macos")]
            Event::Reopen { .. } => {
                let _ = proxy.send_event(Ev::Show);
            }
            Event::UserEvent(Ev::Show) => {
                visible = true;
                if let Some(w) = &main {
                    w.window.set_minimized(false);
                    w.window.set_visible(true);
                    w.window.set_focus();
                } else {
                    let _ = tx.send(Action::Show);
                }
            }
            Event::UserEvent(Ev::Exit) => {
                let _ = tx.send(Action::Quit);
                *flow = ControlFlow::Exit;
            }
            Event::UserEvent(Ev::Offline) => {
                main = None;
            }
            Event::UserEvent(Ev::Ready(session)) if visible && main.is_none() => {
                issue = false;
                serial += 1;
                match panel(target, proxy.clone(), session, &home, serial, None) {
                    Ok(w) => main = Some(w),
                    Err(e) => {
                        message(&e.to_string());
                        visible = false;
                        let _ = tx.send(Action::Hide);
                    }
                }
            }
            Event::UserEvent(Ev::Problem(e)) if visible && !issue => {
                issue = true;
                message(&e);
            }
            Event::UserEvent(Ev::Move(s, m)) => queue.push_back((s, m)),
            Event::UserEvent(Ev::Toast(id, undo)) if toast.as_ref().is_some_and(|v| v.1 == id) => {
                let (panel, _, _) = toast.take().unwrap();
                if undo {
                    let api = panel.session.clone();
                    thread::spawn(move || {
                        if api.api("intake/undo", Some(json!({"id":id}))).is_err() {
                            message("撤销未成功，请检查文件是否已变化。");
                        }
                    });
                }
            }
            Event::UserEvent(Ev::Call(seq, req))
                if main.as_ref().is_some_and(|p| p.serial == seq) =>
            {
                let id = req["id"].as_u64().unwrap_or_default();
                let method = req["method"].as_str().unwrap_or("").to_string();
                let arg = req["arg"].clone();
                let p = proxy.clone();
                #[cfg(unix)]
                if smoke && method=="smokeReady" {
                    let _=fs::write(home.join("ui-ready"),"OK");
                    let _=proxy.send_event(Ev::Exit);
                    return;
                }
                if method == "release" {
                    if !visible {
                        main = None;
                        let _ = tx.send(Action::Hide);
                    }
                } else if method == "setShortcut"
                    || method == "getShortcut"
                    || method == "recoverService"
                {
                    let mut err = String::new();
                    if method == "setShortcut" {
                        if !supports_hotkeys {
                            err = "请在系统的键盘设置中添加自定义快捷键，命令为 smartbox".into();
                        } else if let Err(e) = shortcut(
                            &manager,
                            &home,
                            &mut combo,
                            &mut active,
                            arg.as_str().unwrap_or(""),
                        ) {
                            err = e.to_string()
                        }
                    }
                    if method == "recoverService" {
                        let _ = tx.send(Action::Show);
                    }
                    let _ = p.send_event(Ev::Reply(
                        seq,
                        id,
                        json!({"shortcut":combo,"active":active,"systemShortcut":!supports_hotkeys}),
                        err,
                    ));
                } else {
                    let api = main.as_ref().unwrap().session.clone();
                    thread::spawn(move || {
                        let (v, e) = match bridge::handle(api, &method, arg) {
                            Ok(v) => (v, String::new()),
                            Err(e) => (Value::Null, e.to_string()),
                        };
                        let _ = p.send_event(Ev::Reply(seq, id, v, e));
                    });
                }
            }
            Event::UserEvent(Ev::Reply(seq, id, v, err)) => {
                if let Some(w) = main.as_ref().filter(|w| w.serial == seq) {
                    let _ = w
                        .view
                        .evaluate_script(&format!("window.__receive({id},{v},{})", json!(err)));
                }
            }
            Event::WindowEvent {
                window_id, event, ..
            } if main.as_ref().is_some_and(|p| p.window.id() == window_id) => {
                if matches!(event, WindowEvent::CloseRequested)
                    || matches!(event, WindowEvent::Resized(_))
                        && main.as_ref().unwrap().window.is_minimized()
                {
                    visible = false;
                    let w = main.as_ref().unwrap();
                    w.window.set_visible(false);
                    let _ = w.view.evaluate_script("window.__retire()");
                }
            }
            Event::MainEventsCleared => {
                #[cfg(unix)]
                if smoke {
                    if let Some(w)=&main{
                        let _=w.view.evaluate_script(r#"if(window.smartbox && window.markdownit && document.querySelector('dialog.vault-setup[open]')) window.ipc.postMessage(JSON.stringify({method:"smokeReady"}))"#);
                    }
                }
                #[cfg(target_os = "linux")]
                if quit_signal.exists() && fs::remove_file(&quit_signal).is_ok() {
                    let _ = proxy.send_event(Ev::Exit);
                }
                if signal.exists() && fs::remove_file(&signal).is_ok() {
                    let _ = proxy.send_event(Ev::Show);
                }
                if toast
                    .as_ref()
                    .is_some_and(|t| t.2.elapsed() > Duration::from_secs(22))
                {
                    toast = None
                }
                if toast.is_none() {
                    if let Some((s, v)) = queue.pop_front() {
                        if let Ok(w) = panel(target, proxy.clone(), s, &home, 0, Some(&v)) {
                            toast = Some((
                                w,
                                v["id"].as_str().unwrap_or_default().into(),
                                Instant::now(),
                            ));
                        }
                    }
                }
            }
            _ => {}
        }
    })
}
