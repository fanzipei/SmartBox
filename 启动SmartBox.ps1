$ErrorActionPreference = 'Stop'
$installed = Join-Path $env:LOCALAPPDATA 'Programs\SmartBoxNative\SmartBox.exe'
$staged = Join-Path $PSScriptRoot 'dist\SmartBox-1.1.0\SmartBox.exe'
if (Test-Path -LiteralPath $installed) {
    Start-Process -FilePath $installed -ArgumentList '--show' -WindowStyle Hidden
} elseif (Test-Path -LiteralPath $staged) {
    Start-Process -FilePath $staged -ArgumentList '--show' -WindowStyle Hidden
} elseif (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'build\native-package\SmartBox.exe')) {
    Start-Process -FilePath (Join-Path $PSScriptRoot 'build\native-package\SmartBox.exe') -ArgumentList '--show' -WindowStyle Hidden
} else {
    throw 'Install SmartBox 1.0 or run native/package.ps1 first.'
}

