//! Group the rowid-ordered snapshot before applying the user's sort order.
use pyo3::{exceptions::PyValueError, prelude::*};
use std::collections::{HashMap, HashSet};
type File = (String, String, String, f64, f64, f64, f64, f64);
type Group = (Vec<usize>, Vec<String>, f64);
#[pyfunction]
pub fn library(
    py: Python<'_>,
    rows: Vec<File>,
    workspace: String,
    now: f64,
) -> PyResult<Vec<Group>> {
    py.detach(move || {
        let mut groups: Vec<(Group, f64)> = Vec::new();
        let mut index = HashMap::new();
        for (i, (path, hash, raw, pin, importance, count, last, updated)) in
            rows.into_iter().enumerate()
        {
            if !workspace.is_empty()
                && path.split_once('/').map(|x| x.0) != Some(workspace.as_str())
            {
                continue;
            }
            let mut parts = path.split('/').peekable();
            let mut top = true;
            let mut skip = false;
            while let Some(part) = parts.next() {
                if crate::skip(part, top, parts.peek().is_some()) {
                    skip = true;
                    break;
                }
                top = false;
            }
            if skip {
                continue;
            }
            let n = *index.entry(hash).or_insert_with(|| {
                let recent = if last > 0. {
                    30. * ((last - now) / 2592000.).exp()
                } else {
                    0.
                };
                let score = pin * 10000. + importance * 500. + count.ln_1p() * 20. + recent;
                groups.push(((vec![], vec![], score), updated));
                groups.len() - 1
            });
            let (copies, tags, _) = &mut groups[n].0;
            copies.push(i);
            for tag in serde_json::from_str::<Vec<String>>(&raw)
                .map_err(|_| PyValueError::new_err("无效标签"))?
            {
                if !tags.contains(&tag) {
                    tags.push(tag)
                }
            }
        }
        groups.sort_by(|((_, _, a), x), ((_, _, b), y)| b.total_cmp(a).then(y.total_cmp(x)));
        Ok(groups.into_iter().map(|g| g.0).collect())
    })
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
