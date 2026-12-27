use super::*;
use roxmltree::{Document, Node};
use std::io::{Seek, SeekFrom};
type Archive = zip::ZipArchive<fs::File>;

// Only follow package-local relationships. Never open external URLs, unzip
// arbitrary entries to disk, execute macros, or decode slide media.
fn part(zip: &mut Archive, key: &str, limit: u64) -> Result<Vec<u8>> {
    let mut input = zip.by_name(key)?;
    ensure!(input.size() <= limit, "Office 部件过大");
    let mut out = Vec::new();
    input.by_ref().take(limit + 1).read_to_end(&mut out)?;
    ensure!(out.len() as u64 == input.size(), "Office 部件损坏");
    Ok(out)
}
fn xml(zip: &mut Archive, key: &str) -> Result<String> {
    let bytes = part(zip, key, 48 * 1024 * 1024)?;
    let (codec, n) = encoding_rs::Encoding::for_bom(&bytes).unwrap_or((encoding_rs::UTF_8, 0));
    Ok(codec
        .decode_without_bom_handling(&bytes[n..])
        .0
        .into_owned())
}
fn tag(node: Node<'_, '_>, name: &str) -> bool {
    node.is_element() && node.tag_name().name() == name
}
fn relations(zip: &mut Archive, key: &str, kind: &str) -> Vec<(String, String)> {
    let Some((dir, file)) = key.rsplit_once('/') else {
        return vec![];
    };
    let Ok(data) = xml(zip, &format!("{dir}/_rels/{file}.rels")) else {
        return vec![];
    };
    let Ok(doc) = Document::parse(&data) else {
        return vec![];
    };
    doc.descendants()
        .filter(|n| tag(*n, "Relationship"))
        .filter_map(|r| {
            if !r.attribute("Type")?.ends_with(kind)
                || r.attribute("TargetMode") == Some("External")
            {
                return None;
            }
            let target = r.attribute("Target")?;
            let mut pieces = if target.starts_with('/') {
                vec![]
            } else {
                dir.split('/').collect::<Vec<_>>()
            };
            for s in target.split('/') {
                match s {
                    "" | "." => {}
                    ".." => {
                        pieces.pop()?;
                    }
                    v => pieces.push(v),
                }
            }
            let path = pieces.join("/");
            if !path.ends_with(".xml") || !path.starts_with(&format!("{}/", key.split('/').next()?))
            {
                return None;
            }
            Some((r.attribute("Id")?.to_owned(), path))
        })
        .collect()
}
fn charts(zip: &mut Archive, key: &str) -> String {
    let mut lines = Vec::new();
    for (_, name) in relations(zip, key, "/chart") {
        if !name.contains("/charts/") {
            continue;
        }
        let Ok(raw) = part(zip, &name, 2_000_000) else {
            continue;
        };
        let Ok(doc) = Document::parse(std::str::from_utf8(&raw).unwrap_or("")) else {
            continue;
        };
        for node in doc.descendants().filter(Node::is_element) {
            if tag(node, "title") {
                let title = node
                    .descendants()
                    .filter(|n| tag(*n, "t") || tag(*n, "v"))
                    .filter_map(|n| n.text())
                    .collect::<Vec<_>>()
                    .join(" ");
                if !title.trim().is_empty() {
                    lines.push(format!("图表标题：{title}"))
                }
            } else if tag(node, "ser") {
                for (k, label) in [
                    ("tx", "系列"),
                    ("cat", "类别"),
                    ("xVal", "X 值"),
                    ("yVal", "Y 值"),
                    ("val", "数值"),
                ] {
                    if let Some(field) = node.children().find(|n| tag(*n, k)) {
                        let values = field
                            .descendants()
                            .filter(|n| tag(*n, "v") || tag(*n, "t"))
                            .filter_map(|n| n.text())
                            .map(str::trim)
                            .filter(|s| !s.is_empty())
                            .take(24)
                            .collect::<Vec<_>>();
                        if !values.is_empty() {
                            lines.push(format!("{label}：{}", values.join(" | ")))
                        }
                    }
                }
            }
        }
    }
    lines.join("\n")
}
fn rich_text(root: Node<'_, '_>) -> String {
    let mut text = String::new();
    for n in root.descendants().filter(Node::is_element) {
        match n.tag_name().name() {
            "t" => text.push_str(n.text().unwrap_or("")),
            "tab" => text.push('\t'),
            "br" | "cr" => text.push('\n'),
            "p" if !text.is_empty() && !text.ends_with('\n') => text.push('\n'),
            _ => {}
        }
    }
    text.trim().to_owned()
}
fn word(zip: &mut Archive, out: &mut Located) -> Result<()> {
    let name = "word/document.xml";
    let data = xml(zip, name)?;
    let doc = Document::parse(&data)?;
    let body = doc
        .descendants()
        .find(|n| tag(*n, "body"))
        .context("Word 正文缺失")?;
    let (mut p, mut t) = (0, 0);
    for node in body.children().filter(Node::is_element) {
        if out.full() {
            break;
        }
        if tag(node, "tbl") {
            t += 1;
            for (r, row) in node.children().filter(|n| tag(*n, "tr")).enumerate() {
                let cells = row
                    .children()
                    .filter(|n| tag(*n, "tc"))
                    .map(rich_text)
                    .collect::<Vec<_>>();
                if cells.iter().any(|s| !s.is_empty()) {
                    out.push(
                        &cells.join(" | "),
                        format!("表格 {t}，第 {} 行", r + 1),
                        false,
                    )
                }
                if out.full() {
                    break;
                }
            }
        } else {
            p += 1;
            out.push(&rich_text(node), format!("正文第 {p} 段"), false)
        }
    }
    if !out.full() {
        out.push(&charts(zip, name), "正文图表", false)
    }
    Ok(())
}
fn slides(zip: &mut Archive) -> Vec<(String, String)> {
    let name = "ppt/presentation.xml";
    if let Ok(data) = xml(zip, name) {
        if let Ok(doc) = Document::parse(&data) {
            let links = relations(zip, name, "/slide")
                .into_iter()
                .collect::<std::collections::HashMap<_, _>>();
            let ordered = doc
                .descendants()
                .filter(|n| tag(*n, "sldId"))
                .enumerate()
                .filter_map(|(i, n)| {
                    let rid = n
                        .attributes()
                        .find(|a| a.name() == "id" && a.namespace().is_some())?
                        .value();
                    Some((format!("第 {} 张幻灯片", i + 1), links.get(rid)?.clone()))
                })
                .collect::<Vec<_>>();
            if !ordered.is_empty() {
                return ordered;
            }
        }
    }
    let mut paths = zip
        .file_names()
        .filter_map(|s| {
            Some((
                s.strip_prefix("ppt/slides/slide")?
                    .strip_suffix(".xml")?
                    .parse::<u32>()
                    .ok()?,
                s.to_owned(),
            ))
        })
        .collect::<Vec<_>>();
    paths.sort();
    paths
        .into_iter()
        .map(|(i, s)| (format!("幻灯片片段（slide{i}.xml）"), s))
        .collect()
}
fn presentation(zip: &mut Archive, out: &mut Located) -> Result<String> {
    let mut missed = 0;
    let pages = slides(zip);
    ensure!(!pages.is_empty(), "没有可读取的幻灯片");
    for (label, key) in pages {
        if out.full() {
            break;
        }
        let Ok(data) = xml(zip, &key) else {
            missed += 1;
            continue;
        };
        let Ok(doc) = Document::parse(&data) else {
            missed += 1;
            continue;
        };
        out.push(&rich_text(doc.root_element()), &label, false);
        if !out.full() {
            out.push(&charts(zip, &key), format!("{label} · 图表"), false)
        }
    }
    Ok(if missed > 0 {
        format!("其中 {missed} 张幻灯片未能读取")
    } else {
        String::new()
    })
}
pub fn preview(path: &Path) -> Result<Value> {
    let mut zip = Archive::new(fs::File::open(path)?)?;
    let name = zip
        .file_names()
        .find(|s| s.to_ascii_lowercase().starts_with("docprops/thumbnail."))
        .context("没有内嵌封面")?
        .to_owned();
    let image = decode(std::io::Cursor::new(part(
        &mut zip,
        &name,
        4 * 1024 * 1024,
    )?))?;
    Ok(json!({"thumbnail":jpeg(&paper(image,192,144))?}))
}

