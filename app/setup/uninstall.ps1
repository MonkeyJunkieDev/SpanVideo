<#
.SYNOPSIS
Cleanly uninstalls SpanVideo and optional automation/RGB tasks without touching your wallpaper videos.
#>
param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE "WallpaperSuite"),
    [switch]$Force
)

if (-not $Force) {
    Write-Host "This will remove '$InstallDir', scheduled tasks, Startup shortcuts, and SpanVideo Editor launchers."
    Write-Host "Your wallpaper videos in Originals, CustomSpan, and Archive will NOT be deleted."
    $ans = Read-Host "Continue? (type YES to proceed)"
    if ($ans -ne "YES") { Write-Host "Cancelled."; exit }
}

Get-CimInstance Win32_Process -Filter "Name LIKE 'AutoHotkey%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'WallpaperSuite|screensaver\.ahk' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

foreach ($tn in @("Lively Hotkeys watchdog", "Lively RGB sync")) {
    schtasks /delete /tn $tn /f 2>$null | Out-Null
}

$startup = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
foreach ($f in @("screensaver.ahk.lnk", "screensaver.ahk")) {
    $p = Join-Path $startup $f
    if (Test-Path $p) { Remove-Item $p -Force -ErrorAction SilentlyContinue }
}

$deskLink = Join-Path ([Environment]::GetFolderPath('Desktop')) "SpanVideo Studio.lnk"
if (Test-Path $deskLink) { Remove-Item $deskLink -Force -ErrorAction SilentlyContinue }

$cfgPath = Join-Path $InstallDir "spanvideo\config.json"
if (Test-Path -LiteralPath $cfgPath) {
    try {
        $lib = (Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json).library_dir
        $ed = Join-Path $lib "SpanVideo Editor"
        if (Test-Path $ed) { Remove-Item $ed -Recurse -Force -ErrorAction SilentlyContinue }
    } catch {}
}

$lh = "$env:APPDATA\LivelyHotkeys"
if (Test-Path $lh) {
    cmd /c rmdir "$lh" 2>$null
    if (Test-Path $lh) { Remove-Item $lh -Recurse -Force -ErrorAction SilentlyContinue }
}

if (Test-Path $InstallDir) {
    Start-Process cmd.exe -ArgumentList "/c timeout /t 2 /nobreak >nul & rmdir /s /q `"$InstallDir`"" -WindowStyle Hidden
}
Write-Host "Uninstall complete. Your wallpaper videos were kept safe."
