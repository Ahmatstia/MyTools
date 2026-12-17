param(
    [switch]$Desktop = $true,
    [switch]$StartMenu = $true
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$exePath = Join-Path $root 'MyTools.exe'
$iconPath = Join-Path $root 'desktop\mytools.ico'

if (-not (Test-Path $exePath)) {
    throw "MyTools.exe belum ada. Jalankan .\desktop\build-desktop.ps1 terlebih dahulu."
}

$wsh = New-Object -ComObject WScript.Shell

function New-MyToolsShortcut([string]$ShortcutPath) {
    $dir = Split-Path -Parent $ShortcutPath
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $sc = $wsh.CreateShortcut($ShortcutPath)
    $sc.TargetPath = $exePath
    $sc.WorkingDirectory = $root
    $sc.Description = 'MyTools — Studio Lokal'
    if (Test-Path $iconPath) {
        $sc.IconLocation = "$iconPath,0"
    }
    $sc.Save()
    Write-Host "Shortcut dibuat: $ShortcutPath" -ForegroundColor Green
}

if ($Desktop) {
    $desktopDir = [Environment]::GetFolderPath('Desktop')
    New-MyToolsShortcut (Join-Path $desktopDir 'MyTools.lnk')
}

if ($StartMenu) {
    $startPrograms = [Environment]::GetFolderPath('Programs')
    New-MyToolsShortcut (Join-Path $startPrograms 'MyTools.lnk')
}
