use pyo3::prelude::*;
use rusqlite::{Connection, params};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
};

fn checked(root: &Path, relative: &str) -> Option<PathBuf> {
    let mut path = root.to_path_buf();
    let mut parts = relative.split('/').enumerate().peekable();
    while let Some((i, name)) = parts.next() {
        if name.is_empty()
            || name.ends_with([' ', '.'])
            || name.contains([':', '\\', '\0'])
            || crate::skip(name, i == 0, parts.peek().is_some())
        {
            return None;
        }
        path.push(name);
        if let Ok(m) = path.symlink_metadata() {
            if m.is_symlink() || (m.is_dir() && path.read_link().is_ok()) {
                return None;
            }
        }
    }
    Some(path)
}
#[pyfunction]
pub fn import_bytes(
    py: Python<'_>,
    root: PathBuf,
    relative: String,
    data: &[u8],
    previous: Option<String>,
) -> PyResult<String> {
    py.detach(|| -> io::Result<String> {
        let target = checked(&root, &relative).ok_or_else(|| io::Error::other("无效的文件路径"))?;
        let parent = target
            .parent()
            .ok_or_else(|| io::Error::other("无效目录"))?;
        fs::create_dir_all(parent)?;
        let mut tmp = tempfile::Builder::new()
            .prefix(".smartbox-")
            .suffix(".part")
            .tempfile_in(parent)?;
        tmp.write_all(data)?;
        tmp.as_file().sync_data()?;
        if checked(&root, &relative).as_ref() != Some(&target) {
            return Err(io::Error::other("目录已变化"));
        }
        if let Some(hash) = previous {
            if crate::hash_file(&target)? != hash {
                return Err(io::Error::other("目标文件已变化"));
            }
            tmp.persist(&target).map_err(|e| e.error)?;
        } else {
            tmp.persist_noclobber(&target).map_err(|e| e.error)?;
        }
        Ok(Sha256::digest(data)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect())
    })
    .map_err(Into::into)
}
pub fn access(
    db: &mut Connection,
    root: Option<PathBuf>,
    id: String,
    now: f64,
) -> rusqlite::Result<Option<PathBuf>> {
    let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
    let path = if let Some(root) = root {
        let mut stmt=tx.prepare("SELECT path FROM files WHERE deleted=0 AND hash=(SELECT hash FROM files WHERE id=? AND deleted=0) ORDER BY updated DESC")?;
        let mut paths = stmt.query([&id])?;
        let mut selected = None;
        while let Some(row) = paths.next()? {
            if let Some(p) = checked(&root, &row.get::<_, String>(0)?).filter(|p| p.is_file()) {
                selected = Some(p);
                break;
            }
        }
        let Some(p) = selected else { return Ok(None) };
        p
    } else {
        PathBuf::new()
    };
    let changed=tx.execute("UPDATE files SET access_count=access_count+1,last_access=? WHERE deleted=0 AND hash=(SELECT hash FROM files WHERE id=? AND deleted=0)",params![now,id])?;
    tx.commit()?;
    Ok((changed > 0).then_some(path))
}

pub type Candidate = (String, String, String, String, String, String, String);
pub fn candidates(
    db: &Connection,
    scope: String,
    excluded: Vec<String>,
    keyword: String,
    tag: String,
    copies: bool,
) -> rusqlite::Result<Vec<Candidate>> {
    use std::collections::HashSet;
    let mut seen: HashSet<String> = excluded.into_iter().collect();
    let mut accepted = HashSet::from([tag.to_lowercase()]);
    if !tag.is_empty() && tag != "__untagged__" {
        let mut stmt = db.prepare("SELECT parent,child FROM hashtag_edges")?;
        let edges = stmt
            .query_map([], |r| {
                Ok((
                    r.get::<_, String>(0)?.to_lowercase(),
                    r.get::<_, String>(1)?.to_lowercase(),
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        loop {
            let size = accepted.len();
            for (p, c) in &edges {
                if accepted.contains(p) {
                    accepted.insert(c.clone());
                }
            }
            if size == accepted.len() {
                break;
            }
        }
    }
    let mut result = vec![];
    let mut stmt=db.prepare_cached("SELECT id,hash,path,display_name,hashtags,parse_state FROM files WHERE deleted=0 ORDER BY rowid")?;
    let mut rows = stmt.query([])?;
    while let Some(r) = rows.next()? {
        let hash: String = r.get(1)?;
        if seen.contains(&hash) {
            continue;
        }
        let path: String = r.get(2)?;
        if !scope.is_empty() && path.split_once('/').map(|p| p.0) != Some(&scope) {
            continue;
        }
        if path
            .split('/')
            .enumerate()
            .any(|(i, n)| crate::skip(n, i == 0, true))
        {
            continue;
        }
        let alias: String = r.get(3)?;
        let name = if alias.is_empty() {
            path.rsplit('/').next().unwrap_or("").to_owned()
        } else {
            alias.clone()
        };
        if !keyword.is_empty() && !name.to_lowercase().contains(&keyword) {
            continue;
        }
        let tags: String = r.get(4)?;
        if !tag.is_empty() {
            let labels: Vec<String> = serde_json::from_str(&tags).map_err(|e| {
                rusqlite::Error::FromSqlConversionFailure(
                    4,
                    rusqlite::types::Type::Text,
                    Box::new(e),
                )
            })?;
            if tag == "__untagged__" {
                if !labels.is_empty() {
                    continue;
                }
            } else if !labels.iter().any(|t| accepted.contains(&t.to_lowercase())) {
                continue;
            }
        }
        if !copies {
            seen.insert(hash.clone());
        }
        result.push((r.get(0)?, hash, path, alias, tags, r.get(5)?, name));
    }
    Ok(result)
}
