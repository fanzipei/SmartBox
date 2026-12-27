use super::*;
use ::windows::{
    Foundation::TimeSpan,
    Globalization::Language,
    Graphics::Imaging::*,
    Media::{
        Editing::{MediaClip, MediaComposition, VideoFramePrecision},
        Ocr::OcrEngine,
    },
    Storage::{StorageFile, Streams::DataWriter},
    Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize, RoUninitialize},
    core::HSTRING,
};

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe { RoUninitialize() }
    }
}
impl Apartment {
    fn open() -> Result<Self> {
        // Match each successful initialization on this thread with a Drop.
        unsafe {
            RoInitialize(RO_INIT_MULTITHREADED)?;
        }
        Ok(Self)
    }
}
fn cjk(c: char) -> bool {
    matches!(c,'\u{3040}'..='\u{30ff}'|'\u{3400}'..='\u{9fff}')
}
fn compact(s: &str) -> String {
    let mut result = String::new();
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        if c == ' ' && result.ends_with(cjk) {
            while chars.peek() == Some(&' ') {
                chars.next();
            }
            if chars.peek().is_some_and(|c| cjk(*c)) {
                continue;
            }
        }
        result.push(c);
    }
    result
}
fn select(readings: &[(String, String)]) -> String {
    let en = readings
        .iter()
        .find(|(tag, _)| tag.starts_with("en"))
        .map(|r| r.1.as_str())
        .unwrap_or("");
    let japanese = readings.iter().find(|(lang, t)| {
        if !lang.starts_with("ja") {
            return false;
        }
        let kana = |c: char| ('\u{3041}'..='\u{3096}').contains(&c);
        let n = t.chars().filter(|c| kana(*c)).count();
        n >= 6
            && n * 10 >= t.chars().filter(|c| cjk(*c)).count()
            && t.split(|c| !kana(c))
                .filter(|x| x.chars().count() >= 2)
                .count()
                >= 2
    });
    let asian = japanese.or_else(|| {
        readings.iter().find(|(tag, t)| {
            let n = t.chars().filter(|c| cjk(*c)).count();
            tag.starts_with("zh") && n >= 5 && n * 100 >= 12 * t.chars().count()
        })
    });
    let Some((_, text)) = asian else {
        return if en.is_empty() {
            readings.first().map(|r| r.1.clone()).unwrap_or_default()
        } else {
            en.to_owned()
        };
    };
    if en.lines().count() != text.lines().count() {
        return text.clone();
    }
    text.lines()
        .zip(en.lines())
        .map(|(a, b)| {
            if a.contains(cjk) || b.is_empty() {
                a
            } else {
                b
            }
        })
        .collect::<Vec<_>>()
        .join("\n")
}

