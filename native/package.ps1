param([switch]$InstallerOnly, [switch]$StageOnly)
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
    cargo build --release --locked --manifest-path native/service/Cargo.toml
    if($LASTEXITCODE){throw "Rust service build failed"}
    cargo build --release --locked --manifest-path native/parser/Cargo.toml
    if($LASTEXITCODE){throw "Rust parser build failed"}
    & "$PSScriptRoot/build-video.ps1"
    cargo run --release --locked --manifest-path native/service/Cargo.toml --example stage
    if($LASTEXITCODE){throw "Native staging failed"}
    Copy-Item native/target/release/smartbox-native.exe build/native-package/SmartBox.exe -Force
    Copy-Item desktop/smartbox.ico build/native-package -Force
}
if($StageOnly){return}
$pkg=(Resolve-Path build/native-package).Path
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
$name='SmartBox-Setup-1.1.0-x64.exe'
"$((Get-FileHash "dist/$name").Hash)  $name"|Set-Content "dist/$name.sha256" -Encoding ascii

