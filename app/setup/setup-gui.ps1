<#
.SYNOPSIS
Native Windows Forms Setup & Launcher GUI for SpanVideo.
#>
param([switch]$DryRun)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$AppRoot  = Split-Path $PSScriptRoot -Parent
$RepoRoot = Split-Path $AppRoot -Parent

function Find-DefaultLibraryDir {
    $candidates = @(
        (Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "Documents\Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "OneDrive\Documents\Lively Wallpapers"),
        (Join-Path $env:USERPROFILE "OneDrive\OneDrive Documents\Lively Wallpapers")
    )
    $found = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($found) { return $found }
    return (Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers")
}

# Colors
$cBg     = [System.Drawing.Color]::FromArgb(15, 17, 23)
$cPanel  = [System.Drawing.Color]::FromArgb(23, 26, 35)
$cInput  = [System.Drawing.Color]::FromArgb(30, 34, 48)
$cLogBg  = [System.Drawing.Color]::FromArgb(9, 11, 15)
$cText   = [System.Drawing.Color]::FromArgb(230, 233, 242)
$cMuted  = [System.Drawing.Color]::FromArgb(154, 163, 184)
$cAccent = [System.Drawing.Color]::FromArgb(76, 141, 255)
$cGood   = [System.Drawing.Color]::FromArgb(31, 122, 76)
$cDanger = [System.Drawing.Color]::FromArgb(107, 43, 58)

$form = New-Object System.Windows.Forms.Form
$form.Text = "SpanVideo Setup"
$form.Size = New-Object System.Drawing.Size(700, 610)
$form.MinimumSize = New-Object System.Drawing.Size(660, 560)
$form.StartPosition = "CenterScreen"
$form.BackColor = $cBg
$form.ForeColor = $cText
$form.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)

$lblTitle = New-Object System.Windows.Forms.Label
$lblTitle.Text = "SpanVideo Setup"
$lblTitle.Font = New-Object System.Drawing.Font("Segoe UI", 15, [System.Drawing.FontStyle]::Bold)
$lblTitle.Location = New-Object System.Drawing.Point(20, 14)
$lblTitle.AutoSize = $true
$form.Controls.Add($lblTitle)

$lblSub = New-Object System.Windows.Forms.Label
$lblSub.Text = "Install or update SpanVideo, create a Desktop shortcut, and configure optional extras."
$lblSub.ForeColor = $cMuted
$lblSub.Location = New-Object System.Drawing.Point(22, 46)
$lblSub.AutoSize = $true
$form.Controls.Add($lblSub)

# Paths Group
$pnlPaths = New-Object System.Windows.Forms.Panel
$pnlPaths.Location = New-Object System.Drawing.Point(20, 76)
$pnlPaths.Size = New-Object System.Drawing.Size(644, 118)
$pnlPaths.BackColor = $cPanel
$pnlPaths.Anchor = "Top,Left,Right"
$form.Controls.Add($pnlPaths)

$lblInst = New-Object System.Windows.Forms.Label
$lblInst.Text = "Install Folder:"
$lblInst.Location = New-Object System.Drawing.Point(14, 14)
$lblInst.AutoSize = $true
$pnlPaths.Controls.Add($lblInst)

$txtInst = New-Object System.Windows.Forms.TextBox
$txtInst.Text = (Join-Path $env:USERPROFILE "WallpaperSuite")
$txtInst.Location = New-Object System.Drawing.Point(14, 34)
$txtInst.Size = New-Object System.Drawing.Size(520, 25)
$txtInst.BackColor = $cInput
$txtInst.ForeColor = $cText
$txtInst.BorderStyle = "FixedSingle"
$txtInst.Anchor = "Top,Left,Right"
$pnlPaths.Controls.Add($txtInst)

$btnBrowseInst = New-Object System.Windows.Forms.Button
$btnBrowseInst.Text = "Browse..."
$btnBrowseInst.Location = New-Object System.Drawing.Point(542, 33)
$btnBrowseInst.Size = New-Object System.Drawing.Size(88, 27)
$btnBrowseInst.FlatStyle = "Flat"
$btnBrowseInst.BackColor = $cInput
$btnBrowseInst.Anchor = "Top,Right"
$pnlPaths.Controls.Add($btnBrowseInst)

$lblLib = New-Object System.Windows.Forms.Label
$lblLib.Text = "Lively Wallpapers Folder:"
$lblLib.Location = New-Object System.Drawing.Point(14, 66)
$lblLib.AutoSize = $true
$pnlPaths.Controls.Add($lblLib)

$txtLib = New-Object System.Windows.Forms.TextBox
$txtLib.Text = Find-DefaultLibraryDir
$txtLib.Location = New-Object System.Drawing.Point(14, 86)
$txtLib.Size = New-Object System.Drawing.Size(520, 25)
$txtLib.BackColor = $cInput
$txtLib.ForeColor = $cText
$txtLib.BorderStyle = "FixedSingle"
$txtLib.Anchor = "Top,Left,Right"
$pnlPaths.Controls.Add($txtLib)

$btnBrowseLib = New-Object System.Windows.Forms.Button
$btnBrowseLib.Text = "Browse..."
$btnBrowseLib.Location = New-Object System.Drawing.Point(542, 85)
$btnBrowseLib.Size = New-Object System.Drawing.Size(88, 27)
$btnBrowseLib.FlatStyle = "Flat"
$btnBrowseLib.BackColor = $cInput
$btnBrowseLib.Anchor = "Top,Right"
$pnlPaths.Controls.Add($btnBrowseLib)

$btnBrowseInst.Add_Click({
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $d.SelectedPath = $txtInst.Text
    if ($d.ShowDialog() -eq "OK") { $txtInst.Text = $d.SelectedPath }
})
$btnBrowseLib.Add_Click({
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $d.SelectedPath = $txtLib.Text
    if ($d.ShowDialog() -eq "OK") { $txtLib.Text = $d.SelectedPath }
})

# Features Group
$pnlOpts = New-Object System.Windows.Forms.Panel
$pnlOpts.Location = New-Object System.Drawing.Point(20, 204)
$pnlOpts.Size = New-Object System.Drawing.Size(644, 126)
$pnlOpts.BackColor = $cPanel
$pnlOpts.Anchor = "Top,Left,Right"
$form.Controls.Add($pnlOpts)

$chkCore = New-Object System.Windows.Forms.CheckBox
$chkCore.Text = "SpanVideo Core + Studio Desktop App (Required — installs Python/FFmpeg if missing)"
$chkCore.Checked = $true
$chkCore.Enabled = $false
$chkCore.Location = New-Object System.Drawing.Point(14, 12)
$chkCore.AutoSize = $true
$pnlOpts.Controls.Add($chkCore)

$chkDesktop = New-Object System.Windows.Forms.CheckBox
$chkDesktop.Text = "Create Desktop shortcut ('SpanVideo Studio')"
$chkDesktop.Checked = $true
$chkDesktop.Location = New-Object System.Drawing.Point(14, 40)
$chkDesktop.AutoSize = $true
$pnlOpts.Controls.Add($chkDesktop)

$chkAuto = New-Object System.Windows.Forms.CheckBox
$chkAuto.Text = "Optional: Lively Automation (10-min rotation, game auto-pause, hotkeys — AutoHotkey v2)"
$chkAuto.Checked = $false
$chkAuto.Location = New-Object System.Drawing.Point(14, 68)
$chkAuto.AutoSize = $true
$pnlOpts.Controls.Add($chkAuto)

$chkRgb = New-Object System.Windows.Forms.CheckBox
$chkRgb.Text = "Optional: Wallpaper-Synced PC RGB (MSI Mystic Light, G.Skill RAM, NuPhy Kick75)"
$chkRgb.Checked = $false
$chkRgb.Location = New-Object System.Drawing.Point(14, 96)
$chkRgb.AutoSize = $true
$pnlOpts.Controls.Add($chkRgb)

# Log Box
$txtLog = New-Object System.Windows.Forms.TextBox
$txtLog.Location = New-Object System.Drawing.Point(20, 342)
$txtLog.Size = New-Object System.Drawing.Size(644, 168)
$txtLog.Multiline = $true
$txtLog.ReadOnly = $true
$txtLog.ScrollBars = "Vertical"
$txtLog.BackColor = $cLogBg
$txtLog.ForeColor = $cText
$txtLog.Font = New-Object System.Drawing.Font("Consolas", 9)
$txtLog.BorderStyle = "FixedSingle"
$txtLog.Anchor = "Top,Bottom,Left,Right"
$txtLog.Text = "Ready. Choose your folders and click 'Install / Update' or 'Launch Studio'." + [Environment]::NewLine
$form.Controls.Add($txtLog)

# Buttons Row
$btnInstall = New-Object System.Windows.Forms.Button
$btnInstall.Text = "Install / Update"
$btnInstall.Location = New-Object System.Drawing.Point(20, 522)
$btnInstall.Size = New-Object System.Drawing.Size(145, 34)
$btnInstall.FlatStyle = "Flat"
$btnInstall.BackColor = $cAccent
$btnInstall.ForeColor = [System.Drawing.Color]::White
$btnInstall.Font = New-Object System.Drawing.Font("Segoe UI", 9.5, [System.Drawing.FontStyle]::Bold)
$btnInstall.Anchor = "Bottom,Left"
$form.Controls.Add($btnInstall)

$btnLaunch = New-Object System.Windows.Forms.Button
$btnLaunch.Text = "Launch Studio"
$btnLaunch.Location = New-Object System.Drawing.Point(175, 522)
$btnLaunch.Size = New-Object System.Drawing.Size(135, 34)
$btnLaunch.FlatStyle = "Flat"
$btnLaunch.BackColor = $cGood
$btnLaunch.ForeColor = [System.Drawing.Color]::White
$btnLaunch.Font = New-Object System.Drawing.Font("Segoe UI", 9.5, [System.Drawing.FontStyle]::Bold)
$btnLaunch.Anchor = "Bottom,Left"
$form.Controls.Add($btnLaunch)

$btnGuide = New-Object System.Windows.Forms.Button
$btnGuide.Text = "Open Instructions"
$btnGuide.Location = New-Object System.Drawing.Point(320, 522)
$btnGuide.Size = New-Object System.Drawing.Size(135, 34)
$btnGuide.FlatStyle = "Flat"
$btnGuide.BackColor = $cInput
$btnGuide.Anchor = "Bottom,Left"
$form.Controls.Add($btnGuide)

$btnUninstall = New-Object System.Windows.Forms.Button
$btnUninstall.Text = "Uninstall..."
$btnUninstall.Location = New-Object System.Drawing.Point(554, 522)
$btnUninstall.Size = New-Object System.Drawing.Size(110, 34)
$btnUninstall.FlatStyle = "Flat"
$btnUninstall.BackColor = $cDanger
$btnUninstall.ForeColor = [System.Drawing.Color]::White
$btnUninstall.Anchor = "Bottom,Right"
$form.Controls.Add($btnUninstall)

# Async process runner via temp log polling (thread-safe in PS 5.1)
$script:activeProc = $null
$script:outFile = $null
$script:errFile = $null
$script:outPos = 0
$script:errPos = 0
$script:actionName = ""

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 150

function Read-NewText([string]$path, [ref]$pos) {
    if (-not (Test-Path -LiteralPath $path)) { return "" }
    try {
        $fs = [System.IO.File]::Open($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            if ($fs.Length -le $pos.Value) { return "" }
            $fs.Seek($pos.Value, [System.IO.SeekOrigin]::Begin) | Out-Null
            $sr = New-Object System.IO.StreamReader($fs)
            $txt = $sr.ReadToEnd()
            $pos.Value = $fs.Position
            return $txt
        } finally { $fs.Dispose() }
    } catch { return "" }
}

function Set-ButtonsEnabled([bool]$on) {
    $btnInstall.Enabled = $on
    $btnLaunch.Enabled = $on
    $btnUninstall.Enabled = $on
}

$timer.Add_Tick({
    $o = Read-NewText $script:outFile ([ref]$script:outPos)
    $e = Read-NewText $script:errFile ([ref]$script:errPos)
    if ($o) { $txtLog.AppendText(($o -replace "`r?`n", [Environment]::NewLine)) }
    if ($e) { $txtLog.AppendText(($e -replace "`r?`n", [Environment]::NewLine)) }
    if ($script:activeProc -and $script:activeProc.HasExited) {
        $timer.Stop()
        Start-Sleep -Milliseconds 100
        $o2 = Read-NewText $script:outFile ([ref]$script:outPos)
        $e2 = Read-NewText $script:errFile ([ref]$script:errPos)
        if ($o2) { $txtLog.AppendText(($o2 -replace "`r?`n", [Environment]::NewLine)) }
        if ($e2) { $txtLog.AppendText(($e2 -replace "`r?`n", [Environment]::NewLine)) }
        $rc = $script:activeProc.ExitCode
        Remove-Item $script:outFile, $script:errFile -Force -ErrorAction SilentlyContinue
        $script:activeProc = $null
        Set-ButtonsEnabled $true
        if ($rc -eq 0) {
            [System.Windows.Forms.MessageBox]::Show("$($script:actionName) completed successfully!", "SpanVideo Setup", "OK", "Information") | Out-Null
        } else {
            [System.Windows.Forms.MessageBox]::Show("$($script:actionName) finished with errors (code $rc). Check the log above.", "SpanVideo Setup", "OK", "Error") | Out-Null
        }
    }
})

function Start-ScriptAsync([string]$title, [string]$scriptPath, [string[]]$argList) {
    $txtLog.Clear()
    $txtLog.AppendText("Running $title..." + [Environment]::NewLine)
    Set-ButtonsEnabled $false
    $script:actionName = $title
    $guid = [Guid]::NewGuid().ToString("N")
    $script:outFile = Join-Path $env:TEMP "spanvideo-$guid.out.log"
    $script:errFile = Join-Path $env:TEMP "spanvideo-$guid.err.log"
    $script:outPos = 0
    $script:errPos = 0
    $fullArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $scriptPath) + $argList
    $script:activeProc = Start-Process "powershell.exe" -ArgumentList $fullArgs -RedirectStandardOutput $script:outFile -RedirectStandardError $script:errFile -WindowStyle Hidden -PassThru
    $timer.Start()
}

