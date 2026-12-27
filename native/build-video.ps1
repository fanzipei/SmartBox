# Build a small Win64 video helper, independent of the machine's codecs.
# System prerequisite: MSYS2 with UCRT64 GCC, binutils and zlib.
param([string]$MsysRoot = 'C:\msys64')
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$dest = Join-Path $PWD 'build/ff'
$script = Join-Path $PSScriptRoot 'build-video.sh'
$binary = Join-Path $dest 'ffmpeg-9.1/ffmpeg.exe'
if ((Test-Path -LiteralPath $binary) -and (Get-Item -LiteralPath $binary).LastWriteTimeUtc -ge (Get-Item -LiteralPath $script).LastWriteTimeUtc) { return }
$bash = Join-Path $MsysRoot 'usr/bin/bash.exe'
$tar = Join-Path $MsysRoot 'usr/bin/bsdtar.exe'
if (!(Test-Path -LiteralPath $bash)) { throw "MSYS2 not found at $MsysRoot" }
New-Item -ItemType Directory -Force -Path $dest | Out-Null
function Expand-SmartBoxSource([string]$Url, [string]$Sha256) {
    $file = Join-Path $dest ($Url.Split('/')[-1])
    if (!(Test-Path -LiteralPath $file)) {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $file
    }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Unexpected hash for $file"
    }
    & $tar -xf $file -C $dest
    if ($LASTEXITCODE) { throw "Could not extract $file" }
}
$repo = 'https://repo.msys2.org'
Expand-SmartBoxSource "$repo/msys/x86_64/make-4.4.1-2-x86_64.pkg.tar.zst" '2408AF61717DAE87B00C855B132769A125C708907FC94A46BB16DAE076113E5C'
Expand-SmartBoxSource "$repo/msys/x86_64/nasm-2.16.03-1-x86_64.pkg.tar.zst" 'E5F54D79B94C0290579C20D092603DC97289887BA1C281AC0AF88626BFBF1CAB'
Expand-SmartBoxSource "$repo/mingw/ucrt64/mingw-w64-ucrt-x86_64-pkgconf-1~2.5.1-1-any.pkg.tar.zst" '8C4A94827C7F3F47F570BFAC21BD66C7809887CBA1706F447D152FF194DDE514'
Expand-SmartBoxSource "$repo/mingw/ucrt64/mingw-w64-ucrt-x86_64-dav1d-1.5.2-1-any.pkg.tar.zst" '965A1F82FBB0AC5C2696B043F0754769909581167AF9A52731763A4BC84A5899'
Expand-SmartBoxSource 'https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz' '1A4D394AE63D190A526CD052EB4415C156B5C5E2DF37EFAB41A7DE0B8FDE2433'
$oldPath = $env:PATH
$oldSystem = $env:MSYSTEM
try {
    $env:MSYSTEM = 'UCRT64'
    $env:PATH = "$MsysRoot\usr\bin;$MsysRoot\ucrt64\bin;$oldPath"
    & $bash --noprofile --norc native/build-video.sh
    if ($LASTEXITCODE) { throw 'Video helper build failed' }
} finally {
    $env:PATH = $oldPath
    $env:MSYSTEM = $oldSystem
}
