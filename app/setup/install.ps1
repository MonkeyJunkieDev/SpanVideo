<#
.SYNOPSIS
Installs SpanVideo (and optional Lively automation / RGB sync extras) on Windows.

.DESCRIPTION
Default installs only the hardware-agnostic SpanVideo engine + SpanVideo Studio desktop app.
Use -CreateDesktopShortcut, -WithLivelyAutomation, -WithRgbSync, or -All to enable optional extras.
#>
param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE "WallpaperSuite"),
    [string]$LibraryDir = "",
    [switch]$CreateDesktopShortcut,
    [switch]$WithLivelyAutomation,
    [switch]$WithRgbSync,
    [switch]$All,
    [switch]$SkipWinget
)

$ErrorActionPreference = 'Stop'
if ($All) { $WithLivelyAutomation = $true; $WithRgbSync = $true }
$AppRoot = Split-Path $PSScriptRoot -Parent

Write-Host "=== SpanVideo Installer ===" -ForegroundColor Cyan

# 1. Check / install Python 3 and FFmpeg
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    if ($SkipWinget) { throw "Python 3 not found on PATH." }
    Write-Host "Installing Python 3 via winget..."
    winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    $hasLocalFf = Test-Path (Join-Path $InstallDir "bin\ffmpeg.exe")
    if (-not $hasLocalFf -and -not $SkipWinget) {
        Write-Host "Installing FFmpeg via winget..."
        winget install --id Gyan.FFmpeg -e --source winget --accept-package-agreements --accept-source-agreements
    }
}

# 2. Resolve Lively Wallpapers library directory
if (-not $LibraryDir) {
    $candidates = @(
        (Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "Documents\Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "OneDrive\Documents\Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "OneDrive\OneDrive Documents\Lively Wallpapers")
    )
    $LibraryDir = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $LibraryDir) {
        $LibraryDir = Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers"
    }
}

$OrigDir = Join-Path $LibraryDir "Originals"
$SpanDir = Join-Path $LibraryDir "CustomSpan"
$ArchDir = Join-Path $LibraryDir "Archive"
$EdDir   = Join-Path $LibraryDir "SpanVideo Editor"
New-Item -ItemType Directory -Force $InstallDir, "$InstallDir\spanvideo\launchers", "$InstallDir\bin", $OrigDir, $SpanDir, $ArchDir, $EdDir | Out-Null

# 3. Copy SpanVideo core
foreach ($f in @("spanvideo.py", "framing_picker.py", "aifill.py", "render_all.ps1", "ai_apply.ps1")) {
    Copy-Item (Join-Path $AppRoot "engine\$f") "$InstallDir\spanvideo\$f" -Force
}

$cfgPath = "$InstallDir\spanvideo\config.json"
if (-not (Test-Path -LiteralPath $cfgPath)) {
    @{
        library_dir     = $LibraryDir
        originals_dir   = $OrigDir
        custom_span_dir = $SpanDir
        archive_dir     = $ArchDir
        lively_cli      = "$InstallDir\bin\Livelycu.exe"
        ai_provider     = "none"
        ai_model        = ""
    } | ConvertTo-Json -Depth 3 | Set-Content -Path $cfgPath -Encoding UTF8
}

# Stamp Editor launchers pointing to $InstallDir\spanvideo
$engineDir = "$InstallDir\spanvideo"
Get-ChildItem (Join-Path $AppRoot "launchers") -File | ForEach-Object {
    $content = Get-Content $_.FullName -Raw
    $stamped = $content.Replace("%~dp0..\engine", $engineDir)
    Set-Content (Join-Path "$InstallDir\spanvideo\launchers" $_.Name) $stamped -Encoding ASCII
    Set-Content (Join-Path $EdDir $_.Name) $stamped -Encoding ASCII
}

