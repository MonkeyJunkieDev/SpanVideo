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
param([string]$Package, [string]$Thumb, [string[]]$Colours, [switch]$NoRam, [string]$RequestFile, [switch]$Rebuild)
$swTotal = [Diagnostics.Stopwatch]::StartNew()
$Packages = @()
if ($RequestFile) { try { $Packages = @((Get-Content -LiteralPath $RequestFile -ErrorAction Stop) | ForEach-Object { $_.Trim() } | Where-Object { $_ }) } catch {} }
if ($Package) { $Packages += $Package }
# skip rapid duplicate triggers of the exact same wallpaper within 4 s (avoids double-firing from watcher + fallback timer)
if ($RequestFile -and $Packages) {
    $stamp = Join-Path $PSScriptRoot 'rgb-last.txt'
    $sig = ($Packages -join '|')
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

# Load pre-compiled HID helper (MLHid + Kick75Hid) in ~2 ms instead of compiling C# every sync
if (-not ('MLHid' -as [type])) {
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
# Compute main-monitor center & half-size on the 64x36 sample grid dynamically from spanvideo\layout.json
function Get-MainWeightRegion {
    $def = @{ cx = 43.5; cy = 19.0; rx = 21.0; ry = 10.0 }
    $layPath = Join-Path (Split-Path $here -Parent) 'spanvideo\layout.json'
    if (-not (Test-Path -LiteralPath $layPath)) { return $def }
    try {
        $lay = Get-Content -LiteralPath $layPath -Raw | ConvertFrom-Json
        $ms = @($lay.monitors)
        if (-not $ms.Count) { return $def }
        $x0 = ($ms | ForEach-Object { [double]$_.pixelX } | Measure-Object -Minimum).Minimum
        $y0 = ($ms | ForEach-Object { [double]$_.pixelY } | Measure-Object -Minimum).Minimum
        $x1 = ($ms | ForEach-Object { [double]$_.pixelX + [double]$_.resolutionX } | Measure-Object -Maximum).Maximum
        $y1 = ($ms | ForEach-Object { [double]$_.pixelY + [double]$_.resolutionY } | Measure-Object -Maximum).Maximum
        $vw = [Math]::Max(1.0, $x1 - $x0); $vh = [Math]::Max(1.0, $y1 - $y0)
        $prim = $ms | Where-Object { $_.pixelX -eq 0 -and $_.pixelY -eq 0 } | Select-Object -First 1
        if (-not $prim) { $prim = $ms | Where-Object { $_.primary } | Select-Object -First 1 }
        if (-not $prim) { $prim = $ms | Sort-Object { -([double]$_.resolutionX * [double]$_.resolutionY) } | Select-Object -First 1 }
        return @{
            cx = (([double]$prim.pixelX + [double]$prim.resolutionX / 2.0 - $x0) / $vw) * 64.0
            cy = (([double]$prim.pixelY + [double]$prim.resolutionY / 2.0 - $y0) / $vh) * 36.0
            rx = [Math]::Max(4.0, (([double]$prim.resolutionX / 2.0) / $vw) * 64.0)
            ry = [Math]::Max(4.0, (([double]$prim.resolutionY / 2.0) / $vh) * 36.0)
        }
    } catch { return $def }
}

function Get-WallpaperPalette([string[]]$paths) {
    Add-Type -AssemblyName System.Drawing
    $reg = Get-MainWeightRegion
    $bins = 36; $w = New-Object double[] $bins; $sr = New-Object double[] $bins; $sg = New-Object double[] $bins; $sb = New-Object double[] $bins
    foreach ($path in $paths) {
        $src = [System.Drawing.Bitmap]::FromFile($path)
        $bmp = New-Object System.Drawing.Bitmap 64, 36
        $g = [System.Drawing.Graphics]::FromImage($bmp); $g.DrawImage($src, 0, 0, 64, 36); $g.Dispose(); $src.Dispose()
        for ($y = 0; $y -lt 36; $y++) { for ($x = 0; $x -lt 64; $x++) {
            $c = $bmp.GetPixel($x, $y); $mx = [Math]::Max($c.R, [Math]::Max($c.G, $c.B)); $mn = [Math]::Min($c.R, [Math]::Min($c.G, $c.B))
            $v = $mx / 255.0; $s = if ($mx -gt 0) { ($mx - $mn) / $mx } else { 0 }
            if ($v -lt 0.2 -or $s -lt 0.15) { continue }
            $dx = ($x - $reg.cx) / $reg.rx; $dy = ($y - $reg.cy) / $reg.ry; $centre = 1 - 0.6 * [Math]::Min(1, [Math]::Sqrt($dx * $dx + $dy * $dy))
            $wt = $centre * (0.6 + 0.4 * $s)
            $i = [int][Math]::Floor($c.GetHue() / (360 / $bins)) % $bins
            $w[$i] += $wt; $sr[$i] += $c.R * $wt; $sg[$i] += $c.G * $wt; $sb[$i] += $c.B * $wt
        } }
        $bmp.Dispose()
    }
    $total = ($w | Measure-Object -Sum).Sum
    if ($total -le 0) { return @(@{ hex = 'ffffff'; share = 1.0 }) }
    $left = [double[]]$w.Clone(); $out = @()
    while ($out.Count -lt 4) {
        $top = 0; for ($i = 1; $i -lt $bins; $i++) { if ($left[$i] -gt $left[$top]) { $top = $i } }
        if ($left[$top] -le 0) { break }
        $cw = 0; $cr = 0; $cg = 0; $cb = 0
        foreach ($d in -2..2) { $j = ($top + $d + $bins) % $bins; if ($left[$j] -gt 0) { $cw += $w[$j]; $cr += $sr[$j]; $cg += $sg[$j]; $cb += $sb[$j]; $left[$j] = 0 } }
        $share = $cw / $total
        if ($out.Count -gt 0 -and $share -lt 0.06) { break }
        $out += @{ hex = (Format-LedColour ($cr / $cw) ($cg / $cw) ($cb / $cw)); share = [Math]::Round($share, 3) }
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

function Get-PackagePalette([string]$pkg, [switch]$Fresh) {
    $info = Get-Content (Join-Path $pkg 'LivelyInfo.json') -Raw | ConvertFrom-Json
    # hand-picked subject palette (rgb-palettes.json, by video file name) wins immediately without touching disk cache
    if (-not $Fresh) {
        $ov = Get-OverrideEntry $info.FileName
        if ($ov) { return @($ov.palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } }) }
    }
    $cacheFile = Join-Path $here 'rgb-colours.json'
    $cache = @{}
    try { (Get-Content $cacheFile -Raw -ErrorAction Stop | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cache[$_.Name] = $_.Value } } catch {}
    $video = Join-Path $pkg $info.FileName
    $size = try { (Get-Item -LiteralPath $video -ErrorAction Stop).Length } catch { 0 }
    $key = "{0}|{1}" -f $info.FileName, $size
    if (-not $Fresh -and $cache.ContainsKey($key) -and $cache[$key].palette) {
        return @($cache[$key].palette | ForEach-Object { @{ hex = $_.hex; share = [double]$_.share } })
    }
    $pal = $null
    if (Test-Path -LiteralPath $video) {
        try {
            $tmp = Join-Path $env:TEMP 'lively-rgb-frames'
            $pal = Get-WallpaperPalette (Get-VideoFrames $video $tmp)
            Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        } catch { Write-Log ("frame grab failed for {0}: {1}" -f $key, $_.Exception.Message) }
    }
    if (-not $pal -and $info.Thumbnail) { $pal = Get-WallpaperPalette @(Join-Path $pkg $info.Thumbnail) }
    if (-not $pal) { throw "no colours for $key" }
    $cache[$key] = [pscustomobject]@{ title = $info.Title; palette = @($pal | ForEach-Object { [pscustomobject]$_ }) }
    try { ([pscustomobject]$cache | ConvertTo-Json -Depth 5) | Set-Content $cacheFile -Encoding UTF8 } catch {}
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
    $h = $c.GetHue(); $s = [Math]::Min(0.98, [Math]::Max(0.45, $s0 * 1.15))
    $hh = $h / 60.0; $i = [Math]::Floor($hh) % 6; $f = $hh - [Math]::Floor($hh); $p = 1 - $s; $q = 1 - $s * $f; $t = 1 - $s * (1 - $f)
    $rgb = switch ($i) { 0 { 1, $t, $p } 1 { $q, 1, $p } 2 { $p, 1, $t } 3 { $p, $q, 1 } 4 { $t, $p, 1 } default { 1, $p, $q } }
    return ('{0:x2}{1:x2}{2:x2}' -f [int]($rgb[0] * 255), [int]($rgb[1] * 255), [int]($rgb[2] * 255))
}

# Per-channel LED calibration (linear LEDs vs sRGB screen colours):
#   board (MSI JARGB1 fans + JARGB3 AIO): 2.2 R/G/B (linear WS2812B LEDs)
#   ram   (G.Skill DDR5 ENE DRAM):        2.0 R, 2.4 G (stronger green LED), 2.0 B
#   kb    (NuPhy Kick75 via NuPhyIO):     1.0 R/G/B (firmware handles gamma; send true sRGB directly)
$LedGamma = @{ board = @(2.2, 2.2, 2.2); ram = @(2.0, 2.4, 2.0); kb = @(1.0, 1.0, 1.0) }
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
    if ($Rebuild) {
        Add-Type -AssemblyName System.Drawing
        $cfgFile = Join-Path (Split-Path $here -Parent) 'spanvideo\config.json'
        $libRoot = $null
        if (Test-Path -LiteralPath $cfgFile) { try { $libRoot = (Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json).library_dir } catch {} }
        if (-not $libRoot) { $libRoot = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Lively Wallpapers' }
        $lib = Join-Path $libRoot 'SaveData\wptmp'
        foreach ($d in Get-ChildItem $lib -Directory) {
            if (-not (Test-Path (Join-Path $d.FullName 'LivelyInfo.json'))) { continue }
            try { $pal = Get-PackagePalette $d.FullName -Fresh; Write-Log ("rebuild {0}: {1}" -f $d.Name, (($pal | ForEach-Object { '#{0} {1:p0}' -f $_.hex, $_.share }) -join ', ')) }
            catch { Write-Log ("rebuild {0} failed: {1}" -f $d.Name, $_.Exception.Message) }
        }
        exit 0
    }
    $titles = @()
    if ($Colours) { $pal = @($Colours | ForEach-Object { $_ -split ',' } | ForEach-Object { @{ hex = $_.Trim().TrimStart('#'); share = 1.0 } }) }
    elseif ($Thumb) { Add-Type -AssemblyName System.Drawing; $pal = Get-WallpaperPalette @($Thumb); $titles = @(Split-Path $Thumb -Leaf) }
    else {
        $screens = @(); $n = 0
        foreach ($pk in ($Packages | Select-Object -Unique)) {
            if (-not (Test-Path -LiteralPath (Join-Path $pk 'LivelyInfo.json'))) { continue }
            $inf = Get-Content (Join-Path $pk 'LivelyInfo.json') -Raw | ConvertFrom-Json
            $st = 5; $oe = Get-OverrideEntry $inf.FileName; if ($oe -and $oe.strength) { $st = [int]$oe.strength }
            $screens += [pscustomobject]@{ pal = @(Get-PackagePalette $pk); title = $inf.Title; strength = $st; n = $n++ }
        }
        if (-not $screens) { throw 'no wallpaper given' }
        $screens = @($screens | Sort-Object @{ e = { -$_.strength } }, @{ e = { $_.n } })
        foreach ($sc in $screens) { $titles += ('{0} ({1})' -f $sc.title, $sc.strength) }
        if ($screens.Count -eq 1) { $pal = @($screens[0].pal) } else { Add-Type -AssemblyName System.Drawing; $pal = Merge-Palettes $screens }
    }
    $hexes = @($pal | Where-Object { $_ -and ([string]$_.hex) -match '^[0-9a-fA-F]{6}$' } | ForEach-Object { ([string]$_.hex).ToLower() })
    if (-not $hexes) { throw 'palette came out empty' }

    $primary = $hexes[0]
    $secondaries = if ($hexes.Count -gt 1) { @($hexes[1..($hexes.Count - 1)]) } else { @($primary) }
    $second = [string]$secondaries[0]
    $third  = if ($secondaries.Count -gt 1) { [string]$secondaries[1] } else { $second }
    $fourth = if ($secondaries.Count -gt 2) { [string]$secondaries[2] } else { $second }
    $wave   = if ($secondaries.Count -ge 3) { @($second, $third, $fourth, $third) }
              elseif ($secondaries.Count -eq 2) { @($second, $third, $second, $third) }
              else { @($second, $second, $second, $second) }

    # 1. Instant USB HID updates FIRST: Fans + AIO (secondaries), then Keyboard (backlight = secondary, side = primary)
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

    Write-Log ("[{0}ms: board={1} kb={2} ram={3}]  primary #{4} -> RAM ({5}) + side #{6} | secondaries {7} -> wave + keys #{8} | kb ({9})  - {10}" -f `
        $swTotal.ElapsedMilliseconds, $tBoard, $tKb, $tRam, $primary, $ramMsg, $kbSideHex, (($secondaries | ForEach-Object { '#' + $_ }) -join ','), $kbBackHex, $kbMsg, ($titles -join ' + '))
} catch { Write-Log ("ERROR " + $_.Exception.Message); exit 1 }
