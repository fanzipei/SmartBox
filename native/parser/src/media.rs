use super::*;
use regex::Regex;
#[cfg(windows)]
#[path = "windows.rs"]
mod platform;

#[cfg(target_os = "macos")]
mod mac_video {
    use super::*;
    use std::process::{Command, Stdio};

    pub fn frame(path: &Path) -> Result<DynamicImage> {
        let exe = std::env::current_exe()?.with_file_name("smartbox-video");
        for time in ["1.5", "0"] {
            let output = Command::new(&exe)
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
                .output()?;
            if output.status.success() && !output.stdout.is_empty() {
                let image = decode(std::io::Cursor::new(output.stdout))?;
                ensure!(image.width().max(image.height()) <= 1800, "视频帧尺寸异常");
                return Ok(image);
            }
        }
        bail!("内置解码器无法读取视频")
    }
}

#[cfg(not(windows))]
mod platform {
    use super::*;
    use std::process::Command;
    #[cfg(target_os = "macos")]
    fn helper() -> Result<Command> {
        Ok(Command::new(
            std::env::current_exe()?.with_file_name("smartbox-ocr"),
        ))
    }
    pub fn recognize(img: &RgbImage) -> Result<String> {
        let dir = tempfile::tempdir()?;
        let p = dir.path().join("ocr.png");
        img.save(&p)?;
        #[cfg(target_os = "linux")]
        {
            let output = Command::new("/usr/bin/tesseract")
                .env("OMP_THREAD_LIMIT", "2")
                .arg(&p)
                .args(["stdout", "-l", "chi_sim+eng"])
                .output()?;
            ensure!(output.status.success(), "Tesseract 未能识别图片");
            Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
        }
        #[cfg(target_os = "macos")]
        {
            let output = helper()?.arg(&p).output()?;
            ensure!(output.status.success(), "系统 OCR 未能识别图片");
            Ok(serde_json::from_slice::<Vec<String>>(&output.stdout)?
                .into_iter()
                .next()
                .unwrap_or_default())
        }
    }
    pub fn frame(path: &Path) -> Result<DynamicImage> {
        let dir = tempfile::tempdir()?;
        let p = dir.path().join("frame.png");
        #[cfg(target_os = "macos")]
        ensure!(
            helper()?
                .arg("--frame")
                .arg(path)
                .arg(&p)
                .status()?
                .success(),
            "无法提取视频帧"
        );
        #[cfg(target_os = "linux")]
        for time in ["1.5", "0"] {
            let ok = Command::new("/usr/bin/ffmpeg")
                .args([
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-protocol_whitelist",
                    "file",
                    "-format_whitelist",
                    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,asf,avi",
                    "-ss",
                    time,
                    "-i",
                ])
                .arg(path)
                .args([
                    "-map",
                    "0:v:0",
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1800:1800:force_original_aspect_ratio=decrease",
                ])
                .arg(&p)
                .status()?;
            if ok.success() && p.is_file() {
                break;
            }
        }
        decode(std::io::BufReader::new(fs::File::open(p)?))
    }
}
fn score(s: &str) -> usize {
    use std::sync::LazyLock;
    static WORD: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"[A-Za-z]{4,}|[\u3400-\u9fff]{3,}").unwrap());
    static YEAR: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?:19|20)[0-9]{2}").unwrap());
    s.chars().filter(|c| c.is_alphanumeric()).count()
        + 2 * WORD.find_iter(s).count()
        + 4 * YEAR.find_iter(s).count()
}
pub fn recognize(img: &RgbImage, threshold: usize) -> Result<String> {
    let mut best = platform::recognize(img)?;
    if best.chars().filter(|c| c.is_alphabetic()).count() < threshold {
        use image::imageops::{rotate90, rotate180, rotate270};
        for rotate in [rotate270, rotate180, rotate90] {
            let candidate = platform::recognize(&rotate(img)).unwrap_or_default();
            if score(&candidate) > score(&best) {
                best = candidate;
            }
        }
    }
    Ok(best.trim().to_owned())
}
pub fn read(path: &Path, video: bool) -> Result<Value> {
    let (img, label, decoder) = if video {
        #[cfg(windows)]
        let (frame, source) = {
            // The flag is only for the offline compatibility test harness.
            if std::env::args_os().any(|a| a == "--bundled-video-only") {
                (platform::bundled_frame(path)?, "bundled")
            } else {
                match platform::frame(path) {
                    Ok(image) => (image, "winrt"),
                    Err(_) => (
                        platform::bundled_frame(path).context("系统及内置解码器均无法读取视频")?,
                        "bundled",
                    ),
                }
            }
        };
        // AVFoundation can yield a blank frame on very short MPEG-4 clips.
        #[cfg(target_os = "macos")]
        let (frame, source) = match mac_video::frame(path) {
            Ok(frame) => (frame, "bundled"),
            Err(_) => (platform::frame(path)?, "system"),
        };
        #[cfg(target_os = "linux")]
        let (frame, source) = (platform::frame(path)?, "system");
        (paper(frame, 1800, 1800), "视频片段", source)
    } else {
        (
            paper(
                decode(std::io::BufReader::new(fs::File::open(path)?))?,
                2650,
                2650,
            ),
            "原图文字",
            "",
        )
    };
    let text = recognize(&img, 16)?;
    let mut data = Located::default();
    data.push(&text, label, true);
    let mut result = data.result(if text.is_empty() {
        "本地 OCR 未读到文字"
    } else {
        ""
    });
    if video {
        result["decoder"] = json!(decoder);
        result["ocr_frame"] = json!(jpeg(&paper(DynamicImage::ImageRgb8(img), 1280, 1280))?);
    }
    Ok(result)
}
