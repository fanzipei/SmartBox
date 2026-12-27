//! SmartBox index, job scheduling, filesystem and search.
#![forbid(unsafe_code)]
mod database;
mod exports;
mod files;
mod http;
mod library;
mod operations;
mod parser;
mod schedule;
use aho_corasick::AhoCorasick;
use pyo3::{
    exceptions::{PyOSError, PyValueError},
    prelude::*,
};
use rusqlite::{Connection, OpenFlags};
use sha2::{Digest, Sha256};
#[cfg(unix)]
use std::os::unix::fs::MetadataExt;
#[cfg(windows)]
use std::os::windows::fs::MetadataExt;

fn linked(meta: &std::fs::Metadata) -> bool {
    #[cfg(windows)]
    return meta.file_attributes() & 0x400 != 0;
    #[cfg(unix)]
    return meta.is_symlink();
}
use std::{
    collections::HashMap,
    fs,
    io::{self, Read},
    path::{Path, PathBuf},
    time::Duration,
};

fn hash_file(path: &Path) -> io::Result<String> {
    let mut file = fs::File::open(path)?;
    let mut sha = Sha256::new();
    let mut buf = vec![0u8; 256 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
    }
    Ok(sha.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

#[pyfunction]
fn digest(py: Python<'_>, path: PathBuf) -> PyResult<String> {
    Ok(py.detach(move || hash_file(&path))?)
}

fn skip(name: &str, top: bool, dir: bool) -> bool {
    let n = name.trim_end_matches([' ', '.']).to_lowercase();
    n == "readme"
        || top && n == "文献"
        || !dir
            && (matches!(
                n.as_str(),
                "desktop.ini" | "thumbs.db" | "ehthumbs.db" | ".ds_store"
            ) || n.starts_with("~$")
                || n.starts_with("._")
                || [".tmp", ".part", ".crdownload", ".download"]
                    .iter()
                    .any(|suffix| n.ends_with(suffix)))
}

type Old = (String, String, String);
type Plan = (usize, Vec<(String, Option<Old>)>, Vec<Old>);
struct Entry {
    old: Old,
    len: u64,
    mtime: f64,
}
fn snapshot(database: &Path) -> rusqlite::Result<Vec<Entry>> {
    let db = Connection::open_with_flags(
        database,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.busy_timeout(Duration::from_secs(3))?;
    let mut stmt = db.prepare(
        "SELECT path,id,hash,size,mtime FROM files WHERE deleted=0 ORDER BY updated DESC",
    )?;
    stmt.query_map([], |row| {
        Ok(Entry {
            old: (row.get(0)?, row.get(1)?, row.get(2)?),
            len: row.get(3)?,
            mtime: row.get(4)?,
        })
    })?
    .collect()
}

fn plan(root: &Path, entries: Vec<Entry>) -> io::Result<Plan> {
    let mut pending: HashMap<&str, usize> = entries
        .iter()
        .enumerate()
        .map(|(i, e)| (e.old.0.as_str(), i))
        .collect();
    let mut folders = vec![(root.to_owned(), String::new())];
    let mut count = 0;
    let mut changes = Vec::new();
    while let Some((folder, prefix)) = folders.pop() {
        let mut children = Vec::new();
        for item in fs::read_dir(folder)? {
            let item = item?;
            let name = item
                .file_name()
                .into_string()
                .map_err(|_| io::Error::other("文件名无法编码，保留原索引"))?;
            let meta = item.metadata()?;
            let kind = meta.file_type();
            if kind.is_symlink() || skip(&name, prefix.is_empty(), kind.is_dir()) {
                continue;
            }
            let relative = format!("{prefix}{name}");
            if kind.is_dir() {
                // Never descend into junctions or directory reparse points.
                if !linked(&meta) {
                    children.push((item.path(), relative + "/"));
                } else if fs::read_link(item.path()).is_err() {
                    // A cloud placeholder is not necessarily a junction.
                    return Err(io::Error::new(io::ErrorKind::Unsupported, "特殊目录"));
                }
                continue;
            }
            if !kind.is_file() {
                continue;
            }
            count += 1;
            let previous = pending.remove(relative.as_str()).map(|i| &entries[i]);
            // FILETIME is 100ns since 1601. Split seconds before converting to f64 like CPython.
            #[cfg(windows)]
            let t = i128::from(meta.last_write_time()) - 116444736000000000i128;
            #[cfg(unix)]
            let mtime = meta.mtime() as f64 + meta.mtime_nsec() as f64 / 1_000_000_000.;
            #[cfg(windows)]
            let mtime =
                t.div_euclid(10_000_000) as f64 + t.rem_euclid(10_000_000) as f64 / 10_000_000.;
            if previous.is_some_and(|e| e.len == meta.len() && e.mtime == mtime) {
                continue;
            }
            changes.push((relative, previous.map(|e| e.old.clone())));
        }
        folders.extend(children.into_iter().rev());
    }
    let missing = entries
        .iter()
        .filter(|e| pending.contains_key(e.old.0.as_str()))
        .map(|e| e.old.clone())
        .collect();
    Ok((count, changes, missing))
}

#[pyfunction]
fn diff(py: Python<'_>, root: PathBuf, database: PathBuf) -> PyResult<Plan> {
    py.detach(move || {
        let rows = snapshot(&database).map_err(|e| PyOSError::new_err(e.to_string()))?;
        plan(&root, rows).map_err(|err| {
            if err.kind() == io::ErrorKind::Unsupported {
                pyo3::exceptions::PyNotImplementedError::new_err(err.to_string())
            } else {
                err.into()
            }
        })
    })
}

type Field = (String, u32, u32, usize);
type SearchFile = (String, String, Vec<String>);

#[pyclass(frozen)]
struct Matcher {
    patterns: Vec<String>,
    points: Vec<u32>,
    machine: AhoCorasick,
    ascii: bool,
    literal: bool,
    db: Option<std::sync::Mutex<Connection>>,
}
#[pymethods]
impl Matcher {
    #[new]
    #[pyo3(signature=(terms,index=None))]
    fn new(terms: Vec<(String, u32)>, index: Option<PathBuf>) -> PyResult<Self> {
        let (patterns, points): (Vec<_>, Vec<_>) = terms.into_iter().unzip();
        if patterns.is_empty() || patterns.iter().any(String::is_empty) {
            return Err(PyValueError::new_err("空关键词"));
        }
        let ascii = patterns.iter().all(|p| {
            p.chars()
                .all(|c| c.is_ascii() || ('\u{3400}'..='\u{9fff}').contains(&c))
        });
        let literal = ascii
            && patterns
                .iter()
                .all(|p| !p.bytes().any(|b| b.is_ascii_alphabetic()));
        let machine = AhoCorasick::builder()
            .ascii_case_insensitive(ascii && !literal)
            .build(&patterns)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let db = if let Some(path) = index {
            let conn = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)
                .map_err(|e| PyOSError::new_err(e.to_string()))?;
            conn.execute_batch("PRAGMA cache_size=-1024; BEGIN DEFERRED;")
                .map_err(|e| PyOSError::new_err(e.to_string()))?;
            Some(std::sync::Mutex::new(conn))
        } else {
            None
        };
        Ok(Self {
            db,
            patterns,
            points,
            machine,
            ascii,
            literal,
        })
    }

    // Each term contributes once, including overlapping Chinese bigrams.
    #[pyo3(signature=(fields,source=None))]
    fn score(
        &self,
        py: Python<'_>,
        mut fields: Vec<Field>,
        source: Option<(usize, String, String)>,
    ) -> PyResult<(u64, usize, String)> {
        py.detach(move || {
            if let (Some(connection), Some((idx, id, hash))) = (&self.db, source) {
                let db = connection
                    .lock()
                    .map_err(|_| PyOSError::new_err("索引暂时不可用"))?;
                let mut q = db
                    .prepare_cached("SELECT text FROM files WHERE id=?1 AND hash=?2 AND deleted=0")
                    .map_err(|e| PyOSError::new_err(e.to_string()))?;
                let body = fields
                    .get_mut(idx)
                    .ok_or_else(|| PyValueError::new_err("无效正文字段"))?;
                body.0 = q
                    .query_row([id, hash], |r| r.get(0))
                    .map_err(|_| PyOSError::new_err("索引已变化，请重新搜索"))?;
            }
            Ok(self.score_fields(&fields))
        })
    }

    // One read transaction per search. Never retain the bodies of previous files.
    fn rank_files(
        &self,
        py: Python<'_>,
        files: Vec<SearchFile>,
        weights: Vec<u32>,
        body: usize,
    ) -> PyResult<Vec<(usize, usize, String)>> {
        py.detach(move || {
            let db = self
                .db
                .as_ref()
                .ok_or_else(|| PyValueError::new_err("未指定索引"))?
                .lock()
                .map_err(|_| PyOSError::new_err("索引暂时不可用"))?;
            let mut q = db
                .prepare_cached("SELECT text FROM files WHERE id=?1 AND hash=?2 AND deleted=0")
                .map_err(|e| PyOSError::new_err(e.to_string()))?;
            let mut hits = Vec::new();
            let mut fields = Vec::with_capacity(weights.len());
            for (i, (id, hash, values)) in files.into_iter().enumerate() {
                if values.len() != weights.len() || body >= weights.len() {
                    return Err(PyValueError::new_err("无效搜索字段"));
                }
                fields.extend(values.into_iter().zip(&weights).map(|(v, &w)| (v, w, 0, 0)));
                fields[body].0 = q
                    .query_row([id, hash], |r| r.get(0))
                    .map_err(|_| PyOSError::new_err("索引已变化，请重新搜索"))?;
                let (total, field, excerpt) = self.score_fields(&fields);
                if total > 0 {
                    hits.push((total, i, field, excerpt));
                }
                fields.clear();
            }
            // Stable sort preserves the library order for ties.
            hits.sort_by_key(|h| std::cmp::Reverse(h.0));
            Ok(hits.into_iter().map(|(_, i, f, e)| (i, f, e)).collect())
        })
    }
}

impl Matcher {
    fn score_fields(&self, fields: &[Field]) -> (u64, usize, String) {
        let mut best = (0, 0);
        let (mut total, mut field, mut pos) = (0, 0, 0);
        let mut found = vec![None; self.patterns.len()];
        for (i, (value, weight, hits, offset)) in fields.iter().enumerate() {
            let (weight, hits, offset) = (*weight, *hits, *offset);
            if value.is_empty() {
                continue;
            }
            // Unicode lowercase can expand dotted I and map the Kelvin sign to ASCII.
            let lower =
                if !self.ascii || value.contains('İ') || (!self.literal && value.contains('K')) {
                    std::borrow::Cow::Owned(value.to_lowercase())
                } else {
                    std::borrow::Cow::Borrowed(value.as_str())
                };
            found.fill(None);
            if self.literal && self.patterns.len() <= 4 {
                for (j, pat) in self.patterns.iter().enumerate() {
                    found[j] = lower.find(pat);
                }
            } else {
                let mut left = found.len();
                for m in self.machine.find_overlapping_iter(lower.as_bytes()) {
                    let slot = &mut found[m.pattern().as_usize()];
                    if slot.is_none() {
                        *slot = Some(m.start());
                        left -= 1;
                        if left == 0 {
                            break;
                        }
                    }
                }
            }
            let mut points = 6 * u64::from(hits);
            let mut winner = (0, 0);
            for (entry, &priority) in found.iter().zip(&self.points) {
                if let Some(at) = entry {
                    points += u64::from(priority);
                    if priority > winner.0 {
                        winner = (priority, *at);
                    }
                }
            }
            let score = points * u64::from(weight);
            total += score;
            if (hits, score) > best {
                best = (hits, score);
                field = i;
                pos = if hits > 0 {
                    offset
                } else {
                    lower[..winner.1].chars().count()
                };
            }
        }
        let excerpt = if total == 0 {
            String::new()
        } else {
            let start = pos.saturating_sub(45);
            fields[field]
                .0
                .chars()
                .skip(start)
                .take(pos - start + 115)
                .collect()
        };
        (total, field, excerpt)
    }
}

#[pymodule]
fn smartbox_engine(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(diff, module)?)?;
    module.add_function(wrap_pyfunction!(digest, module)?)?;
    module.add_function(wrap_pyfunction!(library::tag_scope, module)?)?;
    module.add_function(wrap_pyfunction!(operations::endpoint, module)?)?;
    module.add_function(wrap_pyfunction!(operations::chat, module)?)?;
    module.add_function(wrap_pyfunction!(operations::relocate, module)?)?;
    module.add_function(wrap_pyfunction!(exports::xlsx, module)?)?;
    module.add_function(wrap_pyfunction!(exports::corrections, module)?)?;
    module.add_function(wrap_pyfunction!(exports::pack, module)?)?;
    module.add_class::<exports::Bundle>()?;
    module.add_function(wrap_pyfunction!(parser::text_preview, module)?)?;
    module.add_function(wrap_pyfunction!(parser::parse_document, module)?)?;
    module.add_class::<Matcher>()?;
    module.add_class::<http::Server>()?;
    module.add_function(wrap_pyfunction!(files::import_bytes, module)?)?;
    module.add_class::<database::Database>()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn filtering() {
        for n in [
            "~$a.docx",
            "README",
            "DeskTop.INI",
            "file.CRDOWNLOAD",
            ".DS_Store",
            "._img",
            "Thumbs.db",
        ] {
            assert!(skip(n, false, false))
        }
        assert!(skip("文献", true, true));
        assert!(!skip("文献", false, true));
        assert!(!skip("README.md", true, false));
        assert!(!skip("topic.tmp", true, true));
    }
}