if ($CreateDesktopShortcut) {
    $pyExe = (Get-Command pythonw -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
    if (-not $pyExe) { $pyExe = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    if ($pyExe) {
        $desk = [Environment]::GetFolderPath('Desktop')
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut((Join-Path $desk "SpanVideo Studio.lnk"))
        $sc.TargetPath = $pyExe
        $sc.Arguments = "`"$InstallDir\spanvideo\framing_picker.py`""
        $sc.WorkingDirectory = "$InstallDir\spanvideo"
        $sc.Description = "SpanVideo Studio - Multi-Monitor Video Wallpaper Tool"
        $sc.Save()
        Write-Host "Created Desktop shortcut: SpanVideo Studio.lnk"
    }
}

# 4. Optional Lively automation (AutoHotkey v2)
if ($WithLivelyAutomation) {
    New-Item -ItemType Directory -Force "$InstallDir\scripts" | Out-Null
    Copy-Item (Join-Path $AppRoot "extras\lively-automation\screensaver.ahk") "$InstallDir\scripts\screensaver.ahk" -Force
    $ahkExe = Get-Command AutoHotkey64_UIA.exe, AutoHotkey64.exe, AutoHotkey.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
    if (-not $ahkExe -and (Test-Path "$env:ProgramFiles\AutoHotkey\v2\AutoHotkey64_UIA.exe")) {
        $ahkExe = "$env:ProgramFiles\AutoHotkey\v2\AutoHotkey64_UIA.exe"
    }
    if (-not $ahkExe -and (Test-Path "$env:ProgramFiles\AutoHotkey\v2\AutoHotkey64.exe")) {
        $ahkExe = "$env:ProgramFiles\AutoHotkey\v2\AutoHotkey64.exe"
    }
    if ($ahkExe) {
        $startup = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut((Join-Path $startup "screensaver.ahk.lnk"))
        $sc.TargetPath = $ahkExe
        $sc.Arguments = "`"$InstallDir\scripts\screensaver.ahk`""
        $sc.WorkingDirectory = "$InstallDir\scripts"
        $sc.Save()
        Write-Host "Created Startup shortcut for screensaver.ahk."
    } else {
        Write-Warning "AutoHotkey v2 not found. Install AutoHotkey v2 and run $InstallDir\scripts\screensaver.ahk."
    }
}

# 5. Optional Wallpaper-synced RGB
if ($WithRgbSync) {
    New-Item -ItemType Directory -Force "$InstallDir\rgb\OpenRGB\config" | Out-Null
    foreach ($f in @("rgb-sync.ps1", "kick75-rgb.ps1", "RgbHid.cs")) {
        Copy-Item (Join-Path $AppRoot "extras\rgb-sync\$f") "$InstallDir\rgb\$f" -Force
    }
    if (-not (Test-Path "$InstallDir\rgb\OpenRGB\config\OpenRGB.json")) {
        Copy-Item (Join-Path $AppRoot "extras\rgb-sync\OpenRGB.example.json") "$InstallDir\rgb\OpenRGB\config\OpenRGB.json" -Force
    }
    $dllOut = "$InstallDir\rgb\RgbHid.dll"
    Write-Host "Compiling RgbHid.dll from RgbHid.cs..."
    Add-Type -TypeDefinition (Get-Content "$InstallDir\rgb\RgbHid.cs" -Raw) -OutputAssembly $dllOut
    Write-Host "Compiled $dllOut"
}

Write-Host ""
Write-Host "Done! Installed SpanVideo to: $InstallDir" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Open SpanVideo Studio via Desktop shortcut or '$EdDir\5 - Visual framing picker.cmd' to calibrate your monitors."
Write-Host "  2. Drop videos in '$OrigDir' and set Lively Wallpaper Placement -> Span (using '$SpanDir')."
if (-not (Test-Path "$InstallDir\bin\Livelycu.exe") -and $WithLivelyAutomation) {
    Write-Warning "Place Livelycu.exe in '$InstallDir\bin\Livelycu.exe' for Lively CLI automation."
}
