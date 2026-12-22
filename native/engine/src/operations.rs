//! Native operations for desktop intake and OpenAI-compatible connections.
use pyo3::{exceptions::PyValueError, prelude::*};
use std::{
    fs, io,
    path::{Path, PathBuf},
    time::Duration,
};
use ureq::tls::{RootCerts, TlsConfig, TlsProvider};
use url::Url;

fn regular(path: &Path) -> io::Result<fs::Metadata> {
    let meta = path.symlink_metadata()?;
    if !meta.is_file() || crate::linked(&meta) {
        return Err(io::Error::other("文件已变化或为链接"));
    }
    Ok(meta)
}

#[pyfunction]
pub fn relocate(
    py: Python<'_>,
    source: PathBuf,
    target: PathBuf,
    checksum: String,
) -> PyResult<()> {
    py.detach(move || -> io::Result<()> {
        let dir = target
            .parent()
            .ok_or_else(|| io::Error::other("目标目录无效"))?;
        let parent = dir.symlink_metadata()?;
        if !parent.is_dir() || crate::linked(&parent) {
            return Err(io::Error::other("目标目录不能为链接"));
        }
        let before = regular(&source)?;
        if crate::hash_file(&source)? != checksum {
            return Err(io::Error::other("源文件已更改"));
        }
        // Windows rename can replace a destination. Publish without replacement, even across volumes.
        match fs::hard_link(&source, &target) {
            Ok(()) => {}
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => return Err(e),
            Err(e)
                if e.kind() == io::ErrorKind::CrossesDevices
                    || (cfg!(windows) && matches!(e.raw_os_error(), Some(17 | 1 | 50))) =>
            {
                let mut tmp = tempfile::Builder::new().suffix(".part").tempfile_in(dir)?;
                io::copy(&mut fs::File::open(&source)?, &mut tmp)?;
                tmp.as_file().set_modified(before.modified()?)?;
                tmp.as_file().sync_all()?;
                if crate::hash_file(tmp.path())? != checksum {
                    return Err(io::Error::other("跨盘复制校验失败"));
                }
                tmp.persist_noclobber(&target).map_err(|e| e.error)?;
            }
            Err(e) => return Err(e),
        }
        let after = regular(&source)?;
        if after.modified()? != before.modified()?
            || after.len() != before.len()
            || crate::hash_file(&target)? != checksum
            || crate::hash_file(&source)? != checksum
        {
            return Err(io::Error::other("归档期间文件变化，已保留源文件"));
        }
        fs::remove_file(source)
    })
    .map_err(Into::into)
}

#[pyfunction]
pub fn endpoint(base: &str, model: &str, has_key: bool) -> PyResult<String> {
    let invalid = || PyValueError::new_err("API 地址格式无效");
    let url = Url::parse(base).map_err(|_| invalid())?;
    if !matches!(url.scheme(), "http" | "https")
        || !url.has_host()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
        || url.query().is_some()
        || base.contains(['\\', '@'])
        || base.chars().any(|c| c.is_whitespace() || c.is_control())
    {
        return Err(invalid());
    }
    if !has_key && !matches!(url.host_str(), Some("localhost" | "127.0.0.1" | "[::1]")) {
        return Err(PyValueError::new_err("请填写 API Key，本机免密接口可留空"));
    }
    if model.trim().is_empty() {
        return Err(PyValueError::new_err("请填写模型名称"));
    }
    Ok(format!(
        "{}/chat/completions",
        url.as_str().trim_end_matches('/')
    ))
}

#[pyfunction]
pub fn chat(
    py: Python<'_>,
    base: String,
    model: String,
    key: String,
    body: &[u8],
    small: bool,
) -> PyResult<String> {
    let addr = endpoint(&base, &model, !key.is_empty())?;
    py.detach(move || {
        let mut config = ureq::Agent::config_builder()
            .tls_config(
                TlsConfig::builder()
                    .provider(TlsProvider::NativeTls)
                    .root_certs(RootCerts::PlatformVerifier)
                    .build(),
            )
            .max_redirects(0)
            .http_status_as_error(false)
            .timeout_global(Some(Duration::from_secs(if small { 120 } else { 90 })));
        if matches!(
            Url::parse(&addr).ok().as_ref().and_then(Url::host_str),
            Some("localhost" | "127.0.0.1" | "[::1]")
        ) {
            config = config.proxy(None)
        }
        let agent: ureq::Agent = config.build().into();
        let mut req = agent
            .post(&addr)
            .header("Content-Type", "application/json")
            .header("User-Agent", "SmartBox/1");
        if !key.is_empty() {
            req = req.header("Authorization", format!("Bearer {key}"))
        }
        let mut response = req
            .send(body)
            .map_err(|_| PyValueError::new_err("模型连接失败或超时，请检查地址和网络"))?;
        if !response.status().is_success() {
            return Err(PyValueError::new_err(format!(
                "模型接口返回 HTTP {}",
                response.status().as_u16()
            )));
        }
        let bytes = response
            .body_mut()
            .with_config()
            .limit(32 * 1024 * 1024)
            .read_to_vec()
            .map_err(|_| PyValueError::new_err("读取模型回复失败"))?;
        let json: serde_json::Value = serde_json::from_slice(&bytes)
            .map_err(|_| PyValueError::new_err("模型返回格式错误"))?;
        let choice = &json["choices"][0];
        if small && choice["finish_reason"] == "length" {
            return Err(PyValueError::new_err(
                "小模型回复达到长度上限，请缩小任务范围",
            ));
        }
        choice["message"]["content"]
            .as_str()
            .filter(|s| !s.trim().is_empty())
            .map(str::to_owned)
            .ok_or_else(|| PyValueError::new_err("模型未返回文本，请检查模型及输出长度设置"))
    })
}
