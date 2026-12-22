//! Loopback-only desktop transport. One request per connection.
use pyo3::{prelude::*, types::PyBytes};
use std::{
    io::{self, Read, Write},
    net::{TcpListener, TcpStream},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};

#[pyclass(frozen)]
struct Reply(Mutex<TcpStream>);
#[pymethods]
impl Reply {
    fn write(&self, py: Python<'_>, data: &[u8]) -> PyResult<usize> {
        py.detach(|| self.0.lock().unwrap().write_all(data))?;
        Ok(data.len())
    }
    fn file(&self, py: Python<'_>, path: std::path::PathBuf) -> PyResult<()> {
        py.detach(|| {
            io::copy(
                &mut std::fs::File::open(path)?,
                &mut *self.0.lock().unwrap(),
            )
        })?;
        Ok(())
    }
}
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
fn handle(mut socket: TcpStream, key: &str, handler: &Py<PyAny>) -> io::Result<()> {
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
    let valid = Python::attach(|py| -> PyResult<bool> {
        py.import("hmac")?
            .call_method1("compare_digest", (auth.as_bytes(), key.as_bytes()))?
            .extract()
    })
    .unwrap_or(false);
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
    let reply = Reply(Mutex::new(socket.try_clone()?));
    let ok = Python::attach(|py| {
        handler
            .call1(py, (method, path, host, PyBytes::new(py, &body), reply))
            .is_ok()
    });
    if !ok {
        return reject(&socket, 500);
    }
    Ok(())
}
#[pyclass(frozen)]
pub struct Server {
    listener: TcpListener,
    stop: AtomicBool,
}
#[pymethods]
impl Server {
    #[new]
    fn new() -> PyResult<Self> {
        Ok(Self {
            listener: TcpListener::bind(("127.0.0.1", 0))?,
            stop: AtomicBool::new(false),
        })
    }
    #[getter]
    fn port(&self) -> PyResult<u16> {
        Ok(self.listener.local_addr()?.port())
    }
    fn shutdown(&self) {
        if !self.stop.swap(true, Ordering::SeqCst) {
            if let Ok(addr) = self.listener.local_addr() {
                let _ = TcpStream::connect_timeout(&addr, Duration::from_secs(1));
            }
        }
    }
    fn serve(&self, py: Python<'_>, secret: String, handler: Py<PyAny>) -> PyResult<()> {
        let key = Arc::new(format!("Bearer {secret}"));
        let handler = Arc::new(handler);
        py.detach(|| {
            thread::scope(|scope| -> PyResult<()> {
                let (tx, rx) = mpsc::sync_channel::<TcpStream>(24);
                let rx = Arc::new(Mutex::new(rx));
                for _ in 0..8 {
                    let (rx, key, handler) = (rx.clone(), key.clone(), handler.clone());
                    scope.spawn(move || {
                        loop {
                            let stream = rx.lock().unwrap().recv();
                            let Ok(s) = stream else { break };
                            let _ = handle(s, &key, &handler);
                        }
                    });
                }
                while !self.stop.load(Ordering::SeqCst) {
                    let (s, _) = self.listener.accept()?;
                    if self.stop.load(Ordering::SeqCst) {
                        break;
                    }
                    if let Err(mpsc::TrySendError::Full(s)) = tx.try_send(s) {
                        let _ = reject(&s, 503);
                    }
                }
                Ok(())
            })
        })
    }
}
