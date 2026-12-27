use super::*;
#[cfg(windows)]
fn transform(data: &[u8], decrypt: bool) -> Result<Vec<u8>> {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};
    let src = CRYPT_INTEGER_BLOB {
        cbData: data.len().try_into()?,
        pbData: data.as_ptr().cast_mut(),
    };
    let mut dst = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: null_mut(),
    };
    // DPAPI owns the result until LocalFree. No pointers escape this scope.
    unsafe {
        let ok = if decrypt {
            CryptUnprotectData(
                &src,
                null_mut(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut dst,
            )
        } else {
            CryptProtectData(
                &src,
                null(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut dst,
            )
        };
        ensure!(
            ok != 0 && !dst.pbData.is_null(),
            "系统无法读取或保护密钥，请重新设置"
        );
        let out = std::slice::from_raw_parts(dst.pbData, dst.cbData as usize).to_vec();
        LocalFree(dst.pbData.cast());
        Ok(out)
    }
}
#[cfg(unix)]
fn transform(data: &[u8], decrypt: bool) -> Result<Vec<u8>> {
    use aes_gcm::{
        Aes256Gcm, KeyInit, Nonce,
        aead::{Aead, Payload},
    };
    let entry = keyring::Entry::new("com.smartbox.desktop", "SmartBox API encryption key")?;
    let secret = match entry.get_password() {
        Ok(s) => B64.decode(s)?,
        Err(keyring::Error::NoEntry) if !decrypt => {
            let mut key = vec![0; 32];
            getrandom::fill(&mut key).map_err(|_| anyhow!("无法生成密钥"))?;
            entry.set_password(&B64.encode(&key))?;
            key
        }
        _ => bail!("无法访问系统钥匙串"),
    };
    let cipher = Aes256Gcm::new_from_slice(&secret).map_err(|_| anyhow!("密钥无效"))?;
    if decrypt {
        ensure!(data.len() >= 28, "密钥无效");
        return cipher
            .decrypt(
                Nonce::from_slice(&data[..12]),
                Payload {
                    msg: &data[12..],
                    aad: b"SmartBox",
                },
            )
            .map_err(|_| anyhow!("密钥解密失败"));
    }
    let mut buf = vec![0; 12];
    getrandom::fill(&mut buf).map_err(|_| anyhow!("随机数不可用"))?;
    let value = cipher
        .encrypt(
            Nonce::from_slice(&buf),
            Payload {
                msg: data,
                aad: b"SmartBox",
            },
        )
        .map_err(|_| anyhow!("密钥保存失败"))?;
    buf.extend(value);
    Ok(buf)
}
fn prefix() -> &'static str {
    if cfg!(windows) {
        "dpapi:"
    } else if cfg!(target_os = "macos") {
        "macos:"
    } else {
        "linux:"
    }
}
pub fn seal(s: &str) -> Result<String> {
    if s.is_empty() {
        return Ok(String::new());
    }
    Ok(format!(
        "{}{}",
        prefix(),
        B64.encode(transform(s.as_bytes(), false)?)
    ))
}
pub fn open(s: &str) -> Result<String> {
    if s.is_empty() {
        return Ok(String::new());
    }
    let raw = s.strip_prefix(prefix()).context("请重新设置本机密钥")?;
    Ok(String::from_utf8(transform(&B64.decode(raw)?, true)?)?)
}
