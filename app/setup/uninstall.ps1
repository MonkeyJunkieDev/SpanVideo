<#
.SYNOPSIS
Cleanly uninstalls SpanWallpaper Studio and optional automation/RGB tasks without deleting your wallpapers.
#>
param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE "WallpaperSuite"),
    [switch]$Force
)

if (-not $Force) {
    Write-Host "This will remove SpanWallpaper Studio app files from '$InstallDir', shortcuts, and scheduled tasks."
    Write-Host "Your wallpapers folder ($InstallDir\wallpapers) will NOT be deleted."
    $ans = Read-Host "Continue? (type YES to proceed)"
    if ($ans -ne "YES") { Write-Host "Cancelled."; exit }
}

# Stop built-in video_engine.py cleanly if present
$ve = Join-Path $InstallDir "spanvideo\video_engine.py"
if ((Test-Path -LiteralPath $ve) -and (Get-Command python -ErrorAction SilentlyContinue)) {
    try { & python $ve stop 2>$null | Out-Null } catch {}
}

# Stop any remaining AutoHotkey / mpv processes launched by the suite
Get-CimInstance Win32_Process -Filter "Name LIKE 'AutoHotkey%' OR Name = 'mpv.exe' OR Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'WallpaperSuite|screensaver\.ahk|video_engine\.py|spanwallpaper-mpv' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

foreach ($tn in @("Lively Hotkeys watchdog", "Lively RGB sync", "SpanWallpaper Watchdog", "SpanWallpaper RGB sync")) {
    schtasks /delete /tn $tn /f 2>$null | Out-Null
}

$startup = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
foreach ($f in @("screensaver.ahk.lnk", "screensaver.ahk")) {
    $p = Join-Path $startup $f
    if (Test-Path $p) { Remove-Item $p -Force -ErrorAction SilentlyContinue }
}

$desk = [Environment]::GetFolderPath('Desktop')
foreach ($lnk in @("SpanWallpaper Studio.lnk", "SpanVideo Studio.lnk")) {
    $p = Join-Path $desk $lnk
    if (Test-Path $p) { Remove-Item $p -Force -ErrorAction SilentlyContinue }
}

# Remove app subfolders while preserving wallpapers/
if (Test-Path -LiteralPath $InstallDir) {
    foreach ($sub in @("spanvideo", "scripts", "rgb", "SpanWallpaper Studio.cmd")) {
        $p = Join-Path $InstallDir $sub
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

Write-Host "Uninstall complete. Your wallpapers folder was kept safe."
