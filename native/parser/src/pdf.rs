use super::*;
use pdfium_render::prelude::*;
use regex::Regex;
use std::time::{Duration, Instant};

fn render(page: &PdfPage<'_>, w: u32, h: u32, max_scale: f32) -> Result<RgbImage> {
    let (x, y) = (page.width().value, page.height().value);
    ensure!(
        x.is_finite() && y.is_finite() && x > 0. && y > 0.,
        "PDF 页面尺寸异常"
    );
    let scale = (w as f32 / x).min(h as f32 / y).min(max_scale);
    let width = ((x * scale).round() as u32).clamp(1, w);
    let height = ((y * scale).round() as u32).clamp(1, h);
    let bmp = page.render(width as i32, height as i32, None)?;
    Ok(paper(bmp.as_image(), w, h))
}
fn figure_page(data: &Value) -> Option<u16> {
    let text = data["text"].as_str().unwrap_or_default();
    let caption = Regex::new(r"(?im)^\s*(?:fig(?:ure)?\.?|图|表)\s*[0-9]+").unwrap();
    let chars: Vec<_> = text.chars().collect();
    let mut scan = None;
    if let Some(spans) = data["locations"].as_array() {
        for span in spans {
            let Some(n) = span["label"].as_str().and_then(page_number) else {
                continue;
            };
            let start = span["start"].as_u64().unwrap_or_default() as usize;
            let end = span["end"].as_u64().unwrap_or_default() as usize;
            if let Some(part) = chars.get(start..end) {
                if caption.is_match(&part.iter().collect::<String>()) {
                    return Some(n);
                }
            }
            if span["method"] == "ocr" && scan.is_none() {
                scan = Some(n)
            }
        }
    }
    scan.or_else(|| (text.trim().chars().count() < 80).then_some(1))
}
fn page_number(label: &str) -> Option<u16> {
    label
        .trim()
        .strip_prefix('第')?
        .split_once('页')?
        .0
        .trim()
        .parse()
        .ok()
}
fn visual(doc: &PdfDocument<'_>, req: &Value) -> Result<Value> {
    if req["thumbnail"] == true {
        let img = render(&doc.pages().get(0)?, 192, 144, f32::MAX)?;
        return Ok(json!({"thumbnail":jpeg(&img)?}));
    }
    let proof = req["proof"].as_str();
    let n = if let Some(label) = proof {
        if label.trim().is_empty() {
            1
        } else {
            page_number(label).context("无效的页码")?
        }
    } else if let Some(n) = figure_page(req) {
        n
    } else {
        return Ok(json!({"visual":null}));
    };
    ensure!(n > 0 && n <= doc.pages().len(), "无效的页码");
    let page = doc.pages().get(n - 1)?;
    if proof.is_some() {
        return Ok(json!({"image":jpeg(&render(&page,1500,1500,2.)?)?}));
    }
    let img = jpeg(&render(&page, 1440, 1440, 2.)?)?;
    Ok(json!({"visual":[format!("第 {n} 页"),format!("data:image/jpeg;base64,{img}")]}))
}
fn readable(s: &str) -> usize {
    s.chars().filter(|c| c.is_alphanumeric()).count()
}
fn read_page(page: &PdfPage<'_>, n: u16) -> Result<(String, bool)> {
    let text = page
        .text()
        .map(|p| p.all().replace("\r\n", "\n"))
        .unwrap_or_default();
    let count = readable(&text);
    if count < 50 {
        // Scan-only pages, including images nested in a PDF Form, can be
        // anywhere in a file. Avoid OCR of sparse title pages with real text.
        let images = page
            .objects()
            .iter()
            .any(|obj| obj.as_image_object().is_some() || obj.as_x_object_form_object().is_some());
        if count == 0 || (n <= 3 && count < 12) || images {
            let ocr = render(page, 2650, 2650, 3.)
                .and_then(|i| media::recognize(&i, if n <= 3 { 45 } else { 0 }));
            match ocr {
                Ok(t) if readable(&t) > count => return Ok((t, true)),
                Err(e) if count == 0 => return Err(e),
                _ => {}
            }
        }
    }
    Ok((text, false))
}
pub fn read(path: &Path, request: Option<&Value>) -> Result<Value> {
    let dir = std::env::current_exe()?
        .parent()
        .context("缺少解析目录")?
        .to_owned();
    let lib = Pdfium::pdfium_platform_library_name_at_path(&dir);
    let api = Pdfium::new(Pdfium::bind_to_library(lib).context("PDFium 组件不可用")?);
    let doc = api.load_pdf_from_file(path, None).map_err(|e| match e {
        PdfiumError::PdfiumLibraryInternalError(PdfiumInternalError::PasswordError) => {
            anyhow::anyhow!("PDF 需要密码或已加密")
        }
        _ => anyhow::anyhow!("PDF 损坏或无法打开"),
    })?;
    if let Some(v) = request {
        return visual(&doc, v);
    }
    let mut out = Located::default();
    let start = Instant::now();
    let mut missed = 0;
    let mut warning = String::new();
    for idx in 0..doc.pages().len() {
        if out.full() {
            break;
        }
        if start.elapsed() >= Duration::from_secs(95) {
            warning = "PDF 读取达到本地处理时限，已保留读到的页面".into();
            break;
        }
        let result = doc
            .pages()
            .get(idx)
            .map_err(anyhow::Error::from)
            .and_then(|page| read_page(&page, idx + 1));
        match result {
            Ok((text, ocr)) if !text.trim().is_empty() => {
                out.push(&text, format!("第 {} 页", idx + 1), ocr)
            }
            _ => missed += 1,
        }
    }
    if warning.is_empty() {
        if out.text.is_empty() {
            warning = "PDF 中未找到可读正文，请检查扫描清晰度和 OCR 语言".into()
        } else if missed > 0 {
            warning = format!("其中 {missed} 页未读到正文")
        }
    }
    Ok(out.result(&warning))
}