pub fn recognize(img: &RgbImage) -> Result<String> {
    let _runtime = Apartment::open()?;
    let mut engines = vec![];
    if let Ok(e) = OcrEngine::TryCreateFromUserProfileLanguages() {
        engines.push(e)
    }
    for tag in ["en-US", "zh-Hans", "ja"] {
        let lang = Language::CreateLanguage(&HSTRING::from(tag))?;
        if OcrEngine::IsLanguageSupported(&lang)? {
            if let Ok(e) = OcrEngine::TryCreateFromLanguage(&lang) {
                engines.push(e)
            }
        }
    }
    ensure!(!engines.is_empty(), "未安装系统 OCR 语言包");
    let mut pixels = Vec::with_capacity(img.as_raw().len() / 3 * 4);
    for c in img.pixels() {
        pixels.extend_from_slice(&[c[2], c[1], c[0], 255]);
    }
    let writer = DataWriter::new()?;
    writer.WriteBytes(&pixels)?;
    let bmp = SoftwareBitmap::CreateCopyWithAlphaFromBuffer(
        &writer.DetachBuffer()?,
        BitmapPixelFormat::Bgra8,
        img.width() as i32,
        img.height() as i32,
        BitmapAlphaMode::Ignore,
    )?;
    let mut readings = vec![];
    let mut seen = std::collections::HashSet::new();
    let mut succeeded = false;
    for engine in engines {
        let tag = engine
            .RecognizerLanguage()?
            .LanguageTag()?
            .to_string()
            .to_lowercase();
        if !seen.insert(tag.clone()) {
            continue;
        }
        if let Ok(result) = engine.RecognizeAsync(&bmp).and_then(|r| r.join()) {
            succeeded = true;
            let mut lines = vec![];
            for line in result.Lines()? {
                lines.push(compact(&line.Text()?.to_string()));
            }
            let text = lines.join("\n");
            if !text.trim().is_empty() {
                readings.push((tag, text))
            }
        }
    }
    ensure!(succeeded, "Windows OCR 未能读取图片");
    Ok(select(&readings))
}
pub fn frame(path: &Path) -> Result<DynamicImage> {
    let _runtime = Apartment::open()?;
    let file = StorageFile::GetFileFromPathAsync(&HSTRING::from(path.as_os_str()))?.join()?;
    let clip = MediaClip::CreateFromFileAsync(&file)?.join()?;
    let prop = clip.GetVideoEncodingProperties()?;
    let (w, h) = (prop.Width()?, prop.Height()?);
    ensure!(w > 0 && h > 0, "视频无画面");
    let scale = (1800. / w.max(h) as f64).min(1.);
    let target = TimeSpan {
        Duration: 15_000_000.min(clip.OriginalDuration()?.Duration / 2),
    };
    let composition = MediaComposition::new()?;
    composition.Clips()?.Append(&clip)?;
    let stream = composition
        .GetThumbnailAsync(
            target,
            ((w as f64 * scale) as i32).max(1),
            ((h as f64 * scale) as i32).max(1),
            VideoFramePrecision::NearestFrame,
        )?
        .join()?;
    let decoder = BitmapDecoder::CreateAsync(&stream)?.join()?;
    let (width, height) = (decoder.PixelWidth()?, decoder.PixelHeight()?);
    ensure!(width.max(height) <= 4096, "视频预览过大");
    let pixels = decoder
        .GetPixelDataTransformedAsync(
            BitmapPixelFormat::Rgba8,
            BitmapAlphaMode::Ignore,
            &BitmapTransform::new()?,
            ExifOrientationMode::IgnoreExifOrientation,
            ColorManagementMode::DoNotColorManage,
        )?
        .join()?
        .DetachPixelData()?;
    Ok(DynamicImage::ImageRgba8(
        image::RgbaImage::from_raw(width, height, pixels.to_vec()).context("无效画面")?,
    ))
}

// This private FFmpeg build has only the fd and pipe protocols. It cannot
// resolve a filename or URL supplied by a container. Pass an already-open
// file so seeking works even with non-ASCII paths and a trailing MP4 index.
pub fn bundled_frame(path: &Path) -> Result<DynamicImage> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};
    let exe = std::env::current_exe()?.with_file_name("smartbox-video.exe");
    for time in ["1.5", "0"] {
        let output = Command::new(&exe)
            .creation_flags(0x08000000)
            .args([
                "-nostdin",
                "-loglevel",
                "error",
                "-max_alloc",
                "134217728",
                "-threads",
                "2",
                "-protocol_whitelist",
                "fd",
                "-ss",
                time,
                "-i",
                "fd:",
                "-map",
                "0:V:0",
                "-an",
                "-sn",
                "-dn",
                "-frames:v",
                "1",
                "-filter_threads",
                "1",
                "-vf",
                "scale=w='min(iw,1800)':h='min(ih,1800)':force_original_aspect_ratio=decrease",
                "-threads",
                "1",
                "-c:v",
                "bmp",
                "-pix_fmt",
                "bgr24",
                "-f",
                "image2pipe",
                "pipe:1",
            ])
            .stdin(Stdio::from(fs::File::open(path)?))
            .stderr(Stdio::null())
            .output()
            .context("内置视频解码器不可用")?;
        if output.status.success() && !output.stdout.is_empty() {
            let frame = decode(std::io::Cursor::new(output.stdout))?;
            ensure!(frame.width().max(frame.height()) <= 1800, "视频帧尺寸异常");
            return Ok(frame);
        }
    }
    bail!("内置解码器无法读取视频")
}
