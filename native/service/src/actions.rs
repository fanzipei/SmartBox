use super::*;
pub fn notifications(db: &Db, c: &V, o: &V) -> Result<Rows> {
    let since = o["since"]
        .as_f64()
        .or_else(|| o.s("since").parse().ok())
        .unwrap_or(0.);
    rows(
        db,
        "SELECT id,name,path FROM documents_intake_moves WHERE at>=? AND undone=0 AND vault=? ORDER BY at,id",
        params![since, c.s("vault")],
    )
}
fn target(name: &str, text: &str, dirs: &[V]) -> Option<String> {
    let e = ext(name);
    let head = cut(text, 1600).to_lowercase();
    let title = name.to_lowercase();
    let all = format!("{title} {head}");
    let has = |s: &str| s.split('|').any(|v| all.contains(v));
    let legacy = if matches!(
        e.as_str(),
        "pptx" | "ppt" | "pps" | "pptm" | "ppsx" | "ppsm" | "odp"
    ) {
        "PPT"
    } else if has(
        "专利证书|专利号|授权公告号|荣誉证书|获奖证书|一等奖|二等奖|三等奖|doi.org/|毕业证书|学位证书",
    ) {
        "成果库"
    } else if has("申报书|申请书|申请表|意见书|评审意见|工作总结|会议纪要|合同书|劳动合同|协议书")
    {
        "文档材料"
    } else if e == "pdf" && has("幻灯片|课件|讲义|课程汇报") {
        "PPT"
    } else {
        ""
    };
    let mut scores = vec![];
    for w in dirs {
        if w["auto"] != true || !w.s("error").is_empty() {
            continue;
        }
        let n = w.s("name");
        if w["custom"] != true && matches!(n, "PPT" | "成果库" | "文档材料") {
            if n == legacy {
                scores.push((5, n))
            }
            continue;
        }
        let mut signals = vec![];
        for t in w["keywords"].strings() {
            let k = t.to_lowercase();
            if k.chars().count() < 2 {
                continue;
            }
            if title.contains(&k) || e == k {
                signals.push(7)
            } else if cut(&head, 250).contains(&k) {
                signals.push(5)
            } else if head.matches(&k).count() >= 2 {
                signals.push(4)
            } else if head.contains(&k) {
                signals.push(2)
            }
        }
        if let Some(m) = signals.iter().max() {
            scores.push((*m + (signals.len() - 1).min(3), n))
        }
    }
    scores.sort_by(|a, b| b.cmp(a));
    let best = scores.first()?;
    if best.0 < 4 || scores.get(1).is_some_and(|v| v.0 == best.0) {
        None
    } else {
        Some(best.1.to_owned())
    }
}
pub fn intake(app: &App, db: &Db, c: &V) -> Result<bool> {
    let root = Path::new(c.s("vault"));
    let folders = settings::folders(root)?;
    if folders.is_empty() {
        return Ok(false);
    }
    let mut origins = vec![(root, "vault")];
    if c["documents_intake"] == true {
        if let Some(d) = &app.documents {
            if d.is_dir()
                && !linked(&d.symlink_metadata()?)
                && d.canonicalize()? != root.canonicalize()?
            {
                origins.push((d, "documents"))
            }
        }
    }
    let policy = digest(json!([c["vault"], folders]).to_string());
    for (dir, origin) in origins {
        for ent in fs::read_dir(dir)? {
            let ent = ent?;
            let p = ent.path();
            let Some(name) = p.file_name().and_then(|v| v.to_str()) else {
                continue;
            };
            if !visible(name)
                || name.starts_with('.')
                || name.starts_with('~')
                || !matches!(
                    ext(name).as_str(),
                    "txt"
                        | "md"
                        | "csv"
                        | "tsv"
                        | "pdf"
                        | "rtf"
                        | "doc"
                        | "docx"
                        | "xls"
                        | "xlsx"
                        | "ppt"
                        | "pps"
                        | "pptx"
                        | "pptm"
                        | "odp"
                        | "png"
                        | "jpg"
                        | "jpeg"
                        | "webp"
                        | "bmp"
                        | "tif"
                        | "tiff"
                )
            {
                continue;
            }
            let m = p.symlink_metadata()?;
            if !m.is_file() || linked(&m) || m.len() == 0 {
                continue;
            }
            if m.modified()?
                .elapsed()
                .is_ok_and(|d| d < Duration::from_secs(2))
            {
                app.rescan.store(true, Ordering::Release);
                continue;
            }
            // An unrelated change in the vault shouldn't trigger OCR of every
            // unclassified file in Documents. Never cache pending vault files.
            let stamp = (m.len(), m.modified()?, policy.clone());
            if origin == "documents" && app.intake_seen.lock().unwrap().get(&p) == Some(&stamp) {
                continue;
            }
            let hash = hash_file(&p)?;
            let was_undone = |conn: &Db| -> Result<bool> {
                Ok(conn.query_row(
                    "SELECT EXISTS(SELECT 1 FROM documents_intake_moves WHERE vault=? AND origin=? AND name=? AND checksum=? AND undone=1)",
                    params![c.s("vault"),origin,name,hash], |row|row.get(0))?)
            };
            if was_undone(db)? {
                continue;
            }
            let known = one(
                db,
                "SELECT text,parse_state FROM files WHERE deleted=0 AND hash=? ORDER BY parse_state='ready' DESC LIMIT 1",
                [&hash],
            )?;
            if origin == "vault" && (known.is_null() || known["parse_state"] == "pending") {
                continue;
            }
            let data = if known.is_null() {
                jobs::read_file(&p).unwrap_or_default()
            } else {
                known
            };
            let Some(dest) = target(name, data.s("text"), &folders) else {
                if origin == "documents" && !data.s("text").trim().is_empty() {
                    let mut seen = app.intake_seen.lock().unwrap();
                    if seen.len() >= 4096 {
                        seen.clear();
                    }
                    seen.insert(p, stamp);
                }
                continue;
            };
            let rel = format!("{dest}/{name}");
            let to = root.join(&rel);
            if to.try_exists()? {
                continue;
            }
            let _lock = app.fs_lock.lock().unwrap();
            ensure!(
                setting(db, "vault")? == c["vault"]
                    && (origin == "vault" || setting(db, "documents_intake")? == true),
                "目录设置已改变"
            );
            let tx =
                rusqlite::Transaction::new_unchecked(db, rusqlite::TransactionBehavior::Immediate)?;
            // Undo restores the file before its transaction commits. A parallel
            // scan may have seen that file with the previous undo flag.
            if was_undone(&tx)? || to.try_exists()? {
                continue;
            }
            tx.execute("INSERT INTO documents_intake_moves(id,at,name,path,checksum,vault,origin) VALUES(?,?,?,?,?,?,?)",params![uid(),now(),name,rel,hash,c.s("vault"),origin])?;
            event(&tx, "文档归档", &rel, name)?;
            operations::relocate(p, to, hash)?;
            tx.commit()?;
            return Ok(true);
        }
    }
    Ok(false)
}
pub fn image_bytes(p: &Path, size: u32) -> Result<Vec<u8>> {
    use image::ImageDecoder;
    let mut read = image::ImageReader::open(p)?.with_guessed_format()?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(192 * 1024 * 1024);
    read.limits(limits);
    let mut decoder = read.into_decoder()?;
    let orientation = decoder.orientation()?;
    let mut image = image::DynamicImage::from_decoder(decoder)?;
    image.apply_orientation(orientation);
    let img = image.thumbnail(size, size).to_rgb8();
    let mut data = vec![];
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut data, 85).encode_image(&img)?;
    Ok(data)
}
pub fn thumbnail(p: &Path) -> Result<Vec<u8>> {
    let e = ext(&p.to_string_lossy());
    if jobs::picture(&e) {
        return image_bytes(p, 240);
    }
    ensure!(
        matches!(e.as_str(), "pptx" | "pptm" | "pdf" | "ppsx" | "ppsm"),
        "未找到"
    );
    let raw = parser::parse_document(
        p.to_owned(),
        45,
        Some(json!({"thumbnail":true,"text":"","locations":[]}).to_string()),
    )?;
    Ok(B64.decode(parse(&raw)["thumbnail"].as_str().context("未找到")?)?)
}
fn file(db: &Db, id: &str) -> Result<V> {
    let d = one(
        db,
        "SELECT id,path,hash,size,display_name,hashtags,pinned,importance,revision FROM files WHERE id=? AND deleted=0",
        [id],
    )?;
    ensure!(!d.is_null() && visible(d.s("path")), "文件已变化");
    Ok(d)
}
fn tag(s: &str) -> Result<String> {
    let t = s.trim().trim_start_matches('#').trim();
    ensure!(
        !t.is_empty()
            && t.chars().count() <= 48
            && !t.contains(['\n', '\r', '/', '\\'])
            && t != "__untagged__",
        "标签无效"
    );
    Ok(t.into())
}
fn metadata(db: &Db, o: &V) -> Result<()> {
    let ids = o["ids"].strings();
    ensure!(!ids.is_empty() && ids.len() <= 10000, "请选择文件");
    ensure!(
        o.get("display_name").is_none() || ids.len() == 1,
        "请逐个重命名"
    );
    let tags = o["hashtags"]
        .strings()
        .iter()
        .map(|s| tag(s))
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        tags.len() <= 20
            && (o.get("hashtags").is_none() || o["hashtags"].is_array())
            && matches!(o.s("mode"), "" | "add" | "remove" | "replace"),
        "标签设置无效"
    );
    let tx = rusqlite::Transaction::new_unchecked(db, rusqlite::TransactionBehavior::Immediate)?;
    for id in ids {
        let f = file(&tx, &id)?;
        let mut list = f.decode("hashtags").strings();
        let manual = o.get("hashtags").is_some();
        if manual {
            if o.s("mode") == "remove" {
                list.retain(|t| !tags.contains(t))
            } else {
                if o["mode"] != "add" {
                    list.clear()
                }
                for t in &tags {
                    if !list.contains(t) {
                        list.push(t.clone())
                    }
                }
            }
            jobs::register(&tx, &list, folder(f.s("path")))?;
        }
        let mut display = o["display_name"]
            .as_str()
            .unwrap_or(f.s("display_name"))
            .trim()
            .to_owned();
        if !display.is_empty() {
            ensure!(valid_part(&display), "显示名无效");
            let e = ext(f.s("path"));
            if !e.is_empty() && ext(&display) != e {
                display.push('.');
                display.push_str(&e)
            }
        }
        let imp = o
            .get("importance")
            .unwrap_or(&f["importance"])
            .as_u64()
            .context("重要程度无效")?;
        ensure!(imp <= 3, "重要程度无效");
        let pin = o["pinned"].as_bool().unwrap_or(f.n("pinned") != 0.);
        tx.execute("UPDATE files SET hashtags=?,tag_manual=CASE WHEN ? THEN 1 ELSE tag_manual END,pinned=?,importance=?,display_name=?,meta_revision=meta_revision+1 WHERE hash=? AND deleted=0",params![json!(list).to_string(),manual,pin,imp,display,f.s("hash")])?;
        if !o.s("note").is_empty() {
            tx.execute(
                "INSERT INTO feedback(at,file_id,note,project)VALUES(?,?,?,?)",
                params![now(), id, o.s("note"), list.join("、")],
            )?;
        }
        event(&tx, "编辑文件", f.s("path"), &list.join("、"))?;
    }
    tx.commit()?;
    Ok(())
}
fn hashtags(db: &Db, o: &V) -> Result<V> {
    let n = tag(o.s("name"))?;
    let ws = o.s("workspace");
    let tx = rusqlite::Transaction::new_unchecked(db, rusqlite::TransactionBehavior::Immediate)?;
    match o.s("action") {
        "create" | "parents" => {
            jobs::register(&tx, std::slice::from_ref(&n), ws)?;
            tx.execute("UPDATE hashtag_catalog SET active=1 WHERE name=?", [&n])?;
            if o["parents"].is_array() {
                tx.execute("DELETE FROM hashtag_edges WHERE child=?", [&n])?;
                tx.execute(
                    "INSERT OR IGNORE INTO hashtag_parent_overrides VALUES(?)",
                    [&n],
                )?;
                for raw in o["parents"].strings() {
                    let parent = tag(&raw)?;
                    ensure!(
                        !library::ancestors(&json!([parent]), &library::edges(&tx)?)
                            .contains(&n.to_lowercase()),
                        "标签层级不能循环"
                    );
                    jobs::register(&tx, std::slice::from_ref(&parent), ws)?;
                    tx.execute(
                        "INSERT OR IGNORE INTO hashtag_edges VALUES(?,?)",
                        params![parent, n],
                    )?;
                }
            }
        }
        "delete" | "rename" => {
            let target = if o["action"] == "rename" {
                tag(o.s("target"))?
            } else {
                String::new()
            };
            ensure!(n.to_lowercase() != target.to_lowercase(), "标签名未变化");
            if !target.is_empty() {
                jobs::register(&tx, std::slice::from_ref(&target), ws)?;
                tx.execute(
                    "UPDATE hashtag_catalog SET active=1 WHERE name=?",
                    [&target],
                )?;
            }
            for f in rows(
                &tx,
                "SELECT id,hashtags FROM files WHERE deleted=0 AND (?1='' OR substr(path,1,length(?1)+1)=?1||'/')",
                [ws],
            )? {
                let mut tags = f.decode("hashtags").strings();
                let count = tags.len();
                tags.retain(|t| t.to_lowercase() != n.to_lowercase());
                if tags.len() != count {
                    if !target.is_empty() && !tags.contains(&target) {
                        tags.push(target.clone())
                    }
                    tx.execute("UPDATE files SET hashtags=?,tag_manual=1,meta_revision=meta_revision+1 WHERE id=?",params![json!(tags).to_string(),f.s("id")])?;
                }
            }
            tx.execute(
                "DELETE FROM workspace_tags WHERE name=?1 AND (?2='' OR workspace=?2)",
                params![n, ws],
            )?;
            if ws.is_empty() {
                tx.execute("UPDATE hashtag_catalog SET active=0 WHERE name=?", [&n])?;
                tx.execute("REPLACE INTO hashtag_alias VALUES(?,?)", params![n, target])?;
                if !target.is_empty() {
                    tx.execute(
                        "UPDATE OR IGNORE hashtag_edges SET parent=? WHERE parent=?",
                        params![target, n],
                    )?;
                    tx.execute(
                        "UPDATE OR IGNORE hashtag_edges SET child=? WHERE child=?",
                        params![target, n],
                    )?;
                }
                tx.execute(
                    "DELETE FROM hashtag_edges WHERE child=?1 OR parent=?1 OR child=parent",
                    [&n],
                )?;
            }
        }
        _ => bail!("未知标签操作"),
    }
    tx.commit()?;
    library::catalog(db, ws, &library::docs(db, ws)?)
}

