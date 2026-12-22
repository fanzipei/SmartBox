//! Never interpret document text as formulas. Stage ZIPs before publishing.
use pyo3::{exceptions::PyValueError, prelude::*, types::PyBytes};
use rust_xlsxwriter::{Format, FormatAlign, Workbook};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs::File,
    io::{Read, Write},
    path::PathBuf,
};
use zip::{ZipWriter, write::SimpleFileOptions};

#[pyfunction]
pub fn pack(py: Python<'_>, path: PathBuf, files: Vec<(PathBuf, String, String)>) -> PyResult<()> {
    py.detach(
        move || -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
            let dir = path.parent().ok_or("目录无效")?;
            let mut temp = tempfile::NamedTempFile::new_in(dir)?;
            let mut archive = ZipWriter::new(temp.as_file_mut());
            let mut buf = vec![0; 1024 * 1024];
            for (source, name, hash) in files {
                if name.contains(['/', '\\', ':']) || name == ".." || name == "." {
                    return Err("无效文件名".into());
                }
                let mut input = File::open(source)?;
                archive.start_file(
                    name,
                    SimpleFileOptions::default()
                        .compression_method(zip::CompressionMethod::Deflated)
                        .large_file(true),
                )?;
                let mut sum = Sha256::new();
                loop {
                    let n = input.read(&mut buf)?;
                    if n == 0 {
                        break;
                    }
                    sum.update(&buf[..n]);
                    archive.write_all(&buf[..n])?;
                }
                if sum
                    .finalize()
                    .iter()
                    .map(|b| format!("{b:02x}"))
                    .collect::<String>()
                    != hash
                {
                    return Err("源文件在打包时发生变化，未导出，请稍后重试".into());
                }
            }
            archive.finish()?.sync_all()?;
            temp.persist_noclobber(path)?;
            Ok(())
        },
    )
    .map_err(|e| PyValueError::new_err(e.to_string()))
}

#[pyfunction]
pub fn xlsx<'py>(py: Python<'py>, spec: String) -> PyResult<Bound<'py, PyBytes>> {
    let bytes = py
        .detach(move || -> Result<Vec<u8>, String> {
            let sheets: Vec<(String, Vec<f64>, Vec<Vec<serde_json::Value>>)> =
                serde_json::from_str(&spec).map_err(|_| "无效表格")?;
            let mut book = Workbook::new();
            let base = Format::new()
                .set_font_name("Microsoft YaHei")
                .set_font_size(10)
                .set_text_wrap()
                .set_align(FormatAlign::VerticalCenter);
            let header = base
                .clone()
                .set_bold()
                .set_background_color(0x216B59)
                .set_font_color(0xFFFFFF);
            let alt = base.clone().set_background_color(0xF0F6F4);
            for (name, widths, rows) in sheets {
                let sh = book.add_worksheet();
                let err = |e: rust_xlsxwriter::XlsxError| e.to_string();
                sh.set_name(&name).map_err(err)?;
                sh.set_freeze_panes(1, 1).map_err(err)?;
                sh.set_screen_gridlines(false);
                if rows.is_empty()
                    || widths.is_empty()
                    || rows.len() > 1048576
                    || widths.len() > 16384
                {
                    return Err("工作表大小不合适".into());
                }
                sh.autofilter(0, 0, rows.len() as u32 - 1, widths.len() as u16 - 1)
                    .map_err(err)?;
                for (c, w) in widths.iter().enumerate() {
                    sh.set_column_width(c as u16, *w).map_err(err)?;
                }
                for (i, cells) in rows.into_iter().enumerate() {
                    if cells.len() != widths.len() {
                        return Err("工作表列数不匹配".into());
                    }
                    let r = i as u32;
                    let fmt = if r == 0 {
                        &header
                    } else if r % 2 == 1 {
                        &alt
                    } else {
                        &base
                    };
                    sh.set_row_height(
                        r,
                        if r == 0 {
                            28.
                        } else if name == "专利列表" {
                            72.
                        } else {
                            44.
                        },
                    )
                    .map_err(err)?;
                    for (j, v) in cells.into_iter().enumerate() {
                        if let Some(n) = v.as_f64() {
                            sh.write_number_with_format(r, j as u16, n, fmt)
                                .map_err(err)?;
                        } else {
                            sh.write_string_with_format(
                                r,
                                j as u16,
                                v.as_str().unwrap_or_default(),
                                fmt,
                            )
                            .map_err(err)?;
                        }
                    }
                }
            }
            book.save_to_buffer().map_err(|e| e.to_string())
        })
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &bytes))
}

type Fields = HashMap<String, String>;
#[pyfunction]
pub fn corrections(
    py: Python<'_>,
    rules: Vec<(String, String, String, bool)>,
    rows: Vec<Fields>,
) -> Vec<Fields> {
    py.detach(move || {
        let mut exact: HashMap<String, Fields> = HashMap::new();
        let mut aliases: HashMap<String, Fields> = HashMap::new();
        for (k, src, dst, entity) in rules {
            let table = if entity { &mut aliases } else { &mut exact };
            table.entry(k).or_default().insert(src, dst);
        }
        rows.into_iter()
            .map(|mut row| {
                for (k, v) in &mut row {
                    if let Some(s) = exact.get(k).and_then(|m| m.get(v)) {
                        *v = s.clone()
                    } else if let Some(map) = aliases.get(k) {
                        let mut out = String::new();
                        let mut start = 0;
                        for (i, ch) in v.match_indices([';', '；', '、', '\n']) {
                            let piece = &v[start..i];
                            out.push_str(
                                map.get(piece.trim()).map(String::as_str).unwrap_or(piece),
                            );
                            out.push_str(ch);
                            start = i + ch.len();
                        }
                        let piece = &v[start..];
                        out.push_str(map.get(piece.trim()).map(String::as_str).unwrap_or(piece));
                        *v = out;
                    }
                }
                row
            })
            .collect()
    })
}

#[pyclass]
pub struct Bundle(zip::ZipArchive<File>);
#[pymethods]
impl Bundle {
    #[new]
    fn new(py: Python<'_>, path: PathBuf) -> PyResult<Self> {
        py.detach(move || {
            let input = File::open(path)?;
            zip::ZipArchive::new(input)
                .map(Self)
                .map_err(|_| PyValueError::new_err("不支持的压缩包"))
        })
    }
    // Use an explicit, caller-owned staging filename. Never join the archive member name.
    fn unpack(
        &mut self,
        py: Python<'_>,
        index: usize,
        name: String,
        size: u64,
        crc: u32,
        dest: PathBuf,
    ) -> PyResult<Option<String>> {
        py.detach(move || {
            let Ok(mut item) = self.0.by_index(index) else {
                return Ok(None);
            };
            if item.name() != name || item.size() != size || item.crc32() != crc {
                return Ok(None);
            }
            let mut output = File::create_new(dest)?;
            let mut left = size;
            let mut hash = Sha256::new();
            let mut buf = vec![0; 256 * 1024];
            loop {
                let count = item.read(&mut buf)?;
                if count == 0 {
                    break;
                }
                left = left
                    .checked_sub(count as u64)
                    .ok_or_else(|| PyValueError::new_err("压缩包条目超出声明长度"))?;
                output.write_all(&buf[..count])?;
                hash.update(&buf[..count]);
            }
            if left != 0 {
                return Err(PyValueError::new_err("压缩包内容不完整"));
            }
            Ok(Some(
                hash.finalize().iter().map(|b| format!("{b:02x}")).collect(),
            ))
        })
    }
}
