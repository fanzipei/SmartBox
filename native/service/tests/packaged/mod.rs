//! Tests against a staged or installed package, with disposable profiles only.
use super::*;
use rusqlite::Connection;
use std::{env, path::Path, time::Instant};

fn worker() -> PathBuf {
    let dir = env::var_os("SMARTBOX_TEST_WORKER")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../build/native-package/worker")
        });
    dir.canonicalize()
        .expect("Build the package before running the packaged tests")
}

fn fixture(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fixtures")
        .join(name)
}

fn wait_exit(child: &mut Child) {
    let until = Instant::now() + Duration::from_secs(90);
    while Instant::now() < until {
        if let Some(status) = child.try_wait().unwrap() {
            assert!(status.success(), "{status}");
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let _ = child.kill();
    let _ = child.wait();
    panic!("process timeout")
}

#[test]
#[ignore = "requires a packaged desktop and graphical session"]
fn launch() {
    let home = tempfile::tempdir().unwrap();
    fs::create_dir(home.path().join("Documents")).unwrap();
    let exe = env::var_os("SMARTBOX_TEST_APP")
        .map(PathBuf::from)
        .unwrap_or_else(|| worker().parent().unwrap().join("SmartBox.exe"));
    let mut child = Command::new(exe)
        .env("SMARTBOX_DATA_DIR", home.path())
        .env("SMARTBOX_SMOKE", "1")
        .spawn()
        .unwrap();
    wait_exit(&mut child);
    assert!(home.path().join("ui-ready").exists());
    std::thread::sleep(Duration::from_secs(2));
}

fn jpeg(data: &V) {
    let b = B64
        .decode(data.as_str().unwrap().split(',').next_back().unwrap())
        .unwrap();
    image::load_from_memory_with_format(&b, image::ImageFormat::Jpeg).unwrap();
}

fn parse(file: &Path, visual: V, bundled: bool) -> V {
    let work = tempfile::tempdir().unwrap();
    let output = work.path().join("result.json");
    let mut cmd =
        Command::new(worker().join(format!("smartbox-parser{}", env::consts::EXE_SUFFIX)));
    cmd.current_dir(work.path())
        .arg("--extract-file")
        .arg(file)
        .arg("--extract-output")
        .arg(&output);
    if bundled {
        cmd.arg("--bundled-video-only");
    }
    if !visual.is_null() {
        let request = work.path().join("request.json");
        fs::write(&request, visual.to_string()).unwrap();
        cmd.arg("--visual").arg(request);
    }
    wait_exit(&mut cmd.spawn().unwrap());
    serde_json::from_slice(&fs::read(output).unwrap()).unwrap()
}

fn span(text: &str, pos: &V) -> String {
    let from = pos["start"].as_u64().unwrap() as usize;
    let to = pos["end"].as_u64().unwrap() as usize;
    assert!(from < to && to <= text.chars().count());
    text.chars().skip(from).take(to - from).collect()
}

#[test]
#[ignore = "requires a packaged parser, PDFium and OCR"]
fn parser() {
    let run = |name| {
        let v = parse(&fixture(name), V::Null, false);
        assert!(v["error"].as_str().unwrap_or("").is_empty(), "{name}: {v}");
        for loc in v["locations"].as_array().unwrap() {
            span(v["text"].as_str().unwrap(), loc);
        }
        v
    };
    let contains = |v: &V, label: &str, needle: &str| {
        let pos = v["locations"]
            .as_array()
            .unwrap()
            .iter()
            .find(|loc| loc["label"] == label)
            .unwrap();
        assert!(
            span(v["text"].as_str().unwrap(), pos).contains(needle),
            "{label}"
        );
    };
    contains(&run("word.docx"), "表格 1，第 1 行", "第四讲");
    let book = run("book.xlsx");
    contains(&book, "工作表「登记表」第 1 行", "2026-01-19");
    assert!(book["text"].as_str().unwrap().contains("994"));
    let slides = run("slides.pptx");
    let text = slides["text"].as_str().unwrap();
    let mid = text.find("157").unwrap();
    assert!(
        text.find("开场").unwrap() < mid
            && text.find("结尾").unwrap() > mid
            && !text.contains("ignored-media")
    );
    let pdf = run("mixed.pdf");
    contains(&pdf, "第 1 页", "first page");
    contains(&pdf, "第 2 页", "2026");
    contains(&pdf, "第 3 页", "Figure 3");
    assert_eq!(pdf["locations"][1]["method"], "ocr");
    let visual = parse(&fixture("mixed.pdf"), pdf, false);
    assert_eq!(visual["visual"][0], "第 3 页");
    jpeg(&visual["visual"][1]);
    jpeg(&parse(&fixture("mixed.pdf"), json!({"proof":"第 2 页"}), false)["image"]);
    for name in ["mixed.pdf", "slides.pptx"] {
        jpeg(&parse(&fixture(name), json!({"thumbnail":true}), false)["thumbnail"]);
    }
    assert!(
        parse(&fixture("protected.pdf"), V::Null, false)["error"]
            .as_str()
            .unwrap()
            .contains("密码")
    );
    assert!(
        run("rotated.png")["text"]
            .as_str()
            .unwrap()
            .contains("2026")
    );
    let video = run("video.mp4");
    jpeg(&video["ocr_frame"]);
    assert!(video["text"].as_str().unwrap().contains("2026"));
    #[cfg(windows)]
    println!(
        "Chinese OCR: {}",
        parse(&fixture("中文.png"), V::Null, false)["text"]
    );
}

#[cfg(windows)]
#[test]
#[ignore = "requires a Windows package with smartbox-video"]
fn video_codecs() {
    for name in [
        "H264.mp4",
        "HEVC.mp4",
        "VP9.webm",
        "AV1.mkv",
        "无损 FFV1.mkv",
        "ProRes.mov",
        "MJPEG.avi",
        "WMV2.wmv",
    ] {
        for bundled in [false, true] {
            let v = parse(&fixture(name), V::Null, bundled);
            println!("{name} {}", v["decoder"]);
            if bundled {
                assert_eq!(v["decoder"], "bundled");
            }
            jpeg(&v["ocr_frame"]);
            assert!(v["text"].as_str().unwrap().contains("2026"), "{name}");
        }
    }
    let tmp = tempfile::tempdir().unwrap();
    let bad = tmp.path().join("bad.mp4");
    fs::write(&bad, b"not video").unwrap();
    assert!(parse(&bad, V::Null, true)["ocr_frame"].is_null());
}

#[test]
#[ignore = "requires a staged worker"]
fn benchmark() {
    let s = Sandbox::launch(Some(worker()));
    for i in 0..4 {
        fs::create_dir(s.root.join(format!("demo{i}"))).unwrap();
    }
    for i in 0..600 {
        let tag = if i % 10 == 0 { "指针" } else { "算法" };
        s.put(
            &format!("demo{}/{i:04}.txt", i % 4),
            &format!("{} {tag}{}", i % 500, "练习题".repeat(300)),
        );
    }
    s.api("runtime", json!({"scan":true}));
    let deadline = Instant::now() + Duration::from_secs(180);
    loop {
        let state = s.get("state");
        if state["processing"]["read_done"] == 500
            && state["files"].as_array().unwrap().len() == 500
        {
            break;
        }
        assert!(Instant::now() < deadline, "{}", state["processing"]);
        std::thread::sleep(Duration::from_millis(500));
    }
    #[cfg(windows)]
    let memory = || {
        let output=Command::new("powershell.exe").args(["-NoProfile","-Command",&format!("Get-Process -Id {} | Select-Object WorkingSet64,PeakWorkingSet64,PrivateMemorySize64 | ConvertTo-Json -Compress",s.child.id())]).output().unwrap();
        assert!(output.status.success());
        println!("service bytes {}", String::from_utf8_lossy(&output.stdout));
    };
    #[cfg(windows)]
    memory();
    for (route, obj, count) in [
        ("state", V::Null, 500),
        ("state?workspace=demo0", V::Null, 125),
        ("processing", V::Null, 500),
        ("search", json!({"query":"指针","semantic":false}), 50),
    ] {
        let mut ms = Vec::new();
        for i in 0..21 {
            let start = Instant::now();
            let v = s.api(route, obj.clone());
            if i > 0 {
                ms.push(start.elapsed().as_secs_f64() * 1000.0);
            }
            assert_eq!(v["files"].as_array().unwrap().len(), count);
        }
        ms.sort_by(f64::total_cmp);
        println!(
            "{route} median {:.2} ms, p95 {:.2} ms",
            (ms[9] + ms[10]) / 2.,
            ms[18]
        );
    }
    #[cfg(windows)]
    memory();
}

#[test]
#[ignore = "requires a staged service"]
fn connections() {
    use std::net::TcpListener;
    let s = Sandbox::launch(Some(worker()));
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let credentials = cfg!(windows) || env::var_os("SMARTBOX_TEST_KEYRING").is_some();
    let mock = std::thread::spawn(move || {
        for (method, path, model, key) in [
            ("GET", "mini", "", "test-only"),
            ("POST", "mini", "mini", "test-only"),
            ("GET", "large", "", "test-only"),
            ("POST", "large", "large", "test-only"),
            ("POST", "saved", "offline", "synthetic-secret"),
        ] {
            if path == "saved" && !credentials {
                break;
            }
            let (mut socket, _) = listener.accept().unwrap();
            let mut input = BufReader::new(socket.try_clone().unwrap());
            let mut first = String::new();
            input.read_line(&mut first).unwrap();
            let endpoint = if method == "GET" {
                "models"
            } else {
                "chat/completions"
            };
            assert!(first.starts_with(&format!("{method} /{path}/v1/{endpoint} ")));
            let (mut size, mut authorized) = (0, false);
            loop {
                let mut line = String::new();
                input.read_line(&mut line).unwrap();
                if line.trim().is_empty() {
                    break;
                }
                let (name, value) = line.split_once(':').unwrap();
                if name.eq_ignore_ascii_case("content-length") {
                    size = value.trim().parse().unwrap();
                }
                if name.eq_ignore_ascii_case("authorization") {
                    authorized = value.trim() == format!("Bearer {key}");
                }
            }
            assert!(authorized);
            let reply = if method == "GET" {
                json!({"data":[{"id":"alpha"},{"id":"beta"},{"id":"alpha"},{"id":""}]})
            } else {
                let mut bytes = vec![0; size];
                input.read_exact(&mut bytes).unwrap();
                assert_eq!(serde_json::from_slice::<V>(&bytes).unwrap()["model"], model);
                json!({"choices":[{"message":{"content":"ok"}}]})
            }
            .to_string();
            write!(
                socket,
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{reply}",
                reply.len()
            )
            .unwrap();
        }
    });
    let before = s.get("settings");
    for (small, name) in [(true, "mini"), (false, "large")] {
        let base = format!("{url}/{name}/v1");
        let mut req = json!({"small":small,"draft":{"base_url":base,"api_key":"test-only"}});
        assert_eq!(
            s.api("list-models", req.clone())["models"],
            json!(["alpha", "beta"])
        );
        req["draft"]["model"] = json!(name);
        let reply = s.api("test-ai", req);
        assert_eq!(reply["base_url"], base);
        assert_eq!(reply["model"], name);
        assert!(!reply.to_string().contains("test-only"));
    }
    assert_eq!(before, s.get("settings"));
    if credentials {
        s.api("settings",json!({"model":"offline","base_url":format!("{url}/saved/v1"),"api_key":"synthetic-secret","ai_enabled":false}));
        assert_eq!(s.get("settings")["has_api_key"], true);
        let db = Connection::open(s._tmp.path().join("home/index.sqlite3")).unwrap();
        let raw: String = db
            .query_row("SELECT value FROM settings WHERE key='api_key'", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(!raw.contains("synthetic-secret"));
        assert!(raw.contains(if cfg!(windows) { "dpapi:" } else { "linux:" }));
        assert_eq!(s.api("test-ai", json!({}))["ok"], true);
    }
    mock.join().unwrap();
}

#[test]
#[ignore = "requires a staged service and parser"]
fn release() {
    let dir = worker();
    for entry in fs::read_dir(&dir).unwrap() {
        let file = entry.unwrap().file_name().to_string_lossy().to_lowercase();
        assert!(
            !file.contains("python")
                && !file.ends_with(".pyd")
                && !file.ends_with(".py")
                && file != "_internal"
        );
    }
    let s = Sandbox::launch(Some(dir));
    s.put("broken.docx", "broken");
    s.put("text.txt", "UTF8 文件");
    for name in [
        "word.docx",
        "book.xlsx",
        "slides.pptx",
        "rotated.png",
        "mixed.pdf",
        "video.mp4",
    ] {
        let path = s.root.join(name);
        fs::copy(fixture(name), &path).unwrap();
        fs::File::options()
            .write(true)
            .open(path)
            .unwrap()
            .set_modified(SystemTime::now() - Duration::from_secs(10))
            .unwrap();
    }
    s.api("runtime", json!({"scan":true,"watch":true}));
    let db = Connection::open(s._tmp.path().join("home/index.sqlite3")).unwrap();
    let deadline = Instant::now() + Duration::from_secs(150);
    loop {
        let ready:usize=db.query_row("SELECT count(*) FROM files WHERE deleted=0 AND parse_state NOT IN ('reading','pending')",[],|r|r.get(0)).unwrap();
        if ready == 8 {
            break;
        }
        assert!(Instant::now() < deadline, "only {ready} files completed");
        std::thread::sleep(Duration::from_millis(300));
    }
    for (name, needle) in [
        ("text.txt", "UTF8"),
        ("word.docx", "指针"),
        ("book.xlsx", "994"),
        ("slides.pptx", "开场"),
        ("rotated.png", "2026"),
        ("mixed.pdf", "2026"),
        ("video.mp4", "2026"),
    ] {
        let text: String = db
            .query_row("SELECT text FROM files WHERE path=?1", [name], |r| r.get(0))
            .unwrap();
        assert!(text.contains(needle), "{name}: {text}");
    }
    for _ in 0..25 {
        assert_eq!(s.get("state")["files"].as_array().unwrap().len(), 8);
    }
    let state = s.get("state");
    assert!(!state.to_string().contains("ocr_frame"));
    let pdf = state["files"]
        .as_array()
        .unwrap()
        .iter()
        .find(|f| f["path"] == "mixed.pdf")
        .unwrap();
    let proof = s.api(
        "workflows",
        json!({"action":"proof","file":pdf["id"],"page":"第 2 页","field":"编号","value":"2026"}),
    );
    assert!(
        proof["text"].as_str().unwrap().contains("2026")
            && proof["image"].as_str().is_some_and(|v| !v.is_empty())
    );
    let details = s.get("processing");
    let files = details["files"].as_array().unwrap();
    assert_eq!(files.len(), 8);
    assert_eq!(
        files.iter().find(|f| f["path"] == "broken.docx").unwrap()["retryable"],
        true
    );
    let hits = s.api("search", json!({"query":"指针","semantic":false}));
    let hits = hits["files"].as_array().unwrap();
    assert!(hits.iter().any(
        |f| f["path"] == "word.docx" && f["search_excerpt"].as_str().unwrap().contains("指针")
    ));
    for f in hits {
        for field in ["text", "source_spans", "_metadata"] {
            assert!(f.get(field).is_none());
        }
    }
}
