//! Stream live rows in insertion order: the first visible copy owns the metadata.
use crate::database::{owned_value, py_value};
use pyo3::{prelude::*, types::PyDict};
use rusqlite::{Connection, Result, types::Value};
use std::collections::{HashMap, HashSet, hash_map::Entry};

fn visible(path: &str, workspace: &str) -> bool {
    if !workspace.is_empty() && path.split_once('/').map(|x| x.0) != Some(workspace) {
        return false;
    }
    let mut parts = path.split('/').enumerate().peekable();
    while let Some((i, part)) = parts.next() {
        if crate::skip(part, i == 0, parts.peek().is_some()) {
            return false;
        }
    }
    true
}

#[derive(Default, IntoPyObject)]
pub struct Progress {
    pending: usize,
    ready: usize,
    error: usize,
    metadata: usize,
    ai_pending: usize,
}

impl Progress {
    fn observe(&mut self, row: &rusqlite::Row<'_>) -> Result<()> {
        let parse = row.get_ref("parse_state")?.as_str().ok();
        let state = row.get_ref("state")?.as_str().ok();
        match parse {
            Some("pending") => self.pending += 1,
            Some("ready") => {
                self.ready += 1;
                if state == Some("pending") {
                    self.ai_pending += 1;
                }
            }
            Some("error") => self.error += 1,
            Some("metadata") => self.metadata += 1,
            _ => {}
        }
        Ok(())
    }
}

// Global counts, even when the UI is browsing just one workspace.
pub fn progress(db: &Connection) -> Result<Progress> {
    let mut stmt = db.prepare_cached(
        "SELECT path,hash,parse_state,state FROM files WHERE deleted=0 ORDER BY rowid",
    )?;
    let mut rows = stmt.query([])?;
    let mut seen = HashSet::new();
    let mut counts = Progress::default();
    while let Some(row) = rows.next()? {
        if !visible(&row.get::<_, String>(0)?, "") || !seen.insert(row.get::<_, String>(1)?) {
            continue;
        }
        counts.observe(row)?;
    }
    Ok(counts)
}

fn rank(row: &rusqlite::Row<'_>, now: f64) -> Result<(f64, f64)> {
    let last = row.get::<_, f64>("last_access")?;
    let recent = if last > 0. {
        30. * ((last - now) / 2592000.).exp()
    } else {
        0.
    };
    let score = row.get::<_, f64>("pinned")? * 10000.
        + row.get::<_, f64>("importance")? * 500.
        + row.get::<_, f64>("access_count")?.ln_1p() * 20.
        + recent;
    Ok((
        score,
        row.get::<_, Option<f64>>("updated")?.unwrap_or_default(),
    ))
}

#[derive(IntoPyObject)]
struct FileCopy {
    id: String,
    path: String,
}
struct Document {
    values: Vec<Value>,
    copies: Vec<FileCopy>,
    tags: Vec<String>,
    score: f64,
    updated: f64,
}
pub struct Snapshot {
    columns: Vec<String>,
    docs: Vec<Document>,
}

impl Snapshot {
    // Convert only the final documents, after releasing the database mutex.
    pub fn into_rows(self, py: Python<'_>) -> PyResult<Vec<Py<PyDict>>> {
        let keys = self
            .columns
            .into_iter()
            .map(|k| k.into_pyobject(py).unwrap())
            .collect::<Vec<_>>();
        self.docs
            .into_iter()
            .map(|doc| {
                let row = PyDict::new(py);
                for (key, value) in keys.iter().zip(doc.values) {
                    row.set_item(key, py_value(py, value))?;
                }
                row.set_item("copy_count", doc.copies.len())?;
                row.set_item("copies", doc.copies)?;
                row.set_item("hashtags", doc.tags)?;
                row.set_item("rank_score", doc.score)?;
                Ok(row.unbind())
            })
            .collect()
    }
}

