use super::*;
use rfd::{FileDialog, MessageButtons, MessageDialog, MessageDialogResult};
use std::fs;
#[cfg(windows)]
use std::os::windows::{ffi::OsStrExt, fs::MetadataExt};
#[cfg(windows)]
use windows_sys::Win32::UI::Shell::ShellExecuteW;
fn confirm(text: &str) -> bool {
    MessageDialog::new()
        .set_title("SmartBox")
        .set_description(text)
        .set_buttons(MessageButtons::YesNo)
        .show()
        == MessageDialogResult::Yes
}
fn open(path: &Path) -> Result<Value> {
    if !path.exists() {
        return Err("路径已失效".into());
    }
    let ext = path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase();
    if !path.is_dir()
        && ![
            "txt", "md", "jpg", "jpeg", "png", "bmp", "gif", "webp", "pdf", "ppt", "pptx", "doc",
            "docx", "xlsx", "xls", "csv", "zip", "mp4", "mp3", "wav",
        ]
        .contains(&ext.as_str())
        && !confirm(&format!("请确认文件来源可信。打开 {}？", path.display()))
    {
        return Ok(Value::Null);
    }
    #[cfg(target_os = "linux")]
    let opener = "/usr/bin/xdg-open";
    #[cfg(target_os = "macos")]
    let opener = "/usr/bin/open";
    #[cfg(unix)]
    if !std::process::Command::new(opener)
        .arg(path)
        .status()?
        .success()
    {
        return Err("无法打开文件".into());
    }
    #[cfg(windows)]
    {
        let wide = path
            .as_os_str()
            .encode_wide()
            .chain([0])
            .collect::<Vec<_>>();
        unsafe {
            if ShellExecuteW(
                std::ptr::null_mut(),
                std::ptr::null(),
                wide.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                1,
            ) as usize
                <= 32
            {
                return Err("无法打开，请检查文件关联".into());
            }
        }
    }
    Ok(Value::Null)
}
fn linked(path: &Path) -> Result<bool> {
    let meta = fs::symlink_metadata(path)?;
    #[cfg(windows)]
    return Ok(meta.file_attributes() & 0x400 != 0);
    #[cfg(unix)]
    return Ok(meta.is_symlink());
}
fn dir(api: &Session, name: &str) -> Result<PathBuf> {
    if name.contains(['\\', '/', ':']) || name == "." || name == ".." {
        return Err("无效目录".into());
    }
    let query = url::form_urlencoded::Serializer::new(String::new())
        .append_pair("workspace", name)
        .finish();
    let v = api.api(&format!("workspace?{query}"), None)?;
    let path = PathBuf::from(v["directory"].as_str().ok_or("无效目录")?);
    if !path.is_dir()
        || (!name.is_empty()
            && (path.file_name().and_then(|s| s.to_str()) != Some(name) || linked(&path)?))
    {
        return Err("目录不可用".into());
    }
    Ok(path)
}
pub fn handle(api: Session, method: &str, arg: Value) -> Result<Value> {
    let name = arg.as_str().unwrap_or_default();
    match method {
        "chooseVault" => Ok(json!(
            FileDialog::new()
                .set_title("选择 SmartBox 目录")
                .pick_folder()
        )),
        "openVault" => open(&dir(&api, name)?),
        "openSource" => {
            let v = api.api("open", Some(json!({"id":name})))?;
            let path = Path::new(v["path"].as_str().ok_or("无效文件")?);
            open(path)
        }
        "trashFolder" if !name.is_empty() => {
            let p = dir(&api, name)?;
            let old = fs::metadata(&p)?;
            let n = fs::read_dir(&p)?.count();
            let approved = MessageDialog::new()
                .set_title("SmartBox · 删除目录")
                .set_description(format!(
                    "将 {} 和其中全部内容移入回收站？包含 {n} 个顶层项目（含配置）。",
                    p.display()
                ))
                .set_buttons(MessageButtons::OkCancelCustom(
                    "取消".into(),
                    "移入回收站".into(),
                ))
                .show();
            if approved != MessageDialogResult::Custom("移入回收站".into()) {
                return Ok(json!(false));
            }
            let meta = fs::metadata(&p)?;
            if p != dir(&api, name)?
                || dir(&api, "")?.join(name) != p
                || meta.created()? != old.created()?
                || meta.modified()? != old.modified()?
            {
                return Err("目录已变化，请重试".into());
            }
            trash::delete(p)?;
            Ok(json!(true))
        }
        "exportZip" => {
            let Some(target) = FileDialog::new()
                .set_file_name("SmartBox-材料.zip")
                .add_filter("ZIP", &["zip"])
                .save_file()
            else {
                return Ok(json!({"canceled":true}));
            };
            if !target
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("zip"))
            {
                return Err("请选择 .zip 文件".into());
            }
            let mut res = api.request("export", Some(arg))?;
            let count = res
                .headers()
                .get("X-SmartBox-File-Count")
                .and_then(|v| v.to_str().ok())
                .unwrap_or("0")
                .to_string();
            let mut tmp = tempfile::NamedTempFile::new_in(target.parent().ok_or("目录不可用")?)?;
            std::io::copy(&mut res.body_mut().as_reader(), &mut tmp)?;
            tmp.persist(&target)?;
            Ok(json!({"path":target,"count":count}))
        }
        _ => Err("不支持的操作".into()),
    }
}
