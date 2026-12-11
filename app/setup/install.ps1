<#
.SYNOPSIS
Installs SpanWallpaper Studio (and optional Desktop Automation / RGB Sync extras) on Windows.

.DESCRIPTION
Default installs the physical-span photo & video engine, built-in mpv video wallpaper player,
and SpanWallpaper Studio desktop app.
Use -CreateDesktopShortcut, -WithDesktopAutomation, -WithRgbSync, or -All to enable optional extras.
#>
param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE "WallpaperSuite"),
    [string]$LibraryDir = "",
    [switch]$CreateDesktopShortcut,
    [switch]$WithDesktopAutomation,
    [switch]$WithRgbSync,
    [switch]$All,
    [switch]$SkipWinget
)

$ErrorActionPreference = 'Stop'
if ($All) { $WithDesktopAutomation = $true; $WithRgbSync = $true }
$AppRoot = Split-Path $PSScriptRoot -Parent

Write-Host "=== SpanWallpaper Studio Installer ===" -ForegroundColor Cyan

# 1. Check / install Python 3, FFmpeg, and portable mpv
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
$hasMpv = (Get-Command mpv.exe -ErrorAction SilentlyContinue) -or (
    Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\mpv-player*" -Filter "mpv.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
)
if (-not $hasMpv -and -not $SkipWinget) {
    Write-Host "Installing portable mpv via winget..."
    winget install --id mpv-player.mpv-CI.MSVC -e --source winget --accept-package-agreements --accept-source-agreements
}

# 2. Resolve wallpapers library directory (defaults to <InstallDir>\wallpapers)
if (-not $LibraryDir) {
    $LibraryDir = Join-Path $InstallDir "wallpapers"
}

$PhotosOrig = Join-Path $LibraryDir "photos\originals"
$PhotosSpan = Join-Path $LibraryDir "photos\spanned"
$VideosOrig = Join-Path $LibraryDir "videos\originals"
$VideosSpan = Join-Path $LibraryDir "videos\spanned"
$AiFillDir  = Join-Path $LibraryDir "videos\ai-fill"
New-Item -ItemType Directory -Force $InstallDir, "$InstallDir\spanvideo", "$InstallDir\scripts", $PhotosOrig, $PhotosSpan, $VideosOrig, $VideosSpan, $AiFillDir | Out-Null

# 3. Copy core engine + Studio + built-in mpv player
foreach ($f in @("spanvideo.py", "framing_picker.py", "video_engine.py", "aifill.py")) {
    Copy-Item (Join-Path $AppRoot "engine\$f") "$InstallDir\spanvideo\$f" -Force
}

$cfgPath = "$InstallDir\spanvideo\config.json"
if (-not (Test-Path -LiteralPath $cfgPath)) {
    @{
        library_dir          = $LibraryDir
        photos_originals_dir = $PhotosOrig
        photos_spanned_dir   = $PhotosSpan
        videos_originals_dir = $VideosOrig
        videos_spanned_dir   = $VideosSpan
        ai_fill_dir          = $AiFillDir
        ai_provider          = "none"
        ai_model             = ""
    } | ConvertTo-Json -Depth 3 | Set-Content -Path $cfgPath -Encoding UTF8
}

$studioCmd = @"
@echo off
rem Opens SpanWallpaper Studio (Photos, Videos, Desktop & Screensaver, RGB Lighting, Monitors & Calibration).
set "SCRIPT=%~dp0spanvideo\framing_picker.py"
where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw "%SCRIPT%"
    exit /b 0
)
python "%SCRIPT%"
if errorlevel 1 pause
"@
Set-Content -Path (Join-Path $InstallDir "SpanWallpaper Studio.cmd") -Value $studioCmd -Encoding ASCII

if ($CreateDesktopShortcut) {
    $pyExe = (Get-Command pythonw -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
    if (-not $pyExe) { $pyExe = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    if ($pyExe) {
        $desk = [Environment]::GetFolderPath('Desktop')
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut((Join-Path $desk "SpanWallpaper Studio.lnk"))
        $sc.TargetPath = $pyExe
        $sc.Arguments = "`"$InstallDir\spanvideo\framing_picker.py`""
        $sc.WorkingDirectory = "$InstallDir\spanvideo"
        $sc.Description = "SpanWallpaper Studio - Multi-Monitor Photo & Video Wallpaper Suite"
        $sc.Save()
        Write-Host "Created Desktop shortcut: SpanWallpaper Studio.lnk"
    }
}

# 4. Optional Desktop Automation (AutoHotkey v2: hotkeys, synced screensaver, video auto-start, RGB watcher)
if ($WithDesktopAutomation) {
    Copy-Item (Join-Path $AppRoot "extras\desktop-automation\screensaver.ahk") "$InstallDir\scripts\screensaver.ahk" -Force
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
    foreach ($f in @("rgb-sync.ps1", "RgbHid.cs")) {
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
Write-Host "Done! Installed SpanWallpaper Studio to: $InstallDir" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Open '$InstallDir\SpanWallpaper Studio.cmd' (or your Desktop shortcut) to calibrate monitors and frame photos/videos."
Write-Host "  2. Drop photos into '$PhotosOrig' and videos into '$VideosOrig'."
Write-Host "  3. Use the Desktop & Screensaver tab to set slideshows, start video wallpapers, or test synced screensavers."
