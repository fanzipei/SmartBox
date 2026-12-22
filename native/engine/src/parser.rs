//! Keep untrusted document readers out of the catalog process.
use pyo3::{
    exceptions::{PyOSError, PyTimeoutError, PyValueError},
    prelude::*,
};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::{
    fs,
    io::Read,
    path::PathBuf,
    process::{Command, Stdio},
    time::{Duration, Instant},
};
#[cfg(windows)]
const NO_WINDOW: u32 = 0x08000000;

#[pyfunction]
pub fn text_preview(py: Python<'_>, path: PathBuf, limit: usize) -> PyResult<Option<String>> {
    if limit > 1_000_000 {
        return Err(PyValueError::new_err("读取范围无效"));
    }
    py.detach(move || {
        let mut bytes = Vec::new();
        fs::File::open(path)?
            .take((4 * limit + 4) as u64)
            .read_to_end(&mut bytes)?;
        let bytes = bytes.strip_prefix(&[239, 187, 191]).unwrap_or(&bytes);
        let text = match std::str::from_utf8(bytes) {
            Ok(text) => text,
            Err(e) if e.error_len().is_none() && e.valid_up_to() >= 4 * limit => {
                std::str::from_utf8(&bytes[..e.valid_up_to()]).unwrap_or_default()
            }
            Err(_) => return Ok(None),
        };
        Ok(Some(text.chars().take(limit).collect()))
    })
}

// Only the fixed sibling binary is executable. Pass paths as separate arguments,
// never through a shell. A fresh working directory and environment for each file.
#[pyfunction]
pub fn parse_document(
    py: Python<'_>,
    path: PathBuf,
    seconds: u32,
    visual: Option<String>,
) -> PyResult<String> {
    if !(1..=600).contains(&seconds) || !path.is_absolute() {
        return Err(PyValueError::new_err("无效解析请求"));
    }
    py.detach(move || {
        let exe = std::env::current_exe()?.with_file_name(if cfg!(windows) {
            "smartbox-parser.exe"
        } else {
            "smartbox-parser"
        });
        let dir = tempfile::Builder::new()
            .prefix("smartbox-parse-")
            .tempdir()?;
        let result = dir.path().join("result.json");
        let mut cmd = Command::new(exe);
        cmd.env_clear();
        for key in [
            "SystemRoot",
            "WINDIR",
            "SystemDrive",
            "LOCALAPPDATA",
            "APPDATA",
            "USERPROFILE",
            "ProgramData",
            "ProgramFiles",
            "ProgramFiles(x86)",
            "COMSPEC",
            "PROCESSOR_ARCHITECTURE",
        ] {
            if let Some(value) = std::env::var_os(key) {
                cmd.env(key, value);
            }
        }
        #[cfg(windows)]
        let windows = PathBuf::from(
            std::env::var_os("SystemRoot").ok_or_else(|| PyOSError::new_err("系统路径不可用"))?,
        );
        #[cfg(windows)]
        let sys = windows.join("System32");
        if let Some(data) = visual {
            let input = dir.path().join("visual.json");
            fs::write(&input, data)?;
            cmd.arg("--visual").arg(input);
        }
        #[cfg(unix)]
        {
            cmd.env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
                .env("TMPDIR", dir.path())
                .env("LC_CTYPE", if cfg!(target_os = "linux") { "C.UTF-8" } else { "UTF-8" });
            if let Some(home) = std::env::var_os("HOME") {
                cmd.env("HOME", home);
            }
        }
        #[cfg(windows)]
        cmd.creation_flags(NO_WINDOW).env(
            "PATH",
            std::env::join_paths([sys.as_path(), windows.as_path()])
                .map_err(|_| PyValueError::new_err("系统路径无效"))?,
        );
        let mut child = cmd
            .current_dir(dir.path())
            .env("TMP", dir.path())
            .env("TEMP", dir.path())
            .env("PYINSTALLER_RESET_ENVIRONMENT", "1")
            .arg("--extract-file")
            .arg(path)
            .arg("--extract-output")
            .arg(&result)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()?;
        let start = Instant::now();
        loop {
            match child.try_wait() {
                Ok(Some(status)) if status.success() => break,
                Ok(Some(_)) => return Err(PyOSError::new_err("解析进程异常退出")),
                Err(e) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(e.into());
                }
                Ok(None) => {}
            }
            if start.elapsed() >= Duration::from_secs(seconds.into()) {
                #[cfg(windows)]
                let _ = Command::new(sys.join("taskkill.exe"))
                    .args(["/PID", &child.id().to_string(), "/T", "/F"])
                    .creation_flags(NO_WINDOW)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
                let _ = child.kill();
                let _ = child.wait();
                return Err(PyTimeoutError::new_err("读取超时"));
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let mut body = String::new();
        const MAX: u64 = 32 * 1024 * 1024;
        fs::File::open(&result)?
            .take(MAX + 1)
            .read_to_string(&mut body)?;
        if body.len() as u64 > MAX {
            return Err(PyValueError::new_err("解析结果过大"));
        }
        Ok(body)
    })
}
