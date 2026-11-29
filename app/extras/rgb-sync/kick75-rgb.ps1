# NuPhy Kick75 IO backlight colour over USB (NuPhyIO protocol, recorded from drive.nuphy.io on 29 Nov 2026).
#   kick75-rgb.ps1 -Hex 2646ff [-Side ff99b0]   backlight colour (default "Time" effect 0x0e, brightness 100, speed 2)
#                                               and side light colour (his side effect 0, brightness 60)
# Uses pre-compiled RgbHid.dll (instant SetupAPI HID lookup, zero C# compile overhead). Wired USB only; exits 2 if absent.
param([Parameter(Mandatory)][string]$Hex, [string]$Side, [int]$Effect = 0x0e, [int]$Brightness = 100, [int]$Speed = 2, [int]$SideEffect = 0, [int]$SideBrightness = 60)
$ErrorActionPreference = 'Stop'

if (-not ('Kick75Hid' -as [type])) {
    $dll = Join-Path $PSScriptRoot 'RgbHid.dll'
    if (Test-Path -LiteralPath $dll) {
        [void][System.Reflection.Assembly]::LoadFrom($dll)
    } else {
        Add-Type @'
using System; using System.IO; using System.Threading.Tasks; using System.Runtime.InteropServices; using Microsoft.Win32.SafeHandles;
public static class Kick75Hid {
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
  static extern SafeFileHandle CreateFileW(string n, uint a, uint s, IntPtr sa, uint c, uint f, IntPtr t);
  public static string FindPath() { return null; }
  public static FileStream Open(string path) {
    var h = CreateFileW(path, 0xC0000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero);
    if (h.IsInvalid) throw new IOException("open failed, error " + Marshal.GetLastWin32Error());
    return new FileStream(h, FileAccess.ReadWrite, 65, false);
  }
  public static byte[] Xfer(FileStream fs, byte[] pkt, byte expectCmd, int ms) {
    var buf = new byte[65]; Array.Copy(pkt, 0, buf, 1, 64);
    fs.Write(buf, 0, 65); fs.Flush();
    var end = DateTime.UtcNow.AddMilliseconds(ms);
    while (DateTime.UtcNow < end) {
      var r = new byte[65];
      var t = Task.Run(() => fs.Read(r, 0, 65));
      var rem = end - DateTime.UtcNow;
      if (rem <= TimeSpan.Zero || !t.Wait(rem)) return null;
      if (r[1] == 0xAA && r[2] == expectCmd) { var o = new byte[64]; Array.Copy(r, 1, o, 0, 64); return o; }
    }
    return null;
  }
}
'@
    }
}

function New-Packet([byte]$cmd, [byte[]]$body) {
    $p = New-Object byte[] 64
    $p[0] = 0x55; $p[1] = $cmd
    [Array]::Copy($body, 0, $p, 4, $body.Length)
    $sum = 0; for ($i = 4; $i -lt 64; $i++) { $sum += $p[$i] }
    $p[3] = [byte]($sum -band 255)
    return , $p
}

$h = $Hex.TrimStart('#')
$r = [Convert]::ToByte($h.Substring(0, 2), 16); $g = [Convert]::ToByte($h.Substring(2, 2), 16); $b = [Convert]::ToByte($h.Substring(4, 2), 16)

$path = [Kick75Hid]::FindPath()
if (-not $path) {
    $dev = Get-PnpDevice -PresentOnly -Class HIDClass -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -like 'HID\VID_19F5&PID_1026&MI_03\*' } | Select-Object -First 1
    if (-not $dev) { 'kick75: not connected by USB'; exit 2 }
    $path = '\\?\' + ($dev.InstanceId -replace '\\', '#') + '#{4d1e55b2-f16f-11cf-88cb-001111000030}'
}

$fs = [Kick75Hid]::Open($path)
try {
    # handshake: 4 zero bytes + 56 random bytes; the reply's byte 4 is 0 XOR key
    $hs = New-Object byte[] 60; (New-Object Random).NextBytes($hs); for ($i = 0; $i -lt 4; $i++) { $hs[$i] = 0 }
    $rep = [Kick75Hid]::Xfer($fs, (New-Packet 0xEE $hs), 0xEE, 1200)
    if (-not $rep) { throw 'no handshake reply' }
    $key = $rep[4]
    if (($rep[8] -bxor $key) -ne $hs[4]) { throw 'handshake reply did not match' }

    $enc = { param([byte[]]$d) , [byte[]]($d | ForEach-Object { $_ -bxor $key }) }
    $colour = [byte[]](0x09, 0, 0, 0x01, $Effect, $Brightness, $Speed, 0, 0, 0, $r, $g, $b)
    $commit = [byte[]](0x01, 0x01, 0x00, 0x01, 0x64)
    $a1 = [Kick75Hid]::Xfer($fs, (New-Packet 0xD6 (& $enc $colour)), 0xD6, 800)
    $a2 = [Kick75Hid]::Xfer($fs, (New-Packet 0xD6 (& $enc $commit)), 0xD6, 800)
    $sideMsg = ''
    if ($Side) {
        $sh = $Side.TrimStart('#'); $sr = [Convert]::ToByte($sh.Substring(0, 2), 16); $sg = [Convert]::ToByte($sh.Substring(2, 2), 16); $sb = [Convert]::ToByte($sh.Substring(4, 2), 16)
        $sideCol = [byte[]](0x08, 0x09, 0, 0x01, $SideEffect, $SideBrightness, 2, 0, 0, $sr, $sg, $sb)
        $sideCommit = [byte[]](0x01, 0x0a, 0x00, 0x01, $SideBrightness)
        $s1 = [Kick75Hid]::Xfer($fs, (New-Packet 0xD6 (& $enc $sideCol)), 0xD6, 800)
        $s2 = [Kick75Hid]::Xfer($fs, (New-Packet 0xD6 (& $enc $sideCommit)), 0xD6, 800)
        $sideMsg = ", side #{0} acks {1}/{2}" -f $sh, [bool]$s1, [bool]$s2
    }
    "kick75: #{0} sent (key 0x{1:x2}, acks {2}/{3}{4})" -f $h, $key, [bool]$a1, [bool]$a2, $sideMsg
} finally { $fs.Dispose() }