fn export(db: &Db, root: &Path, o: &V, preview: bool) -> Result<Output> {
    let mut entries = vec![];
    let mut names = HashSet::new();
    let mut sources = vec![];
    let mut ids: HashSet<String> = o["ids"].strings().into_iter().collect();
    let tag = o.s("hashtag");
    let edges = library::edges(db)?;
    ensure!(!ids.is_empty() || !tag.is_empty(), "请选择文件");
    for doc in library::docs(db, o.s("workspace"))? {
        let mut selected = vec![];
        let mut paths = vec![];
        for copy in doc["copies"].list() {
            if ids.remove(copy.s("id")) {
                selected.push(copy["id"].clone())
            }
            paths.push(copy.s("path"))
        }
        if selected.is_empty() {
            if tag.is_empty()
                || o["ids"].is_array()
                || !library::ancestors(&doc["hashtags"], &edges).contains(&tag.to_lowercase())
            {
                continue;
            }
            selected.push(doc["id"].clone());
        }
        let mut name = doc.s("name").to_owned();
        ensure!(valid_part(&name), "导出名无效");
        let mut i = 2;
        while !names.insert(name.to_lowercase()) {
            let p = Path::new(doc.s("name"));
            let stem = p.file_stem().unwrap_or_default().to_string_lossy();
            let suffix = p
                .extension()
                .map(|s| format!(".{}", s.to_string_lossy()))
                .unwrap_or_default();
            name = format!("{stem} ({i}){suffix}");
            i += 1
        }
        let path = paths
            .iter()
            .find(|p| safe(root, p).is_ok())
            .context("文件已不存在，请重新扫描")?;
        entries.push(json!({"ids":selected,"name":name,"hash":doc["hash"],"size":doc["size"],"source_path":path,"original_paths":paths}));
        sources.push((safe(root, path)?, name, doc.s("hash").to_string()));
    }
    ensure!(
        ids.is_empty() && !entries.is_empty(),
        "文件已变化，请重新选择"
    );
    let token = digest(json!(entries).to_string());
    if preview {
        return Ok(Output::Json(json!({"entries":entries,"plan_token":token})));
    }
    ensure!(o["plan_token"] == token, "清单已变化，请重新预览");
    let temp = tempfile::tempdir()?;
    let path = temp.path().join("result.zip");
    let count = sources.len();
    crate::exports::pack(path.clone(), sources).map_err(|e| anyhow!(e.to_string()))?;
    Ok(Output::Archive(fs::File::open(path)?, count))
}
pub fn perform(app: &App, db: &mut Db, c: &V, get: bool, route: &str, o: &V) -> Result<Output> {
    let root = Path::new(c.s("vault"));
    let ws = o.s("workspace");
    let id = o.s("id");
    let result = match (get, route) {
        (true, "intake/notifications") => json!(notifications(db, c, o)?),
        (true, "files/thumbnail" | "files/thumbnail-source" | "files/download")
        | (false, "open" | "access") => {
            let f = file(db, id)?;
            ensure!(o.get("v").is_none() || o["v"] == f["hash"], "预览已过期");
            let p = safe(root, f.s("path")).or_else(|e| {
                for v in rows(
                    db,
                    "SELECT path FROM files WHERE hash=? AND deleted=0",
                    [f.s("hash")],
                )? {
                    if let Ok(p) = safe(root, v.s("path")) {
                        return Ok(p);
                    }
                }
                Err(e)
            })?;
            match route {
                "files/thumbnail" => {
                    let _slot = app.previews.lock().unwrap();
                    let data=thumbnail(&p).or_else(|_|{
                        let pdf=one(db,"SELECT f.path FROM presentation_exports p JOIN files f ON p.pdf_hash=f.hash WHERE p.slide_id=? AND f.deleted=0 LIMIT 1",[id])?;
                        let path=safe(root,pdf.s("path")).map_err(|_|anyhow!("未找到"))?;
                        thumbnail(&path)
                    })?;
                    return Ok(Output::Bytes("image/jpeg", data));
                }
                "files/thumbnail-source" => {
                    ensure!(
                        matches!(
                            ext(f.s("path")).as_str(),
                            "ppt" | "pptm" | "pptx" | "pps" | "ppsx" | "ppsm"
                        ),
                        "未找到"
                    );
                    json!({"path":p})
                }
                "files/download" => {
                    ensure!(p.metadata()?.len() <= 40 * 1024 * 1024, "文件过大");
                    json!({"file":f,"data":B64.encode(fs::read(p)?)})
                }
                _ => {
                    db.execute("UPDATE files SET access_count=access_count+1,last_access=? WHERE deleted=0 AND hash=?",params![now(),f.s("hash")])?;
                    json!({"path":p,"ok":true})
                }
            }
        }
        (false, "metadata") => {
            metadata(db, o)?;
            app.notify();
            json!({"ok":true})
        }
        (false, "hashtags") => {
            let v = hashtags(db, o)?;
            app.notify();
            v
        }
        (false, "feedback") => {
            file(db, id)?;
            db.execute(
                "INSERT INTO feedback(at,file_id,note,project) VALUES(?,?,?,?)",
                params![now(), id, o.s("note"), o.s("project")],
            )?;
            json!({"ok":true})
        }
        (false, "search/history") => {
            let term = cut(o.s("query").trim(), 1000);
            let key = term.trim_start_matches('#').trim().to_lowercase();
            if !key.is_empty() {
                db.execute(
                    "REPLACE INTO file_search_history VALUES(?,?,?,?)",
                    params![ws, key, term, now()],
                )?;
                db.execute("DELETE FROM file_search_history WHERE workspace=?1 AND key IN(SELECT key FROM file_search_history WHERE workspace=?1 ORDER BY at DESC LIMIT -1 OFFSET 40)",[ws])?;
            }
            json!({"ok":true})
        }
        (false, "export" | "export/preview") => {
            return export(db, root, o, route.ends_with("preview"));
        }
        (false, "intake/undo") => {
            let _guard = app.fs_lock.lock().unwrap();
            let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
            let m = one(
                &tx,
                "SELECT * FROM documents_intake_moves WHERE id=? AND undone=0 AND vault=?",
                params![id, c.s("vault")],
            )?;
            ensure!(
                valid_part(m.s("name")) && setting(&tx, "vault")? == c["vault"],
                "记录已失效"
            );
            let dest = if m["origin"] == "vault" {
                root
            } else {
                app.documents.as_deref().context("文档目录不可用")?
            };
            tx.execute(
                "UPDATE documents_intake_moves SET undone=1 WHERE id=?",
                [id],
            )?;
            event(&tx, "撤销归档", m.s("path"), m.s("name"))?;
            operations::relocate(
                safe(root, m.s("path"))?,
                dest.join(m.s("name")),
                m.s("checksum").into(),
            )?;
            tx.commit()?;
            app.notify();
            json!({"ok":true})
        }
        (false, "files/import") => {
            let name = o.s("path");
            ensure!(
                visible(name) && name.split('/').count() <= 2,
                "导入路径无效"
            );
            let dir = folder(name);
            if !dir.is_empty() {
                settings::workspace(root, dir)?;
            }
            let bytes = B64.decode(o.s("data"))?;
            ensure!(bytes.len() <= 40 * 1024 * 1024, "文件过大");
            {
                let _guard = app.fs_lock.lock().unwrap();
                ensure!(setting(db, "vault")? == c["vault"], "工作区已切换");
                let mut tmp = tempfile::Builder::new().suffix(".part").tempfile_in(root)?;
                tmp.write_all(&bytes)?;
                tmp.as_file()
                    .set_modified(SystemTime::now() - Duration::from_secs(3))?;
                tmp.persist_noclobber(root.join(name))?;
            }
            jobs::scan(app, db, root)?;
            app.notify();
            json!({"file":one(db,"SELECT id,path,hash,size,revision FROM files WHERE deleted=0 AND path=?",[name])?})
        }
        (false, "retry" | "processing/retry") => {
            let h = if route == "retry" {
                String::new()
            } else {
                file(db, id)?.s("hash").to_owned()
            };
            let mut queued = vec![];
            if db.execute("UPDATE files SET parse_state='pending',error='' WHERE deleted=0 AND parse_state='error' AND (?1='' OR hash=?1)",[&h])?>0{queued.push("read")}
            if db.execute("UPDATE files SET state='pending',error='' WHERE deleted=0 AND state='error' AND (?1='' OR hash=?1)",[&h])?>0{queued.push("analyze")}
            app.notify();
            json!({"queued":queued,"ok":true})
        }
        (false, "files/reprocess") => {
            ensure!(
                o.get("preserve_manual").is_none() || o["preserve_manual"].is_boolean(),
                "选项错误"
            );
            let keep = o["preserve_manual"] != false;
            let count=db.execute("UPDATE files SET revision=revision+1,parse_state='pending',state='pending',error='',tag_manual=CASE WHEN ?2 THEN tag_manual ELSE 0 END,manual=CASE WHEN ?2 THEN manual ELSE 0 END WHERE deleted=0 AND (?1='' OR substr(path,1,length(?1)+1)=?1||'/')",params![ws,keep])?;
            app.notify();
            json!({"queued":count})
        }
        _ => bail!("未找到"),
    };
    Ok(Output::Json(result))
}
