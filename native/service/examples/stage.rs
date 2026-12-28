//! Run from the repository root. Uses the same PDFium builds as v1.1.0.
//! The wheel is a checksummed ZIP. Never import or install its Python code.
use anyhow::{Context, Result, bail, ensure};
use sha2::{Digest, Sha256};
use std::{
    env::consts::{ARCH, EXE_SUFFIX, OS},
    fs,
    io::{self, Cursor},
    path::Path,
    process::Command,
};

fn pdfium(worker: &Path) -> Result<()> {
    let (suffix, lib) = match (OS, ARCH) {
        ("windows", "x86_64") => ("win_amd64.whl", "pdfium.dll"),
        ("macos", "x86_64") => ("macosx_13_0_x86_64.whl", "libpdfium.dylib"),
        ("macos", "aarch64") => ("macosx_13_0_arm64.whl", "libpdfium.dylib"),
        ("linux", "x86_64") => ("manylinux2014_x86_64.whl", "libpdfium.so"),
        _ => bail!("Unsupported platform {OS}/{ARCH}"),
    };
    let (hash, url) = include_str!("../../pdfium.sha256")
        .lines()
        .find(|s| s.ends_with(suffix))
        .and_then(|s| s.split_once(' '))
        .context("Missing PDFium pin")?;
    let path = Path::new("build").join(url.rsplit('/').next().unwrap());
    let bytes = if path.exists() {
        fs::read(&path)?
    } else {
        let output = Command::new("curl")
            .args([
                "-fsSL",
                "--proto",
                "=https",
                "--retry",
                "3",
                "--max-time",
                "120",
                url,
            ])
            .stderr(std::process::Stdio::inherit())
            .output()
            .context("run curl")?;
        ensure!(output.status.success(), "PDFium download failed");
        output.stdout
    };
    ensure!(
        Sha256::digest(&bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
            == hash,
        "PDFium checksum mismatch: {}",
        path.display()
    );
    if !path.exists() {
        fs::write(&path, &bytes)?;
    }
    let mut zip = zip::ZipArchive::new(Cursor::new(bytes))?;
    let mut library = zip.by_name(&format!("pypdfium2_raw/{lib}"))?;
    io::copy(&mut library, &mut fs::File::create(worker.join(lib))?)?;
    drop(library);
    let notices = worker.join("pdfium-licenses");
    for i in 0..zip.len() {
        let mut entry = zip.by_index(i)?;
        if entry.is_dir() {
            continue;
        }
        if let Some(name) = entry.enclosed_name().and_then(|p| {
            p.strip_prefix("pypdfium2-5.15.2.dist-info/licenses")
                .ok()
                .map(Path::to_owned)
        }) {
            let path = notices.join(name);
            fs::create_dir_all(path.parent().unwrap())?;
            io::copy(&mut entry, &mut fs::File::create(path)?)?;
        }
    }
    ensure!(
        notices.join("BUILD_LICENSES/pdfium.txt").is_file(),
        "Missing PDFium notices"
    );
    Ok(())
}

fn icons() -> Result<()> {
    use image::imageops::FilterType::Lanczos3;
    let icon = image::open("web/smartbox.png")?;
    let resize = |n| icon.resize_exact(n, n, Lanczos3);
    fs::write("desktop/menubar.rgba", resize(36).into_rgba8().as_raw())?;
    if OS == "macos" {
        let dir = Path::new("build/SmartBox.iconset");
        fs::create_dir_all(dir)?;
        for n in [16, 32, 128, 256, 512] {
            resize(n).save(dir.join(format!("icon_{n}x{n}.png")))?;
            resize(2 * n).save(dir.join(format!("icon_{n}x{n}@2x.png")))?;
        }
        ensure!(
            Command::new("iconutil")
                .args(["-c", "icns"])
                .arg(dir)
                .status()?
                .success(),
            "iconutil failed"
        );
    } else if OS == "linux" {
        resize(256).save("build/smartbox.png")?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let root = Path::new("build/native-package");
    fs::create_dir_all(root)?;
    if OS != "windows" {
        icons()?;
    }
    let stage = tempfile::tempdir_in("build")?;
    let worker = stage.path().join("worker");
    fs::create_dir(&worker)?;
    for name in ["service", "parser"] {
        let file = format!("smartbox-{name}{EXE_SUFFIX}");
        fs::copy(
            format!("native/{name}/target/release/{file}"),
            worker.join(file),
        )?;
    }
    pdfium(&worker)?;
    if matches!(OS, "windows" | "macos") {
        let win = OS == "windows";
        let dir = Path::new(if win {
            "build/ff/ffmpeg-9.1"
        } else {
            "build/ffmpeg-9.1"
        });
        let licenses = worker.join("video-licenses");
        fs::create_dir(&licenses)?;
        fs::copy(
            dir.join(format!("ffmpeg{EXE_SUFFIX}")),
            worker.join(format!("smartbox-video{EXE_SUFFIX}")),
        )?;
        fs::copy(
            dir.join("COPYING.LGPLv2.1"),
            licenses.join("FFmpeg-LGPL.txt"),
        )?;
        let source = if win { "native" } else { "native/macos" };
        fs::copy(
            format!("{source}/video-sources.txt"),
            licenses.join("SOURCES.txt"),
        )?;
        if win {
            for name in ["COPYING", "PATENTS"] {
                fs::copy(
                    format!("build/ff/ucrt64/share/licenses/dav1d/{name}"),
                    licenses.join(format!("dav1d-{name}.txt")),
                )?;
            }
            for file in ["build-video.sh", "build-video.ps1"] {
                fs::copy(Path::new("native").join(file), licenses.join(file))?;
            }
        } else {
            fs::copy(
                "native/build-video-macos.sh",
                licenses.join("build-video-macos.sh"),
            )?;
        }
    }
    // Always stage a clean tree. Never mix an old bundled runtime into an installer.
    for entry in fs::read_dir(root)? {
        let name = entry?.file_name();
        ensure!(
            matches!(
                name.to_str(),
                Some("worker" | "SmartBox.exe" | "smartbox.ico")
            ),
            "Unexpected package entry {name:?}"
        );
    }
    let dest = root.join("worker");
    let old = stage.path().join("previous");
    if dest.exists() {
        fs::rename(&dest, &old)?;
    }
    if let Err(e) = fs::rename(&worker, &dest) {
        if old.exists() {
            fs::rename(old, dest)?;
        }
        return Err(e.into());
    }
    Ok(())
}
