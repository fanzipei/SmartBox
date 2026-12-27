//! [MS-PPT] 2.1.2 — follow the latest edit and only live slides.
//! No scan for strings in unused sectors, notes, masters or embedded files.
use super::*;
use office::{u16_at, u32_at, unicode};
use std::{
    collections::{HashMap, HashSet},
    io::{Seek, SeekFrom},
};

const DOCUMENT: u16 = 1000;
const SLIDE: u16 = 1006;
const SLIDE_REF: u16 = 1011;
const DRAWING: u16 = 1036;
const TEXT_CHARS: u16 = 4000;
const TEXT_BYTES: u16 = 4008;
const SLIDE_LIST: u16 = 4080;
const EDIT: u16 = 4085;
const CURRENT_USER: u16 = 4086;
const DIRECTORY: u16 = 6002;

#[derive(Clone, Copy)]
struct Record<'a> {
    kind: u16,
    instance: usize,
    body: &'a [u8],
}
fn next<'a>(bytes: &mut &'a [u8]) -> Result<Option<Record<'a>>> {
    if bytes.is_empty() {
        return Ok(None);
    }
    let size = u32_at(bytes, 4)?;
    let rec = Record {
        instance: u16_at(bytes, 0)? >> 4,
        kind: u16_at(bytes, 2)? as u16,
        body: bytes.get(8..8 + size).context("PPT 记录不完整")?,
    };
    *bytes = &bytes[8 + size..];
    Ok(Some(rec))
}

// Seek only to records referenced by the directory. In particular the Pictures
// stream, linked media, and embedded compound files are never read.
fn at(stream: &mut (impl Read + Seek), pos: usize, kind: u16, max: usize) -> Result<Vec<u8>> {
    stream.seek(SeekFrom::Start(pos as u64))?;
    let mut header = [0; 8];
    stream.read_exact(&mut header)?;
    ensure!(u16_at(&header, 2)? == kind as usize, "PPT 记录类型异常");
    let len = u32_at(&header, 4)?;
    ensure!(len <= max, "PPT 部件过大");
    let mut data = vec![0; len];
    stream.read_exact(&mut data)?;
    Ok(data)
}
fn directory(
    stream: &mut (impl Read + Seek),
    mut pos: usize,
) -> Result<(usize, HashMap<usize, usize>)> {
    let mut index = HashMap::new();
    let mut root = None;
    let mut budget = 1_000_000usize;
    for _ in 0..4096 {
        let edit = at(stream, pos, EDIT, 64)?;
        ensure!(edit.len() >= 28, "缺少 PPT 编辑信息");
        root.get_or_insert(u32_at(&edit, 16)?);
        let dir = at(stream, u32_at(&edit, 12)?, DIRECTORY, 8_000_000)?;
        let mut entries = &dir[..];
        while !entries.is_empty() {
            let info = u32_at(entries, 0)?;
            let first = info & 0x000f_ffff;
            let count = info >> 20;
            ensure!(count > 0 && count <= budget, "PPT 对象目录异常");
            budget -= count;
            for i in 0..count {
                let offset = u32_at(entries, 4 * (i + 1))?;
                // Newest edit wins, even when older edits reuse the same id.
                index.entry(first + i).or_insert(offset);
            }
            entries = &entries[(count + 1) * 4..];
        }
        let prev = u32_at(&edit, 8)?;
        if prev == 0 {
            return Ok((root.context("缺少 PPT 根对象")?, index));
        }
        ensure!(prev < pos, "PPT 编辑链无效");
        pos = prev;
    }
    bail!("PPT 编辑链过长")
}

