//! Short-lived offline document worker. No database, credentials or network client.
use anyhow::{Context, Result, bail, ensure};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use image::{DynamicImage, ImageDecoder, RgbImage};
use serde_json::{Value, json};
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
};
mod legacy_ppt;
mod media;
mod office;
mod pdf;
const LIMIT: usize = 100_000;

#[derive(Default)]
struct Located {
    text: String,
    length: usize,
    spans: Vec<Value>,
}
impl Located {
    fn full(&self) -> bool {
        self.length + usize::from(!self.text.is_empty()) >= LIMIT
    }
    fn push(&mut self, text: &str, label: impl Into<String>, ocr: bool) {
        if self.full() || text.trim().is_empty() {
            return;
        }
        if self.length > 0 {
            self.text.push('\n');
            self.length += 1
        }
        let start = self.length;
        for ch in text.chars().take(LIMIT - start) {
            self.text.push(ch);
            self.length += 1;
        }
        // Unicode scalar offsets, including the newline between sections.
        let mut span = json!({"start":start,"end":self.length,"label":label.into()});
        if ocr {
            span["method"] = json!("ocr");
        }
        self.spans.push(span);
    }
    fn result(self, warning: &str) -> Value {
        json!({"text":self.text,"locations":self.spans,"error":warning})
    }
}
fn decode(input: impl std::io::BufRead + std::io::Seek) -> Result<DynamicImage> {
    let mut reader = image::ImageReader::new(input).with_guessed_format()?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(256 * 1024 * 1024);
    limits.max_image_width = Some(40000);
    limits.max_image_height = Some(40000);
    reader.limits(limits);
    let mut decoder = reader.into_decoder()?;
    let orientation = decoder.orientation()?;
    ensure!(decoder.total_bytes() <= 256 * 1024 * 1024, "图片过大");
    let mut image = DynamicImage::from_decoder(decoder)?;
    image.apply_orientation(orientation);
    Ok(image)
}
fn paper(img: DynamicImage, w: u32, h: u32) -> RgbImage {
    let img = if img.width() > w || img.height() > h {
        img.thumbnail(w, h)
    } else {
        img
    };
    if !img.color().has_alpha() {
        return img.into_rgb8();
    }
    let mut layer = image::RgbaImage::from_pixel(img.width(), img.height(), image::Rgba([255; 4]));
    image::imageops::overlay(&mut layer, &img.into_rgba8(), 0, 0);
    DynamicImage::ImageRgba8(layer).into_rgb8()
}
fn jpeg(img: &RgbImage) -> Result<String> {
    let mut out = vec![];
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 85).encode_image(img)?;
    Ok(B64.encode(out))
}
fn extract(path: &Path, visual: Option<&Value>) -> Result<Value> {
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if ext == "pdf" {
        return pdf::read(path, visual);
    }
    if let Some(request) = visual {
        ensure!(
            request["thumbnail"] == true
                && matches!(ext.as_str(), "pptx" | "pptm" | "ppsx" | "ppsm"),
            "无效预览"
        );
        return office::preview(path);
    }
    match ext.as_str() {
        "jpg" | "jpeg" | "tif" | "tiff" | "png" | "gif" | "bmp" | "webp" => {
            media::read(path, false)
        }
        "mov" | "mp4" | "m4v" | "wmv" | "mkv" | "avi" | "webm" => media::read(path, true),
        "ppt" | "pps" | "doc" | "docx" | "docm" | "xlsx" | "xlsm" | "xls" | "pptx" | "pptm"
        | "ppsx" | "ppsm" => office::read(path, &ext),
        _ => bail!("不支持的类型"),
    }
}
fn main() -> Result<()> {
    let args = std::env::args_os().collect::<Vec<_>>();
    let arg = |key: &str| {
        args.windows(2)
            .find(|pair| pair[0] == key)
            .map(|pair| PathBuf::from(&pair[1]))
    };
    let path = arg("--extract-file").context("缺少路径")?;
    let output = arg("--extract-output").context("缺少输出")?;
    let visual: Option<Value> = arg("--visual")
        .map(|p| -> Result<Value> {
            let mut bytes = vec![];
            fs::File::open(p)?
                .take(8 * 1024 * 1024)
                .read_to_end(&mut bytes)?;
            Ok(serde_json::from_slice(&bytes)?)
        })
        .transpose()?;
    let value = match extract(&path, visual.as_ref()) {
        Ok(v) => v,
        Err(e) if visual.is_none() => Located::default().result(&format!("解析失败：{e}")),
        Err(e) => return Err(e),
    };
    let mut writer = std::io::BufWriter::new(fs::File::create_new(output)?);
    serde_json::to_writer(&mut writer, &value)?;
    writer.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unicode_spans_and_truncation() {
        let mut doc = Located::default();
        doc.push("中文😃", "第一段", false);
        doc.push(" ", "空段", false);
        doc.push(&"字".repeat(LIMIT), "第二段", true);
        assert!(doc.full());
        assert_eq!(doc.spans[0]["end"], 3);
        assert_eq!(doc.spans[1]["start"], 4);
        assert_eq!(doc.spans[1]["end"], LIMIT);
        assert_eq!(doc.text.chars().count(), LIMIT);
    }
    #[test]
    fn no_network_or_general_purpose_reader() {
        for name in ["test.py", "demo.zip", "config.txt", "settings.sqlite3"] {
            assert!(extract(Path::new(name), None).is_err());
        }
    }
}