pub fn snapshot(
    db: &Connection,
    workspace: &str,
    now: f64,
    include_text: bool,
) -> Result<(Snapshot, Progress)> {
    let mut progress = Progress::default();
    // Explicit allowlist keeps text and source locations out of public responses.
    let columns = if include_text {
        "f.*"
    } else {
        "f.id,f.path,f.hash,f.size,f.mtime,f.summary,f.project,f.tags,f.state,f.error,
         f.deleted,f.revision,f.updated,f.manual,f.parse_state,f.hashtags,f.display_name,
         f.tag_manual,f.meta_revision,f.pinned,f.importance,f.access_count,f.last_access,
         f.asset_state,f.asset_error"
    };
    let mut stmt = db.prepare_cached(&format!(
        "SELECT {columns},u.metadata AS _metadata FROM files f
         LEFT JOIN file_understanding u ON u.hash=f.hash
         WHERE f.deleted=0 AND (?1='' OR substr(f.path,1,length(?1)+1)=?1||'/') ORDER BY f.rowid"
    ))?;
    let tag_index = stmt.column_index("hashtags")?;
    let columns = stmt
        .column_names()
        .iter()
        .map(|s| s.to_string())
        .collect::<Vec<_>>();
    let mut docs: Vec<Document> = Vec::new();
    let mut index = HashMap::new();
    let mut rows = stmt.query([workspace])?;
    while let Some(row) = rows.next()? {
        let path = row.get::<_, String>("path")?;
        if !visible(&path, workspace) {
            continue;
        }
        let n = match index.entry(row.get::<_, String>("hash")?) {
            Entry::Occupied(e) => *e.get(),
            Entry::Vacant(e) => {
                let n = *e.insert(docs.len());
                let mut values = Vec::with_capacity(columns.len() - 1);
                for i in 0..columns.len() {
                    if i != tag_index {
                        values.push(owned_value(row, i)?);
                    }
                }
                let (score, updated) = rank(row, now)?;
                progress.observe(row)?;
                docs.push(Document {
                    values,
                    copies: vec![],
                    tags: vec![],
                    score,
                    updated,
                });
                n
            }
        };
        let doc = &mut docs[n];
        doc.copies.push(FileCopy {
            id: row.get("id")?,
            path,
        });
        let raw = row.get::<_, String>(tag_index)?;
        for tag in serde_json::from_str::<Vec<String>>(&raw).map_err(|err| {
            rusqlite::Error::FromSqlConversionFailure(
                tag_index,
                rusqlite::types::Type::Text,
                Box::new(err),
            )
        })? {
            if !doc.tags.contains(&tag) {
                doc.tags.push(tag);
            }
        }
    }
    docs.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then(b.updated.total_cmp(&a.updated))
    });
    let mut columns = columns;
    columns.remove(tag_index);
    Ok((Snapshot { columns, docs }, progress))
}

// The progress panel needs no summaries, OCR text, tags or workflow metadata.
#[derive(IntoPyObject)]
struct Stage {
    state: &'static str,
    reason: String,
}
#[derive(IntoPyObject)]
struct Stages {
    read: Stage,
    analyze: Stage,
}
#[derive(IntoPyObject)]
pub struct FileStatus {
    id: String,
    path: String,
    name: String,
    stages: Stages,
    retryable: bool,
}
struct StatusRow {
    score: f64,
    updated: f64,
    id: String,
    path: String,
    name: String,
    parse: String,
    state: String,
    error: String,
    reading: bool,
    analyzing: bool,
}
impl StatusRow {
    fn finish(self, ai: bool) -> FileStatus {
        let read = match self.parse.as_str() {
            "ready" => "done",
            "reading" => "running",
            "metadata" => "limited",
            "error" => "error",
            _ if self.reading => "running",
            _ => "pending",
        };
        let analyze = match self.state.as_str() {
            "ready" => "done",
            "error" if read == "done" => "error",
            _ if self.analyzing => "running",
            _ if read == "done" => {
                if ai {
                    "pending"
                } else {
                    "paused"
                }
            }
            _ if matches!(read, "pending" | "running") => "waiting",
            _ => "unavailable",
        };
        let warning = self.error.starts_with("其中 ") || self.error.starts_with("PDF 读取");
        let read_reason = if matches!(read, "error" | "limited") || (read == "done" && warning) {
            self.error.clone()
        } else {
            String::new()
        };
        let ai_reason = match analyze {
            "error" => self.error,
            "paused" => "在设置中启用 AI 后继续".into(),
            _ => String::new(),
        };
        FileStatus {
            id: self.id,
            path: self.path,
            name: self.name,
            retryable: read == "error" || analyze == "error",
            stages: Stages {
                read: Stage {
                    state: read,
                    reason: read_reason,
                },
                analyze: Stage {
                    state: analyze,
                    reason: ai_reason,
                },
            },
        }
    }
}

