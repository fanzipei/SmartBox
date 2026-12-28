//! Local API regression tests. The default sandbox deliberately has no parser.
mod packaged;
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use serde_json::{Value as V, json};
use std::{
    fs,
    io::{BufRead, BufReader, Cursor, Read, Write},
    path::PathBuf,
    process::{Child, Command, Stdio},
    time::{Duration, SystemTime},
};
const KEY: &str = "synthetic-desktop-session-token";
struct Sandbox {
    child: Child,
    url: String,
    root: PathBuf,
    _tmp: tempfile::TempDir,
}
impl Drop for Sandbox {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Sandbox {
    fn start() -> Self {
        Self::launch(None)
    }
    fn launch(worker: Option<PathBuf>) -> Self {
        let tmp = tempfile::tempdir().unwrap();
        let home = tmp.path().join("home");
        let root = tmp.path().join("Vault");
        let path = if let Some(worker) = &worker {
            // Simulate upgrading an old index before the extended columns exist.
            fs::create_dir(&home).unwrap();
            fs::create_dir(&root).unwrap();
            let db = rusqlite::Connection::open(home.join("index.sqlite3")).unwrap();
            db.execute_batch(include_str!("../src/index.sql")).unwrap();
            db.execute(
                "INSERT INTO settings VALUES('vault',?1)",
                [json!(root).to_string()],
            )
            .unwrap();
            worker.join(format!("smartbox-service{}", std::env::consts::EXE_SUFFIX))
        } else {
            let copy = tmp
                .path()
                .join(format!("test-helper{}", std::env::consts::EXE_SUFFIX));
            fs::copy(env!("CARGO_BIN_EXE_smartbox-service"), &copy).unwrap();
            copy
        };
        let mut child = Command::new(path)
            .env("SMARTBOX_DESKTOP_KEY", KEY)
            .arg("--home")
            .arg(home)
            .arg("--default-vault")
            .arg(&root)
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut line = String::new();
        BufReader::new(child.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        let url = line
            .trim()
            .strip_prefix("SmartBox ready: ")
            .unwrap()
            .to_owned();
        let s = Self {
            child,
            url,
            root,
            _tmp: tmp,
        };
        if worker.is_none() {
            assert_eq!(s.get("state")["setup"], "first");
            assert!(!s.root.exists());
            s.api("vault", json!({"vault":s.root}));
        }
        assert_eq!(s.get("state")["setup"], "provider");
        s.api(
            "settings",
            json!({"base_url":"http://127.0.0.1:1/v1","model":"offline","ai_enabled":false}),
        );
        s
    }
    fn raw(&self, route: &str, v: V) -> (u16, Vec<u8>) {
        let a: ureq::Agent = ureq::Agent::config_builder()
            .proxy(None)
            .http_status_as_error(false)
            .timeout_global(Some(Duration::from_secs(8)))
            .build()
            .into();
        let addr = format!("{}/api/{route}", self.url);
        let auth = format!("Bearer {KEY}");
        let mut r = if v.is_null() {
            a.get(addr).header("Authorization", auth).call()
        } else {
            a.post(addr)
                .header("Authorization", auth)
                .send(v.to_string().as_bytes())
        }
        .unwrap();
        (r.status().as_u16(), r.body_mut().read_to_vec().unwrap())
    }
    fn api(&self, r: &str, o: V) -> V {
        let (status, raw) = self.raw(r, o);
        assert_eq!(status, 200, "{r} {}", String::from_utf8_lossy(&raw));
        serde_json::from_slice(&raw).unwrap()
    }
    fn get(&self, r: &str) -> V {
        self.api(r, V::Null)
    }
    fn wait(&self, route: &str, data: V, cond: impl Fn(&V) -> bool) -> V {
        for _ in 0..100 {
            let v = self.api(route, data.clone());
            if cond(&v) {
                return v;
            }
            std::thread::sleep(Duration::from_millis(70))
        }
        panic!("timeout: {}", self.get("state"))
    }
    fn put(&self, name: &str, data: &str) {
        let mut f = fs::File::create(self.root.join(name)).unwrap();
        f.write_all(data.as_bytes()).unwrap();
        f.set_modified(SystemTime::now() - Duration::from_secs(4))
            .unwrap();
    }
}
#[test]
fn files_and_tags() {
    let s = Sandbox::start();
    s.api(
        "workspace",
        json!({"action":"create","name":"Demo","description":"测试课件","auto":false}),
    );
    s.put("Demo/a.txt", "数组指针课程");
    s.put("Demo/b.txt", "数组指针课程");
    s.put("Demo/desktop.ini", "ignored");
    s.api("scan", json!({}));
    let data = s.wait("state", V::Null, |v| v["processing"]["read_done"] == 1);
    let file = &data["files"][0];
    assert_eq!(file["copy_count"], 2);
    assert_eq!(data["stats"]["original_count"], 2);
    let id = &file["id"];
    s.api(
        "metadata",
        json!({"ids":[id],"hashtags":["计算机"],"display_name":"第一讲","pinned":true}),
    );
    s.api(
        "hashtags",
        json!({"action":"parents","name":"计算机","parents":["教学"]}),
    );
    let found = s.api(
        "search",
        json!({"workspace":"Demo","query":"指针","hashtags":["教学","计算机"],"semantic":false}),
    );
    assert_eq!(found["files"][0]["name"], "第一讲.txt");
    assert!(found["files"][0].get("text").is_none());
    let plan = s.api("export/preview", json!({"ids":[id]}));
    assert_eq!(
        s.raw("export", json!({"ids":[id],"plan_token":"wrong"})).0,
        400
    );
    let (status, b) = s.raw(
        "export",
        json!({"ids":[id],"plan_token":plan["plan_token"]}),
    );
    assert_eq!(status, 200);
    let mut z = zip::ZipArchive::new(Cursor::new(b)).unwrap();
    let mut text = String::new();
    z.by_name("第一讲.txt")
        .unwrap()
        .read_to_string(&mut text)
        .unwrap();
    assert_eq!(text, "数组指针课程");
    assert!(s.root.join("Demo/a.txt").is_file());
    s.api("files/reprocess", json!({"preserve_manual":true}));
    assert_eq!(
        s.wait("state", V::Null, |x| x["processing"]["read_done"] == 1)["files"][0]["hashtags"],
        json!(["计算机"])
    );
    assert_ne!(
        s.raw("files/import", json!({"path":"../out.txt","data":""}))
            .0,
        200
    );
    assert_ne!(
        s.raw("files/import", json!({"path":"Demo/a.txt","data":""}))
            .0,
        200
    );
    let next = s._tmp.path().join("other");
    s.api("vault", json!({"vault":next,"confirm_switch":true}));
    assert_eq!(s.get("state")["files"], json!([]));
    s.api("vault", json!({"vault":s.root,"confirm_switch":true}));
    assert_eq!(s.get("state")["files"][0]["name"], "第一讲.txt");
}
#[test]
fn workflows() {
    let s = Sandbox::start();
    s.put("one.txt","发明名称：示例甲\n专利号：ZL202010123456.1\n发明人：甲；乙\n发明名称：示例乙\n专利号：ZL202110123456.2\n发明人：丙");
    s.put(
        "two.txt",
        "发明名称：示例甲\n专利号：ZL202010123456.1\n发明人：甲；乙",
    );
    s.api("scan", json!({}));
    let id=s.api("workflows",json!({"action":"save","name":"专利列表","backfill":true,"fields":["专利号","发明人","专利名称","专利类型"],"person":"乙"}))["id"].clone();
    let list = json!({"action":"list"});
    let v = s.wait("workflows", list.clone(), |v| {
        v["items"][0]["rows"]
            .as_array()
            .is_some_and(|r| r.len() == 2 && r.iter().all(|r| r["pending"] == false))
    });
    let rows = v["items"][0]["rows"].as_array().unwrap();
    let r = rows
        .iter()
        .find(|r| r["values"]["专利号"] == "ZL202010123456.1")
        .unwrap();
    assert_eq!(r["sources"].as_array().unwrap().len(), 2);
    assert_eq!(r["rank"], "2");
    assert_eq!(r["values"]["专利名称"], "示例甲");
    s.api("workflows",json!({"action":"correct","id":id,"hash":r["hash"],"values":{"发明人":"甲；丁"},"confirm":["发明人"],"expected":r["values"]}));
    let out = s.api("workflows", list);
    assert!(
        out["items"][0]["rows"]
            .as_array()
            .unwrap()
            .iter()
            .any(|r| r["checks"]["发明人"] == "已确认")
    );
    let out = s.api("workflows", json!({"action":"export","id":id}));
    let mut zip = zip::ZipArchive::new(Cursor::new(
        B64.decode(out["data"].as_str().unwrap()).unwrap(),
    ))
    .unwrap();
    assert!(zip.by_name("xl/worksheets/sheet2.xml").is_ok());
}
#[test]
fn routing_and_undo() {
    let s = Sandbox::start();
    s.api(
        "workspace",
        json!({"action":"create","name":"Receipts","keywords":["票据"]}),
    );
    for index in 0..8 {
        let name = format!("票据{index}.txt");
        let target = format!("Receipts/{name}");
        s.put(&name, "合成归档测试");
        s.api("scan", json!({}));
        let moves = s.wait("intake/notifications", V::Null, |v| v[0]["path"] == target);
        s.api("intake/undo", json!({"id":moves[0]["id"]}));
        s.api("scan", json!({}));
        assert_eq!(
            fs::read_to_string(s.root.join(&name)).unwrap(),
            "合成归档测试"
        );
        assert_eq!(s.get("intake/notifications"), json!([]));
    }
    for index in 0..8 {
        assert!(s.root.join(format!("票据{index}.txt")).is_file());
    }
}
#[test]
fn split_http_headers() {
    let s = Sandbox::start();
    let host = s.url.trim_start_matches("http://");
    for _ in 0..24 {
        let mut c = std::net::TcpStream::connect(host).unwrap();
        write!(c,"POST /api/runtime HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {KEY}\r\nContent-Length: 2\r\n\r\n").unwrap();
        std::thread::sleep(Duration::from_millis(8));
        c.write_all(b"{}").unwrap();
        let mut response = String::new();
        c.read_to_string(&mut response).unwrap();
        assert!(response.starts_with("HTTP/1.1 200"))
    }
}
#[test]
fn model_routing_and_consent() {
    let s = Sandbox::start();
    let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", server.local_addr().unwrap());
    let (tx, rx) = std::sync::mpsc::channel();
    let (resume, paused) = std::sync::mpsc::channel();
    let model = std::thread::spawn(move || {
        for i in 0..3 {
            let (mut stream, _) = server.accept().unwrap();
            let mut req = BufReader::new(stream.try_clone().unwrap());
            let mut header = String::new();
            loop {
                let mut line = String::new();
                req.read_line(&mut line).unwrap();
                if line.trim().is_empty() {
                    break;
                }
                header.push_str(&line)
            }
            let len: usize = header
                .lines()
                .find_map(|l| {
                    l.to_lowercase()
                        .strip_prefix("content-length:")
                        .map(|n| n.trim().parse().unwrap())
                })
                .unwrap();
            let mut body = vec![0; len];
            req.read_exact(&mut body).unwrap();
            let data: V = serde_json::from_slice(&body).unwrap();
            tx.send((header, data)).unwrap();
            if i == 0 {
                paused.recv_timeout(Duration::from_secs(10)).unwrap();
            }
            let result = if i == 2 {
                "仅选中内容 [1]".to_owned()
            } else {
                json!({"type":"教学课件","summary":"测试摘要","hashtags":["教学"],"fields":{"课程":{"value":"指针","quote":"指针"}}}).to_string()
            };
            let response = json!({"choices":[{"message":{"content":result}}]}).to_string();
            write!(stream,"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{response}",response.len()).unwrap();
        }
    });
    s.put("first.txt", "指针 alpha");
    s.api("scan", json!({}));
    s.api("settings",json!({"ai_enabled":true,"model":"large","base_url":format!("{url}/large/v1"),"myllm_enabled":true,"myllm_model":"mini","myllm_base_url":format!("{url}/mini/v1")}));
    let (h, m) = rx.recv_timeout(Duration::from_secs(10)).unwrap();
    assert!(h.starts_with("POST /mini/v1/"));
    assert_eq!(m["model"], "mini");
    s.put("second.txt", "指针 bravo");
    s.api("scan", json!({}));
    s.wait("state", V::Null, |v| v["processing"]["read_done"] == 2);
    resume.send(()).unwrap();
    assert_eq!(
        rx.recv_timeout(Duration::from_secs(10)).unwrap().1["model"],
        "mini"
    );
    s.wait("state", V::Null, |v| {
        v["files"]
            .as_array()
            .unwrap()
            .iter()
            .all(|d| d["state"] == "ready")
    });
    let preview = s.api("ask/preview", json!({"question":"指针"}));
    assert_eq!(preview["sources"].as_array().unwrap().len(), 2);
    let mut request = json!({"question":"指针","source_ids":[preview["sources"][0]["id"]],"selection_token":"outdated"});
    assert_eq!(s.raw("ask", request.clone()).0, 400);
    request["selection_token"] = preview["selection_token"].clone();
    let reply = s.api("ask", request);
    assert_eq!(reply["sources"].as_array().unwrap().len(), 1);
    let (h, m) = rx.recv_timeout(Duration::from_secs(5)).unwrap();
    assert!(h.starts_with("POST /large/v1/"));
    assert_eq!(m["model"], "large");
    let prompt = m["messages"][0]["content"].as_str().unwrap();
    assert_ne!(prompt.contains("alpha"), prompt.contains("bravo"));
    model.join().unwrap();
}

#[test]
fn zip_member_reuse_and_missing_parser() {
    let s = Sandbox::start();
    let path = s.root.join("docs.zip");
    let mut archive = zip::ZipWriter::new(fs::File::create(&path).unwrap());
    for (name, content) in [
        ("a.txt", "第一份"),
        ("b.txt", "第二份"),
        ("copy.txt", "第一份"),
    ] {
        archive
            .start_file(name, zip::write::SimpleFileOptions::default())
            .unwrap();
        archive.write_all(content.as_bytes()).unwrap();
    }
    archive
        .finish()
        .unwrap()
        .set_modified(SystemTime::now() - Duration::from_secs(3))
        .unwrap();
    s.put("source.txt", "第一份");
    s.put("broken.pdf", "broken");
    s.api("scan", json!({}));
    let v = s.wait("state", V::Null, |v| {
        v["processing"]["read_done"] == 2 && v["processing"]["read_errors"] == 1
    });
    let zip = v["files"]
        .as_array()
        .unwrap()
        .iter()
        .find(|d| d["name"] == "docs.zip")
        .unwrap();
    let members = zip["understanding"]["members"].as_array().unwrap();
    assert_eq!(members.len(), 3);
    assert_eq!(members[0]["status"], "已关联");
    assert_eq!(members[1]["summary"], "第二份");
    let results = s.api("search", json!({"query":"第二份","semantic":false}));
    assert_eq!(results["files"][0]["name"], "docs.zip");
}
