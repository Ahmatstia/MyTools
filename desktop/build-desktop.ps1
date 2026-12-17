param(
    [switch]$SkipWebBuild,
    [switch]$CreateShortcuts
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$csc = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {
    $csc = Join-Path $env:windir 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path $csc)) {
    throw 'Compiler .NET Framework (csc.exe) tidak ditemukan di Windows.'
}

$iconPath = Join-Path $PSScriptRoot 'mytools.ico'
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $iconPath)) {
    if (-not (Test-Path $python)) { throw 'Jalankan .\setup.ps1 terlebih dahulu.' }
    Write-Host 'Membuat ikon MyTools...'
    & $python (Join-Path $PSScriptRoot 'generate_icon.py')
    if ($LASTEXITCODE -ne 0) { throw 'Gagal membuat ikon MyTools.' }
}

if (-not $SkipWebBuild) {
    Write-Host 'Membangun frontend statis lokal (apps/web/out)...'
    & npm.cmd --prefix (Join-Path $root 'apps\web') run build:local
    if ($LASTEXITCODE -ne 0) { throw 'Build frontend statis gagal.' }
}

$source = Join-Path $PSScriptRoot 'MyToolsLauncher.cs'
$outputExe = Join-Path $root 'MyTools.exe'

Write-Host 'Mengompilasi MyTools.exe (Windows GUI tanpa CMD)...'
& $csc /nologo /optimize+ /target:winexe "/out:$outputExe" "/win32icon:$iconPath" `
    /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll `
    $source
if ($LASTEXITCODE -ne 0) { throw 'Kompilasi MyTools.exe gagal.' }

Write-Host "Berhasil membuat: $outputExe" -ForegroundColor Green

if ($CreateShortcuts) {
    & (Join-Path $PSScriptRoot 'install-shortcut.ps1')
}
