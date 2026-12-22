param([switch]$InstallerOnly)
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
if(!$InstallerOnly){
    if(Test-Path build/cargo/bin/cargo.exe){
        $env:RUSTUP_HOME="$PWD\build\rustup"
        $env:CARGO_HOME="$PWD\build\cargo"
        $env:PATH="$env:CARGO_HOME\bin;$env:PATH"
    }
    # Keep local build and Cargo paths out of distributed debug/panic strings.
    $env:CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$env:USERPROFILE=/home/builder$([char]31)--remap-path-prefix=$PWD=/src/smartbox"
    cargo build --locked --release --manifest-path native/Cargo.toml
    if($LASTEXITCODE){throw "Rust build failed"}
    cargo build --release --locked --manifest-path native/engine/Cargo.toml
    if($LASTEXITCODE){throw "Rust engine build failed"}
    New-Item -ItemType Directory build/engine -Force|Out-Null
    Copy-Item native/engine/target/release/smartbox_engine.dll build/engine/smartbox_engine.pyd -Force
    & build/.venv/Scripts/python.exe -B -m PyInstaller --noconfirm --distpath build/rust-package --workpath build/native-py native/worker.spec
    if($LASTEXITCODE){throw "Worker build failed"}
    Copy-Item native/target/release/smartbox-native.exe build/rust-package/SmartBox.exe -Force
    Copy-Item desktop/smartbox.ico build/rust-package -Force
    Copy-Item build/vision/runtime build/rust-package/worker/vision -Recurse
}
$pkg=(Resolve-Path build/rust-package).Path
$remove=foreach($item in Get-ChildItem $pkg -Recurse -Force|Sort-Object FullName -Descending){
    $path=$item.FullName.Substring($pkg.Length)
    if($path -match '[$"]'){throw "Invalid package path"}
    if($item.PSIsContainer){'RMDir "$INSTDIR'+$path+'"'}else{'Delete "$INSTDIR'+$path+'"'}
}
$remove|Set-Content build/native-remove.nsh -Encoding utf8
$tool=Get-Command makensis.exe -ErrorAction SilentlyContinue
if(!$tool){$tool=Get-ChildItem "$env:LOCALAPPDATA/electron-builder/Cache" -Filter 'makensis.exe' -Recurse|Select-Object -First 1 -ExpandProperty FullName}
if(!$tool){throw "NSIS not installed"}
New-Item -ItemType Directory dist -Force|Out-Null
& $tool /INPUTCHARSET UTF8 native/setup.nsi
if($LASTEXITCODE){throw "Installer failed"}
$name='SmartBox-Setup-0.7.0-x64.exe'
"$((Get-FileHash "dist/$name").Hash)  $name"|Set-Content "dist/$name.sha256" -Encoding ascii

