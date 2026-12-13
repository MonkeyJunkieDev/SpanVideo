# Wallpaper -> PC lighting sync (MSI PRO B860M-P lighting chip + G.Skill RAM + NuPhy Kick75). Run with Windows PowerShell.
#   rgb-sync.ps1 -RequestFile <file>   wallpaper folders, one per line (all screens), written by screensaver.ahk;
#                                       used by the "Lively RGB sync" admin task
#   rgb-sync.ps1 -Package <folder>      one Lively wallpaper folder
#   rgb-sync.ps1 -Thumb <image>         colours from an image (testing)
#   rgb-sync.ps1 -Colours ffb0c8,b8e070 explicit palette
#   -NoRam                skip the RAM (it needs admin rights; the board part does not)
#   -Rebuild              re-analyse every wallpaper in the library and refresh the cache, then exit
# Cohesive alignment:
#   - G.Skill DDR5 RAM (2 sticks):  primary subject colour across all 8 LEDs per stick (Chase Fade effect)
#   - NuPhy Kick75 Side Light (USB): primary subject colour ("Time" / side effect 0, brightness 60)
#   - Fans (JARGB1) + AIO (JARGB3): hardware Wave cycling through all secondary colours
#   - NuPhy Kick75 Back Light (USB): secondary colour ("Time" effect, brightness 100, true sRGB)
param([string]$Package, [string]$Thumb, [string[]]$Colours, [switch]$NoRam, [string]$RequestFile, [switch]$PreviewOnly)
$swTotal = [Diagnostics.Stopwatch]::StartNew()
$Packages = @()
$Monitors = @()
$styleCode = -1
if ($RequestFile) {
    try {
        foreach ($line in (Get-Content -LiteralPath $RequestFile -ErrorAction Stop)) {
            $t = $line.Trim()
            if (-not $t) { continue }
            if ($t -match '^STYLE:(-?\d+)$') { $styleCode = [int]$matches[1]; continue }
            if ($t -match '^MON:(-?\d+),(-?\d+),(-?\d+),(-?\d+),([01])$') {
                $Monitors += @{ l = [double]$matches[1]; t = [double]$matches[2]; r = [double]$matches[3]; b = [double]$matches[4]; primary = ($matches[5] -eq '1') }
                continue
            }
            $Packages += $t
        }
    } catch {}
}
if ($Package) { $Packages += $Package }
# skip rapid duplicate triggers of the exact same wallpaper within 4 s (avoids double-firing from watcher + fallback timer)
if ($RequestFile -and $Packages) {
    $stamp = Join-Path $PSScriptRoot 'rgb-last.txt'
    $sigParts = @("STYLE:$styleCode")
    foreach ($item in $Packages) {
        if (Test-Path -LiteralPath $item -PathType Leaf) {
            try {
                $fi = Get-Item -LiteralPath $item -ErrorAction Stop
                $sigParts += ("{0}|{1}|{2}" -f $item, $fi.Length, $fi.LastWriteTimeUtc.Ticks)
                continue
            } catch {}
        }
        $sigParts += $item
    }
    $sig = ($sigParts -join '|')
    try {
        $prev = Get-Item $stamp -ErrorAction Stop
        if (((Get-Date) - $prev.LastWriteTime).TotalSeconds -lt 4 -and (Get-Content $stamp -Raw).Trim() -eq $sig) { exit 0 }
    } catch {}
    try { Set-Content $stamp $sig } catch {}
}
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$log = Join-Path $here 'rgb.log'
function Write-Log($m) { try { Add-Content -Path $log -Value ("{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) } catch {} }
try { if ((Get-Item $log -ErrorAction Stop).Length -gt 500KB) { Move-Item $log "$log.old" -Force } } catch {}

$script:RgbCfg = @{ pastel_strength = 0.40; fallback_hex = 'aa60ff' }
$rgbCfgPath = Join-Path $here 'rgb-config.json'
if (Test-Path -LiteralPath $rgbCfgPath) {
    try {
        $j = Get-Content -LiteralPath $rgbCfgPath -Raw | ConvertFrom-Json
        if ($null -ne $j.pastel_strength) { $script:RgbCfg.pastel_strength = [Math]::Min(1.0, [Math]::Max(0.0, [double]$j.pastel_strength)) }
        if ($j.fallback_hex -and ([string]$j.fallback_hex).TrimStart('#') -match '^[0-9a-fA-F]{6}$') {
            $script:RgbCfg.fallback_hex = ([string]$j.fallback_hex).TrimStart('#').ToLower()
        }
    } catch {}
}

# Load pre-compiled HID helper (MLHid + Kick75Hid) in ~2 ms instead of compiling C# every sync
if (-not $PreviewOnly -and -not ('MLHid' -as [type])) {
    $dll = Join-Path $here 'RgbHid.dll'
    $cs  = Join-Path $here 'RgbHid.cs'
    if (-not (Test-Path -LiteralPath $dll) -and (Test-Path -LiteralPath $cs)) {
        Add-Type -TypeDefinition (Get-Content -LiteralPath $cs -Raw) -OutputAssembly $dll
    }
    if (Test-Path -LiteralPath $dll) {
        [void][System.Reflection.Assembly]::LoadFrom($dll)
    } else {
        throw "Missing $dll (and $cs)"
    }
}

# ---------- colour picking ----------
function Shift-HsvHex([double]$h, [double]$s, [double]$v = 1.0) {
    $h = (($h % 360) + 360) % 360
    $s = [Math]::Min(0.95, [Math]::Max(0.50, $s))
    $hh = $h / 60.0; $i = [Math]::Floor($hh) % 6; $f = $hh - [Math]::Floor($hh)
    $p = $v * (1 - $s); $q = $v * (1 - $s * $f); $t = $v * (1 - $s * (1 - $f))
    $rgb = switch ($i) { 0 { $v, $t, $p } 1 { $q, $v, $p } 2 { $p, $v, $t } 3 { $p, $q, $v } 4 { $t, $p, $v } default { $v, $p, $q } }
    return ('{0:x2}{1:x2}{2:x2}' -f [int]($rgb[0] * 255), [int]($rgb[1] * 255), [int]($rgb[2] * 255))
}

function Get-FallbackPalette {
    $fb = [string]$script:RgbCfg.fallback_hex
    if ($fb -eq 'aa60ff') {
        return @(
            @{ hex = 'aa60ff'; share = 0.55 },
            @{ hex = 'c478ff'; share = 0.25 },
            @{ hex = '8a5cff'; share = 0.20 }
        )
    }
    Add-Type -AssemblyName System.Drawing
    $c = ConvertFrom-HexColour $fb
    $col = [System.Drawing.Color]::FromArgb($c[0], $c[1], $c[2])
    $h = $col.GetHue()
    $mx = [Math]::Max($c[0], [Math]::Max($c[1], $c[2])); $mn = [Math]::Min($c[0], [Math]::Min($c[1], $c[2]))
    $s0 = if ($mx -gt 0) { ($mx - $mn) / [double]$mx } else { 0.62 }
    $s = [Math]::Max(0.54, $s0)
    return @(
        @{ hex = $fb; share = 0.55 },
        @{ hex = (Shift-HsvHex ($h + 14) ($s - 0.06) 1.0); share = 0.25 },
        @{ hex = (Shift-HsvHex ($h - 14) ($s + 0.04) 1.0); share = 0.20 }
    )
}

function Test-IsNearWhite([string]$hex) {
    $c = ConvertFrom-HexColour $hex
    $mx = [Math]::Max($c[0], [Math]::Max($c[1], $c[2]))
    $mn = [Math]::Min($c[0], [Math]::Min($c[1], $c[2]))
    $s = if ($mx -gt 0) { ($mx - $mn) / $mx } else { 0.0 }
    $v = $mx / 255.0
    return ($s -lt 0.48) -or ($v -gt 0.85 -and $s -lt 0.52)
}

function Get-FallbackMonitors {
    $layPath = Join-Path (Split-Path $here -Parent) 'spanvideo\layout.json'
    if (-not (Test-Path -LiteralPath $layPath)) { return @() }
    try {
        $lay = Get-Content -LiteralPath $layPath -Raw | ConvertFrom-Json
        $ms = @($lay.monitors)
        if (-not $ms.Count) { return @() }
        $hasPrim = $false
        $out = @()
        foreach ($m in $ms) {
            $isPrim = ($m.pixelX -eq 0 -and $m.pixelY -eq 0) -or [bool]$m.primary
            if ($isPrim) { $hasPrim = $true }
            $out += @{
                l = [double]$m.pixelX
                t = [double]$m.pixelY
                r = [double]$m.pixelX + [double]$m.resolutionX
                b = [double]$m.pixelY + [double]$m.resolutionY
                primary = $isPrim
            }
        }
        if (-not $hasPrim -and $out.Count) {
            $biggest = $out | Sort-Object { -(($_.r - $_.l) * ($_.b - $_.t)) } | Select-Object -First 1
            $biggest.primary = $true
        }
        return $out
    } catch { return @() }
}

function Read-FileBytesShared([string]$path) {
    $lastErr = $null
    for ($try = 1; $try -le 4; $try++) {
        try {
            $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
            $fs = [System.IO.FileStream]::new($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
            try {
                $ms = New-Object System.IO.MemoryStream
                $fs.CopyTo($ms)
                return $ms.ToArray()
            } finally {
                if ($ms) { $ms.Dispose() }
                $fs.Dispose()
            }
        } catch [System.IO.IOException] {
            $lastErr = $_
            Start-Sleep -Milliseconds 150
        }
    }
    throw $lastErr
}

function Load-ScaledBitmap([string]$path, [int]$gw = 128, [int]$gh = 72, [double]$CropAspect = 0.0) {
    $bytes = Read-FileBytesShared $path
    $ms = New-Object System.IO.MemoryStream(, $bytes)
    $src = $null
    try {
        try {
            $src = [System.Drawing.Image]::FromStream($ms, $false, $false)
        } catch {
            # Fallback via WinRT BitmapDecoder for modern formats (.webp, .heic, .avif)
            Add-Type -AssemblyName System.Runtime.WindowsRuntime
            $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
            $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
            $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
            $null = [Windows.Graphics.Imaging.BitmapEncoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
            $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
            $asAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
            $await = { param($op, [Type]$t) $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(); $task.Result }
            $awaitAct = { param($op) $task = $asAction.Invoke($null, @($op)); $task.Wait() }
            $file = & $await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
            $inStream = & $await ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
            try {
                $dec = & $await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($inStream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $sb = & $await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                $outStream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
                try {
                    $enc = & $await ([Windows.Graphics.Imaging.BitmapEncoder]::CreateAsync([Windows.Graphics.Imaging.BitmapEncoder]::PngEncoderId, $outStream)) ([Windows.Graphics.Imaging.BitmapEncoder])
                    $enc.SetSoftwareBitmap($sb)
                    & $awaitAct ($enc.FlushAsync())
                    $outStream.Seek(0)
                    $net = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($outStream)
                    try {
                        $pngMs = New-Object System.IO.MemoryStream
                        $net.CopyTo($pngMs)
                        $pngMs.Position = 0
                        $src = [System.Drawing.Image]::FromStream($pngMs, $false, $false)
                        $ms.Dispose()
                        $ms = $pngMs
                    } finally { $net.Dispose() }
                } finally { $outStream.Dispose(); if ($sb) { $sb.Dispose() } }
            } finally { $inStream.Dispose() }
        }
        $bmp = New-Object System.Drawing.Bitmap $gw, $gh
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBilinear
            if ($CropAspect -gt 0.0 -and $src.Width -gt 0 -and $src.Height -gt 0) {
                $srcAspect = $src.Width / [double]$src.Height
                if ($srcAspect -gt $CropAspect) {
                    $ch = $src.Height
                    $cw = [Math]::Max(1, [int][Math]::Round($ch * $CropAspect))
                    $cx = [int](($src.Width - $cw) / 2)
                    $cy = 0
                } else {
                    $cw = $src.Width
                    $ch = [Math]::Max(1, [int][Math]::Round($cw / $CropAspect))
                    $cx = 0
                    $cy = [int](($src.Height - $ch) / 2)
                }
                $dstRect = New-Object System.Drawing.Rectangle 0, 0, $gw, $gh
                $srcRect = New-Object System.Drawing.Rectangle $cx, $cy, $cw, $ch
                $g.DrawImage($src, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
            } else {
                $g.DrawImage($src, 0, 0, $gw, $gh)
            }
        } finally { $g.Dispose() }
        return $bmp
    } finally {
        if ($src) { $src.Dispose() }
        if ($ms) { $ms.Dispose() }
    }
}

function Get-WallpaperPalette([string[]]$paths, [switch]$UseCenterWeight, [object[]]$MonRects = $null, [int]$Style = 5) {
    Add-Type -AssemblyName System.Drawing
    $gw = 128; $gh = 72
    $rects = if ($MonRects -and $MonRects.Count) { @($MonRects) } else { @(Get-FallbackMonitors) }
    $cropAspect = 0.0
    $vx0 = 0.0; $vy0 = 0.0; $vw = 1.0; $vh = 1.0
    $prim = $rects | Where-Object { $_.primary } | Select-Object -First 1
    if (-not $prim -and $rects.Count) { $prim = $rects[0] }
    $spanVis = ($Style -eq 5 -and $rects.Count -gt 0 -and -not $UseCenterWeight)
    if ($spanVis) {
        $vx0 = ($rects | ForEach-Object { [double]$_.l } | Measure-Object -Minimum).Minimum
        $vy0 = ($rects | ForEach-Object { [double]$_.t } | Measure-Object -Minimum).Minimum
        $vx1 = ($rects | ForEach-Object { [double]$_.r } | Measure-Object -Maximum).Maximum
        $vy1 = ($rects | ForEach-Object { [double]$_.b } | Measure-Object -Maximum).Maximum
        $vw = [Math]::Max(1.0, $vx1 - $vx0); $vh = [Math]::Max(1.0, $vy1 - $vy0)
        $cropAspect = $vw / $vh
    } elseif ($Style -eq 4 -and $prim) {
        $allSameAspect = $true
        $pAspect = ([double]$prim.r - [double]$prim.l) / [Math]::Max(1.0, [double]$prim.b - [double]$prim.t)
        foreach ($mr in $rects) {
            $mAspect = ([double]$mr.r - [double]$mr.l) / [Math]::Max(1.0, [double]$mr.b - [double]$mr.t)
            if ([Math]::Abs($mAspect - $pAspect) -gt 0.15) { $allSameAspect = $false; break }
        }
        if ($allSameAspect) { $cropAspect = $pAspect }
    }

    # Precompute monitor weight per sample cell (0 = dead L-shape off-screen pixel in Span mode)
    $wtGrid = New-Object 'double[,]' $gh, $gw
    for ($y = 0; $y -lt $gh; $y++) {
        $ny = ($y + 0.5) / $gh
        for ($x = 0; $x -lt $gw; $x++) {
            $nx = ($x + 0.5) / $gw
            if ($spanVis) {
                $px = $vx0 + $nx * $vw; $py = $vy0 + $ny * $vh
                $hitMon = $null
                foreach ($mr in $rects) {
                    if ($px -ge $mr.l -and $px -lt $mr.r -and $py -ge $mr.t -and $py -lt $mr.b) {
                        $hitMon = $mr; break
                    }
                }
                if (-not $hitMon) { $wtGrid[$y, $x] = 0.0; continue }
                if ($hitMon.primary -or ($prim -and $hitMon.l -eq $prim.l -and $hitMon.t -eq $prim.t)) {
                    $mcx = ($hitMon.l + $hitMon.r) / 2.0; $mcy = ($hitMon.t + $hitMon.b) / 2.0
                    $mrx = [Math]::Max(1.0, ($hitMon.r - $hitMon.l) / 2.0); $mry = [Math]::Max(1.0, ($hitMon.b - $hitMon.t) / 2.0)
                    $dx = ($px - $mcx) / $mrx; $dy = ($py - $mcy) / $mry
                    $wtGrid[$y, $x] = 1.0 - 0.35 * [Math]::Min(1.0, [Math]::Sqrt($dx * $dx + $dy * $dy))
                } else {
                    $wtGrid[$y, $x] = 0.60
                }
            } else {
                $dx = ($nx - 0.5) / 0.5; $dy = ($ny - 0.5) / 0.5
                $wtGrid[$y, $x] = 1.0 - 0.45 * [Math]::Min(1.0, [Math]::Sqrt($dx * $dx + $dy * $dy))
            }
        }
    }

    $bins = 36; $w = New-Object double[] $bins; $sr = New-Object double[] $bins; $sg = New-Object double[] $bins; $sb = New-Object double[] $bins
    $transcoded = Join-Path $env:APPDATA 'Microsoft\Windows\Themes\TranscodedWallpaper'
    $bmps = @()
    try {
        foreach ($path in $paths) {
            try { $bmps += (Load-ScaledBitmap $path $gw $gh $cropAspect) }
            catch {
                if (($path -ne $transcoded) -and (Test-Path -LiteralPath $transcoded -PathType Leaf)) {
                    $bmps += (Load-ScaledBitmap $transcoded $gw $gh $cropAspect)
                } else { throw }
            }
        }
        $samplePass = {
            param([double]$minV, [double]$minS, [int]$minMaxRgb, [double]$whiteMaxS)
            [Array]::Clear($w, 0, $bins); [Array]::Clear($sr, 0, $bins); [Array]::Clear($sg, 0, $bins); [Array]::Clear($sb, 0, $bins)
            $hits = 0
            foreach ($bmp in $bmps) {
                for ($y = 0; $y -lt $gh; $y++) { for ($x = 0; $x -lt $gw; $x++) {
                    $monWt = $wtGrid[$y, $x]
                    if ($monWt -le 0.0) { continue }
                    $c = $bmp.GetPixel($x, $y); $mx = [Math]::Max($c.R, [Math]::Max($c.G, $c.B)); $mn = [Math]::Min($c.R, [Math]::Min($c.G, $c.B))
                    if ($mx -lt $minMaxRgb) { continue }
                    $v = $mx / 255.0; $s = ($mx - $mn) / [double]$mx
                    if ($v -lt $minV -or $s -lt $minS) { continue }
                    if ($v -gt 0.78 -and $s -lt $whiteMaxS) { continue }
                    $wt = $monWt * [Math]::Pow($s, 1.35) * (0.4 + 0.6 * $v)
                    $i = [int][Math]::Floor($c.GetHue() / (360.0 / $bins)) % $bins
                    $w[$i] += $wt; $sr[$i] += $c.R * $wt; $sg[$i] += $c.G * $wt; $sb[$i] += $c.B * $wt
                    $hits++
                } }
            }
            return $hits
        }
        $hits = & $samplePass 0.14 0.22 36 0.38
        $total = ($w | Measure-Object -Sum).Sum
        if ($hits -lt 16 -or $total -lt 4.0) {
            $hits = & $samplePass 0.05 0.20 14 0.38
            $total = ($w | Measure-Object -Sum).Sum
        }
        if ($total -le 0) { return (Get-FallbackPalette) }
    } finally {
        foreach ($b in $bmps) { if ($b) { $b.Dispose() } }
    }
    $left = [double[]]$w.Clone(); $out = @()
    while ($out.Count -lt 4) {
        $top = 0; for ($i = 1; $i -lt $bins; $i++) { if ($left[$i] -gt $left[$top]) { $top = $i } }
        if ($left[$top] -le 0) { break }
        $cw = 0; $cr = 0; $cg = 0; $cb = 0
        foreach ($d in -2..2) { $j = ($top + $d + $bins) % $bins; if ($left[$j] -gt 0) { $cw += $w[$j]; $cr += $sr[$j]; $cg += $sg[$j]; $cb += $sb[$j]; $left[$j] = 0 } }
        $share = $cw / $total
        if ($out.Count -gt 0 -and $share -lt 0.025) { break }
        $out += @{ hex = (Format-LedColour ($cr / $cw) ($cg / $cw) ($cb / $cw)); share = [Math]::Round($share, 3) }
    }
    if ($out.Count -gt 2) {
        $restSorted = @($out[1..($out.Count - 1)] | Sort-Object { -$_.share })
        $out = @($out[0]) + $restSorted
    }
    return $out
}

function Get-VideoFrames([string]$video, [string]$dir) {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Media.Editing.MediaClip, Windows.Media.Editing, ContentType = WindowsRuntime]
    $null = [Windows.Media.Editing.MediaComposition, Windows.Media.Editing, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.ImageStream, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    $await = { param($op, [Type]$t) $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(); $task.Result }
    $file = & $await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($video)) ([Windows.Storage.StorageFile])
    $clip = & $await ([Windows.Media.Editing.MediaClip]::CreateFromFileAsync($file)) ([Windows.Media.Editing.MediaClip])
    $comp = New-Object Windows.Media.Editing.MediaComposition
    [void][System.Collections.Generic.ICollection[Windows.Media.Editing.MediaClip]].GetMethod('Add').Invoke($comp.Clips, @($clip))
    $dur = $clip.OriginalDuration
    New-Item -ItemType Directory -Force $dir | Out-Null
    $out = @(); $i = 0
    foreach ($p in 0.15, 0.4, 0.65, 0.9) {
        $ts = [TimeSpan]::FromTicks([long]($dur.Ticks * $p))
        $st = & $await ($comp.GetThumbnailAsync($ts, 320, 180, [Windows.Media.Editing.VideoFramePrecision]::NearestKeyFrame)) ([Windows.Graphics.Imaging.ImageStream])
        $net = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($st)
        $fp = Join-Path $dir "frame$i.jpg"; $fs = [IO.File]::Create($fp); $net.CopyTo($fs); $fs.Close(); $net.Dispose()
        $out += $fp; $i++
    }
    return $out
}

# Cache parsed rgb-palettes.json in memory for the run
$script:PaletteOverrides = $null
function Get-OverrideEntry([string]$fileName) {
    $norm = { param($n) ([IO.Path]::GetFileNameWithoutExtension($n) -replace '_span(ned)?$', '').ToLower() }
    $want = & $norm $fileName
    if ($null -eq $script:PaletteOverrides) {
        try { $script:PaletteOverrides = Get-Content (Join-Path $here 'rgb-palettes.json') -Raw -ErrorAction Stop | ConvertFrom-Json } catch { $script:PaletteOverrides = $false }
    }
    if (-not $script:PaletteOverrides) { return $null }
    foreach ($p in $script:PaletteOverrides.PSObject.Properties) { if ((& $norm $p.Name) -eq $want) { return $p.Value } }
    return $null
}

function Get-VideoPalette([string]$videoPath) {
    $leaf = Split-Path $videoPath -Leaf
    $ov = Get-OverrideEntry $leaf
    if ($ov) { return @($ov.palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } }) }
    $tmp = Join-Path $env:TEMP 'lively-rgb-frames'
    try {
        $frames = Get-VideoFrames $videoPath $tmp
        return @(Get-WallpaperPalette $frames -Style 5)
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Get-PackagePalette([string]$pkg, [switch]$Fresh) {
    $info = Get-Content (Join-Path $pkg 'LivelyInfo.json') -Raw | ConvertFrom-Json
    if (-not $Fresh) {
        $ov = Get-OverrideEntry $info.FileName
        if ($ov) { return @($ov.palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } }) }
    }
    $video = Join-Path $pkg $info.FileName
    $pal = $null
    if (Test-Path -LiteralPath $video) {
        try {
            $tmp = Join-Path $env:TEMP 'lively-rgb-frames'
            $pal = Get-WallpaperPalette (Get-VideoFrames $video $tmp)
            Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        } catch { Write-Log ("frame grab failed for {0}: {1}" -f $info.FileName, $_.Exception.Message) }
    }
    if (-not $pal -and $info.Thumbnail) { $pal = Get-WallpaperPalette @(Join-Path $pkg $info.Thumbnail) }
    if (-not $pal) { throw "no colours for $($info.FileName)" }
    return $pal
}

function Merge-Palettes($screens) {
    $list = @($screens); $n = $list.Count
    $order = @(); foreach ($s in $list) { $p = @($s.pal); if ($p.Count) { $order += @{ hex = [string]$p[0].hex; share = 1.0 } } }
    $rest = @(); foreach ($s in $list) { $p = @($s.pal); for ($i = 1; $i -lt $p.Count; $i++) { $rest += @{ hex = [string]$p[$i].hex; share = [double]$p[$i].share / $n } } }
    $order += @($rest | Sort-Object { - $_.share })
    $out = @()
    foreach ($e in $order) {
        if ($e.hex -notmatch '^[0-9a-fA-F]{6}$') { continue }
        $h = Get-HexHue $e.hex; $dup = $false
        if ($n -gt 1) { foreach ($o in $out) { $d = [Math]::Abs((Get-HexHue $o.hex) - $h); if ([Math]::Min($d, 360 - $d) -lt 30) { $dup = $true } } }
        if (-not $dup -and $out.Count -lt 4) { $out += @{ hex = $e.hex; share = [Math]::Round($e.share, 3) } }
    }
    return $out
}
function Get-HexHue([string]$hex) { $c = ConvertFrom-HexColour $hex; [System.Drawing.Color]::FromArgb($c[0], $c[1], $c[2]).GetHue() }

function Format-LedColour([double]$r, [double]$g, [double]$b) {
    Add-Type -AssemblyName System.Drawing
    $c = [System.Drawing.Color]::FromArgb([int]$r, [int]$g, [int]$b)
    $mx = [Math]::Max($r, [Math]::Max($g, $b)); $mn = [Math]::Min($r, [Math]::Min($g, $b))
    $s0 = if ($mx -gt 0) { ($mx - $mn) / $mx } else { 0 }
    $h = $c.GetHue()
    $pStr = [double]$script:RgbCfg.pastel_strength
    if ($h -le 42 -or $h -ge 342) {
        # Warm fiery orange/red: stay true bright fiery orange/red (avoid peach wash or dark burnt red)
        $minS = 0.88 - 0.14 * $pStr; $maxS = 0.94 - 0.10 * $pStr
    } elseif ($h -le 72) {
        # Yellow/gold: prevent pale white/cream wash
        $minS = 0.82 - 0.16 * $pStr; $maxS = 0.92 - 0.12 * $pStr
    } else {
        # Cool/green/cyan/blue/purple/lilac: light, airy, luminous like approved video palettes
        $minS = 0.78 - 0.30 * $pStr; $maxS = 0.90 - 0.26 * $pStr
    }
    $s = [Math]::Min($maxS, [Math]::Max($minS, $minS + ($maxS - $minS) * [Math]::Min(1.0, [Math]::Max(0.0, ($s0 - 0.20) / 0.60))))
    $hh = $h / 60.0; $i = [Math]::Floor($hh) % 6; $f = $hh - [Math]::Floor($hh); $p = 1 - $s; $q = 1 - $s * $f; $t = 1 - $s * (1 - $f)
    $rgb = switch ($i) { 0 { 1, $t, $p } 1 { $q, 1, $p } 2 { $p, 1, $t } 3 { $p, $q, 1 } 4 { $t, $p, 1 } default { 1, $p, $q } }
    return ('{0:x2}{1:x2}{2:x2}' -f [int]($rgb[0] * 255), [int]($rgb[1] * 255), [int]($rgb[2] * 255))
}

function Get-CompanionWaveHex([string]$hex) {
    Add-Type -AssemblyName System.Drawing
    $c0 = ConvertFrom-HexColour $hex
    $col = [System.Drawing.Color]::FromArgb($c0[0], $c0[1], $c0[2])
    $mx = [Math]::Max($c0[0], [Math]::Max($c0[1], $c0[2]))
    $mn = [Math]::Min($c0[0], [Math]::Min($c0[1], $c0[2]))
    $s0 = if ($mx -gt 0) { ($mx - $mn) / [double]$mx } else { 0.7 }
    $h = $col.GetHue()
    $shift = if ($h -le 50 -or $h -ge 330) { 22.0 } else { -22.0 }
    $h2 = (($h + $shift) % 360.0 + 360.0) % 360.0
    $s2 = [Math]::Max(0.58, $s0 - 0.10)
    $hh = $h2 / 60.0; $i = [Math]::Floor($hh) % 6; $f = $hh - [Math]::Floor($hh); $p = 1 - $s2; $q = 1 - $s2 * $f; $t = 1 - $s2 * (1 - $f)
    $rgb = switch ($i) { 0 { 1, $t, $p } 1 { $q, 1, $p } 2 { $p, 1, $t } 3 { $p, $q, 1 } 4 { $t, $p, 1 } default { 1, $p, $q } }
    return ('{0:x2}{1:x2}{2:x2}' -f [int]($rgb[0] * 255), [int]($rgb[1] * 255), [int]($rgb[2] * 255))
}

# Per-channel LED calibration (balanced to avoid dark/deep midtone crush on ARGB fans & RAM):
$LedGamma = @{ board = @(1.65, 1.65, 1.65); ram = @(1.6, 1.85, 1.6); kb = @(1.0, 1.0, 1.0) }
function ConvertTo-LedHex([string]$hex, [string]$device = 'board') {
    $c = ConvertFrom-HexColour $hex; $gm = $LedGamma[$device]
    $o = for ($k = 0; $k -lt 3; $k++) { [int][Math]::Round([Math]::Pow($c[$k] / 255.0, $gm[$k]) * 255) }
    return ('{0:x2}{1:x2}{2:x2}' -f $o[0], $o[1], $o[2])
}

function ConvertFrom-HexColour([string]$hex) {
    $hex = $hex.Trim().TrimStart('#')
    return [byte[]]@([Convert]::ToByte($hex.Substring(0, 2), 16), [Convert]::ToByte($hex.Substring(2, 2), 16), [Convert]::ToByte($hex.Substring(4, 2), 16))
}

# ---------- MSI lighting chip (USB HID 0DB0:0076, Mystic Light 761) ----------
# Hardware effect on every header via the chip's own effect engine (JARGB1 = Case Fans, JARGB3 = AIO).
# effect 0x01 = Wave, 0x02 = Steady; speed byte 0x03; flag 0xb5 = use custom colours
function Set-BoardEffect([byte]$effect, [string[]]$colours, [byte]$speed) {
    $n = 0; $h = [MLHid]::Open([ref]$n)
    try {
        $cfg = [MLHid]::Get($h, 0x50, $n)
        $cs = New-Object 'System.Collections.Generic.List[byte[]]'
        foreach ($k in 0..3) { $cs.Add([byte[]](ConvertFrom-HexColour (ConvertTo-LedHex $colours[$k % $colours.Count] 'board'))) }
        foreach ($r in 0, 1, 2, 9, 17) {
            $o = 1 + 16 * $r
            $cfg[$o] = $effect
            for ($i = 0; $i -lt 4; $i++) { [Array]::Copy($cs[$i], 0, $cfg, $o + 1 + 3 * $i, 3) }
            $cfg[$o + 13] = $speed; $cfg[$o + 14] = 0xb5
            if ($r -lt 3) { $cfg[$o + 15] = 0x1e } elseif ($r -eq 9) { $cfg[$o + 15] = 0x00 }
        }
        [MLHid]::Set($h, $cfg)
    } finally { $h.Dispose() }
}

# ---------- NuPhy Kick75 keyboard (USB wired, in-process via RgbHid.dll) ----------
function New-KbPacket([byte]$cmd, [byte[]]$body) {
    $p = New-Object byte[] 64
    $p[0] = 0x55; $p[1] = $cmd
    [Array]::Copy($body, 0, $p, 4, $body.Length)
    $sum = 0; for ($i = 4; $i -lt 64; $i++) { $sum += $p[$i] }
    $p[3] = [byte]($sum -band 255)
    return , $p
}

function Set-KeyboardColour([string]$hex, [string]$side, [int]$Effect = 0x0e, [int]$Brightness = 100, [int]$Speed = 2, [int]$SideEffect = 0, [int]$SideBrightness = 60) {
    try {
        $path = [Kick75Hid]::FindPath()
        if (-not $path) { return 'not on USB' }
        $rgb = ConvertFrom-HexColour $hex
        $fs = [Kick75Hid]::Open($path)
        try {
            $hs = New-Object byte[] 60; (New-Object Random).NextBytes($hs); for ($i = 0; $i -lt 4; $i++) { $hs[$i] = 0 }
            $rep = [Kick75Hid]::Xfer($fs, (New-KbPacket 0xEE $hs), 0xEE, 1200)
            if (-not $rep) { return 'no handshake' }
            $key = $rep[4]
            if (($rep[8] -bxor $key) -ne $hs[4]) { return 'handshake mismatch' }
            $enc = { param([byte[]]$d) $out = New-Object byte[] $d.Length; for ($i = 0; $i -lt $d.Length; $i++) { $out[$i] = [byte]($d[$i] -bxor $key) }; return , $out }

            # Front-facing key backlight (secondary colour)
            $colour = [byte[]](0x09, 0, 0, 0x01, $Effect, $Brightness, $Speed, 0, 0, 0, $rgb[0], $rgb[1], $rgb[2])
            $commit = [byte[]](0x01, 0x01, 0x00, 0x01, 0x64)
            $a1 = [Kick75Hid]::Xfer($fs, (New-KbPacket 0xD6 (& $enc $colour)), 0xD6, 800)
            $a2 = [Kick75Hid]::Xfer($fs, (New-KbPacket 0xD6 (& $enc $commit)), 0xD6, 800)

            # Side button understrip (primary subject colour)
            $sOk = $true
            if ($side) {
                $srgb = ConvertFrom-HexColour $side
                $sideCol = [byte[]](0x08, 0x09, 0, 0x01, $SideEffect, $SideBrightness, 2, 0, 0, $srgb[0], $srgb[1], $srgb[2])
                $sideCommit = [byte[]](0x01, 0x0a, 0x00, 0x01, $SideBrightness)
                $s1 = [Kick75Hid]::Xfer($fs, (New-KbPacket 0xD6 (& $enc $sideCol)), 0xD6, 800)
                $s2 = [Kick75Hid]::Xfer($fs, (New-KbPacket 0xD6 (& $enc $sideCommit)), 0xD6, 800)
                $sOk = [bool]($s1 -and $s2)
            }
            if ($a1 -and $a2 -and $sOk) { return 'ok' }
            return ("partial k={0}/{1} s={2}" -f [bool]$a1, [bool]$a2, $sOk)
        } finally { $fs.Dispose() }
    } catch { return "failed: $($_.Exception.Message)" }
}

# ---------- RAM via OpenRGB (2x G.Skill DDR5 ENE DRAM, 8 LEDs/stick, needs admin + PawnIO) ----------
function Set-RamColour([string]$primaryHex, [string]$mode = 'Chase Fade') {
    $pLed = ConvertTo-LedHex $primaryHex 'ram'
    $steps = @($pLed, $pLed, $pLed, $pLed, $pLed, $pLed, $pLed, $pLed)
    $list = $steps -join ','
    $orgb = Join-Path $here 'OpenRGB\OpenRGB.exe'
    $cfgDir = Join-Path $here 'OpenRGB\config'
    $logDir = Join-Path $cfgDir 'logs'
    $modeArg = '"' + $mode + '"'
    $found = 0
    for ($try = 1; $try -le 3; $try++) {
        $before = Get-Date
        $p = Start-Process $orgb -ArgumentList '--noautoconnect', '--config', ('"' + $cfgDir + '"'), '-d', '0', '-m', $modeArg, '-c', $list, '-d', '1', '-m', $modeArg, '-c', $list -WindowStyle Hidden -PassThru
        if (-not $p.WaitForExit(15000)) { $p.Kill(); throw 'OpenRGB timed out' }
        $lg = Get-ChildItem $logDir -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge $before.AddSeconds(-2) } | Sort-Object LastWriteTime | Select-Object -Last 1
        $found = if ($lg) { @(Select-String -Path $lg.FullName -Pattern 'Registering RGB controller ENE DRAM').Count } else { 0 }
        Get-ChildItem $logDir -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -Skip 5 | Remove-Item -ErrorAction SilentlyContinue
        if ($found -ge 2 -and $p.ExitCode -eq 0) { return "ok ($pLed)" }
        Start-Sleep -Milliseconds 700
    }
    return "only $found stick(s) found (exit $($p.ExitCode))"
}

try {
    $titles = @()
    $hasOv = $false
    try {
        if ($Colours) { $pal = @($Colours | ForEach-Object { $_ -split ',' } | ForEach-Object { @{ hex = $_.Trim().TrimStart('#'); share = 1.0 } }) }
        elseif ($Thumb) {
            Add-Type -AssemblyName System.Drawing
            $leaf = Split-Path $Thumb -Leaf
            $oe = Get-OverrideEntry $leaf
            if ($oe) {
                $hasOv = $true
                $pal = @($oe.palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } })
            } elseif ($leaf -match '\.(mp4|mkv|webm|mov|m4v)$') {
                $pal = Get-VideoPalette $Thumb
            } else {
                $pal = Get-WallpaperPalette @($Thumb) -Style 5
            }
            $titles = @($leaf)
        } else {
            $screens = @(); $n = 0
            $transcoded = Join-Path $env:APPDATA 'Microsoft\Windows\Themes\TranscodedWallpaper'
            foreach ($pk in ($Packages | Select-Object -Unique)) {
                if ($pk -match '^COLOR:#?([0-9a-fA-F]{6})$') {
                    $hex = $matches[1].ToLower()
                    $rgb = ConvertFrom-HexColour $hex
                    $mx = [Math]::Max($rgb[0], [Math]::Max($rgb[1], $rgb[2]))
                    $mn = [Math]::Min($rgb[0], [Math]::Min($rgb[1], $rgb[2]))
                    $v = $mx / 255.0
                    $s = if ($mx -gt 0) { ($mx - $mn) / [double]$mx } else { 0.0 }
                    $outHex = if ($s -lt 0.22 -or $v -lt 0.08 -or ($v -gt 0.78 -and $s -lt 0.38)) { $hex } else { Format-LedColour $rgb[0] $rgb[1] $rgb[2] }
                    $screens += [pscustomobject]@{ pal = @(@{ hex = $outHex; share = 1.0 }); title = "Solid #$hex"; strength = 5; n = $n++ }
                    continue
                }
                if (Test-Path -LiteralPath (Join-Path $pk 'LivelyInfo.json')) {
                    $inf = Get-Content (Join-Path $pk 'LivelyInfo.json') -Raw | ConvertFrom-Json
                    $st = 5; $oe = Get-OverrideEntry $inf.FileName; if ($oe -and $oe.strength) { $st = [int]$oe.strength }
                    $screens += [pscustomobject]@{ pal = @(Get-PackagePalette $pk); title = $inf.Title; strength = $st; n = $n++ }
                    continue
                }
                $imgPath = if (Test-Path -LiteralPath $pk -PathType Leaf) { $pk } elseif (Test-Path -LiteralPath $transcoded -PathType Leaf) { $transcoded } else { $null }
                if ($imgPath) {
                    $leaf = Split-Path $imgPath -Leaf
                    $oe = Get-OverrideEntry $leaf
                    if ($oe) {
                        $hasOv = $true
                        $p = @($oe.palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } })
                        $st = if ($oe.strength) { [int]$oe.strength } else { 5 }
                        $screens += [pscustomobject]@{ pal = $p; title = $leaf; strength = $st; n = $n++ }
                    } elseif ($leaf -match '\.(mp4|mkv|webm|mov|m4v)$') {
                        $screens += [pscustomobject]@{ pal = @(Get-VideoPalette $imgPath); title = $leaf; strength = 5; n = $n++ }
                    } else {
                        $useCenter = ($styleCode -ne 5)
                        $screens += [pscustomobject]@{ pal = @(Get-WallpaperPalette @($imgPath) -UseCenterWeight:$useCenter -MonRects $Monitors -Style $styleCode); title = $leaf; strength = 5; n = $n++ }
                    }
                }
            }
            if (-not $screens) { throw 'no wallpaper given' }
            $screens = @($screens | Sort-Object @{ e = { -$_.strength } }, @{ e = { $_.n } })
            foreach ($sc in $screens) { $titles += ('{0} ({1})' -f $sc.title, $sc.strength) }
            if ($screens.Count -eq 1) { $pal = @($screens[0].pal) } else { Add-Type -AssemblyName System.Drawing; $pal = Merge-Palettes $screens }
        }
    } catch {
        if (-not $PreviewOnly) { Write-Log ("Palette fallback (lavender-lilac): " + $_.Exception.Message) }
        $pal = Get-FallbackPalette
        $titles = @('fallback-lavender')
    }
    $hexes = @($pal | Where-Object { $_ -and ([string]$_.hex) -match '^[0-9a-fA-F]{6}$' } | ForEach-Object { ([string]$_.hex).ToLower() } | Where-Object { -not (Test-IsNearWhite $_) })
    if (-not $hexes) {
        $pal = Get-FallbackPalette
        $hexes = @($pal | ForEach-Object { ([string]$_.hex).ToLower() })
        $titles = @('fallback-lavender')
    }

    $primary = $hexes[0]
    $secondaries = @(if ($hexes.Count -gt 1) { $hexes[1..($hexes.Count - 1)] } else { $primary })
    if ($PreviewOnly) {
        Write-Output (@{
            ok = $true; primary = $primary; secondaries = $secondaries; hexes = $hexes; titles = $titles; override = [bool]$hasOv
        } | ConvertTo-Json -Compress)
        exit 0
    }
    $second = [string]$secondaries[0]
    $third  = if ($secondaries.Count -gt 1) { [string]$secondaries[1] } else { $second }
    $fourth = if ($secondaries.Count -gt 2) { [string]$secondaries[2] } else { $second }
    $wave   = if ($secondaries.Count -ge 3) { @($second, $third, $fourth, $third) }
              elseif ($secondaries.Count -eq 2) { @($second, $third, $second, $third) }
              elseif ($second -ne $primary) { @($primary, $second, $primary, $second) }
              else { $comp = Get-CompanionWaveHex $primary; @($primary, $comp, $primary, $comp) }

    # 1. Instant USB HID updates FIRST: Fans + AIO (always multi-colour Wave), then Keyboard (backlight = secondary, side = primary)
    $t0 = $swTotal.ElapsedMilliseconds
    Set-BoardEffect 0x01 $wave 0x03
    $tBoard = $swTotal.ElapsedMilliseconds - $t0

    $t1 = $swTotal.ElapsedMilliseconds
    $kbBackHex = ConvertTo-LedHex $second 'kb'
    $kbSideHex = ConvertTo-LedHex $primary 'kb'
    $kbMsg = Set-KeyboardColour $kbBackHex $kbSideHex
    $tKb = $swTotal.ElapsedMilliseconds - $t1

    # 2. RAM via OpenRGB (all 8 LEDs = primary subject colour, preserving Chase Fade effect)
    $t2 = $swTotal.ElapsedMilliseconds
    $ramMsg = if ($NoRam) { 'skipped' } else { try { Set-RamColour $primary 'Chase Fade' } catch { "failed: $($_.Exception.Message)" } }
    $tRam = $swTotal.ElapsedMilliseconds - $t2

    Write-Log ("[{0}ms: board={1} kb={2} ram={3}]  primary #{4} -> RAM ({5}) + side #{6} | wave ({7}) + keys #{8} | kb ({9})  - {10}" -f `
        $swTotal.ElapsedMilliseconds, $tBoard, $tKb, $tRam, $primary, $ramMsg, $kbSideHex, ($wave -join ','), $kbBackHex, $kbMsg, ($titles -join ' + '))
} catch { Write-Log ("ERROR " + $_.Exception.Message); exit 1 } finally { [System.GC]::Collect() }
