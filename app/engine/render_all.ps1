# Renders an aligned span version of every video in Lively Wallpapers\Originals into Lively Wallpapers\CustomSpan.
#   (no switch)  only videos that don't have a CustomSpan version yet
#   -Redo        re-render ALL of them (after a monitor change): replaces the CustomSpan files and
#                clears their old Lively library entries so the wallpaper script re-imports the new ones.
# Run it with Windows PowerShell (powershell.exe): Controlled Folder Access lets that write into Documents,
# but not python/ffmpeg, so renders go to Ready\ first and are moved in afterwards.
#   -Only a,b    limit to these originals (names without extension), e.g. after changing framing.json
param([switch]$Redo, [string[]]$Only)

$cfgPath = Join-Path $PSScriptRoot "config.json"
$cfg = $null
if (Test-Path -LiteralPath $cfgPath) {
  try { $cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json } catch {}
}

$lib = if ($cfg -and $cfg.library_dir) { $cfg.library_dir } else {
  $cands = @(
    (Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers"),
    (Join-Path $env:USERPROFILE "Documents\Lively Wallpapers"),
    (Join-Path $env:USERPROFILE "OneDrive\Documents\Lively Wallpapers"),
    (Join-Path $env:USERPROFILE "OneDrive\OneDrive Documents\Lively Wallpapers")
  )
  ($cands | Where-Object { Test-Path $_ } | Select-Object -First 1)
}
if (-not $lib) { $lib = Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Lively Wallpapers" }

$out    = if ($cfg -and $cfg.custom_span_dir) { $cfg.custom_span_dir } else { Join-Path $lib "CustomSpan" }
$src    = if ($cfg -and $cfg.originals_dir)   { $cfg.originals_dir }   else { Join-Path $lib "Originals" }
$tmpdir = Join-Path $PSScriptRoot "Ready"
$py     = Join-Path $PSScriptRoot "spanvideo.py"
$log    = Join-Path $PSScriptRoot "render_all.log"
$cli    = if ($cfg -and $cfg.lively_cli) { $cfg.lively_cli } else { Join-Path (Split-Path $PSScriptRoot -Parent) "bin\Livelycu.exe" }

New-Item -ItemType Directory -Force $out, $tmpdir | Out-Null
function Say($m) { Write-Host $m; Add-Content $log $m }
Say "=== $(Get-Date -Format s) start$(if ($Redo) { ' (redo all)' })"

$todo = @(Get-ChildItem $src -File | Where-Object { $_.Extension -match '^\.(mp4|mkv|webm|mov|avi|wmv|m4v)$' } |
          Where-Object { -not $Only -or $Only -contains $_.BaseName } |
          Where-Object { $Redo -or -not (Test-Path (Join-Path $out ($_.BaseName + "_span.mp4"))) })
if ($todo.Count -eq 0) { Say "Nothing new to render."; return }
Say "$($todo.Count) video(s) to render."

$done = @()
$i = 0
foreach ($v in $todo) {
  $i++
  $name = $v.BaseName + "_span.mp4"
  $tmp  = Join-Path $tmpdir $name
  Write-Host "[$i/$($todo.Count)] $($v.Name) ..."
  $errLog = Join-Path $tmpdir ($v.BaseName + ".err.log")
  & python -B $py render $v.FullName --out $tmp > $errLog 2>&1
  if ($LASTEXITCODE -eq 0 -and (Test-Path $tmp)) {
    Remove-Item $errLog -Force -ErrorAction SilentlyContinue
    $done += $name; Say "ok   $($v.Name)"
  } else {
    $tail = if (Test-Path $errLog) { (Get-Content $errLog -Tail 5) -join " | " } else { "" }
    Say "FAIL $($v.Name) (exit $LASTEXITCODE) $tail"
  }
}

if ($Redo -and $done.Count -and (Test-Path -LiteralPath $cli)) {
  # drop the old library entries of the files being replaced, so Lively imports the new versions
  & $cli closewp --monitor -1 | Out-Null
  Start-Sleep 3
  $wptmp = Join-Path $lib "SaveData\wptmp"; $wpdata = Join-Path $lib "SaveData\wpdata"
  Get-ChildItem $wptmp -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    $info = Join-Path $_.FullName "LivelyInfo.json"
    if ((Test-Path $info) -and ((Get-Content $info -Raw) -match '"FileName"\s*:\s*"([^"]*)"') -and ($done -contains $Matches[1])) {
      Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
      Remove-Item (Join-Path $wpdata $_.Name) -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}
foreach ($name in $done) { Move-Item (Join-Path $tmpdir $name) (Join-Path $out $name) -Force }
Say "=== $(Get-Date -Format s) done: $($done.Count) added to CustomSpan. Lively imports them over the next few minutes (one every ~15 s)."
