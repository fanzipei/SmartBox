//! Single writer for the desktop index. No connection or statement crosses the FFI boundary.
use crate::schedule::Scheduler;
use pyo3::{
    exceptions::{PyRuntimeError, PyValueError},
    prelude::*,
    types::{PyBytes, PyTuple},
};
use rusqlite::{
    Connection, OptionalExtension, params_from_iter,
    types::{Value, ValueRef},
};
use std::{path::PathBuf, sync::Mutex, time::Duration};

#[derive(FromPyObject)]
enum Input {
    Integer(i64),
    Real(f64),
    Text(String),
    Blob(Py<PyBytes>),
}
type Params = Vec<Option<Input>>;
fn params(py: Python<'_>, values: Params) -> Vec<Value> {
    values
        .into_iter()
        .map(|v| match v {
            Some(Input::Integer(n)) => Value::Integer(n),
            Some(Input::Real(f)) => Value::Real(f),
            Some(Input::Text(s)) => Value::Text(s),
            Some(Input::Blob(b)) => Value::Blob(b.as_bytes(py).to_vec()),
            None => Value::Null,
        })
        .collect()
}
fn error(e: rusqlite::Error) -> PyErr {
    PyRuntimeError::new_err(e.to_string())
}

pub(crate) fn owned_value(r: &rusqlite::Row<'_>, i: usize) -> rusqlite::Result<Value> {
    let v = r.get_ref(i)?;
    if matches!(v, ValueRef::Text(_)) {
        v.as_str().map_err(|e| {
            rusqlite::Error::FromSqlConversionFailure(i, v.data_type(), Box::new(e))
        })?;
    }
    Ok(Value::from(v))
}
pub(crate) fn py_value(py: Python<'_>, v: Value) -> Py<PyAny> {
    match v {
        Value::Null => py.None(),
        Value::Integer(n) => n.into_pyobject(py).unwrap().into_any().unbind(),
        Value::Real(f) => f.into_pyobject(py).unwrap().into_any().unbind(),
        Value::Text(s) => s.into_pyobject(py).unwrap().into_any().unbind(),
        Value::Blob(b) => PyBytes::new(py, &b).into_any().unbind(),
    }
}

