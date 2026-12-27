use super::*;
pub fn init(db: &mut Db, root: &str) -> Result<()> {
    db.execute_batch("PRAGMA journal_mode=WAL;")?;
    let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
    tx.execute_batch(include_str!("../../../smartbox/index.sql"))?;
    tx.execute_batch("CREATE TABLE IF NOT EXISTS hashtag_catalog(name TEXT PRIMARY KEY COLLATE NOCASE,active INTEGER NOT NULL DEFAULT 1);
 CREATE TABLE IF NOT EXISTS hashtag_edges(parent TEXT COLLATE NOCASE,child TEXT COLLATE NOCASE,PRIMARY KEY(parent,child));
 CREATE TABLE IF NOT EXISTS hashtag_alias(source TEXT PRIMARY KEY COLLATE NOCASE,target TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS hashtag_parent_overrides(name TEXT PRIMARY KEY COLLATE NOCASE);
 CREATE TABLE IF NOT EXISTS workspace_tags(workspace TEXT,name TEXT COLLATE NOCASE,PRIMARY KEY(workspace,name));
 CREATE TABLE IF NOT EXISTS flow_checks(flow TEXT,key TEXT,data TEXT,PRIMARY KEY(flow,key));
 CREATE TABLE IF NOT EXISTS patent_edits(flow TEXT,number TEXT,edits TEXT,PRIMARY KEY(flow,number));
 CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY,config TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS workflow_rows(flow TEXT,hash TEXT,signature TEXT,extracted TEXT,edits TEXT DEFAULT '{}',error TEXT,PRIMARY KEY(flow,hash));
 CREATE TABLE IF NOT EXISTS documents_intake_moves(id TEXT PRIMARY KEY,at REAL NOT NULL,name TEXT NOT NULL,path TEXT NOT NULL,checksum TEXT NOT NULL,vault TEXT NOT NULL,undone INTEGER NOT NULL DEFAULT 0,origin TEXT DEFAULT 'documents');")?;
    for col in [
        "parse_state TEXT DEFAULT 'pending'",
        "source_spans TEXT",
        "hashtags TEXT DEFAULT '[]'",
        "display_name TEXT DEFAULT ''",
        "tag_manual INTEGER DEFAULT 0",
        "meta_revision INTEGER DEFAULT 1",
        "pinned INTEGER DEFAULT 0",
        "importance INTEGER DEFAULT 0",
        "access_count INTEGER DEFAULT 0",
        "last_access REAL DEFAULT 0",
        "asset_state TEXT DEFAULT 'unsupported'",
        "asset_error TEXT DEFAULT ''",
    ] {
        if tx.query_row(
            "SELECT count(*) FROM pragma_table_info('files') WHERE name=?",
            [col.split(' ').next().unwrap()],
            |r| r.get::<_, i32>(0),
        )? == 0
        {
            tx.execute_batch(&format!("ALTER TABLE files ADD COLUMN {col}"))?
        }
    }
    if tx.query_row(
        "SELECT count(*) FROM pragma_table_info('documents_intake_moves') WHERE name='origin'",
        [],
        |r| r.get::<_, i32>(0),
    )? == 0
    {
        tx.execute_batch(
            "ALTER TABLE documents_intake_moves ADD COLUMN origin TEXT DEFAULT 'documents'",
        )?
    }
    tx.execute_batch(
        "UPDATE files SET parse_state='pending' WHERE parse_state='reading';
 CREATE INDEX IF NOT EXISTS sb_parse_queue ON files(parse_state,updated,id) WHERE deleted=0;
 CREATE INDEX IF NOT EXISTS sb_hash_live ON files(hash) WHERE deleted=0;
 CREATE INDEX IF NOT EXISTS sb_ai_queue ON files(state,parse_state,updated,id) WHERE deleted=0;",
    )?;
    // Retry only metadata-only old slides and failed video decodes once, also
    // for inactive vaults. Do not reset user labels, edits or successful reads.
    if setting(&tx, "legacy_video_reader_v1")?.is_null() {
        tx.execute_batch("UPDATE files SET parse_state='pending',state='pending',error=''
            WHERE (parse_state='metadata' AND (lower(path) LIKE '%.ppt' OR lower(path) LIKE '%.pps'))
            OR (parse_state='error' AND (lower(path) LIKE '%.mov' OR lower(path) LIKE '%.mp4'
            OR lower(path) LIKE '%.m4v' OR lower(path) LIKE '%.wmv' OR lower(path) LIKE '%.avi'
            OR lower(path) LIKE '%.webm' OR lower(path) LIKE '%.mkv'));
            INSERT OR REPLACE INTO settings(key,value) VALUES('legacy_video_reader_v1','true');")?;
    }
    let existing = !setting(&tx, "vault")?.is_null();
    let defaults = json!({"vault":root,"vault_confirmed":existing,"documents_intake":false,"auto_organize":false,"base_url":"","model":"","api_key":"","ai_enabled":false,"myllm_enabled":false,"myllm_base_url":"","myllm_model":"","myllm_api_key":"","myllm_visual_model":"","image_filter_mode":"local"});
    for (k, v) in defaults.as_object().unwrap() {
        tx.execute(
            "INSERT OR IGNORE INTO settings VALUES(?,?)",
            params![k, v.to_string()],
        )?;
    }
    tx.commit()?;
    Ok(())
}
pub fn load(db: &Db) -> Result<V> {
    let mut obj = json!({});
    for r in rows(db, "SELECT key,value FROM settings", [])? {
        obj[r.s("key")] = r.decode("value");
    }
    Ok(obj)
}
pub fn setup(c: &V) -> &'static str {
    if c["vault_confirmed"] != true {
        "first"
    } else if fs::read_dir(c.s("vault")).is_err() {
        "unavailable"
    } else if c.s("base_url").is_empty()
        || c.s("model").is_empty()
        || (c["myllm_enabled"] == true
            && (c.s("myllm_model").is_empty() || c.s("myllm_base_url").is_empty()))
    {
        "provider"
    } else {
        ""
    }
}
pub fn public(c: &V) -> V {
    let mut v = json!({"setup":setup(c),"has_api_key":!c.s("api_key").is_empty(),"has_myllm_key":!c.s("myllm_api_key").is_empty()});
    for k in [
        "vault",
        "documents_intake",
        "auto_organize",
        "base_url",
        "model",
        "ai_enabled",
        "myllm_enabled",
        "myllm_base_url",
        "myllm_model",
        "myllm_visual_model",
        "image_filter_mode",
    ] {
        v[k] = c[k].clone()
    }
    v
}
fn provider(c: &V, draft: &V, small: bool, check: bool) -> Result<(String, String, String)> {
    let prefix = if small { "myllm_" } else { "" };
    let stored = |k: &str| c.s(&format!("{prefix}{k}"));
    let field = |k: &str| {
        draft[k]
            .as_str()
            .unwrap_or_else(|| stored(k))
            .trim()
            .to_owned()
    };
    let base = field("base_url");
    let model = field("model");
    let changed = base.trim_end_matches('/') != stored("base_url").trim_end_matches('/');
    let action = draft.s("key_action");
    ensure!(matches!(action, "" | "clear" | "reuse"), "密钥操作无效");
    let supplied = draft.s("api_key").trim();
    let key = if action == "clear" {
        ensure!(
            changed
                && matches!(
                    url::Url::parse(&base)?.host_str(),
                    Some("localhost" | "127.0.0.1" | "[::1]")
                ),
            "仅切换到本地时可清空密钥"
        );
        String::new()
    } else if !supplied.is_empty() {
        supplied.to_owned()
    } else {
        ensure!(
            !changed || stored("api_key").is_empty() || action == "reuse",
            "接口地址已改变，请重新输入密钥或确认复用"
        );
        secrets::open(stored("api_key"))?
    };
    if check {
        operations::endpoint(&base, &model, !key.is_empty())?;
    }
    Ok((base, model, key))
}
pub fn save(app: &App, db: &mut Db, d: &V, vault_only: bool) -> Result<()> {
    let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
    let mut c = load(&tx)?;
    if !vault_only {
        for k in ["documents_intake", "ai_enabled", "myllm_enabled"] {
            if let Some(v) = d.get(k) {
                ensure!(v.is_boolean(), "开关设置无效");
                c[k] = v.clone()
            }
        }
        for small in [false, true] {
            let p = if small { "myllm_" } else { "" };
            let mut draft = json!({});
            for k in ["base_url", "model", "api_key", "key_action"] {
                let name = format!("{p}{k}");
                if let Some(v) = d.get(&name) {
                    ensure!(v.is_string(), "模型配置格式无效");
                    draft[k] = v.clone()
                }
            }
            if small && c["myllm_enabled"] != true && draft == json!({}) {
                continue;
            }
            let (url, model, key) =
                provider(&c, &draft, small, !small || c["myllm_enabled"] == true)?;
            c[format!("{p}base_url")] = json!(url);
            c[format!("{p}model")] = json!(model);
            if draft.s("key_action") == "clear" || !draft.s("api_key").trim().is_empty() {
                c[format!("{p}api_key")] = json!(secrets::seal(&key)?)
            }
        }
        if d["myllm_visual_model"].is_string() {
            c["myllm_visual_model"] = json!(d.s("myllm_visual_model").trim())
        }
    }
    if d.get("vault").is_some() {
        let path = Path::new(d.s("vault"));
        ensure!(path.is_absolute(), "请选择绝对路径");
        let prev = Path::new(c.s("vault"));
        let changed = path != prev;
        ensure!(
            !changed || c["vault_confirmed"] != true || d["confirm_switch"] == true,
            "请确认切换目录"
        );
        ensure!(
            changed || c["vault_confirmed"] != true || path.is_dir(),
            "原目录不可用"
        );
        fs::create_dir_all(path)?;
        fs::read_dir(path)?;
        let canonical = path.canonicalize()?;
        let home = app.home.canonicalize()?;
        ensure!(
            !canonical.starts_with(&home)
                && !home.starts_with(&canonical)
                && !linked(&path.symlink_metadata()?),
            "不能选择程序数据目录或链接"
        );
        if changed {
            tx.execute(
                "INSERT OR REPLACE INTO vault_members SELECT id,? FROM files WHERE deleted=0",
                [c.s("vault")],
            )?;
            tx.execute(
                "UPDATE files SET deleted=1,revision=revision+1 WHERE deleted=0",
                [],
            )?;
            tx.execute("UPDATE files SET deleted=0,revision=revision+1,parse_state=CASE WHEN parse_state='reading' THEN 'pending' ELSE parse_state END WHERE id IN (SELECT id FROM vault_members WHERE root=?)",[d.s("vault")])?;
            tx.execute("DELETE FROM vault_members WHERE root=?", [d.s("vault")])?;
        }
        c["vault"] = d["vault"].clone();
        c["vault_confirmed"] = json!(true)
    } else {
        ensure!(!vault_only, "请选择目录")
    }
    for k in [
        "vault",
        "vault_confirmed",
        "documents_intake",
        "ai_enabled",
        "myllm_enabled",
        "base_url",
        "model",
        "api_key",
        "myllm_model",
        "myllm_visual_model",
        "myllm_base_url",
        "myllm_api_key",
    ] {
        tx.execute(
            "REPLACE INTO settings VALUES(?,?)",
            params![k, c[k].to_string()],
        )?;
    }
    tx.commit()?;
    Ok(())
}
fn chat(p: (String, String, String), small: bool, content: V, tokens: u32) -> Result<String> {
    let (base, model, key) = p;
    let body = json!({"model":model,"messages":[{"role":"user","content":content}],"stream":false,"max_tokens":tokens,"temperature":0.1});
    operations::chat(base, model, key, &serde_json::to_vec(&body)?, small, false)
}
pub fn models(c: &V, d: &V) -> Result<V> {
    let draft = &d["draft"];
    ensure!(draft["base_url"].is_string(), "请填写接口地址");
    let (base, _, key) = provider(c, draft, d["small"] == true, false)?;
    Ok(json!({"models":operations::models(&base,&key)?}))
}
pub fn test(c: &V, d: &V) -> Result<V> {
    let small = d["small"] == true;
    let draft = &d["draft"];
    ensure!(
        draft.is_null() || draft["base_url"].is_string() && draft["model"].is_string(),
        "请填写接口地址和模型名称"
    );
    let p = provider(c, draft, small, true)?;
    let res = json!({"base_url":p.0,"model":p.1,"ok":true});
    let body = json!({"model":p.1,"messages":[{"role":"user","content":"Reply only with OK."}],"stream":false,"max_tokens":256});
    operations::chat(p.0, p.1, p.2, &serde_json::to_vec(&body)?, small, true)?;
    Ok(res)
}
pub fn ai(c: &V, content: V, large: bool) -> Result<String> {
    ensure!(c["ai_enabled"] == true, "请先启用 AI");
    let visual = content.is_array();
    let small =
        !large && c["myllm_enabled"] == true && (!visual || !c.s("myllm_visual_model").is_empty());
    let mut p = provider(c, &V::Null, small, true)?;
    if small && visual {
        p.1 = c.s("myllm_visual_model").into()
    }
    chat(p, small, content, if large { 4096 } else { 2048 })
}
pub fn object(text: &str) -> Result<V> {
    let start = text.find('{').context("未返回结构化结果")?;
    let end = text.rfind('}').context("结果不完整")?;
    ensure!(start < end, "结果格式错误");
    Ok(serde_json::from_str(&text[start..=end])?)
}
fn keywords(n: &str, d: &str) -> Vec<String> {
    let text=Regex::new("用于|主要|有关|相关|整理|归档|收集|保存|存放|管理|包含|包括|比如|例如|以及|文件夹|文件|资料|材料|等|的|和|与|或|及").unwrap().replace_all(d," ");
    let mut out = vec![];
    for term in std::iter::once(n).chain(text.split(|c:char|!c.is_alphanumeric())).chain("报销 发票 合同 协议 账单 差旅 机票 行程单 住宿 预算 凭证 专利 证书 论文 课件 讲义 申报 采购 收据 简历 会议纪要 照片 教案 作业".split(' ').filter(|t|d.contains(t))){
 if (2..=48).contains(&term.chars().count())&&!out.contains(&term.to_lowercase()){out.push(term.to_lowercase())}
 }
    out.truncate(30);
    out
}
fn read(p: &Path, max: u64) -> Result<String> {
    if !p.try_exists()? {
        return Ok(String::new());
    }
    let m = p.symlink_metadata()?;
    ensure!(
        !linked(&m) && m.is_file() && m.len() <= max,
        "配置文件无效或过大"
    );
    Ok(fs::read_to_string(p)?
        .trim_start_matches('\u{feff}')
        .to_string())
}
fn config_dir(path: &Path) -> Result<PathBuf> {
    for entry in fs::read_dir(path)? {
        let p = entry?.path();
        if p.file_name()
            .unwrap_or_default()
            .eq_ignore_ascii_case("README")
        {
            ensure!(
                p.is_dir() && !linked(&p.symlink_metadata()?),
                "README 必须是常规目录"
            );
            return Ok(p);
        }
    }
    Ok(path.join("README"))
}
pub fn workspace(root: &Path, n: &str) -> Result<V> {
    if !n.is_empty() {
        ensure!(
            valid_part(n) && !skip(n, true, true) && !n.starts_with('.'),
            "目录名无效"
        )
    }
    let p = root.join(n);
    ensure!(
        p.is_dir() && !linked(&p.symlink_metadata()?),
        "工作区不存在"
    );
    let mut v = json!({"name":n,"directory":p,"auto":true,"custom":false,"configured":false,"error":"","description":"","keywords":[],"ask":"","search":"","tags":"","readme":""});
    if n.is_empty() {
        return Ok(v);
    }
    let load = || -> Result<V> {
        let dir = config_dir(&p)?;
        let raw = read(&dir.join("config.json"), 12000)?;
        let data = if raw.is_empty() {
            json!({})
        } else {
            serde_json::from_str(&raw)?
        };
        ensure!(data.is_object(), "配置格式错误");
        let mut w = v.clone();
        for name in ["ask", "search", "tags", "readme"] {
            w[name] = json!(read(
                &dir.join(format!("{name}.md")),
                if name == "readme" { 12000 } else { 4000 }
            )?)
        }
        w["description"] = json!(cut(data.s("description"), 200));
        w["auto"] = json!(data.get("auto_route").is_none() || data["auto_route"] == true);
        w["custom"] = json!(data.get("folder_keywords").is_some());
        w["keywords"] = data
            .get("folder_keywords")
            .cloned()
            .unwrap_or_else(|| json!(keywords(n, data.s("description"))));
        ensure!(
            w["keywords"].is_array() && w["keywords"].list().iter().all(V::is_string),
            "归档关键词无效"
        );
        w["aliases"] = data["search_aliases"].clone();
        w["answer_source_limit"] = data["answer_source_limit"].clone();
        w["configured"] = json!(
            ["description", "ask", "tags", "search", "readme"]
                .iter()
                .any(|k| !w.s(k).is_empty())
        );
        Ok(w)
    };
    match load() {
        Ok(w) => Ok(w),
        Err(e) => {
            v["error"] = json!(e.to_string());
            v["auto"] = json!(false);
            Ok(v)
        }
    }
}
pub fn folders(root: &Path) -> Result<Rows> {
    let mut out = vec![];
    for item in fs::read_dir(root)? {
        let item = item?;
        if item.file_type()?.is_dir() {
            if let Ok(w) = workspace(root, &item.file_name().to_string_lossy()) {
                out.push(w)
            }
        }
    }
    out.sort_by_key(|v| v.s("name").to_lowercase());
    Ok(out)
}
pub fn configure(root: &Path, d: &V) -> Result<V> {
    let n = d.s("name").trim();
    let desc = d.s("description").trim();
    ensure!(
        valid_part(n)
            && visible(n)
            && !n.starts_with('.')
            && n.chars().count() <= 80
            && desc.chars().count() <= 200,
        "目录名或说明无效"
    );
    let words = d
        .get("keywords")
        .cloned()
        .unwrap_or_else(|| json!(keywords(n, desc)));
    if d["action"] == "suggest" {
        return Ok(json!({"keywords":words}));
    }
    ensure!(
        words.is_array()
            && words.list().len() <= 40
            && words
                .list()
                .iter()
                .all(|v| (2..=48).contains(&v.as_str().unwrap_or("").trim().chars().count())),
        "关键词格式错误"
    );
    let p = root.join(n);
    match d.s("action") {
        "create" => fs::create_dir(&p)?,
        "edit" => {
            workspace(root, n)?;
        }
        _ => bail!("操作无效"),
    };
    let dir = config_dir(&p)?;
    if !dir.exists() {
        fs::create_dir(&dir)?;
    }
    let path = dir.join("config.json");
    let raw = read(&path, 12000)?;
    let mut val = if raw.is_empty() {
        json!({})
    } else {
        serde_json::from_str(&raw)?
    };
    ensure!(val.is_object(), "目录配置无效");
    val["description"] = json!(desc);
    val["folder_keywords"] = words;
    val["auto_route"] = json!(d["auto"] != false);
    let encoded = serde_json::to_vec_pretty(&val)?;
    ensure!(encoded.len() <= 12000, "目录配置过长");
    let mut tmp = tempfile::NamedTempFile::new_in(&dir)?;
    tmp.write_all(&encoded)?;
    tmp.persist(path)?;
    for (name, body) in [
        ("readme", format!("# {n}\n\n{desc}\n")),
        ("ask", "请引用原文位置，缺少依据时标注待核实。".into()),
        ("tags", "优先使用已有的宽泛主题标签。".into()),
        ("search", "结合目录用途及关键词检索。".into()),
    ] {
        let dest = dir.join(format!("{name}.md"));
        if !dest.try_exists()? {
            fs::File::create_new(dest)?.write_all(body.as_bytes())?
        }
    }
    workspace(root, n)
}