$btnInstall.Add_Click({
    $args = @("-InstallDir", $txtInst.Text.Trim(), "-LibraryDir", $txtLib.Text.Trim())
    if ($chkDesktop.Checked) { $args += "-CreateDesktopShortcut" }
    if ($chkAuto.Checked)    { $args += "-WithLivelyAutomation" }
    if ($chkRgb.Checked)     { $args += "-WithRgbSync" }
    Start-ScriptAsync "Install / Update" (Join-Path $PSScriptRoot "install.ps1") $args
})

$btnUninstall.Add_Click({
    $res = [System.Windows.Forms.MessageBox]::Show(
        "Remove SpanVideo from '$($txtInst.Text.Trim())', shortcuts, and scheduled tasks?`n`nYour wallpaper videos in Originals, CustomSpan, and Archive will NOT be deleted.",
        "Confirm Uninstall", "YesNo", "Warning")
    if ($res -ne "Yes") { return }
    Start-ScriptAsync "Uninstall" (Join-Path $PSScriptRoot "uninstall.ps1") @("-InstallDir", $txtInst.Text.Trim(), "-Force")
})

$btnLaunch.Add_Click({
    $installed = Join-Path $txtInst.Text.Trim() "spanvideo\framing_picker.py"
    $target = if (Test-Path -LiteralPath $installed) { $installed } else { Join-Path $AppRoot "engine\framing_picker.py" }
    $py = (Get-Command pythonw -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
    if (-not $py) { $py = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source) }
    if (-not $py) {
        [System.Windows.Forms.MessageBox]::Show("Python 3 is not installed yet. Click 'Install / Update' first!", "Python Missing", "OK", "Warning") | Out-Null
        return
    }
    Start-Process $py -ArgumentList "`"$target`""
})

$btnGuide.Add_Click({
    $rm = Join-Path $RepoRoot "README.md"
    if (Test-Path -LiteralPath $rm) { Start-Process $rm }
})

if ($DryRun) {
    $form.Dispose()
    Write-Output "SETUP_GUI_DRYRUN_OK"
    exit 0
}

[void]$form.ShowDialog()