pub fn details(
    db: &Connection,
    workspace: &str,
    now: f64,
    ai: bool,
    reading: &str,
    analyzing: &str,
) -> Result<Vec<FileStatus>> {
    let mut stmt = db.prepare_cached(
        "SELECT id,path,hash,display_name,parse_state,state,error,pinned,importance,access_count,last_access,updated
         FROM files WHERE deleted=0 AND (?1='' OR substr(path,1,length(?1)+1)=?1||'/') ORDER BY rowid")?;
    let mut rows = stmt.query([workspace])?;
    let mut docs: Vec<StatusRow> = Vec::new();
    let mut index = HashMap::new();
    while let Some(row) = rows.next()? {
        let path = row.get::<_, String>("path")?;
        if !visible(&path, workspace) {
            continue;
        }
        let n = match index.entry(row.get::<_, String>("hash")?) {
            Entry::Occupied(e) => *e.get(),
            Entry::Vacant(e) => {
                let n = *e.insert(docs.len());
                let (score, updated) = rank(row, now)?;
                let mut name = row.get::<_, String>("display_name")?;
                if name.is_empty() {
                    name = path.rsplit('/').next().unwrap_or_default().to_owned();
                }
                docs.push(StatusRow {
                    score,
                    updated,
                    id: row.get("id")?,
                    path: path.clone(),
                    name,
                    parse: row.get("parse_state")?,
                    state: row.get("state")?,
                    error: row.get("error")?,
                    reading: false,
                    analyzing: false,
                });
                n
            }
        };
        docs[n].reading |= !reading.is_empty() && reading == path;
        docs[n].analyzing |= !analyzing.is_empty() && analyzing == path;
    }
    docs.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then(b.updated.total_cmp(&a.updated))
    });
    Ok(docs.into_iter().map(|d| d.finish(ai)).collect())
}

// Inputs use Python casefold, so aliases match even outside ASCII.
#[pyfunction]
pub fn tag_scope(
    py: Python<'_>,
    rows: Vec<Vec<String>>,
    edges: Vec<(String, String)>,
    wanted: HashSet<String>,
    all: bool,
) -> (Vec<usize>, HashMap<String, usize>) {
    py.detach(move || {
        let mut parents: HashMap<String, Vec<String>> = HashMap::new();
        for (parent, child) in edges {
            parents.entry(child).or_default().push(parent)
        }
        let mut counts = HashMap::new();
        let mut ids = vec![];
        for (i, mut stack) in rows.into_iter().enumerate() {
            if stack.is_empty() && !wanted.is_empty() {
                stack.push("__untagged__".into())
            }
            let mut seen = HashSet::new();
            while let Some(tag) = stack.pop() {
                if seen.insert(tag.clone()) {
                    if let Some(more) = parents.get(&tag) {
                        stack.extend(more.iter().cloned())
                    }
                    if wanted.is_empty() {
                        *counts.entry(tag).or_default() += 1
                    }
                }
            }
            if !wanted.is_empty()
                && (if all {
                    wanted.is_subset(&seen)
                } else {
                    !wanted.is_disjoint(&seen)
                })
            {
                ids.push(i)
            }
        }
        (ids, counts)
    })
}
