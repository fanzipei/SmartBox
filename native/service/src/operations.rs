//! Native operations for desktop intake and OpenAI-compatible connections.
use anyhow::{Context, Result, anyhow};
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

pub fn relocate(source: PathBuf, target: PathBuf, checksum: String) -> Result<()> {
    (move || -> io::Result<()> {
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
    })()
    .map_err(Into::into)
}

fn api_base(base: &str, has_key: bool) -> Result<String> {
    let invalid = || anyhow!("API 地址格式无效");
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
        return Err(anyhow!("请填写 API Key，本机免密接口可留空"));
    }
    Ok(url.as_str().trim_end_matches('/').to_owned())
}

pub fn endpoint(base: &str, model: &str, has_key: bool) -> Result<String> {
    let root = api_base(base, has_key)?;
    if model.trim().is_empty() {
        return Err(anyhow!("请填写模型名称"));
    }
    Ok(format!("{root}/chat/completions"))
}

fn agent(base: &str, seconds: u64) -> ureq::Agent {
    let mut config = ureq::Agent::config_builder()
        .tls_config(
            TlsConfig::builder()
                .provider(TlsProvider::NativeTls)
                .root_certs(RootCerts::PlatformVerifier)
                .build(),
        )
        .max_redirects(0)
        .http_status_as_error(false)
        .timeout_connect(Some(Duration::from_secs(12)))
        .timeout_global(Some(Duration::from_secs(seconds)));
    if matches!(
        Url::parse(base).ok().as_ref().and_then(Url::host_str),
        Some("localhost" | "127.0.0.1" | "[::1]")
    ) {
        config = config.proxy(None);
    }
    config.build().into()
}

// Never include credentials, provider bodies or URLs in error details.
fn transport_error(err: &ureq::Error) -> anyhow::Error {
    use ureq::Error as E;
    anyhow!(match err {
        E::HostNotFound => "无法解析模型服务域名，请检查地址和 DNS",
        E::Timeout(_) => "模型服务响应超时，请检查网络或等待模型加载后重试",
        E::ConnectProxyFailed(_) | E::InvalidProxyUrl => "无法连接代理，请检查系统代理和网络设置",
        E::Tls(_) | E::NativeTls(_) => "HTTPS 握手失败，请检查服务证书、系统时间和网络代理",
        E::ConnectionFailed => "无法连接模型服务，请检查地址、端口和代理",
        E::Io(e) if e.kind() == io::ErrorKind::TimedOut => "模型服务响应超时，请稍后重试",
        E::Io(e) if e.kind() == io::ErrorKind::ConnectionRefused =>
            "连接被拒绝，请检查模型服务或代理是否已启动",
        E::Io(_) => "模型连接中断，请检查网络和代理后重试",
        E::Http(_) => "模型请求格式无效，请检查地址和密钥中是否有非法字符",
        _ => "模型服务未正常响应，请检查接口协议和网络",
    })
}

fn request(
    addr: &str,
    key: &str,
    body: Option<&[u8]>,
    seconds: u64,
    probe: bool,
) -> Result<serde_json::Value> {
    let start = std::time::Instant::now();
    let timeout = Duration::from_secs(seconds);
    for attempt in 0..2 {
        let remaining = timeout.saturating_sub(start.elapsed());
        let client = agent(addr, remaining.as_secs().max(1));
        let response = if let Some(data) = body {
            let mut req = client
                .post(addr)
                .header("Content-Type", "application/json")
                .header("User-Agent", "SmartBox/1");
            if !key.is_empty() {
                req = req.header("Authorization", format!("Bearer {key}"))
            }
            req.send(data)
        } else {
            let mut req = client
                .get(addr)
                .header("Accept", "application/json")
                .header("User-Agent", "SmartBox/1");
            if !key.is_empty() {
                req = req.header("Authorization", format!("Bearer {key}"))
            }
            req.call()
        };
        let retry = attempt == 0 && start.elapsed() + Duration::from_secs(2) < timeout;
        let mut response = match response {
            Ok(r) => r,
            Err(e) => {
                // Only repeat real inference if no connection was established.
                if retry
                    && (matches!(
                        e,
                        ureq::Error::HostNotFound
                            | ureq::Error::ConnectionFailed
                            | ureq::Error::ConnectProxyFailed(_)
                    ) || probe
                        && matches!(
                            e,
                            ureq::Error::Io(_)
                                | ureq::Error::Timeout(_)
                                | ureq::Error::NativeTls(_)
                                | ureq::Error::Tls(_)
                        ))
                {
                    std::thread::sleep(Duration::from_millis(500));
                    continue;
                }
                return Err(transport_error(&e));
            }
        };
        let code = response.status().as_u16();
        if !response.status().is_success() {
            if retry && probe && matches!(code, 502..=504) {
                std::thread::sleep(Duration::from_millis(700));
                continue;
            }
            let reason = match code {
                300..=399 => "服务发生重定向，请填写最终接口地址",
                401 => "API Key 无效或已过期",
                403 => "服务拒绝访问，请检查密钥权限、模型权限和网关限制",
                404 if body.is_none() => "此服务未提供模型列表，请手动输入模型名",
                404 => "找不到接口或模型，请核对 Base URL 和模型名",
                400 | 422 => "请求参数不受支持，请核对模型名和接口格式",
                429 => "请求过于频繁或额度不足，请稍后重试",
                500..=599 => "服务或网关暂时不可用，请稍后重试",
                _ => "请求未被接受，请核对接口配置",
            };
            return Err(anyhow!("HTTP {code} · {reason}"));
        }
        let bytes = response
            .body_mut()
            .with_config()
            .limit(if body.is_none() {
                4 * 1024 * 1024
            } else {
                32 * 1024 * 1024
            })
            .read_to_vec()
            .map_err(|_| anyhow!("读取模型回复失败"))?;
        return serde_json::from_slice(&bytes)
            .map_err(|_| anyhow!("接口未返回 JSON，请检查 Base URL 是否指向 API 而非网页"));
    }
    unreachable!()
}

pub fn models(base: &str, key: &str) -> Result<Vec<String>> {
    let root = api_base(base, !key.is_empty())?;
    let json = request(&format!("{root}/models"), key, None, 30, true)?;
    let entries = json["data"]
        .as_array()
        .or_else(|| json.as_array())
        .context("服务未提供标准模型列表，请手动填写")?;
    let mut seen = std::collections::HashSet::new();
    let ids: Vec<_> = entries
        .iter()
        .filter_map(|v| v["id"].as_str().or_else(|| v.as_str()))
        .map(str::trim)
        .filter(|s| {
            !s.is_empty() && s.len() <= 512 && !s.chars().any(char::is_control) && seen.insert(*s)
        })
        .take(3000)
        .map(str::to_owned)
        .collect();
    if ids.is_empty() {
        return Err(anyhow!("此密钥未列出可用模型，请手动填写或检查权限"));
    }
    Ok(ids)
}

pub fn chat(
    base: String,
    model: String,
    key: String,
    body: &[u8],
    small: bool,
    probe: bool,
) -> Result<String> {
    let addr = endpoint(&base, &model, !key.is_empty())?;
    let json = request(&addr, &key, Some(body), if small { 120 } else { 90 }, probe)?;
    let choice = &json["choices"][0];
    if small && choice["finish_reason"] == "length" {
        return Err(anyhow!("小模型回复达到长度上限，请缩小任务范围"));
    }
    choice["message"]["content"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .map(str::to_owned)
        .ok_or_else(|| anyhow!("模型未返回文本，请检查模型及输出长度设置"))
}