fn sheets(path: &Path, out: &mut Located) -> Result<()> {
    use calamine::{Data, Reader};
    let mut book = calamine::open_workbook_auto(path)?;
    for name in book.sheet_names() {
        if out.full() {
            break;
        }
        let data = book.worksheet_range(&name)?;
        let first_row = data.start().map_or(1, |(r, _)| r as usize + 1);
        out.push(
            &format!("工作表：{name}"),
            format!("工作表「{name}」"),
            false,
        );
        for (index, row) in data.rows().enumerate() {
            if out.full() {
                break;
            }
            let Some(last) = row.iter().rposition(|v| !matches!(v, Data::Empty)) else {
                continue;
            };
            let mut line = String::new();
            let mut remaining = LIMIT - out.length;
            for (i, cell) in row[..=last].iter().enumerate() {
                if i > 0 {
                    line.push_str(" | ");
                    remaining = remaining.saturating_sub(3)
                }
                let s = match cell {
                    Data::DateTime(v) if v.is_datetime() => {
                        v.as_datetime().map(|d| d.to_string()).unwrap_or_default()
                    }
                    _ => cell.to_string(),
                };
                line.extend(s.chars().take(remaining));
                remaining = remaining.saturating_sub(s.chars().count());
                if remaining == 0 {
                    break;
                }
            }
            out.push(
                &line,
                format!("工作表「{name}」第 {} 行", first_row + index),
                false,
            )
        }
    }
    Ok(())
}
pub(super) fn u16_at(b: &[u8], at: usize) -> Result<usize> {
    Ok(u16::from_le_bytes(
        b.get(at..at + 2)
            .context("旧版文档结构不完整")?
            .try_into()?,
    ) as usize)
}
pub(super) fn u32_at(b: &[u8], at: usize) -> Result<usize> {
    Ok(u32::from_le_bytes(
        b.get(at..at + 4)
            .context("旧版文档结构不完整")?
            .try_into()?,
    ) as usize)
}
pub(super) fn unicode(bytes: &[u8]) -> String {
    String::from_utf16_lossy(
        &bytes
            .chunks_exact(2)
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect::<Vec<_>>(),
    )
}
// Word 97-2003 FIB fcClx points into 0Table/1Table, not WordDocument.
fn binary_word(path: &Path, out: &mut Located) -> Result<()> {
    let mut file = cfb::open(path)?;
    let mut main = file.open_stream("WordDocument")?;
    let mut fib = [0; 0x1aa];
    main.read_exact(&mut fib)?;
    ensure!(
        u16_at(&fib, 0)? == 0xa5ec && u16_at(&fib, 2)? >= 0xc1,
        "旧版 Word 格式不支持"
    );
    let flags = u16_at(&fib, 10)?;
    ensure!(flags & 0x8100 == 0, "Word 文档已加密");
    let story = u32_at(&fib, 0x4c)?;
    let size = u32_at(&fib, 0x1a6)?;
    ensure!((5..=8_000_000).contains(&size), "Word 索引长度异常");
    let mut table = file.open_stream(if flags & 0x200 != 0 {
        "1Table"
    } else {
        "0Table"
    })?;
    table.seek(SeekFrom::Start(u32_at(&fib, 0x1a2)? as u64))?;
    let mut clx = vec![0; size];
    table.read_exact(&mut clx)?;
    let mut p = 0;
    while clx.get(p) == Some(&1) {
        p += 3 + u16_at(&clx, p + 1)?
    }
    ensure!(clx.get(p) == Some(&2), "Word 索引缺失");
    let len = u32_at(&clx, p + 1)?;
    ensure!(len >= 4 && (len - 4) % 12 == 0, "Word 索引无效");
    let plc = clx.get(p + 5..p + 5 + len).context("Word 索引不完整")?;
    let count = (len - 4) / 12;
    let mut text = String::new();
    let mut left = LIMIT;
    for i in 0..count {
        let start = u32_at(plc, i * 4)?;
        if start >= story || left == 0 {
            break;
        }
        let n = u32_at(plc, i * 4 + 4)?
            .min(story)
            .saturating_sub(start)
            .min(left);
        if n == 0 {
            continue;
        }
        let pos = u32_at(plc, 4 * (count + 1) + 8 * i + 2)?;
        let narrow = pos & 0x40000000 != 0;
        let offset = pos & 0x3fffffff;
        main.seek(SeekFrom::Start(
            (if narrow { offset / 2 } else { offset }) as u64,
        ))?;
        let mut raw = vec![0; if narrow { n } else { n * 2 }];
        main.read_exact(&mut raw)?;
        if narrow {
            text.push_str(&encoding_rs::WINDOWS_1252.decode(&raw).0)
        } else {
            text.push_str(&unicode(&raw))
        }
        left -= n;
    }
    text = text.replace(['\r', '\x0b'], "\n").replace('\x07', " | ");
    text.retain(|c| !c.is_control() || matches!(c, '\t' | '\n'));
    out.push(&text, "正文", false);
    Ok(())
}
pub fn read(path: &Path, ext: &str) -> Result<Value> {
    let mut out = Located::default();
    let mut warning = String::new();
    match ext {
        "xls" | "xlsx" | "xlsm" => sheets(path, &mut out)?,
        "ppt" | "pps" => warning = legacy_ppt::read(path, &mut out)?,
        "doc" => binary_word(path, &mut out)?,
        "docx" | "docm" => word(&mut Archive::new(fs::File::open(path)?)?, &mut out)?,
        _ => warning = presentation(&mut Archive::new(fs::File::open(path)?)?, &mut out)?,
    }
    if out.text.is_empty() && warning.is_empty() {
        warning = "未找到可读正文".into()
    }
    Ok(out.result(&warning))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn word97_mixed_pieces_and_encryption() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("旧版.doc");
        let mut b = vec![0u8; 512];
        b[..4].copy_from_slice(&[0xec, 0xa5, 0xc1, 0]);
        b[0x4c] = 5;
        b[0x1a6] = 33;
        b.extend_from_slice(b"abc");
        b.extend("你好".encode_utf16().flat_map(u16::to_le_bytes));
        let mut table = vec![0u8; 33];
        table[0] = 2;
        table[1] = 28;
        table[9] = 3;
        table[13] = 5;
        table[19..23].copy_from_slice(&0x40000400u32.to_le_bytes());
        table[27..31].copy_from_slice(&515u32.to_le_bytes());
        for encrypted in [false, true] {
            b[11] = encrypted as u8;
            let mut file = cfb::create(&path)?;
            file.create_stream("WordDocument")?.write_all(&b)?;
            file.create_stream("0Table")?.write_all(&table)?;
            drop(file);
            let r = read(&path, "doc");
            if encrypted {
                assert!(r.unwrap_err().to_string().contains("加密"))
            } else {
                assert_eq!(r?["text"], "abc你好");
            }
        }
        Ok(())
    }
    #[test]
    fn broken_slide_and_external_relationship() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("deck.pptx");
        let mut z = zip::ZipWriter::new(fs::File::create(&path)?);
        for (name, data) in [
            ("ppt/slides/slide2.xml", "<slide><p><t>only</t></p></slide>"),
            ("ppt/slides/slide1.xml", "<broken>"),
            (
                "ppt/slides/_rels/slide2.xml.rels",
                r#"<Relationships><Relationship Type="x/chart" Id="r" TargetMode="External" Target="../charts/file.xml"/></Relationships>"#,
            ),
            (
                "ppt/charts/file.xml",
                "<chart><title><t>ignored</t></title></chart>",
            ),
        ] {
            z.start_file(name, zip::write::SimpleFileOptions::default())?;
            z.write_all(data.as_bytes())?;
        }
        drop(z.finish()?);
        let doc = read(&path, "pptx")?;
        assert_eq!(doc["text"], "only");
        assert!(doc["error"].as_str().unwrap().contains("1 张"));
        Ok(())
    }
}
