use super::*;
#[cfg(windows)]
use std::os::windows::fs::MetadataExt;
pub fn linked(meta: &std::fs::Metadata) -> bool {
    #[cfg(windows)]
    return meta.file_attributes() & 0x400 != 0;
    #[cfg(unix)]
    return meta.is_symlink();
}
pub fn hash_file(path: &Path) -> io::Result<String> {
    let mut file = fs::File::open(path)?;
    let mut sha = Sha256::new();
    let mut buf = vec![0u8; 256 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
    }
    Ok(sha.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

pub fn skip(name: &str, top: bool, dir: bool) -> bool {
    let n = name.trim_end_matches([' ', '.']).to_lowercase();
    n == "readme"
        || top && n == "文献"
        || !dir
            && (matches!(
                n.as_str(),
                "desktop.ini" | "thumbs.db" | "ehthumbs.db" | ".ds_store"
            ) || n.starts_with("~$")
                || n.starts_with("._")
                || [".tmp", ".part", ".crdownload", ".download"]
                    .iter()
                    .any(|suffix| n.ends_with(suffix)))
}