#[derive(Default)]
struct SlideText {
    lines: Vec<String>,
    bytes: usize,
}
impl SlideText {
    fn add(&mut self, rec: Record<'_>) {
        if self.bytes >= 4 * LIMIT {
            return;
        }
        let text = match rec.kind {
            TEXT_CHARS => unicode(&rec.body[..rec.body.len().min(2 * LIMIT)]),
            // TextBytesAtom supplies the low byte of each Unicode character.
            TEXT_BYTES => rec
                .body
                .iter()
                .take(LIMIT)
                .map(|&c| char::from(c))
                .collect(),
            _ => return,
        };
        let text = text.replace(['\r', '\u{b}'], "\n").replace('\0', "");
        let s = text.trim();
        if !s.is_empty() {
            self.bytes += s.len();
            self.lines.push(s.into())
        }
    }
}
fn shapes(mut data: &[u8], out: &mut SlideText, depth: usize) -> Result<()> {
    ensure!(depth <= 48, "PPT 组合图形嵌套过深");
    while let Some(rec) = next(&mut data)? {
        match rec.kind {
            // PPDrawing, OfficeArtDgContainer, SpgrContainer and SpContainer
            DRAWING | 0xf002..=0xf004 => shapes(rec.body, out, depth + 1)?,
            0xf00d => {
                let mut textbox = rec.body;
                while let Some(item) = next(&mut textbox)? {
                    out.add(item)
                }
            }
            _ => {}
        }
    }
    Ok(())
}
fn present(stream: &mut (impl Read + Seek), current: &[u8], out: &mut Located) -> Result<String> {
    ensure!(u32_at(current, 4)? == 0xe391c05f, "PPT 已加密或格式不支持");
    let (root, objects) = directory(stream, u32_at(current, 8)?)?;
    let doc = at(
        stream,
        *objects.get(&root).context("PPT 主文档缺失")?,
        DOCUMENT,
        64 << 20,
    )?;
    let mut data = &doc[..];
    let mut missed = 0;
    let mut number = 0;
    let mut used = HashSet::new();
    while let Some(rec) = next(&mut data)? {
        if rec.kind != SLIDE_LIST || rec.instance != 0 {
            continue;
        }
        let mut list = rec.body;
        while let Some(entry) = next(&mut list)? {
            if out.full() {
                break;
            }
            if entry.kind != SLIDE_REF {
                continue;
            }
            number += 1;
            let mut outline = SlideText::default();
            while !list.is_empty() && u16_at(list, 2)? != SLIDE_REF as usize {
                if let Some(atom) = next(&mut list)? {
                    outline.add(atom)
                }
            }
            let mut inline = SlideText::default();
            let page = (|| -> Result<()> {
                let id = u32_at(entry.body, 0)?;
                let offset = *objects.get(&id).context("缺少幻灯片")?;
                ensure!(used.insert(offset), "幻灯片引用重复");
                let slide = at(stream, offset, SLIDE, 64 << 20)?;
                shapes(&slide, &mut inline, 0)
            })();
            if page.is_err() {
                missed += 1
            }
            // Placeholders can be duplicated in the outline and on the drawing.
            // Keep repeated cells within one table.
            let mut repeated = HashMap::new();
            for line in &outline.lines {
                *repeated.entry(line.as_str()).or_insert(0usize) += 1;
            }
            inline.lines.retain(|line| {
                if let Some(n) = repeated.get_mut(line.as_str()) {
                    if *n > 0 {
                        *n -= 1;
                        return false;
                    }
                }
                true
            });
            outline.lines.extend(inline.lines);
            out.push(
                &outline.lines.join("\n"),
                format!("第 {number} 张幻灯片"),
                false,
            );
        }
    }
    ensure!(number > 0, "没有可读取的幻灯片");
    ensure!(
        number != missed || !out.text.is_empty(),
        "PPT 幻灯片索引已损坏"
    );
    Ok(if missed > 0 {
        format!("其中 {missed} 张幻灯片未能完整读取")
    } else {
        String::new()
    })
}
pub fn read(path: &Path, out: &mut Located) -> Result<String> {
    let mut file = cfb::open(path)?;
    let current = at(
        &mut file.open_stream("Current User")?,
        0,
        CURRENT_USER,
        65536,
    )?;
    let mut stream = file.open_stream("PowerPoint Document")?;
    present(&mut stream, &current, out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;
    fn record(kind: u16, flags: u16, body: &[u8]) -> Vec<u8> {
        [
            flags.to_le_bytes().as_slice(),
            &kind.to_le_bytes(),
            &(body.len() as u32).to_le_bytes(),
            body,
        ]
        .concat()
    }
    fn add(file: &mut Vec<u8>, rec: Vec<u8>) -> u32 {
        let offset = file.len() as u32;
        file.extend(rec);
        offset
    }
    fn reference(id: u32) -> Vec<u8> {
        record(SLIDE_REF, 0, &id.to_le_bytes())
    }
    fn shape(text: &str) -> Vec<u8> {
        let mut block = record(
            TEXT_CHARS,
            0,
            &text
                .encode_utf16()
                .flat_map(u16::to_le_bytes)
                .collect::<Vec<_>>(),
        );
        for kind in [0xf00d, 0xf004, 0xf003, 0xf002, DRAWING, SLIDE] {
            block = record(kind, 15, &block);
        }
        block
    }
    fn append_edit(file: &mut Vec<u8>, prev: u32, first: u32, offsets: &[u32]) -> u32 {
        let mut entries = (first | ((offsets.len() as u32) << 20))
            .to_le_bytes()
            .to_vec();
        for n in offsets {
            entries.extend(n.to_le_bytes());
        }
        let dir = add(file, record(DIRECTORY, 0, &entries));
        let mut edit = [0; 28];
        edit[8..12].copy_from_slice(&prev.to_le_bytes());
        edit[12..16].copy_from_slice(&dir.to_le_bytes());
        edit[16] = 1;
        add(file, record(EDIT, 0, &edit))
    }
    #[test]
    fn uses_slide_order_latest_edit_and_outline_text_only() -> Result<()> {
        let slides = [
            reference(3),
            record(TEXT_BYTES, 0, b"Caf\xe9"),
            reference(2),
        ]
        .concat();
        let notes = [reference(4), record(TEXT_BYTES, 0, b"private")].concat();
        let mut data = record(
            DOCUMENT,
            15,
            &[
                record(SLIDE_LIST, 47, &notes),
                record(SLIDE_LIST, 15, &slides),
            ]
            .concat(),
        );
        let old = add(&mut data, shape("deleted"));
        let second = add(&mut data, shape("Café"));
        let notes = add(&mut data, shape("more notes"));
        let previous = append_edit(&mut data, 0, 1, &[0, old, second, notes]);
        let current = add(&mut data, shape("当前内容"));
        let head = append_edit(&mut data, previous, 2, &[current]);
        let mut user = [0u8; 20];
        user[4..8].copy_from_slice(&0xe391c05fu32.to_le_bytes());
        user[8..12].copy_from_slice(&head.to_le_bytes());
        let dir = tempfile::tempdir()?;
        let p = dir.path().join("测试.PPT");
        let mut cfb = cfb::create(&p)?;
        cfb.create_stream("Current User")?
            .write_all(&record(CURRENT_USER, 0, &user))?;
        cfb.create_stream("PowerPoint Document")?.write_all(&data)?;
        drop(cfb);
        let value = extract(&p, None)?;
        assert_eq!(value["text"], "Café\n当前内容");
        assert_eq!(value["locations"][1]["label"], "第 2 张幻灯片");
        assert_eq!(value["locations"][1]["start"], 5);
        user[4] = 0;
        assert!(present(&mut Cursor::new(data), &user, &mut Located::default()).is_err());
        Ok(())
    }
    #[test]
    fn invalid_chain_and_truncated_record_are_rejected() {
        let mut file = vec![0; 10];
        let head = append_edit(&mut file, u32::MAX, 1, &[0]);
        assert!(directory(&mut Cursor::new(file), head as usize).is_err());
        assert!(next(&mut &b"\x0f\x00\x00\x00\xff\xff\xff\xff"[..]).is_err());
    }
}