#[pyclass(frozen)]
pub struct Database {
    db: Mutex<Option<Connection>>,
    pub(crate) jobs: Scheduler,
}
type ResultSet = (Vec<String>, Vec<Py<PyTuple>>, i64, i64);
impl Database {
    fn access<T: Send>(
        &self,
        py: Python<'_>,
        f: impl FnOnce(&mut Connection) -> rusqlite::Result<T> + Send,
    ) -> PyResult<T> {
        py.detach(|| {
            let mut lock = self
                .db
                .lock()
                .map_err(|_| PyRuntimeError::new_err("索引锁异常"))?;
            let conn = lock
                .as_mut()
                .ok_or_else(|| PyRuntimeError::new_err("索引已关闭"))?;
            f(conn).map_err(error)
        })
    }
}
#[pymethods]
impl Database {
    #[new]
    fn new(py: Python<'_>, path: PathBuf) -> PyResult<Self> {
        let db=py.detach(||->rusqlite::Result<Connection>{
            let mut db=Connection::open(&path)?;
            db.busy_timeout(Duration::from_secs(5))?;
            db.set_prepared_statement_cache_capacity(64);
            db.execute_batch("PRAGMA journal_mode=WAL; PRAGMA trusted_schema=OFF; PRAGMA cache_size=-2048;")?;
            let transaction=db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
            transaction.execute_batch(include_str!("../../../smartbox/index.sql"))?;
            for (col,sql) in [
                ("parse_state","ALTER TABLE files ADD COLUMN parse_state TEXT DEFAULT 'pending';
                  UPDATE files SET parse_state=CASE WHEN text!='' THEN 'ready' WHEN error!='' THEN 'metadata' ELSE 'pending' END"),
                ("source_spans","ALTER TABLE files ADD COLUMN source_spans TEXT")
            ] {
                if !transaction.query_row("SELECT EXISTS(SELECT 1 FROM pragma_table_info('files') WHERE name=?)",[col],|r|r.get::<_,bool>(0))? {
                    transaction.execute_batch(sql)?;
                }
            }
            transaction.execute_batch("UPDATE files SET parse_state='pending' WHERE parse_state='reading';
                CREATE INDEX IF NOT EXISTS sb_parse_queue ON files(parse_state,updated,id) WHERE deleted=0;
                CREATE INDEX IF NOT EXISTS sb_hash_live ON files(hash) WHERE deleted=0;
                CREATE INDEX IF NOT EXISTS sb_ai_queue ON files(state,parse_state,updated,id) WHERE deleted=0;")?;
            transaction.commit()?;
            Ok(db)
        }).map_err(error)?;
        Ok(Self {
            db: Mutex::new(Some(db)),
            jobs: Scheduler::new(),
        })
    }
    // Build the settings response from one snapshot. Never return keys or tokens.
    fn public_settings(&self, py: Python<'_>) -> PyResult<String> {
        self.access(py, |db| {
            let mut data = serde_json::Map::new();
            let mut query = db.prepare_cached("SELECT key,value FROM settings")?;
            let mut rows = query.query([])?;
            while let Some(row) = rows.next()? {
                let key: String = row.get(0)?;
                let raw: String = row.get(1)?;
                let value: serde_json::Value =
                    serde_json::from_str(&raw).map_err(|_| rusqlite::Error::InvalidQuery)?;
                match key.as_str() {
                    "api_key" | "myllm_api_key" => {
                        let name = if key == "api_key" {
                            "has_api_key"
                        } else {
                            "has_myllm_key"
                        };
                        data.insert(
                            name.into(),
                            value.as_str().is_some_and(|s| !s.is_empty()).into(),
                        );
                    }
                    "vault" | "base_url" | "model" | "ai_enabled" | "auto_organize"
                    | "image_filter_mode" | "myllm_enabled" | "myllm_base_url" | "myllm_model"
                    | "myllm_visual_model" | "documents_intake" => {
                        data.insert(key, value);
                    }
                    _ => {}
                }
            }
            Ok(serde_json::Value::Object(data).to_string())
        })
    }
    fn file_progress(&self, py: Python<'_>) -> PyResult<crate::library::Progress> {
        self.access(py, |db| crate::library::progress(db))
    }
    fn file_snapshot(
        &self,
        py: Python<'_>,
        workspace: String,
        now: f64,
        include_text: bool,
    ) -> PyResult<(Vec<Py<pyo3::types::PyDict>>, crate::library::Progress)> {
        let (snapshot, counts) = self.access(py, move |db| {
            crate::library::snapshot(db, &workspace, now, include_text)
        })?;
        Ok((snapshot.into_rows(py)?, counts))
    }
    fn file_details(
        &self,
        py: Python<'_>,
        workspace: String,
        now: f64,
        ai: bool,
        reading: String,
        analyzing: String,
    ) -> PyResult<Vec<crate::library::FileStatus>> {
        self.access(py, move |db| {
            crate::library::details(db, &workspace, now, ai, &reading, &analyzing)
        })
    }
    fn execute(&self, py: Python<'_>, sql: String, bindings: Params) -> PyResult<ResultSet> {
        let args = params(py, bindings);
        let (names, rows, count, id) = self.access(py, move |db| {
            let op = sql.split_ascii_whitespace().next().unwrap_or("");
            let write = ["insert", "update", "delete", "replace"]
                .iter()
                .any(|s| op.eq_ignore_ascii_case(s));
            if write && db.is_autocommit() {
                db.execute_batch("BEGIN DEFERRED")?;
            }
            let mut stmt = db.prepare_cached(&sql)?;
            let cols = stmt.column_count();
            let names = stmt
                .column_names()
                .into_iter()
                .map(str::to_owned)
                .collect::<Vec<_>>();
            let mut rows = Vec::new();
            let mut cursor = stmt.query(params_from_iter(args))?;
            while let Some(r) = cursor.next()? {
                let mut row = Vec::with_capacity(cols);
                for i in 0..cols {
                    row.push(owned_value(r, i)?);
                }
                rows.push(row);
            }
            Ok((
                names,
                rows,
                if write { db.changes() as i64 } else { -1 },
                db.last_insert_rowid(),
            ))
        })?;
        let mut result = Vec::with_capacity(rows.len());
        for row in rows {
            let items = row.into_iter().map(|v| py_value(py, v));
            result.push(PyTuple::new(py, items)?.unbind());
        }
        Ok((names, result, count, id))
    }
    fn many(&self, py: Python<'_>, sql: String, bindings: Vec<Params>) -> PyResult<usize> {
        let args = bindings
            .into_iter()
            .map(|p| params(py, p))
            .collect::<Vec<_>>();
        self.access(py, move |db| {
            if db.is_autocommit() {
                db.execute_batch("BEGIN DEFERRED")?;
            }
            let save = db.savepoint()?;
            let mut n = 0;
            {
                let mut stmt = save.prepare_cached(&sql)?;
                for row in args {
                    n += stmt.execute(params_from_iter(row))?;
                }
            }
            save.commit()?;
            Ok(n)
        })
    }
    fn script(&self, py: Python<'_>, sql: String) -> PyResult<()> {
        self.commit(py)?;
        self.access(py, move |db| db.execute_batch(&sql))
    }
    fn commit(&self, py: Python<'_>) -> PyResult<()> {
        if self.access(py, |db| {
            if db.is_autocommit() {
                return Ok(false);
            }
            db.execute_batch("COMMIT")?;
            Ok(true)
        })? {
            self.jobs.changed();
        }
        Ok(())
    }
    fn rollback(&self, py: Python<'_>) -> PyResult<()> {
        self.access(py, |db| {
            if db.is_autocommit() {
                Ok(())
            } else {
                db.execute_batch("ROLLBACK")
            }
        })
    }
    #[getter]
    fn in_transaction(&self, py: Python<'_>) -> PyResult<bool> {
        self.access(py, |db| Ok(!db.is_autocommit()))
    }
    #[getter]
    fn total_changes(&self, py: Python<'_>) -> PyResult<u64> {
        self.access(py, |db| Ok(db.total_changes()))
    }
    fn close(&self, py: Python<'_>) -> PyResult<()> {
        self.jobs.stop();
        py.detach(|| {
            self.db
                .lock()
                .map_err(|_| PyRuntimeError::new_err("索引锁异常"))?
                .take();
            Ok(())
        })
    }
    fn claim_reader(&self, py: Python<'_>) -> PyResult<Option<(String, bool)>> {
        self.access(py,|db|{
            let tx=db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
            let pending=tx.query_row("SELECT id,hash FROM files WHERE deleted=0 AND parse_state='pending'
                ORDER BY lower(path) LIKE '%.zip',updated,id LIMIT 1",[],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?))).optional()?;
            let job=if let Some((id,hash))=pending{
                tx.execute("UPDATE files SET parse_state='reading' WHERE hash=? AND deleted=0",[hash])?;
                Some((id,false))
            }else{
                tx.query_row("SELECT id FROM files WHERE deleted=0 AND parse_state='ready' AND source_spans IS NULL
                  AND (lower(substr(path,-4))='.pdf' OR lower(substr(path,-5)) IN ('.pptx','.docx','.xlsx'))
                  ORDER BY updated,id LIMIT 1",[],|r|Ok((r.get(0)?,true))).optional()?
            };
            tx.commit()?;
            Ok(job)
        })
    }
    fn next_ai(&self, py: Python<'_>, library: bool, compact: bool) -> PyResult<Option<String>> {
        self.access(py, |db| {
            let rules = [
                (true, "state='pending' AND parse_state='ready' AND text!='' AND lower(path) NOT LIKE '%.zip'"),
                (library, "state='ready' AND parse_state='ready' AND text!='' AND lower(path) NOT LIKE '%.zip'
                    AND NOT EXISTS(SELECT 1 FROM file_understanding u WHERE u.hash=files.hash)"),
                (library, "parse_state IN ('metadata','error') AND state IN ('pending','ready') AND summary=''
                    AND lower(path) NOT LIKE '%.zip' AND NOT EXISTS(SELECT 1 FROM file_understanding u WHERE u.hash=files.hash)"),
                (compact, "parse_state IN ('metadata','error') AND state='pending' AND tag_manual=0 AND hashtags='[]'
                    AND lower(path) NOT LIKE '%desktop.ini' AND lower(path) NOT LIKE '%thumbs.db'")
            ];
            for (active, condition) in rules {
                if active {
                    let sql = format!("SELECT id FROM files WHERE deleted=0 AND {condition} ORDER BY updated,id LIMIT 1");
                    let job = db.prepare_cached(&sql)?.query_row([], |r| r.get(0)).optional()?;
                    if job.is_some() {return Ok(job)}
                }
            }
            Ok(None)
        })
    }
    fn file_access(
        &self,
        py: Python<'_>,
        id: String,
        now: f64,
        root: Option<PathBuf>,
    ) -> PyResult<PathBuf> {
        self.access(py, move |db| crate::files::access(db, root, id, now))?
            .ok_or_else(|| PyValueError::new_err("文件已不可用，请刷新"))
    }
    fn workflow_docs(
        &self,
        py: Python<'_>,
        scope: String,
        excluded: Vec<String>,
        keyword: String,
        tag: String,
        copies: bool,
    ) -> PyResult<Vec<crate::files::Candidate>> {
        self.access(py, move |db| {
            crate::files::candidates(db, scope, excluded, keyword, tag, copies)
        })
    }
    fn pending(&self, py: Python<'_>, ai: bool) -> PyResult<bool> {
        self.access(py, |db| {
            db.prepare_cached("SELECT EXISTS(SELECT 1 FROM files WHERE deleted=0 AND
              (parse_state IN ('pending','reading') OR
              (? AND state='pending' AND parse_state='ready' AND text!='' AND lower(path) NOT LIKE '%.zip')))")?
              .query_row([ai], |r| r.get(0))
        })
    }
    fn heartbeat(&self, watch: bool, scan: bool) {
        self.jobs.heartbeat(watch, scan);
    }
    fn wait_task(&self, py: Python<'_>, lane: usize) -> PyResult<bool> {
        if lane >= 6 {
            return Err(PyValueError::new_err("未知队列"));
        }
        Ok(py.detach(|| self.jobs.wait(lane)))
    }
    fn finish_task(&self, lane: usize, worked: bool, failed: bool) -> PyResult<()> {
        if lane >= 6 {
            return Err(PyValueError::new_err("未知队列"));
        }
        self.jobs.finish(lane, worked, failed);
        Ok(())
    }
    fn retire(&self) -> bool {
        self.jobs.retire()
    }
    fn stop_jobs(&self) {
        self.jobs.stop()
    }
}
