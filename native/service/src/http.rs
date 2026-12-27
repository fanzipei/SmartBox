//! Loopback-only desktop transport. One request per connection.
use super::{App, Output};
use std::{
    io::{self, Read, Write},
    net::{TcpListener, TcpStream},
    sync::{Arc, Mutex, atomic::Ordering, mpsc},
    thread,
    time::{Duration, Instant},
};
use subtle::ConstantTimeEq;

fn send(mut stream: &TcpStream, status: u16, kind: &str, body: &[u8]) -> io::Result<()> {
    write!(
        stream,
        "HTTP/1.1 {status} Response\r\nConnection: close\r\nContent-Length: {}\r\nContent-Type: {kind}\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'\r\n\r\n",
        body.len()
    )?;
    stream.write_all(body)
}
fn reject(s: &TcpStream, code: u16) -> io::Result<()> {
    send(
        s,
        code,
        "application/json",
        br#"{"error":"Invalid local request"}"#,
    )
}
fn asset(path: &str) -> Option<&'static [u8]> {
    macro_rules! assets {
        ($($file:literal),*)=>{match path {$(
            concat!("/",$file)=>Some(include_bytes!(concat!("../../../web/",$file))),
        )* _=>None}}
    }
    assets!(
        "index.html",
        "app.js",
        "connections.js",
        "style.css",
        "smartbox.png",
        "icon.svg",
        "directories.js",
        "workflows.js",
        "workflows.css",
        "markdown-it.min.js",
        "assistant-ui.js",
        "processing-ui.js",
        "processing-ui.css",
        "search-ui.js",
        "search-suggestions.js",
        "file-filters.js",
        "file-interactions.js",
        "file-previews.js",
        "graph-ui.js",
        "export-ui.js",
        "export-ui.css",
        "materials-ui.js",
        "materials-ui.css"
    )
}
fn handle(mut socket: TcpStream, key: &str, handler: &App) -> io::Result<()> {
    socket.set_write_timeout(Some(Duration::from_secs(30)))?;
    let mut raw = Vec::new();
    let mut buf = [0; 4096];
    let deadline = Instant::now() + Duration::from_secs(6);
    let end = loop {
        let timeout = deadline.saturating_duration_since(Instant::now());
        if timeout.is_zero() || raw.len() >= 32768 {
            return reject(&socket, 400);
        }
        socket.set_read_timeout(Some(timeout))?;
        let n = socket.read(&mut buf)?;
        if n == 0 {
            return Ok(());
        }
        let offset = raw.len().saturating_sub(3);
        raw.extend_from_slice(&buf[..n]);
        if let Some(pos) = raw[offset..].windows(4).position(|w| w == b"\r\n\r\n") {
            break offset + pos + 4;
        }
    };
    let mut slots = [httparse::EMPTY_HEADER; 96];
    let mut req = httparse::Request::new(&mut slots);
    if !matches!(req.parse(&raw[..end]),Ok(httparse::Status::Complete(n)) if n==end) {
        return reject(&socket, 400);
    }
    let method = req.method.unwrap_or("");
    let path = req.path.unwrap_or("");
    if !matches!(method, "GET" | "POST")
        || !path.starts_with('/')
        || path.starts_with("//")
        || path.contains(['\\', '#'])
    {
        return reject(&socket, 400);
    }
    let mut headers = std::collections::HashMap::new();
    for h in req.headers.iter() {
        let name = h.name.to_ascii_lowercase();
        if matches!(name.as_str(), "transfer-encoding" | "expect") {
            return reject(&socket, 400);
        }
        if matches!(
            name.as_str(),
            "content-length" | "host" | "origin" | "authorization"
        ) {
            let Ok(text) = std::str::from_utf8(h.value) else {
                return reject(&socket, 400);
            };
            if headers.insert(name, text).is_some() {
                return reject(&socket, 400);
            }
        }
    }
    let host = socket.local_addr()?.to_string();
    if headers.get("host") != Some(&host.as_str())
        || headers
            .get("origin")
            .is_some_and(|v| *v != format!("http://{host}"))
    {
        return reject(&socket, 403);
    }
    let route = path.split('?').next().unwrap_or("");
    if method == "GET" && !route.starts_with("/api/") {
        if route == "/health" {
            return send(
                &socket,
                200,
                "application/json",
                br#"{"ok":true,"app":"SmartBox"}"#,
            );
        }
        let route = if route == "/" { "/index.html" } else { route };
        let Some(data) = asset(route) else {
            return reject(&socket, 404);
        };
        let kind = match route.rsplit('.').next() {
            Some("js") => "text/javascript; charset=utf-8",
            Some("css") => "text/css; charset=utf-8",
            Some("svg") => "image/svg+xml",
            Some("png") => "image/png",
            _ => "text/html; charset=utf-8",
        };
        return send(&socket, 200, kind, data);
    }
    let auth = headers.get("authorization").copied().unwrap_or("");
    let valid = bool::from(auth.as_bytes().ct_eq(key.as_bytes()));
    if !valid {
        return reject(&socket, if route == "/api/bootstrap" { 403 } else { 401 });
    }
    let len = headers
        .get("content-length")
        .unwrap_or(&"0")
        .parse::<usize>()
        .unwrap_or(usize::MAX);
    if len > 40 * 1024 * 1024 * 4 / 3 + 16384 || (method == "GET") != (len == 0) {
        return reject(&socket, 400);
    }
    let mut body = raw[end..].to_vec();
    if body.len() > len {
        return reject(&socket, 400);
    }
    let deadline = Instant::now() + Duration::from_secs(30);
    while body.len() < len {
        let timeout = deadline.saturating_duration_since(Instant::now());
        if timeout.is_zero() {
            return reject(&socket, 408);
        }
        socket.set_read_timeout(Some(timeout))?;
        let size = buf.len().min(len - body.len());
        let n = socket.read(&mut buf[..size])?;
        if n == 0 {
            return Ok(());
        }
        body.extend_from_slice(&buf[..n]);
    }
    match handler.request(method, path, &body) {
        Ok(Output::Json(v)) => send(&socket, 200, "application/json", &serde_json::to_vec(&v)?),
        Ok(Output::Bytes(m, b)) => send(&socket, 200, m, &b),
        Ok(Output::Archive(mut file, count)) => {
            write!(
                socket,
                "HTTP/1.1 200 OK\r\nConnection: close\r\nX-SmartBox-File-Count: {count}\r\nContent-Type: application/zip\r\nCache-Control: no-store\r\nContent-Length: {}\r\n\r\n",
                file.metadata()?.len()
            )?;
            io::copy(&mut file, &mut socket)?;
            Ok(())
        }
        Err(e) => send(
            &socket,
            if e.to_string() == "未找到" {
                404
            } else {
                400
            },
            "application/json",
            &serde_json::to_vec(&serde_json::json!({"error":e.to_string()}))?,
        ),
    }
}
pub fn serve(app: Arc<App>, secret: String, port: u16) -> io::Result<()> {
    let listener = TcpListener::bind(("127.0.0.1", port))?;
    let key = Arc::new(format!("Bearer {secret}"));
    let (tx, rx) = mpsc::sync_channel::<TcpStream>(24);
    let rx = Arc::new(Mutex::new(rx));
    let addr = listener.local_addr()?;
    for _ in 0..8 {
        let (rx, key, app) = (rx.clone(), key.clone(), app.clone());
        thread::spawn(move || {
            loop {
                let stream = rx.lock().unwrap().recv();
                let Ok(s) = stream else { break };
                let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    handle(s, &key, &app)
                }));
                if app.stop.load(Ordering::Acquire) {
                    let _ = TcpStream::connect_timeout(&addr, Duration::from_secs(1));
                    break;
                }
            }
        });
    }
    println!("SmartBox ready: http://{}", listener.local_addr()?);
    io::stdout().flush()?;
    // Block while idle. On Windows, sockets inherit nonblocking mode from
    // the listener and a split HTTP header/body would otherwise hit WouldBlock.
    while !app.stop.load(Ordering::Acquire) {
        let (s, _) = listener.accept()?;
        if app.stop.load(Ordering::Acquire) {
            break;
        }
        if let Err(mpsc::TrySendError::Full(s)) = tx.try_send(s) {
            let _ = reject(&s, 503);
        }
    }
    thread::sleep(Duration::from_millis(100));
    Ok(())
}
