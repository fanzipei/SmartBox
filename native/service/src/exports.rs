use rust_xlsxwriter::{Format, FormatAlign, Workbook};
use sha2::{Digest, Sha256};
use std::{
    fs::File,
    io::{Read, Write},
    path::PathBuf,
};
use zip::{ZipWriter, write::SimpleFileOptions};
pub fn pack(
    path: PathBuf,
    files: Vec<(PathBuf, String, String)>,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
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
}
pub fn xlsx(spec: String) -> Result<Vec<u8>, String> {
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
        if rows.is_empty() || widths.is_empty() || rows.len() > 1048576 || widths.len() > 16384 {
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
                    sh.write_string_with_format(r, j as u16, v.as_str().unwrap_or_default(), fmt)
                        .map_err(err)?;
                }
            }
        }
    }
    book.save_to_buffer().map_err(|e| e.to_string())
}
