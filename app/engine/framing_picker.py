#!/usr/bin/env python3
"""
SpanWallpaper Studio (stdlib-only, zero dependencies).
Unified local web UI for framing static photo & video wallpapers, managing AI gap-fill backdrops,
calibrating multi-monitor layouts, and rendering to Windows Span / Lively Wallpaper.
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aifill
import spanvideo as sv
import video_engine as ve

SUITE_DIR = os.path.dirname(HERE)
RGB_DIR = os.path.join(SUITE_DIR, "rgb")

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".m4v")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
META_CACHE = {}
PHOTO_META_CACHE = {}


def get_dirs():
    cfg = sv.load_config()
    return cfg["library_dir"], cfg["videos_originals_dir"], cfg["videos_spanned_dir"], cfg["archive_dir"]


def get_static_dir():
    cfg = sv.load_config()
    sdir = (cfg.get("static_photos_dir") or "").strip()
    if sdir and os.path.isdir(sdir):
        return sdir
    return cfg["photos_originals_dir"]


def get_videos_dir():
    cfg = sv.load_config()
    vdir = (cfg.get("videos_dir") or "").strip()
    if vdir and os.path.isdir(vdir):
        return vdir
    return cfg["videos_originals_dir"]


def is_default_photos_dir(folder):
    orig = sv.load_config().get("photos_originals_dir") or ""
    if not folder or not orig:
        return True
    return os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(orig))


def is_lively_videos_dir(folder):
    orig_dir = sv.load_config().get("videos_originals_dir") or ""
    if not folder or not orig_dir:
        return True
    return os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(orig_dir))


def video_output_dir(folder=None):
    fdir = (folder or get_videos_dir()).strip()
    if is_lively_videos_dir(fdir):
        return sv.load_config()["videos_spanned_dir"]
    return os.path.join(fdir, "Spanned")


def video_framing_path(folder=None):
    fdir = (folder or get_videos_dir()).strip()
    return os.path.join(video_output_dir(fdir), "framing.json")


def static_spanned_dir(folder):
    if not folder:
        return ""
    if is_default_photos_dir(folder):
        return sv.load_config()["photos_spanned_dir"]
    return os.path.join(folder, "Spanned")


def static_framing_path(folder):
    sp = static_spanned_dir(folder)
    return os.path.join(sp, "framing-static.json") if sp else ""


def load_static_framing(folder):
    fp = static_framing_path(folder)
    if not fp:
        return {}
    try:
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_static_framing(folder, data):
    sp = static_spanned_dir(folder)
    if not sp:
        return
    os.makedirs(sp, exist_ok=True)
    with open(static_framing_path(folder), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def static_render_state_path(folder):
    sp = static_spanned_dir(folder)
    return os.path.join(sp, ".render-state.json") if sp else ""


def load_static_render_state(folder):
    rp = static_render_state_path(folder)
    if not rp:
        return {}
    try:
        with open(rp, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_static_render_state(folder, state):
    sp = static_spanned_dir(folder)
    rp = static_render_state_path(folder)
    if not sp or not rp:
        return
    os.makedirs(sp, exist_ok=True)
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
        f.write("\n")


def _static_sig(src_path, entry):
    try:
        st = os.stat(src_path)
        mtime_ns, size = st.st_mtime_ns, st.st_size
    except OSError:
        mtime_ns, size = 0, 0
    return {
        "mode": (entry or {}).get("fill", "plain"),
        "main_window": (entry or {}).get("main_window", "") if entry else "",
        "mtime_ns": mtime_ns,
        "size": size,
    }


def _is_static_stale(folder, name, src_path, rend_path, fr, rstate):
    if not rend_path:
        return True
    sig = _static_sig(src_path, fr.get(name))
    if name in rstate:
        return rstate[name] != sig
    try:
        rmt = os.path.getmtime(rend_path)
        fp = static_framing_path(folder)
        if fp and os.path.isfile(fp) and rmt < os.path.getmtime(fp):
            return True
        if os.path.isfile(src_path) and rmt < os.path.getmtime(src_path):
            return True
    except OSError:
        return True
    return False


def find_static_photo(folder, name):
    if not folder or not os.path.isdir(folder) or not name:
        return None
    try:
        for fn in os.listdir(folder):
            full = os.path.join(folder, fn)
            if not os.path.isfile(full):
                continue
            base, ext = os.path.splitext(fn)
            if base == name and ext.lower() in IMAGE_EXTS:
                return full
    except OSError:
        pass
    return None


def find_rendered_static_photo(folder, name):
    sp = static_spanned_dir(folder)
    if not sp or not os.path.isdir(sp):
        return None
    for ext in (".jpg", ".jpeg", ".png"):
        p = os.path.join(sp, f"{name}_span{ext}")
        if os.path.isfile(p):
            return p
    return None


def list_static_photos(folder):
    items = []
    if not folder or not os.path.isdir(folder):
        return items
    fr = load_static_framing(folder)
    rstate = load_static_render_state(folder)
    try:
        entries = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return items
    for fn in entries:
        if fn.startswith("."):
            continue
        full = os.path.join(folder, fn)
        if not os.path.isfile(full):
            continue
        base, ext = os.path.splitext(fn)
        if ext.lower() not in IMAGE_EXTS:
            continue
        rend = find_rendered_static_photo(folder, base)
        stale = _is_static_stale(folder, base, full, rend, fr, rstate)
        items.append({
            "name": base,
            "file": fn,
            "path": full,
            "rendered": rend is not None,
            "stale": stale,
            "rendered_file": os.path.basename(rend) if rend else "",
            "framing": fr.get(base),
        })
    return items


def get_photo_meta(folder, name):
    p = find_static_photo(folder, name)
    if not p:
        return None
    try:
        st = os.stat(p)
        sig = (p, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (p, 0, 0)
    cached = PHOTO_META_CACHE.get(p)
    if cached and cached.get("sig") == sig:
        return cached
    vw, vh, _fps, _dur = sv.probe(p)
    meta = {"path": p, "vw": vw, "vh": vh, "sig": sig}
    PHOTO_META_CACHE[p] = meta
    return meta


def browse_folder_dialog(initial_dir=""):
    init_escaped = (initial_dir or "").replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description = 'Select your static wallpapers folder'; "
        "$d.ShowNewFolderButton = $true; "
        f"$init = '{init_escaped}'; "
        "if ($init -and (Test-Path -LiteralPath $init)) { $d.SelectedPath = $init }; "
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
    )
    r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True)
    if r.returncode != 0:
        return ""
    return (r.stdout or "").strip()


def apply_windows_span_wallpaper(image_path, position=5):
    esc = image_path.replace("'", "''")
    ps = (
        f"$p = '{esc}'; "
        "if (-not (Test-Path -LiteralPath $p)) { throw 'Image file not found' }; "
        "Add-Type -TypeDefinition @'\n"
        "using System;\n"
        "using System.Runtime.InteropServices;\n"
        "[ComImport, Guid(\"B92B56A9-8B55-4E14-9A89-0199BBB6F93B\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]\n"
        "public interface IDesktopWallpaper {\n"
        "    void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID, [MarshalAs(UnmanagedType.LPWStr)] string wallpaper);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetMonitorDevicePathAt(uint monitorIndex);\n"
        "    uint GetMonitorDevicePathCount();\n"
        "    void GetMonitorRECT([MarshalAs(UnmanagedType.LPWStr)] string monitorID, out RECT displayRect);\n"
        "    void SetBackgroundColor(uint color);\n"
        "    uint GetBackgroundColor();\n"
        "    void SetPosition(int position);\n"
        "    int GetPosition();\n"
        "    void SetSlideshow(IntPtr items);\n"
        "    IntPtr GetSlideshow();\n"
        "    void SetSlideshowOptions(uint options, uint slideshowTick);\n"
        "    void GetSlideshowOptions(out uint options, out uint slideshowTick);\n"
        "    void AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitorID, int direction);\n"
        "    int GetStatus();\n"
        "    void Enable([MarshalAs(UnmanagedType.Bool)] bool enable);\n"
        "}\n"
        "[StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }\n"
        "public static class WinSpanApply {\n"
        "    [DllImport(\"user32.dll\", CharSet = CharSet.Unicode, SetLastError = true)]\n"
        "    public static extern bool SystemParametersInfoW(uint uiAction, uint uiParam, string pvParam, uint fWinIni);\n"
        "    public static void Apply(string path, int pos) {\n"
        "        try {\n"
        "            var t = Type.GetTypeFromCLSID(new Guid(\"C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD\"));\n"
        "            var dw = (IDesktopWallpaper)Activator.CreateInstance(t);\n"
        "            dw.Enable(true);\n"
        "            dw.SetPosition(pos);\n"
        "            dw.SetWallpaper(null, path);\n"
        "        } catch (Exception ex) {\n"
        "            if (!SystemParametersInfoW(0x0014, 0, path, 3)) {\n"
        "                throw new Exception(\"IDesktopWallpaper & SystemParametersInfoW failed: \" + ex.Message);\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
        "'@; "
        f"[WinSpanApply]::Apply($p, {int(position)})"
    )
    b64 = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-EncodedCommand", b64], capture_output=True, text=True)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout)[-300:]
    return True, "Applied as Windows Span wallpaper."


def apply_windows_span_slideshow(folder_path, default_tick_ms=60000, tick_ms=None, shuffle=None, position=5):
    esc = folder_path.replace("'", "''")
    t_arg = -1 if tick_ms is None else max(10000, int(tick_ms))
    s_arg = -1 if shuffle is None else (1 if shuffle else 0)
    ps = (
        f"$p = '{esc}'; "
        "if (-not (Test-Path -LiteralPath $p -PathType Container)) { throw 'Slideshow folder not found' }; "
        "Add-Type -TypeDefinition @'\n"
        "using System;\n"
        "using System.Runtime.InteropServices;\n"
        "[ComImport, Guid(\"B92B56A9-8B55-4E14-9A89-0199BBB6F93B\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]\n"
        "public interface IDesktopWallpaper {\n"
        "    void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID, [MarshalAs(UnmanagedType.LPWStr)] string wallpaper);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetMonitorDevicePathAt(uint monitorIndex);\n"
        "    uint GetMonitorDevicePathCount();\n"
        "    void GetMonitorRECT([MarshalAs(UnmanagedType.LPWStr)] string monitorID, out RECT displayRect);\n"
        "    void SetBackgroundColor(uint color);\n"
        "    uint GetBackgroundColor();\n"
        "    void SetPosition(int position);\n"
        "    int GetPosition();\n"
        "    void SetSlideshow(IntPtr items);\n"
        "    IntPtr GetSlideshow();\n"
        "    void SetSlideshowOptions(int options, uint slideshowTick);\n"
        "    void GetSlideshowOptions(out int options, out uint slideshowTick);\n"
        "    void AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitorID, int direction);\n"
        "    int GetStatus();\n"
        "    void Enable([MarshalAs(UnmanagedType.Bool)] bool enable);\n"
        "}\n"
        "[StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }\n"
        "public static class WinSpanSlideshow {\n"
        "    [DllImport(\"shell32.dll\", CharSet = CharSet.Unicode, PreserveSig = false)]\n"
        "    public static extern void SHCreateItemFromParsingName(string pszPath, IntPtr pbc, ref Guid riid, out IntPtr ppv);\n"
        "    [DllImport(\"shell32.dll\", PreserveSig = false)]\n"
        "    public static extern void SHCreateShellItemArrayFromShellItem(IntPtr psi, ref Guid riid, out IntPtr ppv);\n"
        "    public static void Apply(string folderPath, uint defaultTickMs, int explicitTickMs, int explicitShuffle, int pos) {\n"
        "        var dw = (IDesktopWallpaper)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid(\"C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD\")));\n"
        "        int opts = 1; uint tick = defaultTickMs;\n"
        "        try {\n"
        "            int curOpts; uint curTick;\n"
        "            dw.GetSlideshowOptions(out curOpts, out curTick);\n"
        "            if (curTick >= 10000) tick = curTick;\n"
        "            opts = (curOpts | 1);\n"
        "        } catch { opts = 1; tick = defaultTickMs; }\n"
        "        if (explicitTickMs >= 10000) tick = (uint)explicitTickMs;\n"
        "        if (explicitShuffle == 1) opts = 1;\n"
        "        else if (explicitShuffle == 0) opts = 0;\n"
        "        dw.Enable(true);\n"
        "        dw.SetPosition(pos);\n"
        "        Guid iidItem = new Guid(\"43826d1e-e718-42ee-bc55-a1e261c37bfe\");\n"
        "        Guid iidArr  = new Guid(\"B63EA76D-1F85-456F-A19C-48159EFA858B\");\n"
        "        IntPtr itemPtr, arrPtr;\n"
        "        SHCreateItemFromParsingName(folderPath, IntPtr.Zero, ref iidItem, out itemPtr);\n"
        "        try {\n"
        "            SHCreateShellItemArrayFromShellItem(itemPtr, ref iidArr, out arrPtr);\n"
        "            try {\n"
        "                dw.SetSlideshow(arrPtr);\n"
        "            } finally {\n"
        "                Marshal.Release(arrPtr);\n"
        "            }\n"
        "        } finally {\n"
        "            Marshal.Release(itemPtr);\n"
        "        }\n"
        "        dw.SetSlideshowOptions(opts, tick);\n"
        "        for (int i = 0; i < 8; i++) {\n"
        "            try { dw.AdvanceSlideshow(null, 0); break; }\n"
        "            catch { if (i == 7) throw; System.Threading.Thread.Sleep(250); }\n"
        "        }\n"
        "    }\n"
        "}\n"
        "'@; "
        f"[WinSpanSlideshow]::Apply($p, {int(default_tick_ms)}, {t_arg}, {s_arg}, {int(position)})"
    )
    b64 = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-EncodedCommand", b64], capture_output=True, text=True)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout)[-300:]
    return True, "Applied folder as Windows slideshow."


def get_cached_wallpaper_name():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            raw, _ = winreg.QueryValueEx(k, "TranscodedImageCache")
        if isinstance(raw, (bytes, bytearray)) and len(raw) > 24:
            p = raw[24:].decode("utf-16le", errors="ignore").split("\x00", 1)[0].strip()
            if p:
                return os.path.basename(p)
    except Exception:
        pass
    return ""


def get_active_windows_wallpaper():
    ps = (
        "Add-Type -TypeDefinition @'\n"
        "using System;\n"
        "using System.Runtime.InteropServices;\n"
        "[ComImport, Guid(\"B92B56A9-8B55-4E14-9A89-0199BBB6F93B\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]\n"
        "public interface IDesktopWallpaper {\n"
        "    void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID, [MarshalAs(UnmanagedType.LPWStr)] string wallpaper);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitorID);\n"
        "    [return: MarshalAs(UnmanagedType.LPWStr)] string GetMonitorDevicePathAt(uint monitorIndex);\n"
        "    uint GetMonitorDevicePathCount();\n"
        "    void GetMonitorRECT([MarshalAs(UnmanagedType.LPWStr)] string monitorID, out IntPtr displayRect);\n"
        "    void SetBackgroundColor(uint color);\n"
        "    uint GetBackgroundColor();\n"
        "    void SetPosition(int position);\n"
        "    int GetPosition();\n"
        "    void SetSlideshow(IntPtr items);\n"
        "    IntPtr GetSlideshow();\n"
        "    void SetSlideshowOptions(int options, uint slideshowTick);\n"
        "    void GetSlideshowOptions(out int options, out uint slideshowTick);\n"
        "    void AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitorID, int direction);\n"
        "    int GetStatus();\n"
        "    void Enable([MarshalAs(UnmanagedType.Bool)] bool enable);\n"
        "}\n"
        "public static class WinWpQuery {\n"
        "    public static string Current() {\n"
        "        try {\n"
        "            var dw = (IDesktopWallpaper)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid(\"C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD\")));\n"
        "            return dw.GetWallpaper(dw.GetMonitorDevicePathAt(0)) ?? \"\";\n"
        "        } catch { return \"\"; }\n"
        "    }\n"
        "}\n"
        "'@; "
        "[WinWpQuery]::Current()"
    )
    b64 = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-EncodedCommand", b64], capture_output=True, text=True)
    if r.returncode != 0:
        return ""
    return (r.stdout or "").strip()


def clean_unused_static_renders(folder):
    out_dir = static_spanned_dir(folder)
    if not out_dir or not os.path.isdir(out_dir):
        return 0, ""
    raw_active = get_active_windows_wallpaper()
    active_norm = os.path.normcase(os.path.abspath(raw_active)) if raw_active else ""
    rstate = load_static_render_state(folder)
    removed = 0
    kept_name = ""
    for fn in list(os.listdir(out_dir)):
        base, ext = os.path.splitext(fn)
        if ext.lower() not in IMAGE_EXTS or not base.endswith("_span"):
            continue
        full = os.path.normcase(os.path.abspath(os.path.join(out_dir, fn)))
        if active_norm and full == active_norm:
            kept_name = fn
            continue
        try:
            os.remove(os.path.join(out_dir, fn))
            stem = base[:-5]
            rstate.pop(stem, None)
            removed += 1
        except OSError:
            pass
    save_static_render_state(folder, rstate)
    return removed, kept_name


def load_framing(folder=None):
    fp = video_framing_path(folder)
    try:
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_framing(data, folder=None):
    fp = video_framing_path(folder)
    out_dir = os.path.dirname(fp)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def load_kit():
    kp = os.path.join(sv.AIDIR, "kit.json")
    try:
        with open(kp, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def find_video_path(name, folder=None):
    orig_dir = (folder or get_videos_dir()).strip()
    if not orig_dir or not os.path.isdir(orig_dir):
        return None
    for ext in VIDEO_EXTS:
        p = os.path.join(orig_dir, name + ext)
        if os.path.isfile(p):
            return p
    return None


def find_ai_file(name, kind="filled"):
    if kind == "extend":
        p = os.path.join(sv.AIDIR, name + "_extend.png")
        return p if os.path.isfile(p) else None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        p = os.path.join(sv.AIDIR, name + "_filled" + ext)
        if os.path.isfile(p):
            return p
    return None


def list_originals(folder=None):
    items = []
    fdir = (folder or get_videos_dir()).strip()
    span_dir = video_output_dir(fdir)
    if not fdir or not os.path.isdir(fdir):
        return items
    fr = load_framing(fdir)
    for fn in sorted(os.listdir(fdir), key=str.lower):
        base, ext = os.path.splitext(fn)
        if ext.lower() not in VIDEO_EXTS:
            continue
        rendered = bool(span_dir and os.path.isfile(os.path.join(span_dir, base + "_span.mp4")))
        has_ai = sv.ai_backdrop(base) is not None
        has_extend = find_ai_file(base, "extend") is not None
        items.append({
            "name": base,
            "file": fn,
            "path": os.path.join(fdir, fn),
            "rendered": rendered,
            "has_ai": has_ai,
            "has_extend": has_extend,
            "framing": fr.get(base),
        })
    return items


def get_video_meta(name, folder=None):
    p = find_video_path(name, folder)
    if not p:
        return None
    cached = META_CACHE.get(p)
    if cached and os.path.isfile(cached["path"]):
        return cached
    vw, vh, fps, dur = sv.probe(p)
    meta = {"path": p, "vw": vw, "vh": vh, "fps": fps, "dur": dur}
    META_CACHE[p] = meta
    return meta


def render_custom_video(src_path, out_path, mode="plain", mwin=""):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    stem = os.path.splitext(os.path.basename(src_path))[0]
    fd, tmp_path = tempfile.mkstemp(prefix="spanvid_", suffix=".mp4")
    os.close(fd)
    try:
        cmd = [
            sys.executable, os.path.join(HERE, "spanvideo.py"),
            "render", src_path, "--out", tmp_path, "--no-framing",
        ]
        if mode and mode != "plain":
            fill = (sv.ai_backdrop(stem) or "mirror") if mode == "ai" else mode
            cmd += ["--fill", fill]
            if mwin:
                cmd += ["--main-window", str(mwin)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            return r.returncode, (r.stderr or r.stdout)[-400:]
        shutil.copy2(tmp_path, out_path)
        return 0, ""
    finally:
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def load_rgb_config():
    p = os.path.join(RGB_DIR, "rgb-config.json")
    cfg = {"pastel_strength": 0.4, "fallback_hex": "aa60ff"}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            cfg.update(d)
    except (OSError, ValueError):
        pass
    return cfg


def save_rgb_config(patch):
    cfg = load_rgb_config()
    if "pastel_strength" in patch:
        cfg["pastel_strength"] = round(min(1.0, max(0.0, float(patch["pastel_strength"]))), 3)
    if "fallback_hex" in patch:
        hx = str(patch["fallback_hex"]).strip().lstrip("#").lower()
        if len(hx) == 6 and all(c in "0123456789abcdef" for c in hx):
            cfg["fallback_hex"] = hx
    os.makedirs(RGB_DIR, exist_ok=True)
    with open(os.path.join(RGB_DIR, "rgb-config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    return cfg


def load_rgb_palettes():
    p = os.path.join(RGB_DIR, "rgb-palettes.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_rgb_palettes(data):
    os.makedirs(RGB_DIR, exist_ok=True)
    with open(os.path.join(RGB_DIR, "rgb-palettes.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def find_rgb_override(name):
    if not name:
        return None
    want = os.path.splitext(os.path.basename(name))[0].lower()
    if want.endswith("_span"):
        want = want[:-5]
    pals = load_rgb_palettes()
    for k, v in pals.items():
        kn = os.path.splitext(os.path.basename(k))[0].lower()
        if kn.endswith("_span"):
            kn = kn[:-5]
        if kn == want:
            return k, v
    return None


def preview_rgb_for_file(path):
    ps1 = os.path.join(RGB_DIR, "rgb-sync.ps1")
    if not os.path.isfile(ps1) or not path or not os.path.isfile(path):
        return {"ok": False, "error": "File or rgb-sync.ps1 not found"}
    r = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, "-Thumb", path, "-PreviewOnly"],
        capture_output=True, text=True, creationflags=0x08000000,
    )
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or r.stdout)[-300:]}
    try:
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        return {"ok": False, "error": str(e)}


def trigger_rgb_hardware_sync(media_path=""):
    if media_path and os.path.isfile(media_path):
        ve.trigger_rgb_sync(media_path, int(ve.load_state().get("photo_fit", 5)))
        return True, "Triggered RGB sync for active media."
    r = subprocess.run(["schtasks.exe", "/run", "/tn", "Lively RGB sync"], capture_output=True, text=True, creationflags=0x08000000)
    if r.returncode == 0:
        return True, "Triggered RGB sync."
    return False, (r.stderr or r.stdout)[-200:]


def enrich_layout():
    if not os.path.isfile(sv.DEFAULT_LAYOUT):
        try:
            ns = argparse.Namespace(diagonal=["27"], gap_mm=0.0, layout=sv.DEFAULT_LAYOUT)
            sv.cmd_detect(ns)
        except Exception:
            return {"monitors": [], "mainName": "", "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}
    lay = sv.load_layout(sv.DEFAULT_LAYOUT)
    out = []
    for m in lay["monitors"]:
        pw, ph = sv.phys_size(m)
        e = dict(m)
        e["physW"] = pw
        e["physH"] = ph
        e["ppi"] = round(sv.ppi(m), 1)
        out.append(e)
    mm = sv.main_monitor(lay)
    bx, by, bw, bh = sv.phys_bbox(lay)
    return {
        "monitors": out,
        "mainName": mm["name"],
        "bbox": {"x": bx, "y": by, "w": bw, "h": bh},
    }


EDITOR_ONLY_BLOCKED = {
    "/api/photos/apply",
    "/api/photos/apply-slideshow",
    "/api/playback/photo-slideshow",
    "/api/playback/video-start",
    "/api/playback/video-control",
    "/api/playback/screensaver",
    "/api/rgb/sync-now",
    "/api/rgb/config",
    "/api/rgb/override",
}


def is_editor_only():
    return bool(sv.load_config().get("editor_only_mode", False))


def public_config():
    cfg = sv.load_config()
    return {
        "library_dir": cfg["library_dir"],
        "photos_originals_dir": cfg["photos_originals_dir"],
        "photos_spanned_dir": cfg["photos_spanned_dir"],
        "videos_originals_dir": cfg["videos_originals_dir"],
        "videos_spanned_dir": cfg["videos_spanned_dir"],
        "videos_dir": get_videos_dir(),
        "static_photos_dir": get_static_dir(),
        "last_view": cfg.get("last_view", "photos"),
        "editor_only_mode": bool(cfg.get("editor_only_mode", False)),
        "ai_provider": cfg.get("ai_provider", "none"),
        "ai_model": cfg.get("ai_model", ""),
        "has_api_key": bool(cfg.get("ai_api_key")),
        "default_models": aifill.DEFAULT_MODELS,
    }


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SpanWallpaper Studio</title>
<style>
  :root {
    --bg: #0f1117; --panel: #171a23; --card: #1e2230; --border: #2c3245;
    --text: #e6e9f2; --muted: #9aa3b8; --accent: #4c8dff; --ok: #2ecc71; --warn: #f5a623; --err: #ff5c6c;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: "Segoe UI", system-ui, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { display: flex; align-items: center; justify-content: space-between; padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); gap: 16px; }
  .brand { display: flex; align-items: center; gap: 14px; }
  header h1 { font-size: 15px; margin: 0; font-weight: 600; letter-spacing: 0.2px; white-space: nowrap; }
  .tabs { display: flex; gap: 6px; }
  .tab { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 6px 12px; border-radius: 6px; font-size: 13px; cursor: pointer; }
  .tab.active { background: #263659; border-color: #3f63a8; color: #fff; font-weight: 600; }
  .layout { flex: 1; display: flex; min-height: 0; }
  aside { width: 290px; background: var(--panel); border-right: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }
  .search { padding: 10px; border-bottom: 1px solid var(--border); display: grid; gap: 8px; }
  .view-switch { display: none; }
  .folder-bar { display: flex; align-items: center; gap: 8px; padding: 8px 16px; background: #141822; border-bottom: 1px solid var(--border); font-size: 12px; flex-wrap: wrap; }
  .folder-bar input { flex: 1; min-width: 240px; font-size: 12px; padding: 5px 9px; }
  .search input { width: 100%; padding: 7px 10px; border-radius: 6px; border: 1px solid var(--border); background: var(--bg); color: var(--text); font-size: 13px; }
  .list { flex: 1; overflow-y: auto; padding: 6px; }
  .item { padding: 8px 10px; border-radius: 6px; cursor: pointer; display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 13px; margin-bottom: 2px; }
  .item:hover { background: var(--card); }
  .item.active { background: #263659; border: 1px solid #3f63a8; }
  .item .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badges { display: flex; gap: 4px; flex-shrink: 0; }
  .badge { font-size: 10px; padding: 2px 6px; border-radius: 99px; font-weight: 600; text-transform: uppercase; }
  .b-new { background: #262a36; color: var(--muted); }
  .b-stale { background: #4a3512; color: var(--warn); }
  .b-ai { background: #2b2152; color: #b99cff; }
  .b-fr { background: #193a2b; color: var(--ok); }
  .b-pl { background: #262a36; color: var(--muted); }
  main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .tab-pane { display: none; flex: 1; flex-direction: column; min-height: 0; }
  .tab-pane.active { display: flex; }
  .toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); font-size: 13px; }
  .ctrl { display: flex; align-items: center; gap: 6px; }
  .ctrl label { color: var(--muted); font-size: 12px; }
  select, button, input[type=text], input[type=password], input[type=number], textarea {
    background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; font-size: 13px;
  }
  button { cursor: pointer; }
  button:hover { border-color: #4f5b7d; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  button.primary:hover { filter: brightness(1.08); }
  button.good { background: #1f7a4c; border-color: #289960; color: #fff; font-weight: 600; }
  button.danger { background: #3b1c24; border-color: #6b2b3a; color: #ff9aa5; }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input[type=range] { accent-color: var(--accent); cursor: pointer; }
  .stage { flex: 1; display: grid; grid-template-columns: 1fr 1fr; gap: 12px; padding: 12px 16px; min-height: 0; }
  .pane { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .pane-head { padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; }
  .canvas-wrap { flex: 1; position: relative; display: flex; align-items: center; justify-content: center; padding: 10px; min-height: 0; background: #090b0f; }
  canvas { max-width: 100%; max-height: 100%; display: block; }
  #srcCanvas { cursor: grab; }
  #srcCanvas:active { cursor: grabbing; }
  .scroll-page { flex: 1; overflow-y: auto; padding: 16px; display: grid; gap: 16px; align-content: start; }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; display: grid; gap: 12px; }
  .card h2 { margin: 0; font-size: 15px; font-weight: 600; }
  .card p { margin: 0; font-size: 13px; color: var(--muted); line-height: 1.45; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  .img-box { background: #090b0f; border: 1px solid var(--border); border-radius: 6px; padding: 8px; min-height: 180px; display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 8px; }
  .img-box img { max-width: 100%; max-height: 260px; border-radius: 4px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }
  .status { padding: 8px 16px; background: var(--panel); border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .warn-pill { color: var(--warn); font-weight: 600; }
  .ok-pill { color: var(--ok); font-weight: 600; }
  .err-pill { color: var(--err); font-weight: 600; }
  .swatch { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 6px; background: var(--card); border: 1px solid var(--border); font-size: 12px; }
  .swatch-dot { width: 18px; height: 18px; border-radius: 4px; border: 1px solid rgba(255,255,255,0.25); }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>SpanWallpaper Studio <span id="editorOnlyBadge" class="badge b-fr" style="display:none;vertical-align:middle;margin-left:6px;">Editor-Only Mode</span></h1>
    <div class="tabs">
      <button class="tab active" data-tab="photos" onclick="switchTopTab('photos', this)">Photos (Static)</button>
      <button class="tab" data-tab="videos" onclick="switchTopTab('videos', this)">Videos</button>
      <button class="tab" data-tab="desktop" onclick="switchTab('desktop', this)">Desktop &amp; Screensaver</button>
      <button class="tab" data-tab="rgb" onclick="switchTab('rgb', this)">RGB Lighting</button>
      <button class="tab" data-tab="aifill" onclick="switchTab('aifill', this)">AI Backdrops</button>
      <button class="tab" data-tab="monitors" onclick="switchTab('monitors', this)">Monitors &amp; Calibration</button>
      <button class="tab" data-tab="guide" onclick="switchTab('guide', this)">How to Use</button>
    </div>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;">
    <button onclick="refreshAll()">Refresh</button>
    <button class="danger" onclick="shutdownApp()">Close</button>
  </div>
</header>
<div class="layout">
  <aside>
    <div class="search">
      <input id="q" placeholder="Filter wallpapers..." oninput="renderList()">
    </div>
    <div class="list" id="list"></div>
  </aside>
  <main>
    <!-- TAB 1: FRAMING & LIBRARY -->
    <section id="tab-framing" class="tab-pane active">
      <div class="folder-bar" id="folderBar">
        <label id="folderBarLabel" style="color:var(--muted);font-weight:600;">Photos Folder</label>
        <input id="folderInput" type="text" placeholder="Paste folder path or click Browse...">
        <button onclick="setFolderFromInput()">Load</button>
        <button onclick="browseActiveFolder()">Browse...</button>
        <button onclick="openFolder('active_source')" title="Open current source wallpaper folder">Open Source</button>
        <button id="btnOpenOut" onclick="openFolder('active_out')" title="Open rendered Spanned output folder">Open Spanned</button>
        <button id="btnResetDefaultPhotos" style="display:none" onclick="resetDefaultPhotosFolder()" title="Switch back to WallpaperSuite default photos folder">Use Default Photos</button>
        <button id="btnResetLively" style="display:none" onclick="resetLivelyFolder()" title="Switch back to WallpaperSuite default videos folder">Use Default Videos</button>
        <button id="btnCleanPhotos" onclick="cleanUnusedPhotos()" title="Delete unused *_span files from Spanned\ while keeping all saved framings and the active desktop wallpaper">Clean Unused Renders</button>
        <button id="btnWinBg" onclick="openFolder('win_bg')" title="Open Windows Background settings">Windows Settings</button>
      </div>
      <div class="toolbar">
        <div class="ctrl">
          <label>Mode</label>
          <select id="mode" onchange="onModeChange()">
            <option value="plain">Plain physical span</option>
            <option value="mirror">Custom frame + Mirror fill</option>
            <option value="fade">Custom frame + Dark fade</option>
            <option value="blur">Custom frame + Soft blur</option>
            <option value="black">Custom frame + Black</option>
            <option value="ai">Custom frame + AI backdrop</option>
          </select>
        </div>
        <div class="ctrl">
          <label>Zoom <span id="zoomVal">0.56</span></label>
          <input id="zoom" type="range" min="0.35" max="0.95" step="0.005" value="0.563" oninput="onZoom(this.value)">
        </div>
        <div class="ctrl" id="timeCtrl">
          <label>Time <span id="timeVal">3.0s</span></label>
          <input id="time" type="range" min="0" max="15" step="0.5" value="3" onchange="loadFrame()">
        </div>
        <div style="flex:1"></div>
        <button id="btnFillBoth" style="display:none" onclick="fillBothPhoto()" title="Crop cleanly to fill both monitors with no black bars">Fill Both</button>
        <button id="btnFitWhole" style="display:none" onclick="fitWholePhoto()" title="Fit the entire photo inside your screens with black fill">Fit Whole</button>
        <button onclick="resetCenter()">Center</button>
        <button class="primary" id="btnSave" onclick="saveCurrent(false)" title="Save crop/position metadata only — no image/video duplicate created">Save Framing</button>
        <button class="good" id="btnRender" onclick="saveCurrent(true)">Save &amp; Render</button>
        <button class="primary" id="btnDownloadPhoto" style="display:none" onclick="downloadCurrentPhoto()" title="Save framing, render resized _span.jpg, and download it to set manually in Windows Background settings">Download Resized</button>
        <button id="btnRenderAll" onclick="renderAllNew()">Render New / Edited</button>
        <button class="primary" id="btnApplyWall" style="display:none" onclick="applyWallpaperNow()" title="Render ONLY this photo and set it as a single non-rotating Windows Span wallpaper">Set Single Wallpaper</button>
        <button class="good" id="btnApplySlideshow" style="display:none" onclick="applySlideshowFolder()" title="Render any new/edited photos and set Spanned\ as your rotating Windows Span slideshow">Apply Folder as Slideshow</button>
        <button class="primary" id="btnPlayVideo" style="display:none" onclick="playSingleVideo()" title="Render (if needed) and play this single looping video behind desktop icons">Play Single Video</button>
        <button class="good" id="btnStartVidRot" style="display:none" onclick="startVideoRotation()" title="Start rotating video wallpapers from this folder's Spanned\ output">Start Video Rotation</button>
        <button class="danger" id="btnArchive" onclick="archiveCurrent()">Archive</button>
      </div>
      <div class="stage">
        <div class="pane">
          <div class="pane-head">
            <span id="srcLabel">Source Video (Gold = Main, Cyan = Side screens)</span>
            <span id="coordsText"></span>
          </div>
          <div class="canvas-wrap"><canvas id="srcCanvas"></canvas></div>
        </div>
        <div class="pane">
          <div class="pane-head">
            <span>Multi-Monitor Desk Preview</span>
            <span id="overflowHint"></span>
          </div>
          <div class="canvas-wrap"><canvas id="prevCanvas"></canvas></div>
        </div>
      </div>
    </section>

    <!-- TAB 2: AI BACKDROPS -->
    <section id="tab-aifill" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>AI Backdrop Studio &mdash; <span id="aiCurName">Select a wallpaper</span></h2>
          <p>Use either the <b>Free Manual</b> workflow (export the magenta template, paste into Gemini/ChatGPT web, upload the filled image) or configure your own <b>BYOK API Key</b> (saved locally in <code>config.local.json</code>, zero Antigravity credits used).</p>
          <div class="row">
            <button class="primary" onclick="exportAiTemplate()">1. Export Template (_extend.png)</button>
            <button onclick="copyAiPrompt()">Copy Prompt</button>
            <label style="display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--border);border-radius:6px;padding:6px 10px;cursor:pointer;">
              <span>2. Upload Filled PNG</span>
              <input id="aiUploadInput" type="file" accept="image/*" style="display:none" onchange="uploadAiFilled(this)">
            </label>
            <button class="good" onclick="generateAiOne(false)">Generate This Wallpaper (BYOK)</button>
            <button class="good" onclick="generateAiOne(true)">Generate &amp; Render This Wallpaper</button>
            <button class="primary" onclick="renderAiOne()">Render This Wallpaper</button>
            <button onclick="generateAiAll()">Regenerate All AI</button>
            <button onclick="applyAiFills()">Re-render All AI</button>
          </div>
          <textarea id="aiPrompt" rows="2" style="width:100%;font-family:inherit;"></textarea>
          <div class="grid2">
            <div class="img-box">
              <span style="font-size:12px;color:var(--muted);">Template (_extend.png)</span>
              <img id="aiExtImg" alt="No template yet">
            </div>
            <div class="img-box">
              <span style="font-size:12px;color:var(--muted);">Filled Backdrop (_filled.png)</span>
              <img id="aiFillImg" alt="No filled backdrop yet">
            </div>
          </div>
        </div>

        <div class="card">
          <h2>BYOK Image API Settings (Optional)</h2>
          <p>Stored strictly on your PC (<code>config.json</code> / gitignored <code>config.local.json</code>). Leave Provider on <code>Manual</code> if you prefer uploading images yourself for free. Gemini BYOK image generation requires pay-as-you-go billing in Google AI Studio (free tier has 0 image quota).</p>
          <div class="row">
            <div class="ctrl">
              <label>Provider</label>
              <select id="aiProvider" onchange="onProviderChange()">
                <option value="none">Manual only (free)</option>
                <option value="gemini">Google Gemini Image API</option>
                <option value="openai">OpenAI Images API</option>
              </select>
            </div>
            <div class="ctrl">
              <label>Model</label>
              <input id="aiModel" type="text" list="aiModelList" placeholder="gemini-2.5-flash-image" style="width:220px;">
              <datalist id="aiModelList">
                <option value="gemini-2.5-flash-image"></option>
                <option value="gemini-3.1-flash-image"></option>
                <option value="gemini-3-pro-image"></option>
                <option value="gpt-image-1"></option>
              </datalist>
            </div>
            <div class="ctrl">
              <label>API Key</label>
              <input id="aiKey" type="password" placeholder="Paste key to set/replace" style="width:240px;">
            </div>
            <button class="primary" onclick="saveAiSettings()">Save AI Settings</button>
            <button onclick="testAiSettings()">Test Key &amp; Model</button>
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 3: DESKTOP & SCREENSAVER -->
    <section id="tab-desktop" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>Live Desktop Status</h2>
          <p id="deskLiveStatus">Loading status...</p>
        </div>

        <div class="card">
          <h2>Static Photo Desktop &amp; Slideshow Controls</h2>
          <p>Controls Windows native wallpaper &amp; slideshow directly (automatically stops the video engine if running).</p>
          <div class="row">
            <div class="ctrl">
              <label>Fit Mode</label>
              <select id="photoFitSelect">
                <option value="5">Span (multi-monitor)</option>
                <option value="4">Fill</option>
                <option value="3">Fit</option>
              </select>
            </div>
            <div class="ctrl">
              <label>Change Every</label>
              <select id="photoIntervalSelect">
                <option value="1">1 min</option>
                <option value="5">5 min</option>
                <option value="15">15 min</option>
                <option value="30">30 min</option>
                <option value="60">1 hour</option>
              </select>
            </div>
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
              <input id="photoShuffleChk" type="checkbox" checked>
              <span>Shuffle</span>
            </label>
            <button class="good" onclick="applyDesktopPhotoSlideshow()">Apply Photo Slideshow Now</button>
          </div>
        </div>

        <div class="card">
          <h2>Lightweight Video Wallpaper Engine (<code>mpv</code> Direct3D11)</h2>
          <p>Zero-gap switching via IPC, automatic game/fullscreen pause &amp; VRAM release, and synced RGB updates — with Lively completely removed.</p>
          <div class="row">
            <div class="ctrl">
              <label>Rotate Every</label>
              <select id="vidIntervalSelect">
                <option value="1">1 min</option>
                <option value="5">5 min</option>
                <option value="15">15 min</option>
                <option value="30" selected>30 min</option>
                <option value="60">1 hour</option>
              </select>
            </div>
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
              <input id="vidShuffleChk" type="checkbox" checked>
              <span>Shuffle</span>
            </label>
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
              <input id="vidPauseFsChk" type="checkbox" checked>
              <span>Pause on Fullscreen</span>
            </label>
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
              <input id="vidFreeGameChk" type="checkbox" checked>
              <span>Free 100% VRAM in Games</span>
            </label>
          </div>
          <div class="row">
            <button class="good" onclick="startVideoRotation(true)">Start Video Rotation</button>
            <button class="primary" onclick="playSingleVideo(true)">Play Selected Single Video</button>
            <button onclick="controlVideoEngine('next')">Next Video (Win+PgUp)</button>
            <button onclick="controlVideoEngine('toggle-pause')">Pause / Resume (Win+PgDn)</button>
            <button class="danger" onclick="controlVideoEngine('stop')">Stop Video Engine</button>
          </div>
        </div>

        <div class="card">
          <h2>Screensaver (Auto-Linked to Active Desktop Content)</h2>
          <p>Plays your active photo, slideshow, or live video fullscreen when idle or when you press <code>Win+Home</code>, freeing 100% of player/bitmap memory immediately on wake.</p>
          <div class="row">
            <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
              <input id="ssEnabledChk" type="checkbox">
              <span>Enable Idle Screensaver</span>
            </label>
            <div class="ctrl">
              <label>Idle Timeout</label>
              <select id="ssTimeoutSelect">
                <option value="1">1 min</option>
                <option value="3">3 min</option>
                <option value="5">5 min</option>
                <option value="10" selected>10 min</option>
                <option value="15">15 min</option>
                <option value="30">30 min</option>
              </select>
            </div>
            <button class="primary" onclick="saveScreensaverSettings()">Save Screensaver Settings</button>
            <button onclick="testScreensaverNow()">Test Screensaver Now</button>
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 4: RGB LIGHTING -->
    <section id="tab-rgb" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>Global Pastel Tuning &amp; Fallback Colour</h2>
          <p>Applies automatically whenever static photos or video wallpapers change (excluding white/grey washes). Saved to <code>rgb\rgb-config.json</code>.</p>
          <div class="row">
            <div class="ctrl">
              <label>Pastel Softness <span id="rgbPastelVal">40%</span> <small style="color:var(--muted)">(0% Vivid &rarr; 100% Soft Pastel)</small></label>
              <input id="rgbPastelSlider" type="range" min="0" max="1" step="0.05" value="0.4" oninput="document.getElementById('rgbPastelVal').textContent=Math.round(this.value*100)+'%'">
            </div>
            <div class="ctrl">
              <label>Fallback Colour (Monochrome/Dark)</label>
              <input id="rgbFallbackPicker" type="color" value="#aa60ff" style="width:46px;height:32px;padding:2px;">
            </div>
            <button class="primary" onclick="saveRgbSettings()">Save Global RGB Settings</button>
            <button class="good" onclick="syncRgbNow()">Sync Hardware Now</button>
          </div>
        </div>

        <div class="card">
          <h2>Selected Wallpaper Colour Preview &amp; Custom Override &mdash; <span id="rgbCurName">Select a wallpaper on the left</span></h2>
          <p>Preview what colours the auto-picker pulls from the selected wallpaper, or pin custom Primary &amp; Wave colours directly in <code>rgb\rgb-palettes.json</code>.</p>
          <div class="row" id="rgbSwatches">
            <span style="color:var(--muted);font-size:12px;">Click Preview Auto Colours to inspect.</span>
          </div>
          <div class="row">
            <button class="primary" onclick="previewCurrentRgb()">Preview Auto Colours</button>
            <div class="ctrl">
              <label>Primary (RAM + Side)</label>
              <input id="rgbOv1" type="color" value="#aa60ff" style="width:46px;height:32px;padding:2px;">
            </div>
            <div class="ctrl">
              <label>Wave 1 (Keys + Fans)</label>
              <input id="rgbOv2" type="color" value="#c478ff" style="width:46px;height:32px;padding:2px;">
            </div>
            <div class="ctrl">
              <label>Wave 2</label>
              <input id="rgbOv3" type="color" value="#8a5cff" style="width:46px;height:32px;padding:2px;">
            </div>
            <button class="good" onclick="saveRgbOverride()">Pin Custom Override</button>
            <button class="danger" onclick="clearRgbOverride()">Reset to Auto</button>
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 5: MONITORS & CALIBRATION -->
    <section id="tab-monitors" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>Monitors &amp; Physical Desk Layout</h2>
          <p>Arrange your screens in Windows Display Settings first, enter each screen's diagonal size (inches) and bezel gap (mm), then click <b>Detect &amp; Save Layout</b>. Use <b>Generate Alignment Grid</b> and nudge mm until diagonal lines run straight across bezels, then click <b>Re-render Entire Library</b>.</p>
          <table>
            <thead>
              <tr><th>Display</th><th>Resolution</th><th>Windows Pos</th><th>Primary</th><th>Diagonal (in)</th><th>Nudge (mm)</th></tr>
            </thead>
            <tbody id="monTable"></tbody>
          </table>
          <div class="row">
            <div class="ctrl">
              <label>Bezel Gap (mm)</label>
              <input id="gapMm" type="number" step="0.5" value="0" style="width:90px;">
            </div>
            <button class="primary" onclick="detectLayout()">Detect &amp; Save Layout</button>
            <button onclick="generatePattern()">Generate Alignment Grid</button>
            <button class="good" id="btnRedoAll" onclick="redoAllWallpapers()">Re-render Entire Library</button>
          </div>
          <div class="img-box" id="patternBox" style="display:none;">
            <span style="font-size:12px;color:var(--muted);">Alignment Pattern Preview (<code>pattern_spanned.png</code>)</span>
            <img id="patternImg" alt="Pattern preview">
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 6: HOW TO USE -->
    <section id="tab-guide" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>1. Photos (Static) vs Videos &amp; Lean WallpaperSuite Folders</h2>
          <p>Everything lives neatly inside <code>WallpaperSuite\wallpapers\</code> (<code>photos\originals</code> &rarr; <code>spanned</code>, and <code>videos\originals</code> &rarr; <code>spanned</code>), or pick any custom folder with <b>Browse...</b> to auto-render into a <code>Spanned\</code> subfolder.</p>
        </div>

        <div class="card">
          <h2>2. Zero-Duplication Single Wallpaper vs Rotating Slideshow</h2>
          <p>Frame as many wallpapers as you like with <b>Save Framing</b> (stores only JSON coordinates, zero duplicate images). Click <b>Set Single Wallpaper</b> for one static image, <b>Clean Unused Renders</b> to prune old <code>*_span</code> files while keeping your saved framings, or open <b>Desktop &amp; Screensaver</b> for full timer/shuffle/screensaver controls.</p>
        </div>

        <div class="card">
          <h2>3. Native Video Engine &amp; Hotkeys (No Lively Needed)</h2>
          <p>Click <b>Play Single Video</b> or <b>Start Video Rotation</b> to play spanned videos directly behind your desktop icons via lightweight hardware-decoded <code>mpv</code>. Hotkeys: <code>Win+Home</code> (synced screensaver), <code>Win+Shift+Home</code> (sleep), <code>Win+PgUp</code> (next photo/video), <code>Win+PgDn</code> (pause/resume video).</p>
        </div>

        <div class="card">
          <h2>4. Live RGB Lighting Studio</h2>
          <p>Open <b>RGB Lighting</b> to preview colours extracted from any photo or video, adjust global <b>Pastel Strength</b> and monochrome <b>Fallback Colour</b>, or pin custom overrides per wallpaper.</p>
        </div>

        <div class="card">
          <h2>5. Monitors &amp; Seamless Mirror Fill</h2>
          <p>Calibrate dual/mixed monitors in <b>Monitors &amp; Calibration</b>. Using <b>Mirror fill</b> on wide space/horizon shots cleanly mirrors adjacent image content pixel-for-pixel outward into any black space without overlap distortion.</p>
        </div>
      </div>
    </section>
  </main>
</div>
<div class="status">
  <span id="statusMsg">Select a wallpaper on the left to begin.</span>
  <span id="resMsg"></span>
</div>

<script>
let STATE = {
  view: 'photos', photoFolder: '', videoFolder: '', isDefaultPhotos: true, isLively: true,
  layout: null, items: [], cur: null, img: null, aiImg: null, kit: {}, config: {},
  vw: 3840, vh: 2160, dur: 15, x0: 0.22, y0: 0.25, w: 0.563, mode: 'plain'
};
let dragging = false, dragStart = null;

function activeFolder() {
  return STATE.view === 'photos' ? STATE.photoFolder : STATE.videoFolder;
}

function zoomBounds() {
  return STATE.view === 'photos' ? { min: 0.15, max: 2.0 } : { min: 0.35, max: 0.95 };
}

function syncViewUI() {
  const ed = !!(STATE.config && STATE.config.editor_only_mode);
  if (ed) STATE.view = 'photos';
  const isP = (STATE.view === 'photos');
  const edBadge = document.getElementById('editorOnlyBadge');
  if (edBadge) edBadge.style.display = ed ? '' : 'none';
  ['videos', 'desktop', 'rgb'].forEach(t => {
    const el = document.querySelector(`.tab[data-tab="${t}"]`);
    if (el) el.style.display = ed ? 'none' : '';
  });
  document.getElementById('folderBarLabel').textContent = isP ? 'Photos Folder' : 'Videos Folder';
  document.getElementById('folderInput').value = isP ? STATE.photoFolder : STATE.videoFolder;
  document.getElementById('btnOpenOut').textContent = 'Open Spanned';
  document.getElementById('btnResetDefaultPhotos').style.display = (isP && !STATE.isDefaultPhotos) ? '' : 'none';
  document.getElementById('btnResetLively').style.display = (!ed && !isP && !STATE.isLively) ? '' : 'none';
  document.getElementById('btnCleanPhotos').style.display = isP ? '' : 'none';
  document.getElementById('btnWinBg').style.display = isP ? '' : 'none';
  document.getElementById('timeCtrl').style.display = isP ? 'none' : '';
  document.getElementById('btnFillBoth').style.display = isP ? '' : 'none';
  document.getElementById('btnFitWhole').style.display = isP ? '' : 'none';
  document.getElementById('btnDownloadPhoto').style.display = isP ? '' : 'none';
  document.getElementById('btnApplyWall').style.display = (isP && !ed) ? '' : 'none';
  document.getElementById('btnApplySlideshow').style.display = (isP && !ed) ? '' : 'none';
  document.getElementById('btnPlayVideo').style.display = (!isP && !ed) ? '' : 'none';
  document.getElementById('btnStartVidRot').style.display = (!isP && !ed) ? '' : 'none';
  document.getElementById('btnRenderAll').textContent = 'Render New / Edited';
  document.getElementById('btnArchive').style.display = (!ed && !isP && STATE.isLively) ? '' : 'none';
  const redoBtn = document.getElementById('btnRedoAll');
  if (redoBtn) redoBtn.style.display = ed ? 'none' : '';
  const aiTab = document.querySelector('.tab[data-tab="aifill"]');
  if (aiTab) aiTab.style.display = (!ed && !isP && STATE.isLively) ? '' : 'none';
  if ((ed || isP || !STATE.isLively) && document.getElementById('tab-aifill').classList.contains('active')) {
    switchTab('framing', document.querySelector(`.tab[data-tab="${STATE.view}"]`));
  }
  const aiOpt = document.querySelector('#mode option[value="ai"]');
  if (aiOpt) aiOpt.style.display = (!ed && !isP && STATE.isLively) ? '' : 'none';
  const zb = zoomBounds();
  const zEl = document.getElementById('zoom');
  zEl.min = String(zb.min);
  zEl.max = String(zb.max);
  updateSrcLabel();
}

async function switchTopTab(view, btn) {
  if (view === 'videos' && STATE.config && STATE.config.editor_only_mode) return;
  switchTab('framing', btn || document.querySelector(`.tab[data-tab="${view}"]`));
  await switchView(view);
}

async function switchView(view) {
  if (view === 'videos' && STATE.config && STATE.config.editor_only_mode) return;
  if (STATE.view === view && STATE.layout) return;
  STATE.view = view;
  STATE.cur = null;
  STATE.img = null;
  postJson('/api/view', { view }).catch(() => {});
  syncViewUI();
  await refreshAll();
  if (STATE.items.length) {
    const pick = STATE.items.find(i => !i.rendered || i.stale) || STATE.items[0];
    selectItem(pick.name);
  } else {
    document.getElementById('resMsg').textContent = '';
    setStatus(view === 'photos' ? 'No images found in folder. Pick a folder above and click Load.' : 'No videos found in selected folder.');
  }
}

function switchTab(id, btn) {
  document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  const targetTab = (id === 'framing') ? STATE.view : id;
  if (!btn) btn = document.querySelector(`.tab[data-tab="${targetTab}"]`);
  if (btn) btn.classList.add('active');
  const paneId = (id === 'photos' || id === 'videos') ? 'framing' : id;
  document.getElementById('tab-' + paneId).classList.add('active');
  if (id === 'desktop') loadDesktopTab();
  if (id === 'rgb') loadRgbTab();
  if (id === 'monitors') loadMonitorsTab();
  if (id === 'aifill') refreshAiTab();
}

function openTab(id) { switchTab(id, null); }

async function openFolder(which) {
  const { ok, data } = await postJson('/api/open-folder', {
    which, view: STATE.view, folder: activeFolder()
  });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Could not open folder'), 'err');
  else setStatus(data.message, 'ok');
}

async function init() {
  try {
    const r = await fetch('/api/init');
    const d = await r.json();
    STATE.config = d.config || {};
  } catch { STATE.config = {}; }
  const params = new URLSearchParams(window.location.search);
  const vParam = params.get('view');
  if (STATE.config.editor_only_mode) {
    STATE.view = 'photos';
  } else if (vParam === 'photos' || vParam === 'videos') {
    STATE.view = vParam;
  } else {
    STATE.view = (STATE.config.last_view === 'videos') ? 'videos' : 'photos';
  }
  switchTab('framing', document.querySelector(`.tab[data-tab="${STATE.view}"]`));
  syncViewUI();
  await refreshAll();
  if (STATE.items.length) {
    const pick = STATE.items.find(i => !i.rendered || i.stale) || STATE.items[0];
    selectItem(pick.name);
  } else if (STATE.view === 'photos') {
    setStatus('Select a static wallpapers folder above to begin.');
  }
}

async function refreshAll() {
  const curName = STATE.cur ? STATE.cur.name : null;
  if (STATE.view === 'photos') {
    const q = STATE.photoFolder ? `?folder=${encodeURIComponent(STATE.photoFolder)}` : '';
    const r = await fetch('/api/photos/init' + q);
    const d = await r.json();
    STATE.layout = d.layout;
    STATE.photoFolder = d.folder || '';
    STATE.isDefaultPhotos = (d.is_default !== false);
    STATE.items = d.items || [];
    if (d.config) STATE.config = d.config;
    document.getElementById('folderInput').value = STATE.photoFolder;
  } else {
    const q = STATE.videoFolder ? `?folder=${encodeURIComponent(STATE.videoFolder)}` : '';
    const r = await fetch('/api/init' + q);
    const d = await r.json();
    STATE.layout = d.layout;
    STATE.videoFolder = d.folder || '';
    STATE.isLively = (d.is_lively !== false);
    STATE.items = d.items || [];
    STATE.kit = d.kit || {};
    STATE.config = d.config || {};
    document.getElementById('folderInput').value = STATE.videoFolder;
    document.getElementById('aiPrompt').value = d.prompt || '';
    syncAiConfigUI();
  }
  syncViewUI();
  renderList();
  updateSrcLabel();
  if (curName) {
    const found = STATE.items.find(i => i.name === curName);
    if (found) STATE.cur = found;
  }
  if (STATE.view === 'videos') refreshAiTab();
  drawAll();
}

function updateSrcLabel() {
  if (!STATE.layout) return;
  const mn = STATE.layout.mainName || 'MAIN';
  const others = (STATE.layout.monitors || []).filter(m => m.name !== mn).map(m => m.name).join(', ') || 'Side';
  const kind = STATE.view === 'photos' ? 'Source Image' : 'Source Video';
  document.getElementById('srcLabel').textContent = `${kind} (Gold = ${mn}, Cyan = ${others})`;
}

function syncAiConfigUI() {
  const c = STATE.config;
  document.getElementById('aiProvider').value = c.ai_provider || 'none';
  document.getElementById('aiModel').value = c.ai_model || '';
  document.getElementById('aiKey').placeholder = c.has_api_key ? '•••••••• (saved locally)' : 'Paste API key';
}

function onProviderChange() {
  const p = document.getElementById('aiProvider').value;
  const defs = STATE.config.default_models || {};
  const def = defs[p] || '';
  const m = document.getElementById('aiModel');
  const cur = m.value.trim();
  const knownDefs = Object.values(defs);
  if ((!cur || knownDefs.includes(cur)) && def) m.value = def;
  else if (p === 'none' && knownDefs.includes(cur)) m.value = '';
}

function renderList() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const el = document.getElementById('list');
  el.innerHTML = '';
  for (const it of STATE.items) {
    if (q && !it.name.toLowerCase().includes(q)) continue;
    const div = document.createElement('div');
    div.className = 'item' + (STATE.cur && STATE.cur.name === it.name ? ' active' : '');
    div.onclick = () => selectItem(it.name);
    let badges = '';
    if (STATE.view === 'photos') {
      if (it.rendered && !it.stale) {
        badges += '<span class="badge b-fr">rendered</span>';
      } else if (it.framing) {
        badges += `<span class="badge b-stale">${it.stale ? 'edited' : 'framed'}</span>`;
      } else {
        badges += '<span class="badge b-new">new</span>';
      }
      if (it.framing) {
        badges += `<span class="badge b-pl">${it.framing.fill || 'framed'}</span>`;
      }
    } else {
      if (!it.rendered) badges += '<span class="badge b-new">NEW</span>';
      if (it.framing) {
        if (it.framing.fill === 'ai') badges += '<span class="badge b-ai">AI</span>';
        else badges += `<span class="badge b-fr">${it.framing.fill || 'framed'}</span>`;
      } else {
        badges += '<span class="badge b-pl">plain</span>';
      }
    }
    div.innerHTML = `<span class="nm" title="${it.name}">${it.name}</span><span class="badges">${badges}</span>`;
    el.appendChild(div);
  }
}

function selectItem(name) {
  const it = STATE.items.find(i => i.name === name);
  if (!it) return;
  STATE.cur = it;
  STATE.aiImg = null;
  renderList();
  if (it.framing && it.framing.main_window) {
    const parts = String(it.framing.main_window).split(',').map(Number);
    STATE.x0 = parts[0]; STATE.y0 = parts[1]; STATE.w = parts[2];
    STATE.mode = it.framing.fill || (STATE.view === 'photos' ? 'black' : 'mirror');
  } else {
    STATE.mode = 'plain';
    STATE.x0 = 0.22; STATE.y0 = 0.25; STATE.w = 0.563;
  }
  syncControls();
  loadFrame();
  if (STATE.view === 'videos') {
    loadAiPreviewForCurrent();
    refreshAiTab();
  }
}

function loadAiPreviewForCurrent() {
  if (!STATE.cur || !STATE.cur.has_ai) { STATE.aiImg = null; return; }
  const im = new Image();
  im.onload = () => { STATE.aiImg = im; drawAll(); };
  im.onerror = () => { STATE.aiImg = null; };
  im.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=filled&t=${Date.now()}`;
}

function refreshAiTab() {
  const nm = STATE.cur ? STATE.cur.name : 'Select a wallpaper';
  document.getElementById('aiCurName').textContent = nm;
  const extImg = document.getElementById('aiExtImg');
  const fillImg = document.getElementById('aiFillImg');
  if (STATE.cur && STATE.cur.has_extend) {
    extImg.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=extend&t=${Date.now()}`;
    extImg.style.display = 'block';
  } else {
    extImg.removeAttribute('src');
    extImg.style.display = 'none';
  }
  if (STATE.cur && STATE.cur.has_ai) {
    fillImg.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=filled&t=${Date.now()}`;
    fillImg.style.display = 'block';
  } else {
    fillImg.removeAttribute('src');
    fillImg.style.display = 'none';
  }
}

function syncControls() {
  document.getElementById('mode').value = STATE.mode;
  document.getElementById('zoom').value = STATE.w;
  document.getElementById('zoom').disabled = (STATE.mode === 'plain');
  document.getElementById('zoomVal').textContent = Number(STATE.w).toFixed(3);
}

function onModeChange() {
  STATE.mode = document.getElementById('mode').value;
  if (STATE.mode !== 'plain' && STATE.cur && !STATE.cur.framing) {
    const c = computeCrops('plain');
    const mm = c.find(x => x.m.name === STATE.layout.mainName);
    const zb = zoomBounds();
    if (mm) {
      STATE.x0 = mm.cx / STATE.vw;
      STATE.y0 = mm.cy / STATE.vh;
      STATE.w = Math.min(zb.max, Math.max(zb.min, mm.cw / STATE.vw));
    }
  }
  syncControls();
  drawAll();
}

function onZoom(val) {
  const nw = parseFloat(val);
  const ow = STATE.w;
  const mm = STATE.layout.monitors.find(m => m.name === STATE.layout.mainName);
  const aspect = mm.physH / mm.physW;
  const cx = STATE.x0 + ow / 2;
  const cy = STATE.y0 + (ow * STATE.vw * aspect / STATE.vh) / 2;
  STATE.w = nw;
  STATE.x0 = cx - nw / 2;
  STATE.y0 = cy - (nw * STATE.vw * aspect / STATE.vh) / 2;
  document.getElementById('zoomVal').textContent = nw.toFixed(3);
  drawAll();
}

function resetCenter() {
  if (STATE.mode === 'plain') { STATE.mode = (STATE.view === 'photos' ? 'black' : 'mirror'); syncControls(); }
  const mm = STATE.layout.monitors.find(m => m.name === STATE.layout.mainName);
  const aspect = mm.physH / mm.physW;
  const hFrac = (STATE.w * STATE.vw * aspect) / STATE.vh;
  STATE.x0 = (1 - STATE.w) / 2;
  STATE.y0 = (1 - hFrac) / 2;
  drawAll();
}

function applyFitPreset(kind) {
  if (!STATE.img || !STATE.layout) return;
  const lay = STATE.layout;
  const mm = lay.monitors.find(m => m.name === lay.mainName) || lay.monitors[0];
  const k = (kind === 'contain')
    ? Math.max(STATE.vw / lay.bbox.w, STATE.vh / lay.bbox.h)
    : Math.min(STATE.vw / lay.bbox.w, STATE.vh / lay.bbox.h);
  const vx0 = lay.bbox.x + (lay.bbox.w - STATE.vw / k) / 2;
  const vy0 = lay.bbox.y + (lay.bbox.h - STATE.vh / k) / 2;
  const cx = (mm.physicalX - vx0) * k;
  const cy = (mm.physicalY - vy0) * k;
  const cw = mm.physW * k;
  const zb = zoomBounds();
  STATE.mode = 'black';
  STATE.w = Math.min(zb.max, Math.max(zb.min, cw / STATE.vw));
  STATE.x0 = cx / STATE.vw;
  STATE.y0 = cy / STATE.vh;
  syncControls();
  drawAll();
}

function fillBothPhoto() { applyFitPreset('cover'); }
function fitWholePhoto() { applyFitPreset('contain'); }

async function loadFrame() {
  if (!STATE.cur) return;
  if (STATE.view === 'photos') {
    setStatus(`Loading image ${STATE.cur.name}...`);
    const resp = await fetch(`/api/photo?folder=${encodeURIComponent(STATE.photoFolder)}&name=${encodeURIComponent(STATE.cur.name)}`);
    if (!resp.ok) { setStatus('Failed to load image: ' + await resp.text(), 'err'); return; }
    STATE.vw = parseInt(resp.headers.get('X-Image-Width') || '3840', 10);
    STATE.vh = parseInt(resp.headers.get('X-Image-Height') || '2160', 10);
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      STATE.img = img;
      URL.revokeObjectURL(url);
      document.getElementById('resMsg').textContent = `Source: ${STATE.vw}x${STATE.vh}`;
      setStatus(`Ready: ${STATE.cur.name}`);
      drawAll();
    };
    img.src = url;
    return;
  }
  const t = parseFloat(document.getElementById('time').value) || 0;
  document.getElementById('timeVal').textContent = t.toFixed(1) + 's';
  setStatus(`Loading frame for ${STATE.cur.name}...`);
  const resp = await fetch(`/api/frame?folder=${encodeURIComponent(STATE.videoFolder)}&name=${encodeURIComponent(STATE.cur.name)}&at=${t}`);
  if (!resp.ok) { setStatus('Failed to load frame: ' + await resp.text(), 'err'); return; }
  STATE.vw = parseInt(resp.headers.get('X-Video-Width') || '3840', 10);
  STATE.vh = parseInt(resp.headers.get('X-Video-Height') || '2160', 10);
  STATE.dur = parseFloat(resp.headers.get('X-Video-Duration') || '15');
  document.getElementById('time').max = Math.max(1, Math.floor(STATE.dur));
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const img = new Image();
  img.onload = () => {
    STATE.img = img;
    URL.revokeObjectURL(url);
    document.getElementById('resMsg').textContent = `Source: ${STATE.vw}x${STATE.vh} (${STATE.dur.toFixed(1)}s)`;
    setStatus(`Ready: ${STATE.cur.name}`);
    drawAll();
  };
  img.src = url;
}

function computeCrops(modeOverride) {
  const mode = modeOverride || STATE.mode;
  const lay = STATE.layout;
  const vw = STATE.vw, vh = STATE.vh;
  const mm = lay.monitors.find(m => m.name === lay.mainName) || lay.monitors[0];
  let k, vx0, vy0;
  if (mode === 'plain') {
    k = Math.min(vw / lay.bbox.w, vh / lay.bbox.h);
    vx0 = lay.bbox.x + (lay.bbox.w - vw / k) / 2;
    vy0 = lay.bbox.y + (lay.bbox.h - vh / k) / 2;
  } else {
    k = STATE.w * vw / mm.physW;
    vx0 = mm.physicalX - STATE.x0 * vw / k;
    vy0 = mm.physicalY - STATE.y0 * vh / k;
  }
  return lay.monitors.map(m => ({
    m,
    cx: (m.physicalX - vx0) * k,
    cy: (m.physicalY - vy0) * k,
    cw: m.physW * k,
    ch: m.physH * k,
  }));
}

function drawAll() {
  if (!STATE.img || !STATE.layout || !STATE.layout.monitors.length) return;
  const crops = computeCrops();
  drawSource(crops);
  drawPreview(crops);
  document.getElementById('coordsText').textContent = STATE.mode === 'plain'
    ? 'Plain physical span'
    : `main_window: "${STATE.x0.toFixed(3)},${STATE.y0.toFixed(3)},${STATE.w.toFixed(3)}"`;
  const padL = Math.max(0, -Math.min(...crops.map(c => c.cx)));
  const padT = Math.max(0, -Math.min(...crops.map(c => c.cy)));
  const padR = Math.max(0, Math.max(...crops.map(c => c.cx + c.cw)) - STATE.vw);
  const padB = Math.max(0, Math.max(...crops.map(c => c.cy + c.ch)) - STATE.vh);
  const hint = document.getElementById('overflowHint');
  const srcWord = STATE.view === 'photos' ? 'source image' : 'source video';
  if (padL + padT + padR + padB > 4) {
    if (STATE.mode === 'ai' && !(STATE.cur && STATE.cur.has_ai)) {
      hint.innerHTML = `<span class="warn-pill">No AI fill yet &mdash; renders mirror fallback until generated in AI Backdrops</span>`;
    } else {
      hint.innerHTML = `<span class="warn-pill">Extends past source edge (${STATE.mode} fill active)</span>`;
    }
  } else {
    hint.innerHTML = `<span class="ok-pill">100% inside ${srcWord} (no fill needed)</span>`;
  }
}

function drawSource(crops) {
  const cv = document.getElementById('srcCanvas');
  const ctx = cv.getContext('2d');
  const minX = Math.min(0, ...crops.map(c => c.cx)) - STATE.vw * 0.04;
  const minY = Math.min(0, ...crops.map(c => c.cy)) - STATE.vh * 0.04;
  const maxX = Math.max(STATE.vw, ...crops.map(c => c.cx + c.cw)) + STATE.vw * 0.04;
  const maxY = Math.max(STATE.vh, ...crops.map(c => c.cy + c.ch)) + STATE.vh * 0.04;
  const bw = maxX - minX, bh = maxY - minY;
  const W = 900, H = Math.round(W * bh / bw);
  cv.width = W; cv.height = H;
  const sx = W / bw, sy = H / bh;
  cv._tx = { minX, minY, sx, sy };

  ctx.fillStyle = '#0c0e14';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = '#1b2030'; ctx.lineWidth = 1;
  for (let x = 0; x < W; x += 24) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
  for (let y = 0; y < H; y += 24) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }

  ctx.drawImage(STATE.img, (0 - minX) * sx, (0 - minY) * sy, STATE.vw * sx, STATE.vh * sy);
  ctx.strokeStyle = 'rgba(255,255,255,0.25)'; ctx.lineWidth = 1.5;
  ctx.strokeRect((0 - minX) * sx, (0 - minY) * sy, STATE.vw * sx, STATE.vh * sy);

  for (const c of crops) {
    const isMain = c.m.name === STATE.layout.mainName;
    const rx = (c.cx - minX) * sx, ry = (c.cy - minY) * sy, rw = c.cw * sx, rh = c.ch * sy;
    ctx.strokeStyle = isMain ? '#ffcc33' : '#38d9ff';
    ctx.lineWidth = isMain ? 3 : 2.5;
    ctx.strokeRect(rx, ry, rw, rh);
    ctx.fillStyle = isMain ? 'rgba(255,204,51,0.10)' : 'rgba(56,217,255,0.08)';
    ctx.fillRect(rx, ry, rw, rh);
    if (isMain) {
      ctx.strokeStyle = 'rgba(255,204,51,0.32)'; ctx.lineWidth = 1;
      for (const f of [1/3, 2/3]) {
        ctx.beginPath(); ctx.moveTo(rx + rw * f, ry); ctx.lineTo(rx + rw * f, ry + rh); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(rx, ry + rh * f); ctx.lineTo(rx + rw, ry + rh * f); ctx.stroke();
      }
    }
    ctx.fillStyle = isMain ? '#ffcc33' : '#38d9ff';
    ctx.font = 'bold 13px Segoe UI, sans-serif';
    ctx.fillText(isMain ? `MAIN (${c.m.name})` : c.m.name, rx + 8, ry + 20);
  }
}

function drawPreview(crops) {
  const cv = document.getElementById('prevCanvas');
  const ctx = cv.getContext('2d');
  const lay = STATE.layout;
  const W = 900, H = Math.round(W * lay.bbox.h / lay.bbox.w);
  cv.width = W; cv.height = H;
  ctx.fillStyle = '#050608';
  ctx.fillRect(0, 0, W, H);

  const sx = W / lay.bbox.w, sy = H / lay.bbox.h;
  const iw = STATE.img.naturalWidth, ih = STATE.img.naturalHeight;
  const padL = Math.max(0, -Math.min(...crops.map(c => c.cx)));
  const padT = Math.max(0, -Math.min(...crops.map(c => c.cy)));
  const padR = Math.max(0, Math.max(...crops.map(c => c.cx + c.cw)) - STATE.vw);
  const padB = Math.max(0, Math.max(...crops.map(c => c.cy + c.ch)) - STATE.vh);
  const kitEntry = STATE.cur ? STATE.kit[STATE.cur.name] : null;

  for (const c of crops) {
    const dx = (c.m.physicalX - lay.bbox.x) * sx;
    const dy = (c.m.physicalY - lay.bbox.y) * sy;
    const dw = c.m.physW * sx;
    const dh = c.m.physH * sy;
    ctx.save();
    ctx.beginPath(); ctx.rect(dx, dy, dw, dh); ctx.clip();
    ctx.fillStyle = '#000'; ctx.fillRect(dx, dy, dw, dh);

    const toScreenX = x => dx + ((x - c.cx) / c.cw) * dw;
    const toScreenY = y => dy + ((y - c.cy) / c.ch) * dh;
    const imgX = toScreenX(0), imgY = toScreenY(0);
    const imgW = (STATE.vw / c.cw) * dw, imgH = (STATE.vh / c.ch) * dh;

    if (STATE.mode === 'mirror') {
      const txMaxL = Math.max(1, Math.ceil(padL / STATE.vw));
      const txMaxR = Math.max(1, Math.ceil(padR / STATE.vw));
      const tyMaxT = Math.max(1, Math.ceil(padT / STATE.vh));
      const tyMaxB = Math.max(1, Math.ceil(padB / STATE.vh));
      for (let tx = -txMaxL; tx <= txMaxR; tx++) {
        for (let ty = -tyMaxT; ty <= tyMaxB; ty++) {
          if (tx === 0 && ty === 0) continue;
          const flipX = Math.abs(tx) % 2 === 1;
          const flipY = Math.abs(ty) % 2 === 1;
          const x0 = imgX + tx * imgW;
          const y0 = imgY + ty * imgH;
          ctx.save();
          ctx.translate(flipX ? x0 + imgW : x0, flipY ? y0 + imgH : y0);
          ctx.scale(flipX ? -1 : 1, flipY ? -1 : 1);
          ctx.drawImage(STATE.img, 0, 0, iw, ih, 0, 0, imgW, imgH);
          ctx.restore();
        }
      }
    } else if (STATE.mode === 'blur') {
      ctx.save();
      ctx.filter = 'blur(18px) brightness(0.85)';
      ctx.drawImage(STATE.img, dx - 20, dy - 20, dw + 40, dh + 40);
      ctx.restore();
    } else if (STATE.mode === 'ai') {
      if (STATE.aiImg && kitEntry) {
        const ax = toScreenX(-(padL + kitEntry.off_x));
        const ay = toScreenY(-(padT + kitEntry.off_y));
        const aw = (kitEntry.kit_w / c.cw) * dw;
        const ah = (kitEntry.kit_h / c.ch) * dh;
        ctx.drawImage(STATE.aiImg, ax, ay, aw, ah);
      } else {
        ctx.fillStyle = '#251a3a';
        ctx.fillRect(dx, dy, dw, dh);
        ctx.fillStyle = '#c4a8ff';
        ctx.font = '13px Segoe UI, sans-serif';
        ctx.fillText('AI backdrop fills here', dx + 14, dy + 28);
      }
    }

    ctx.drawImage(STATE.img, imgX, imgY, imgW, imgH);

    if (STATE.mode === 'fade') {
      const fW = imgW * 0.15;
      const gL = ctx.createLinearGradient(imgX, 0, imgX + fW, 0);
      gL.addColorStop(0, 'rgba(0,0,0,1)'); gL.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = gL; ctx.fillRect(imgX, imgY, fW, imgH);
      const gR = ctx.createLinearGradient(imgX + imgW - fW, 0, imgX + imgW, 0);
      gR.addColorStop(0, 'rgba(0,0,0,0)'); gR.addColorStop(1, 'rgba(0,0,0,1)');
      ctx.fillStyle = gR; ctx.fillRect(imgX + imgW - fW, imgY, fW, imgH);
      const gT = ctx.createLinearGradient(0, imgY, 0, imgY + fW);
      gT.addColorStop(0, 'rgba(0,0,0,1)'); gT.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = gT; ctx.fillRect(imgX, imgY, imgW, fW);
      const gB = ctx.createLinearGradient(0, imgY + imgH - fW, 0, imgY + imgH);
      gB.addColorStop(0, 'rgba(0,0,0,0)'); gB.addColorStop(1, 'rgba(0,0,0,1)');
      ctx.fillStyle = gB; ctx.fillRect(imgX, imgY + imgH - fW, imgW, fW);
    }
    ctx.restore();

    ctx.strokeStyle = c.m.name === lay.mainName ? '#ffcc33' : '#38d9ff';
    ctx.lineWidth = 2;
    ctx.strokeRect(dx + 1, dy + 1, dw - 2, dh - 2);
  }
}

const srcCv = document.getElementById('srcCanvas');
srcCv.addEventListener('mousedown', e => {
  if (!STATE.img) return;
  if (STATE.mode === 'plain') {
    STATE.mode = (STATE.view === 'photos' ? 'black' : 'mirror');
    const c = computeCrops('plain');
    const mm = c.find(x => x.m.name === STATE.layout.mainName);
    const zb = zoomBounds();
    STATE.x0 = mm.cx / STATE.vw; STATE.y0 = mm.cy / STATE.vh; STATE.w = Math.min(zb.max, Math.max(zb.min, mm.cw / STATE.vw));
    syncControls();
  }
  dragging = true;
  dragStart = { mx: e.clientX, my: e.clientY, x0: STATE.x0, y0: STATE.y0 };
});
window.addEventListener('mousemove', e => {
  if (!dragging || !srcCv._tx) return;
  const rect = srcCv.getBoundingClientRect();
  const scaleX = srcCv.width / rect.width, scaleY = srcCv.height / rect.height;
  const dxSrc = ((e.clientX - dragStart.mx) * scaleX) / srcCv._tx.sx;
  const dySrc = ((e.clientY - dragStart.my) * scaleY) / srcCv._tx.sy;
  STATE.x0 = dragStart.x0 + dxSrc / STATE.vw;
  STATE.y0 = dragStart.y0 + dySrc / STATE.vh;
  drawAll();
});
window.addEventListener('mouseup', () => { dragging = false; });
srcCv.addEventListener('wheel', e => {
  e.preventDefault();
  if (STATE.mode === 'plain') onModeChange();
  const zb = zoomBounds();
  const nw = Math.min(zb.max, Math.max(zb.min, STATE.w + (e.deltaY > 0 ? 0.015 : -0.015)));
  document.getElementById('zoom').value = nw;
  onZoom(nw);
}, { passive: false });

async function postJson(url, payload) {
  const r = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload || {})
  });
  return { ok: r.ok, data: await r.json() };
}

async function setFolderFromInput() {
  const folder = document.getElementById('folderInput').value.trim();
  if (!folder) return;
  const ep = STATE.view === 'photos' ? '/api/photos/folder' : '/api/videos/folder';
  setStatus(`Loading ${STATE.view} folder...`);
  const { ok, data } = await postJson(ep, { folder });
  if (!ok || !data.ok) { setStatus('Error: ' + (data.error || 'Invalid folder'), 'err'); return; }
  if (STATE.view === 'photos') STATE.photoFolder = data.folder;
  else { STATE.videoFolder = data.folder; STATE.isLively = (data.is_lively !== false); }
  STATE.cur = null;
  STATE.img = null;
  await refreshAll();
  if (STATE.items.length) selectItem((STATE.items.find(i => !i.rendered || i.stale) || STATE.items[0]).name);
  setStatus(`Loaded ${STATE.items.length} file(s).`, 'ok');
}

async function browseActiveFolder() {
  const isP = STATE.view === 'photos';
  const ep = isP ? '/api/photos/browse' : '/api/videos/browse';
  setStatus(`Choose your ${STATE.view} folder in the Windows dialog...`);
  const { ok, data } = await postJson(ep, { initial: activeFolder() });
  if (!ok || !data.ok) { setStatus('Error: ' + (data.error || 'Could not browse'), 'err'); return; }
  if (data.cancelled) { setStatus('Folder selection cancelled.'); return; }
  if (isP) STATE.photoFolder = data.folder;
  else { STATE.videoFolder = data.folder; STATE.isLively = (data.is_lively !== false); }
  STATE.cur = null;
  STATE.img = null;
  await refreshAll();
  if (STATE.items.length) selectItem((STATE.items.find(i => !i.rendered || i.stale) || STATE.items[0]).name);
  setStatus(`Loaded ${STATE.items.length} file(s) from ${activeFolder()}.`, 'ok');
}

async function resetDefaultPhotosFolder() {
  if (STATE.view !== 'photos') return;
  const { ok, data } = await postJson('/api/photos/reset-default', {});
  if (!ok || !data.ok) { setStatus('Error: ' + (data.error || 'Failed'), 'err'); return; }
  STATE.photoFolder = data.folder;
  STATE.isDefaultPhotos = true;
  STATE.cur = null;
  STATE.img = null;
  await refreshAll();
  if (STATE.items.length) selectItem((STATE.items.find(i => !i.rendered || i.stale) || STATE.items[0]).name);
  setStatus('Switched back to WallpaperSuite default photos folder.', 'ok');
}

async function resetLivelyFolder() {
  if (STATE.view !== 'videos') return;
  const { ok, data } = await postJson('/api/videos/reset-lively', {});
  if (!ok || !data.ok) { setStatus('Error: ' + (data.error || 'Failed'), 'err'); return; }
  STATE.videoFolder = data.folder;
  STATE.isLively = true;
  STATE.cur = null;
  STATE.img = null;
  await refreshAll();
  if (STATE.items.length) selectItem((STATE.items.find(i => !i.rendered) || STATE.items[0]).name);
  setStatus('Switched back to WallpaperSuite default videos folder.', 'ok');
}

async function playSingleVideo(fromDesk) {
  const name = STATE.cur ? STATE.cur.name : '';
  if (!fromDesk && !name) return;
  setStatus(name ? `Starting single video wallpaper (${name})...` : 'Starting single video wallpaper...');
  const payload = {
    mode: 'video_single',
    folder: STATE.videoFolder,
    video: name,
    video_interval_min: parseInt(document.getElementById('vidIntervalSelect').value || '30', 10),
    video_shuffle: document.getElementById('vidShuffleChk').checked,
    pause_on_fullscreen: document.getElementById('vidPauseFsChk').checked,
    free_vram_on_game: document.getElementById('vidFreeGameChk').checked,
  };
  if (!fromDesk && STATE.cur && STATE.view === 'videos') {
    payload.save_mode = STATE.mode;
    payload.main_window = `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`;
  }
  const { ok, data } = await postJson('/api/playback/video-start', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed starting video engine'), 'err');
  else { setStatus(data.message || 'Video wallpaper running!', 'ok'); if (document.getElementById('tab-desktop').classList.contains('active')) loadDesktopTab(); }
}

async function startVideoRotation(fromDesk) {
  setStatus('Starting video wallpaper rotation...');
  const payload = {
    mode: 'video_rotation',
    folder: STATE.videoFolder,
    video: STATE.cur && STATE.view === 'videos' ? STATE.cur.name : '',
    video_interval_min: parseInt(document.getElementById('vidIntervalSelect').value || '30', 10),
    video_shuffle: document.getElementById('vidShuffleChk').checked,
    pause_on_fullscreen: document.getElementById('vidPauseFsChk').checked,
    free_vram_on_game: document.getElementById('vidFreeGameChk').checked,
  };
  const { ok, data } = await postJson('/api/playback/video-start', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed starting rotation'), 'err');
  else { setStatus(data.message || 'Video rotation started!', 'ok'); if (document.getElementById('tab-desktop').classList.contains('active')) loadDesktopTab(); }
}

async function controlVideoEngine(action) {
  const { ok, data } = await postJson('/api/playback/video-control', { action });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Command failed'), 'err');
  else { setStatus(data.message || 'Done!', 'ok'); await loadDesktopTab(); }
}

async function loadDesktopTab() {
  try {
    const r = await fetch('/api/playback/state');
    const d = await r.json();
    if (!d.ok) return;
    const st = d.state || {}, eng = d.engine || {};
    document.getElementById('photoFitSelect').value = String(st.photo_fit || 5);
    document.getElementById('photoIntervalSelect').value = String(st.photo_interval_min || 1);
    document.getElementById('photoShuffleChk').checked = (st.photo_shuffle !== false);
    document.getElementById('vidIntervalSelect').value = String(st.video_interval_min || 30);
    document.getElementById('vidShuffleChk').checked = (st.video_shuffle !== false);
    document.getElementById('vidPauseFsChk').checked = (st.pause_on_fullscreen !== false);
    document.getElementById('vidFreeGameChk').checked = (st.free_vram_on_game !== false);
    document.getElementById('ssEnabledChk').checked = !!st.screensaver_enabled;
    document.getElementById('ssTimeoutSelect').value = String(st.screensaver_timeout_min || 10);
    const engTxt = eng.running
      ? `mpv Running (${eng.mpv_mb ? eng.mpv_mb + ' MB RAM' : 'PID ' + eng.pid}${eng.paused ? ', Paused' : ''})`
      : 'Stopped (0 MB video RAM)';
    document.getElementById('deskLiveStatus').innerHTML =
      `<b>Mode:</b> <code>${st.mode || 'photo_slideshow'}</code> &nbsp;|&nbsp; <b>Video Engine:</b> ${engTxt}` +
      (st.video_active && (st.mode || '').startsWith('video')
        ? ` &nbsp;|&nbsp; <b>Active Video:</b> <code>${st.video_active}</code>`
        : (d.active_photo ? ` &nbsp;|&nbsp; <b>Active Photo:</b> <code>${d.active_photo}</code>` : ''));
  } catch {}
}

async function applyDesktopPhotoSlideshow() {
  setStatus('Applying Windows photo slideshow...');
  const payload = {
    folder: STATE.photoFolder,
    fit: parseInt(document.getElementById('photoFitSelect').value || '5', 10),
    interval_min: parseInt(document.getElementById('photoIntervalSelect').value || '1', 10),
    shuffle: document.getElementById('photoShuffleChk').checked,
  };
  const { ok, data } = await postJson('/api/playback/photo-slideshow', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await loadDesktopTab(); }
}

async function saveScreensaverSettings() {
  const payload = {
    screensaver_enabled: document.getElementById('ssEnabledChk').checked,
    screensaver_timeout_min: parseInt(document.getElementById('ssTimeoutSelect').value || '10', 10),
  };
  const { ok, data } = await postJson('/api/playback/screensaver', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await loadDesktopTab(); }
}

async function testScreensaverNow() {
  const payload = {
    screensaver_enabled: document.getElementById('ssEnabledChk').checked,
    screensaver_timeout_min: parseInt(document.getElementById('ssTimeoutSelect').value || '10', 10),
    test: true,
  };
  const { ok, data } = await postJson('/api/playback/screensaver', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else setStatus(data.message, 'ok');
}

async function loadRgbTab() {
  const nm = STATE.cur ? STATE.cur.name : '';
  document.getElementById('rgbCurName').textContent = nm || 'Select a wallpaper on the left';
  try {
    const r = await fetch(`/api/rgb/config?name=${encodeURIComponent(nm)}`);
    const d = await r.json();
    if (!d.ok) return;
    const cfg = d.config || {};
    document.getElementById('rgbPastelSlider').value = String(cfg.pastel_strength ?? 0.4);
    document.getElementById('rgbPastelVal').textContent = Math.round((cfg.pastel_strength ?? 0.4) * 100) + '%';
    document.getElementById('rgbFallbackPicker').value = '#' + (cfg.fallback_hex || 'aa60ff');
    if (d.override && d.override.palette && d.override.palette.length) {
      const p = d.override.palette;
      document.getElementById('rgbOv1').value = '#' + p[0].hex;
      document.getElementById('rgbOv2').value = '#' + (p[1] ? p[1].hex : p[0].hex);
      document.getElementById('rgbOv3').value = '#' + (p[2] ? p[2].hex : (p[1] ? p[1].hex : p[0].hex));
    }
    if (nm) await previewCurrentRgb();
  } catch {}
}

async function saveRgbSettings() {
  const payload = {
    pastel_strength: parseFloat(document.getElementById('rgbPastelSlider').value),
    fallback_hex: document.getElementById('rgbFallbackPicker').value,
  };
  const { ok, data } = await postJson('/api/rgb/config', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); if (STATE.cur) await previewCurrentRgb(); }
}

async function previewCurrentRgb() {
  if (!STATE.cur) return;
  const box = document.getElementById('rgbSwatches');
  box.innerHTML = '<span style="color:var(--muted);font-size:12px;">Sampling colours...</span>';
  const { ok, data } = await postJson('/api/rgb/preview', {
    view: STATE.view, folder: activeFolder(), name: STATE.cur.name, path: STATE.cur.path
  });
  if (!ok || !data.ok) {
    box.innerHTML = `<span class="err-pill">${data.error || 'Preview failed'}</span>`;
    return;
  }
  const labels = ['Primary (RAM + Side)', 'Wave 1 (Keys + Fans)', 'Wave 2', 'Wave 3'];
  const all = [data.primary, ...(data.secondaries || [])];
  box.innerHTML = all.slice(0, 4).map((hx, idx) =>
    `<span class="swatch"><span class="swatch-dot" style="background:#${hx}"></span><b>${labels[idx] || 'Accent'}</b> <code>#${hx}</code></span>`
  ).join('') + (data.override ? ' <span class="badge b-fr">Custom Override</span>' : '');
  document.getElementById('rgbOv1').value = '#' + data.primary;
  if (all[1]) document.getElementById('rgbOv2').value = '#' + all[1];
  if (all[2]) document.getElementById('rgbOv3').value = '#' + all[2];
}

async function saveRgbOverride() {
  if (!STATE.cur) return;
  const payload = {
    name: STATE.cur.file || STATE.cur.name,
    colours: [
      document.getElementById('rgbOv1').value,
      document.getElementById('rgbOv2').value,
      document.getElementById('rgbOv3').value,
    ],
  };
  const { ok, data } = await postJson('/api/rgb/override', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await previewCurrentRgb(); }
}

async function clearRgbOverride() {
  if (!STATE.cur) return;
  const { ok, data } = await postJson('/api/rgb/override', { name: STATE.cur.file || STATE.cur.name, clear: true });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await previewCurrentRgb(); }
}

async function syncRgbNow() {
  setStatus('Syncing RGB hardware...');
  const { ok, data } = await postJson('/api/rgb/sync-now', { path: STATE.cur ? STATE.cur.path : '' });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Sync failed'), 'err');
  else setStatus(data.message, 'ok');
}

async function cleanUnusedPhotos() {
  if (STATE.view !== 'photos') return;
  setStatus('Cleaning unused *_span files from Spanned\\...');
  const { ok, data } = await postJson('/api/photos/clean', { folder: STATE.photoFolder });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Cleanup failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function saveCurrent(alsoRender) {
  if (!STATE.cur) return;
  const payload = {
    name: STATE.cur.name, mode: STATE.mode,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
    folder: activeFolder()
  };
  setStatus(alsoRender ? `Saving & rendering ${STATE.cur.name}...` : `Saving framing for ${STATE.cur.name}...`);
  const url = STATE.view === 'photos'
    ? (alsoRender ? '/api/photos/render' : '/api/photos/save')
    : (alsoRender ? '/api/render' : '/api/save');
  const { ok, data } = await postJson(url, payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message || 'Done!', 'ok'); await refreshAll(); }
}

async function downloadCurrentPhoto() {
  if (!STATE.cur || STATE.view !== 'photos') return;
  const name = STATE.cur.name;
  const payload = {
    name, mode: STATE.mode,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
    folder: activeFolder()
  };
  setStatus(`Rendering & preparing ${name}_span.jpg for download...`);
  const { ok, data } = await postJson('/api/photos/render', payload);
  if (!ok || !data.ok) {
    setStatus('Error: ' + (data.error || 'Render failed'), 'err');
    return;
  }
  await refreshAll();
  const dlUrl = `/api/photos/download?folder=${encodeURIComponent(activeFolder())}&name=${encodeURIComponent(name)}&t=${Date.now()}`;
  const resp = await fetch(dlUrl);
  if (!resp.ok) {
    setStatus('Error downloading resized file.', 'err');
    return;
  }
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = `${name}_span.jpg`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
  setStatus(`Downloaded ${name}_span.jpg! Set it as Span in Windows Background settings.`, 'ok');
}

async function renderAllNew() {
  if (STATE.view === 'photos') {
    setStatus('Rendering new & edited photos...');
    const { ok, data } = await postJson('/api/photos/render-new', { folder: STATE.photoFolder });
    if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
    else { setStatus(data.message, 'ok'); await refreshAll(); }
    return;
  }
  setStatus('Rendering unrendered videos...');
  const { ok, data } = await postJson('/api/render-new', { folder: STATE.videoFolder });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function applySlideshowFolder() {
  if (STATE.view !== 'photos') return;
  setStatus('Rendering any new/edited photos and setting Windows Span slideshow...');
  const { ok, data } = await postJson('/api/photos/apply-slideshow', { folder: STATE.photoFolder });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function applyWallpaperNow() {
  if (!STATE.cur || STATE.view !== 'photos') return;
  setStatus(`Rendering & setting ${STATE.cur.name} as Windows Span wallpaper...`);
  const payload = {
    folder: STATE.photoFolder,
    name: STATE.cur.name,
    mode: STATE.mode,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`
  };
  const { ok, data } = await postJson('/api/photos/apply', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function archiveCurrent() {
  if (!STATE.cur) return;
  if (!confirm(`Archive "${STATE.cur.name}"? This moves the original to archive/, removes its spanned render, and deletes its framing entry.`)) return;
  setStatus(`Archiving ${STATE.cur.name}...`);
  const { ok, data } = await postJson('/api/archive', { name: STATE.cur.name });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { STATE.cur = null; setStatus(data.message, 'ok'); await refreshAll(); if (STATE.items.length) selectItem(STATE.items[0].name); }
}

async function exportAiTemplate() {
  if (!STATE.cur) return;
  setStatus(`Building _extend.png template for ${STATE.cur.name}...`);
  const payload = {
    name: STATE.cur.name,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`
  };
  const { ok, data } = await postJson('/api/ai/template', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

function copyAiPrompt() {
  const txt = document.getElementById('aiPrompt').value;
  navigator.clipboard.writeText(txt).then(() => setStatus('Copied outpaint prompt to clipboard.', 'ok'));
}

async function uploadAiFilled(input) {
  if (!STATE.cur || !input.files.length) return;
  const f = input.files[0];
  const b64 = await new Promise((res, rej) => {
    const rd = new FileReader();
    rd.onload = () => res(String(rd.result).split(',')[1]);
    rd.onerror = rej;
    rd.readAsDataURL(f);
  });
  setStatus(`Saving filled backdrop for ${STATE.cur.name}...`);
  const { ok, data } = await postJson('/api/ai/upload', { name: STATE.cur.name, b64 });
  input.value = '';
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function saveAiSettings() {
  const payload = {
    ai_provider: document.getElementById('aiProvider').value,
    ai_model: document.getElementById('aiModel').value.trim(),
    ai_api_key: document.getElementById('aiKey').value.trim(),
  };
  const { ok, data } = await postJson('/api/ai/settings', payload);
  document.getElementById('aiKey').value = '';
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function testAiSettings() {
  setStatus('Testing AI API key and model...');
  const payload = {
    ai_provider: document.getElementById('aiProvider').value,
    ai_model: document.getElementById('aiModel').value.trim(),
    ai_api_key: document.getElementById('aiKey').value.trim(),
  };
  const { ok, data } = await postJson('/api/ai/test', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Test failed'), 'err');
  else setStatus(data.message, 'ok');
}

async function generateAiOne(alsoRender) {
  if (!STATE.cur) return;
  setStatus(alsoRender
    ? `Generating AI backdrop & rendering ${STATE.cur.name}... (may take 30-90s)`
    : `Calling BYOK AI API for ${STATE.cur.name}... (may take 15-45s)`);
  const { ok, data } = await postJson('/api/ai/generate', {
    name: STATE.cur.name,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
    prompt: document.getElementById('aiPrompt').value,
    render: !!alsoRender,
  });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function renderAiOne() {
  if (!STATE.cur) return;
  setStatus(`Rendering ${STATE.cur.name} with AI backdrop to Spanned...`);
  const { ok, data } = await postJson('/api/render', {
    name: STATE.cur.name,
    mode: 'ai',
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
  });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else {
    const kind = (data.message || '').includes('mirror fallback') ? 'err' : 'ok';
    setStatus(data.message || 'Done!', kind);
    await refreshAll();
  }
}

async function generateAiAll() {
  setStatus('Regenerating ALL AI backdrops via BYOK API...');
  const { ok, data } = await postJson('/api/ai/generate', { all: true, prompt: document.getElementById('aiPrompt').value });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function applyAiFills() {
  setStatus('Re-rendering all AI-backdrop wallpapers to Lively...');
  const { ok, data } = await postJson('/api/ai/apply', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function loadMonitorsTab() {
  const r = await fetch('/api/monitors');
  const d = await r.json();
  const tbody = document.getElementById('monTable');
  tbody.innerHTML = '';
  const curByName = {};
  (d.layout.monitors || []).forEach(m => { curByName[m.name] = m; });
  for (const w of d.windows) {
    const cur = curByName[w.name] || {};
    const diag = cur.diagonal || 27;
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><b>${w.name}</b></td>
      <td>${w.resolutionX}x${w.resolutionY}</td>
      <td>(${w.pixelX}, ${w.pixelY})</td>
      <td>${w.primary ? 'Yes' : 'No'}</td>
      <td><input class="diag-in" data-name="${w.name}" type="number" step="0.1" value="${diag}" style="width:80px;"></td>
      <td>
        <button onclick="nudgeMon('${w.name}', -1, 0)">X -1</button>
        <button onclick="nudgeMon('${w.name}', 1, 0)">X +1</button>
        <button onclick="nudgeMon('${w.name}', 0, -1)">Y -1</button>
        <button onclick="nudgeMon('${w.name}', 0, 1)">Y +1</button>
      </td>`;
    tbody.appendChild(tr);
  }
}

async function detectLayout() {
  const diagonals = {};
  document.querySelectorAll('.diag-in').forEach(el => { diagonals[el.dataset.name] = parseFloat(el.value) || 27; });
  const gap_mm = parseFloat(document.getElementById('gapMm').value) || 0;
  setStatus('Detecting Windows monitors and saving layout.json...');
  const { ok, data } = await postJson('/api/layout/detect', { diagonals, gap_mm });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); await loadMonitorsTab(); }
}

async function nudgeMon(monitor, x_mm, y_mm) {
  const { ok, data } = await postJson('/api/layout/nudge', { monitor, x_mm, y_mm });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); await loadMonitorsTab(); }
}

async function generatePattern() {
  setStatus('Generating physical alignment grid pattern_spanned.png...');
  const { ok, data } = await postJson('/api/layout/pattern', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else {
    document.getElementById('patternBox').style.display = 'flex';
    document.getElementById('patternImg').src = `/api/pattern?t=${Date.now()}`;
    setStatus(data.message, 'ok');
  }
}

async function redoAllWallpapers() {
  if (!confirm('Re-render EVERY wallpaper from Originals for the updated monitor layout? This can take several minutes.')) return;
  setStatus('Re-rendering entire library for new monitor layout... (please wait)');
  const { ok, data } = await postJson('/api/render-all-redo', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

function setStatus(msg, kind) {
  const el = document.getElementById('statusMsg');
  el.textContent = msg;
  el.className = kind === 'err' ? 'err-pill' : (kind === 'ok' ? 'ok-pill' : '');
}

let shuttingDown = false;
async function shutdownApp() {
  shuttingDown = true;
  try { await fetch('/api/shutdown', { method: 'POST' }); } catch {}
  window.close();
  document.body.innerHTML = '<div style="padding:40px;color:#9aa3b8;font-family:Segoe UI;">SpanVideo Studio closed. You can close this window.</div>';
}

window.addEventListener('beforeunload', () => {
  if (!shuttingDown) {
    try { navigator.sendBeacon('/api/shutdown'); } catch {}
  }
});

init();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _write_all(self, raw):
        self.wfile.write(raw)
        self.wfile.flush()

    def _send_json(self, obj, code=200):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self._write_all(raw)

    def _send_file(self, path, ctype):
        with open(path, "rb") as f:
            raw = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self._write_all(raw)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            raw = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self._write_all(raw)
            return
        if u.path == "/api/init":
            qs = urllib.parse.parse_qs(u.query)
            vfolder = (qs.get("folder") or [get_videos_dir()])[0].strip()
            self._send_json({
                "layout": enrich_layout(),
                "folder": vfolder,
                "output_dir": video_output_dir(vfolder),
                "is_lively": is_lively_videos_dir(vfolder),
                "items": list_originals(vfolder),
                "config": public_config(),
                "kit": load_kit(),
                "prompt": aifill.DEFAULT_PROMPT,
            })
            return
        if u.path == "/api/photos/init":
            qs = urllib.parse.parse_qs(u.query)
            folder = (qs.get("folder") or [get_static_dir()])[0].strip()
            self._send_json({
                "layout": enrich_layout(),
                "folder": folder,
                "is_default": is_default_photos_dir(folder),
                "spanned_dir": static_spanned_dir(folder),
                "items": list_static_photos(folder),
                "config": public_config(),
            })
            return
        if u.path == "/api/photos/download":
            qs = urllib.parse.parse_qs(u.query)
            folder = (qs.get("folder") or [get_static_dir()])[0].strip()
            name = (qs.get("name") or [""])[0]
            src = find_static_photo(folder, name)
            if not src:
                self.send_error(404, "Image not found")
                return
            out_dir = static_spanned_dir(folder)
            out = os.path.join(out_dir, f"{name}_span.jpg")
            fr = load_static_framing(folder)
            rstate = load_static_render_state(folder)
            entry = fr.get(name)
            if (not os.path.isfile(out)) or _is_static_stale(folder, name, src, out, fr, rstate):
                mode = (entry or {}).get("fill", "plain")
                mwin = (entry or {}).get("main_window")
                rc, _p, err = sv.render_image(
                    src, out, fit="cover",
                    fill=("black" if mode == "plain" else mode),
                    main_window=(None if mode == "plain" else mwin),
                )
                if rc != 0 or not os.path.isfile(out):
                    self.send_error(500, err or "Render failed")
                    return
                rstate[name] = _static_sig(src, entry)
                save_static_render_state(folder, rstate)
            safe_name = os.path.basename(f"{name}_span.jpg").replace('"', "").replace("\r", "").replace("\n", "")
            with open(out, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self._write_all(raw)
            return
        if u.path == "/api/playback/state":
            self._send_json({"ok": True, "state": ve.load_state(), "engine": ve.get_status(), "active_photo": get_cached_wallpaper_name()})
            return
        if u.path == "/api/rgb/config":
            qs = urllib.parse.parse_qs(u.query)
            nm = (qs.get("name") or [""])[0]
            ov = find_rgb_override(nm)
            self._send_json({"ok": True, "config": load_rgb_config(), "override": ov[1] if ov else None})
            return
        if u.path == "/api/photo":
            qs = urllib.parse.parse_qs(u.query)
            folder = (qs.get("folder") or [get_static_dir()])[0].strip()
            name = (qs.get("name") or [""])[0]
            meta = get_photo_meta(folder, name)
            if not meta:
                self.send_error(404, "Image not found")
                return
            ff = sv.find_tool("ffmpeg")
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-i", meta["path"],
                   "-vf", "scale='min(1600,iw)':-2", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "pipe:1"]
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode != 0 or not r.stdout:
                self.send_error(500, r.stderr.decode("utf-8", "ignore")[-300:])
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(r.stdout)))
            self.send_header("X-Image-Width", str(meta["vw"]))
            self.send_header("X-Image-Height", str(meta["vh"]))
            self.end_headers()
            self._write_all(r.stdout)
            return
        if u.path == "/api/monitors":
            self._send_json({
                "windows": sv.windows_monitors(),
                "layout": enrich_layout(),
            })
            return
        if u.path == "/api/pattern":
            p = os.path.join(HERE, "pattern_spanned.png")
            if not os.path.isfile(p):
                self.send_error(404)
                return
            self._send_file(p, "image/png")
            return
        if u.path == "/api/aifill":
            qs = urllib.parse.parse_qs(u.query)
            name = os.path.basename((qs.get("name") or [""])[0])
            kind = (qs.get("kind") or ["filled"])[0]
            p = find_ai_file(name, kind)
            if not p:
                self.send_error(404)
                return
            ext = os.path.splitext(p)[1].lower()
            ctype = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            self._send_file(p, ctype)
            return
        if u.path == "/api/frame":
            qs = urllib.parse.parse_qs(u.query)
            vfolder = (qs.get("folder") or [get_videos_dir()])[0].strip()
            name = (qs.get("name") or [""])[0]
            at = float((qs.get("at") or ["3"])[0])
            meta = get_video_meta(name, vfolder)
            if not meta:
                self.send_error(404, "Video not found")
                return
            t = min(max(0.0, at), max(0.0, meta["dur"] - 0.1)) if meta["dur"] else 0.0
            ff = sv.find_tool("ffmpeg")
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", meta["path"],
                   "-vf", "scale='min(1280,iw)':-2", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "pipe:1"]
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode != 0 or not r.stdout:
                self.send_error(500, r.stderr.decode("utf-8", "ignore")[-300:])
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(r.stdout)))
            self.send_header("X-Video-Width", str(meta["vw"]))
            self.send_header("X-Video-Height", str(meta["vh"]))
            self.send_header("X-Video-Duration", f"{meta['dur']:.2f}")
            self.end_headers()
            self._write_all(r.stdout)
            return
        self.send_error(404)

    def _apply_save(self, body):
        folder = (body.get("folder") or get_videos_dir()).strip()
        name = body.get("name", "")
        mode = body.get("mode", "plain")
        mwin = body.get("main_window", "")
        if not name or not find_video_path(name, folder):
            return False, "Video not found"
        fr = load_framing(folder)
        if mode == "plain":
            fr.pop(name, None)
        else:
            entry = {"main_window": mwin, "fill": mode}
            if mode == "ai" and is_lively_videos_dir(folder):
                entry["fallback"] = fr.get(name, {}).get("fallback", "mirror")
            fr[name] = entry
        save_framing(fr, folder)
        return True, f"Saved framing for {name} ({mode})."

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/shutdown":
            ln = int(self.headers.get("Content-Length", "0"))
            if ln:
                self.rfile.read(ln)
            self._send_json({"ok": True})
            threading.Timer(0.05, self.server.shutdown).start()
            return
        ln = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}

        if is_editor_only() and u.path in EDITOR_ONLY_BLOCKED:
            self._send_json({"ok": False, "error": "Disabled in Editor-Only mode (wallpapers and RGB are managed manually)."}, 403)
            return

        try:
            if u.path == "/api/view":
                v = "videos" if (body.get("view") == "videos") else "photos"
                sv.save_config({"last_view": v}, local=True)
                self._send_json({"ok": True, "view": v})
                return

            if u.path == "/api/videos/folder":
                folder = (body.get("folder") or "").strip().strip('"')
                if not folder or not os.path.isdir(folder):
                    self._send_json({"ok": False, "error": f"Folder not found: {folder}"}, 400)
                    return
                sv.save_config({"videos_dir": folder}, local=True)
                self._send_json({
                    "ok": True, "folder": folder, "output_dir": video_output_dir(folder),
                    "is_lively": is_lively_videos_dir(folder), "items": list_originals(folder),
                })
                return

            if u.path == "/api/videos/browse":
                chosen = browse_folder_dialog((body.get("initial") or get_videos_dir()).strip())
                if not chosen:
                    self._send_json({"ok": True, "cancelled": True})
                    return
                sv.save_config({"videos_dir": chosen}, local=True)
                self._send_json({
                    "ok": True, "cancelled": False, "folder": chosen, "output_dir": video_output_dir(chosen),
                    "is_lively": is_lively_videos_dir(chosen), "items": list_originals(chosen),
                })
                return

            if u.path == "/api/videos/reset-lively":
                folder = get_dirs()[1]
                sv.save_config({"videos_dir": folder}, local=True)
                self._send_json({
                    "ok": True, "folder": folder, "output_dir": video_output_dir(folder),
                    "is_lively": True, "items": list_originals(folder),
                })
                return

            if u.path == "/api/save":
                ok, msg = self._apply_save(body)
                self._send_json({"ok": ok, "message": msg, "error": None if ok else msg}, 200 if ok else 400)
                return

            if u.path == "/api/render":
                ok, msg = self._apply_save(body)
                if not ok:
                    self._send_json({"ok": False, "error": msg}, 400)
                    return
                folder = (body.get("folder") or get_videos_dir()).strip()
                name = body["name"]
                src = find_video_path(name, folder)
                out = os.path.join(video_output_dir(folder), f"{name}_span.mp4")
                rc, err = render_custom_video(src, out, body.get("mode", "plain"), body.get("main_window", ""))
                if rc != 0:
                    self._send_json({"ok": False, "error": err or "Render failed"}, 500)
                    return
                if body.get("mode") == "ai" and sv.ai_backdrop(name) is None:
                    self._send_json({"ok": True, "message": f"Rendered {name}_span.mp4 using mirror fallback (no _filled.png yet — open AI Backdrops tab)."})
                    return
                out_name = os.path.basename(video_output_dir(folder))
                self._send_json({"ok": True, "out": out, "message": f"Rendered {name}_span.mp4 into {out_name}\\!"})
                return

            if u.path == "/api/render-new":
                folder = (body.get("folder") or get_videos_dir()).strip()
                items = list_originals(folder)
                todo = [it for it in items if not it["rendered"]]
                out_dir = video_output_dir(folder)
                out_name = os.path.basename(out_dir) if out_dir else "Spanned"
                if not todo:
                    self._send_json({"ok": True, "message": f"All videos in this folder are already rendered in {out_name}\\."})
                    return
                fr = load_framing(folder)
                done = 0
                for it in todo:
                    e = fr.get(it["name"])
                    mode = (e or {}).get("fill", "plain")
                    mwin = (e or {}).get("main_window", "")
                    out = os.path.join(out_dir, f"{it['name']}_span.mp4")
                    rc, err = render_custom_video(it["path"], out, mode, mwin)
                    if rc != 0:
                        self._send_json({"ok": False, "error": f"Failed on {it['name']}: {err}"}, 500)
                        return
                    done += 1
                self._send_json({"ok": True, "message": f"Rendered {done} video(s) into {out_name}\\."})
                return

            if u.path == "/api/render-all-redo":
                folder = (body.get("folder") or get_videos_dir()).strip()
                items = list_originals(folder)
                fr = load_framing(folder)
                out_dir = video_output_dir(folder)
                done = 0
                for it in items:
                    e = fr.get(it["name"])
                    mode = (e or {}).get("fill", "plain")
                    mwin = (e or {}).get("main_window", "")
                    out = os.path.join(out_dir, f"{it['name']}_span.mp4")
                    rc, err = render_custom_video(it["path"], out, mode, mwin)
                    if rc != 0:
                        self._send_json({"ok": False, "error": f"Failed on {it['name']}: {err}"}, 500)
                        return
                    done += 1
                self._send_json({"ok": True, "message": f"Re-rendered all {done} video(s) for the current monitor layout."})
                return

            if u.path == "/api/archive":
                name = os.path.basename(body.get("name", ""))
                vp = find_video_path(name)
                if not vp:
                    self._send_json({"ok": False, "error": "Video not found"}, 404)
                    return
                _lib, _orig, span_dir, arch_dir = get_dirs()
                span_file = os.path.join(span_dir, name + "_span.mp4")
                ps_cmd = (
                    f"New-Item -ItemType Directory -Force -Path '{arch_dir}' | Out-Null; "
                    f"Move-Item -LiteralPath '{vp}' -Destination '{os.path.join(arch_dir, os.path.basename(vp))}' -Force; "
                    f"if (Test-Path -LiteralPath '{span_file}') {{ Remove-Item -LiteralPath '{span_file}' -Force }}"
                )
                r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True)
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                fr = load_framing()
                if name in fr:
                    fr.pop(name, None)
                    save_framing(fr)
                self._send_json({"ok": True, "message": f"Archived {name} (moved to archive/ and removed spanned render)."})
                return

            if u.path == "/api/ai/settings":
                prov = (body.get("ai_provider") or "none").strip().lower()
                mdl = (body.get("ai_model") or "").strip()
                key = (body.get("ai_api_key") or "").strip()
                sv.save_config({"ai_provider": prov, "ai_model": mdl}, local=False)
                if key:
                    sv.save_config({"ai_api_key": key}, local=True)
                self._send_json({"ok": True, "message": f"Saved AI settings (provider: {prov})."})
                return

            if u.path == "/api/ai/test":
                cfg = sv.load_config()
                prov = (body.get("ai_provider") or cfg.get("ai_provider") or "none").strip().lower()
                if prov not in ("gemini", "openai"):
                    self._send_json({"ok": False, "error": "Select Google Gemini or OpenAI provider first."}, 400)
                    return
                mdl = (body.get("ai_model") or cfg.get("ai_model") or aifill.DEFAULT_MODELS[prov]).strip()
                key = (body.get("ai_api_key") or cfg.get("ai_api_key") or "").strip()
                if not key:
                    self._send_json({"ok": False, "error": f"No API key provided or saved for '{prov}'."}, 400)
                    return
                try:
                    if prov == "gemini":
                        test_url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(mdl, safe='')}?key={urllib.parse.quote(key, safe='')}"
                        req = urllib.request.Request(test_url, headers={"User-Agent": "SpanVideo-Studio"})
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            resp.read()
                        self._send_json({
                            "ok": True,
                            "message": f"Connected! Gemini model '{mdl}' is valid. (Note: Gemini image generation requires billing enabled in Google AI Studio; free tier has 0 image quota.)"
                        })
                    else:
                        test_url = f"https://api.openai.com/v1/models/{urllib.parse.quote(mdl, safe='')}"
                        req = urllib.request.Request(test_url, headers={"Authorization": f"Bearer {key}", "User-Agent": "SpanVideo-Studio"})
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            resp.read()
                        self._send_json({"ok": True, "message": f"Connected! OpenAI model '{mdl}' is valid and ready."})
                except urllib.error.HTTPError as e:
                    err = e.read().decode("utf-8", "ignore").replace(key, "<REDACTED>")
                    if prov == "gemini" and e.code == 404:
                        self._send_json({"ok": False, "error": f"Gemini model '{mdl}' not found (404). Try 'gemini-2.5-flash-image' or 'gemini-3.1-flash-image'."}, 400)
                    elif prov == "openai" and e.code == 404:
                        self._send_json({"ok": False, "error": f"OpenAI model '{mdl}' not found (404). Try 'gpt-image-1'."}, 400)
                    elif e.code in (400, 401, 403):
                        self._send_json({"ok": False, "error": f"API key rejected (HTTP {e.code}): {err[:220]}"}, 400)
                    else:
                        self._send_json({"ok": False, "error": f"API test failed (HTTP {e.code}): {err[:220]}"}, 400)
                except Exception as e:
                    self._send_json({"ok": False, "error": f"API test failed: {str(e).replace(key, '<REDACTED>')}"}, 500)
                return

            if u.path == "/api/ai/template":
                name = os.path.basename(body.get("name", ""))
                mwin = body.get("main_window")
                out, entry, prompt = aifill.build_template(name, main_window=mwin)
                self._send_json({"ok": True, "message": f"Built template {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']}).", "prompt": prompt})
                return

            if u.path == "/api/ai/upload":
                name = os.path.basename(body.get("name", ""))
                b64 = body.get("b64", "")
                if not name or not b64:
                    self._send_json({"ok": False, "error": "Missing name or image data"}, 400)
                    return
                raw = base64.b64decode(b64)
                kit = load_kit()
                entry = kit.get(name)
                if not entry:
                    _, entry, _ = aifill.build_template(name)
                out = os.path.join(sv.AIDIR, name + "_filled.png")
                aifill._normalize_filled_image(raw, out, entry["kit_w"], entry["kit_h"])
                self._send_json({"ok": True, "message": f"Saved {name}_filled.png ({entry['kit_w']}x{entry['kit_h']})."})
                return

            if u.path == "/api/ai/generate":
                prompt = body.get("prompt")
                if body.get("all"):
                    fr = load_framing()
                    names = [k for k, v in fr.items() if not k.startswith("_") and v.get("fill") == "ai"]
                    if not names:
                        self._send_json({"ok": False, "error": "No wallpapers with fill='ai' in framing.json"}, 400)
                        return
                    for nm in names:
                        aifill.generate_ai_backdrop(nm, prompt=prompt)
                    self._send_json({"ok": True, "message": f"Generated {len(names)} AI backdrop(s) via BYOK API."})
                    return
                name = os.path.basename(body.get("name", ""))
                mwin = body.get("main_window")
                if mwin and find_video_path(name):
                    fr = load_framing()
                    fr[name] = {
                        "main_window": mwin,
                        "fill": "ai",
                        "fallback": fr.get(name, {}).get("fallback", "mirror"),
                    }
                    save_framing(fr)
                out, entry = aifill.generate_ai_backdrop(name, prompt=prompt, main_window=mwin)
                if body.get("render"):
                    src = find_video_path(name)
                    out_v = os.path.join(video_output_dir(), f"{name}_span.mp4")
                    rc, err = render_custom_video(src, out_v, "ai", mwin or "")
                    if rc != 0:
                        self._send_json({"ok": False, "error": f"Generated {os.path.basename(out)}, but render failed: {err}"}, 500)
                        return
                    self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']}) and rendered {name}_span.mp4!"})
                    return
                self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']})."})
                return

            if u.path == "/api/ai/apply":
                fr = load_framing()
                names = [k for k, v in fr.items() if not k.startswith("_") and v.get("fill") == "ai"]
                if not names:
                    self._send_json({"ok": False, "error": "No AI-filled wallpapers found in framing.json."}, 400)
                    return
                for nm in names:
                    src = find_video_path(nm)
                    if src:
                        out_v = os.path.join(video_output_dir(), f"{nm}_span.mp4")
                        rc, err = render_custom_video(src, out_v, "ai", fr[nm].get("main_window", ""))
                        if rc != 0:
                            self._send_json({"ok": False, "error": f"Failed on {nm}: {err}"}, 500)
                            return
                self._send_json({"ok": True, "message": f"Re-rendered {len(names)} AI wallpaper(s)."})
                return

            if u.path == "/api/layout/detect":
                diags = body.get("diagonals") or {}
                gap_mm = float(body.get("gap_mm") or 0.0)
                diag_args = [f"{k}={float(v)}" for k, v in diags.items()] or ["27"]
                ns = argparse.Namespace(diagonal=diag_args, gap_mm=gap_mm, layout=sv.DEFAULT_LAYOUT)
                sv.cmd_detect(ns)
                self._send_json({"ok": True, "message": "Detected Windows monitors and saved layout.json."})
                return

            if u.path == "/api/layout/nudge":
                mon = body.get("monitor", "")
                x_mm = float(body.get("x_mm") or 0.0)
                y_mm = float(body.get("y_mm") or 0.0)
                ns = argparse.Namespace(monitor=mon, x_mm=x_mm, y_mm=y_mm, layout=sv.DEFAULT_LAYOUT)
                sv.cmd_nudge(ns)
                self._send_json({"ok": True, "message": f"Nudged {mon} by ({x_mm:+.1f}mm, {y_mm:+.1f}mm)."})
                return

            if u.path == "/api/layout/pattern":
                rc, out = sv.make_pattern(sv.DEFAULT_LAYOUT)
                if rc != 0:
                    self._send_json({"ok": False, "error": "Failed to generate pattern_spanned.png"}, 500)
                    return
                self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)}. Set it as a spanned wallpaper to check bezel alignment."})
                return

            if u.path == "/api/photos/folder":
                folder = (body.get("folder") or "").strip().strip('"')
                if not folder or not os.path.isdir(folder):
                    self._send_json({"ok": False, "error": f"Folder not found: {folder}"}, 400)
                    return
                sv.save_config({"static_photos_dir": folder}, local=True)
                self._send_json({"ok": True, "folder": folder, "items": list_static_photos(folder)})
                return

            if u.path == "/api/photos/browse":
                chosen = browse_folder_dialog((body.get("initial") or get_static_dir()).strip())
                if not chosen:
                    self._send_json({"ok": True, "cancelled": True})
                    return
                sv.save_config({"static_photos_dir": chosen}, local=True)
                self._send_json({"ok": True, "cancelled": False, "folder": chosen, "items": list_static_photos(chosen)})
                return

            if u.path == "/api/photos/save":
                folder = (body.get("folder") or get_static_dir()).strip()
                name = body.get("name", "")
                mode = body.get("mode", "plain")
                mwin = body.get("main_window", "")
                if not find_static_photo(folder, name):
                    self._send_json({"ok": False, "error": "Image not found"}, 404)
                    return
                fr = load_static_framing(folder)
                if mode == "plain":
                    fr.pop(name, None)
                else:
                    fr[name] = {"main_window": mwin, "fill": mode}
                save_static_framing(folder, fr)
                self._send_json({"ok": True, "message": f"Saved static framing for {name} ({mode})."})
                return

            if u.path == "/api/photos/render":
                folder = (body.get("folder") or get_static_dir()).strip()
                name = body.get("name", "")
                mode = body.get("mode", "plain")
                mwin = body.get("main_window", "")
                src = find_static_photo(folder, name)
                if not src:
                    self._send_json({"ok": False, "error": "Image not found"}, 404)
                    return
                fr = load_static_framing(folder)
                if mode == "plain":
                    fr.pop(name, None)
                else:
                    fr[name] = {"main_window": mwin, "fill": mode}
                save_static_framing(folder, fr)
                out = os.path.join(static_spanned_dir(folder), f"{name}_span.jpg")
                rc, p, err = sv.render_image(
                    src, out, fit="cover",
                    fill=("black" if mode == "plain" else mode),
                    main_window=(None if mode == "plain" else mwin),
                )
                if rc != 0:
                    self._send_json({"ok": False, "error": err or "Render failed"}, 500)
                    return
                rstate = load_static_render_state(folder)
                rstate[name] = _static_sig(src, fr.get(name))
                save_static_render_state(folder, rstate)
                out_name = os.path.basename(static_spanned_dir(folder))
                self._send_json({"ok": True, "out": out, "message": f"Rendered {name}_span.jpg ({p['out'][0]}x{p['out'][1]}) into {out_name}\\!"})
                return

            if u.path == "/api/photos/render-new":
                folder = (body.get("folder") or get_static_dir()).strip()
                items = list_static_photos(folder)
                out_dir = static_spanned_dir(folder)
                out_name = os.path.basename(out_dir) if out_dir else "Spanned"
                todo = [it for it in items if (not it["rendered"]) or it.get("stale")]
                if not todo:
                    self._send_json({"ok": True, "message": f"All photos in this folder are already up to date in {out_name}\\."})
                    return
                fr = load_static_framing(folder)
                rstate = load_static_render_state(folder)
                done = 0
                for it in todo:
                    e = fr.get(it["name"])
                    mode = (e or {}).get("fill", "plain")
                    mwin = (e or {}).get("main_window")
                    out = os.path.join(out_dir, f"{it['name']}_span.jpg")
                    rc, _p, err = sv.render_image(
                        it["path"], out, fit="cover",
                        fill=("black" if mode == "plain" else mode),
                        main_window=(None if mode == "plain" else mwin),
                    )
                    if rc != 0:
                        self._send_json({"ok": False, "error": f"Failed on {it['name']}: {err}"}, 500)
                        return
                    rstate[it["name"]] = _static_sig(it["path"], e)
                    done += 1
                save_static_render_state(folder, rstate)
                self._send_json({"ok": True, "message": f"Rendered {done} new/edited photo(s) into {out_name}\\."})
                return

            if u.path == "/api/photos/apply":
                folder = (body.get("folder") or get_static_dir()).strip()
                name = body.get("name", "")
                mode = body.get("mode", "plain")
                mwin = body.get("main_window", "")
                src = find_static_photo(folder, name)
                if not src:
                    self._send_json({"ok": False, "error": "Image not found"}, 404)
                    return
                fr = load_static_framing(folder)
                if mode == "plain":
                    fr.pop(name, None)
                else:
                    fr[name] = {"main_window": mwin, "fill": mode}
                save_static_framing(folder, fr)
                out = os.path.join(static_spanned_dir(folder), f"{name}_span.jpg")
                rc, p, err = sv.render_image(
                    src, out, fit="cover",
                    fill=("black" if mode == "plain" else mode),
                    main_window=(None if mode == "plain" else mwin),
                )
                if rc != 0:
                    self._send_json({"ok": False, "error": err or "Render failed"}, 500)
                    return
                rstate = load_static_render_state(folder)
                rstate[name] = _static_sig(src, fr.get(name))
                save_static_render_state(folder, rstate)
                ve.cmd_stop()
                st_cur = ve.save_state({"mode": "photo_single"})
                ok_ap, msg_ap = apply_windows_span_wallpaper(out, position=int(st_cur.get("photo_fit", 5)))
                if not ok_ap:
                    self._send_json({"ok": False, "error": f"Rendered, but setting wallpaper failed: {msg_ap}"}, 500)
                    return
                if body.get("clean_others"):
                    clean_unused_static_renders(folder)
                self._send_json({"ok": True, "message": f"Rendered {name}_span.jpg ({p['out'][0]}x{p['out'][1]}) and set live as your single Windows Span wallpaper!"})
                return

            if u.path == "/api/photos/reset-default":
                folder = sv.load_config()["photos_originals_dir"]
                sv.save_config({"static_photos_dir": folder}, local=True)
                self._send_json({"ok": True, "folder": folder, "items": list_static_photos(folder)})
                return

            if u.path == "/api/photos/clean":
                folder = (body.get("folder") or get_static_dir()).strip()
                if not folder or not os.path.isdir(folder):
                    self._send_json({"ok": False, "error": "Photos folder not found"}, 404)
                    return
                removed, kept = clean_unused_static_renders(folder)
                kept_note = f" Kept active: {kept}." if kept else ""
                self._send_json({
                    "ok": True, "removed": removed, "kept": kept,
                    "message": f"Removed {removed} unused render(s) from Spanned\\ (saved framings preserved).{kept_note}"
                })
                return

            if u.path == "/api/photos/apply-slideshow":
                folder = (body.get("folder") or get_static_dir()).strip()
                if not folder or not os.path.isdir(folder):
                    self._send_json({"ok": False, "error": "Photos folder not found"}, 404)
                    return
                items = list_static_photos(folder)
                out_dir = static_spanned_dir(folder)
                out_name = os.path.basename(out_dir) if out_dir else "Spanned"
                todo = [it for it in items if (not it["rendered"]) or it.get("stale")]
                fr = load_static_framing(folder)
                rstate = load_static_render_state(folder)
                done = 0
                for it in todo:
                    e = fr.get(it["name"])
                    mode = (e or {}).get("fill", "plain")
                    mwin = (e or {}).get("main_window")
                    out = os.path.join(out_dir, f"{it['name']}_span.jpg")
                    rc, _p, err = sv.render_image(
                        it["path"], out, fit="cover",
                        fill=("black" if mode == "plain" else mode),
                        main_window=(None if mode == "plain" else mwin),
                    )
                    if rc != 0:
                        self._send_json({"ok": False, "error": f"Failed on {it['name']}: {err}"}, 500)
                        return
                    rstate[it["name"]] = _static_sig(it["path"], e)
                    done += 1
                if done:
                    save_static_render_state(folder, rstate)
                has_imgs = False
                if out_dir and os.path.isdir(out_dir):
                    for fn in os.listdir(out_dir):
                        ext = os.path.splitext(fn)[1].lower()
                        if ext in IMAGE_EXTS and os.path.splitext(fn)[0].endswith("_span"):
                            has_imgs = True
                            break
                if not has_imgs:
                    self._send_json({"ok": False, "error": f"No rendered *_span images found in {out_name}\\."}, 400)
                    return
                ve.cmd_stop()
                st_cur = ve.load_state()
                tick_ms = max(1, int(st_cur.get("photo_interval_min", 1))) * 60000
                shuf = bool(st_cur.get("photo_shuffle", True))
                pos = int(st_cur.get("photo_fit", 5))
                ve.save_state({"mode": "photo_slideshow", "photo_folder": out_dir})
                ok_ss, msg_ss = apply_windows_span_slideshow(out_dir, tick_ms=tick_ms, shuffle=shuf, position=pos)
                if not ok_ss:
                    self._send_json({"ok": False, "error": f"Setting Windows slideshow failed: {msg_ss}"}, 500)
                    return
                prefix = f"Rendered {done} photo(s) and set " if done else "Set "
                self._send_json({"ok": True, "rendered": done, "message": f"{prefix}{out_name}\\ as your live Windows Span slideshow!"})
                return

            if u.path == "/api/playback/photo-slideshow":
                folder = (body.get("folder") or get_static_dir()).strip()
                out_dir = static_spanned_dir(folder) if (folder and os.path.isdir(folder)) else sv.load_config()["photos_spanned_dir"]
                fit = int(body.get("fit") or 5)
                iv_min = max(1, int(body.get("interval_min") or 1))
                shuf = bool(body.get("shuffle", True))
                ve.cmd_stop()
                ve.save_state({"mode": "photo_slideshow", "photo_folder": out_dir, "photo_fit": fit, "photo_interval_min": iv_min, "photo_shuffle": shuf})
                ok_ss, msg_ss = apply_windows_span_slideshow(out_dir, tick_ms=iv_min * 60000, shuffle=shuf, position=fit)
                if not ok_ss:
                    self._send_json({"ok": False, "error": msg_ss}, 500)
                    return
                self._send_json({"ok": True, "message": f"Active: Photo slideshow every {iv_min} min (shuffle={'on' if shuf else 'off'})."})
                return

            if u.path == "/api/playback/video-start":
                mode = "video_single" if body.get("mode") == "video_single" else "video_rotation"
                vfolder = (body.get("folder") or get_videos_dir()).strip()
                out_dir = video_output_dir(vfolder)
                vname = (body.get("video") or "").strip()
                if body.get("save_mode") and vname:
                    self._apply_save({"folder": vfolder, "name": vname, "mode": body.get("save_mode"), "main_window": body.get("main_window", "")})
                if vname:
                    span_mp4 = os.path.join(out_dir, f"{vname}_span.mp4")
                    if not os.path.isfile(span_mp4):
                        src_v = find_video_path(vname, vfolder)
                        if src_v:
                            fr = load_framing(vfolder)
                            e = fr.get(vname) or {}
                            rc, err = render_custom_video(src_v, span_mp4, e.get("fill", "plain"), e.get("main_window", ""))
                            if rc != 0:
                                self._send_json({"ok": False, "error": f"Render failed: {err}"}, 500)
                                return
                ve.save_state({
                    "mode": mode,
                    "video_folder": out_dir,
                    "video_active": (f"{vname}_span.mp4" if vname else ve.load_state().get("video_active", "")),
                    "video_interval_min": max(1, int(body.get("video_interval_min") or 30)),
                    "video_shuffle": bool(body.get("video_shuffle", True)),
                    "pause_on_fullscreen": bool(body.get("pause_on_fullscreen", True)),
                    "free_vram_on_game": bool(body.get("free_vram_on_game", True)),
                    "video_paused": False,
                })
                res = ve.cmd_start(f"{vname}_span.mp4" if vname else "")
                label = "single looping video" if mode == "video_single" else "video rotation"
                self._send_json({"ok": bool(res.get("ok")), "message": f"Started {label} via lightweight mpv engine!"})
                return

            if u.path == "/api/playback/video-control":
                act = (body.get("action") or "").strip()
                if act == "stop":
                    ve.cmd_stop()
                    st_cur = ve.load_state()
                    if st_cur.get("mode", "").startswith("video"):
                        ve.save_state({"mode": "photo_slideshow"})
                    self._send_json({"ok": True, "message": "Stopped video engine and restored static desktop wallpaper."})
                    return
                if act == "next":
                    ve.write_cmd("next") if ve.is_pid_alive(ve._read_pid()) else ve.cmd_start()
                    self._send_json({"ok": True, "message": "Switched to next video."})
                    return
                if act == "toggle-pause":
                    if ve.is_pid_alive(ve._read_pid()):
                        ve.write_cmd("toggle-pause")
                    else:
                        ve.save_state({"video_paused": not bool(ve.load_state().get("video_paused"))})
                    self._send_json({"ok": True, "message": "Toggled video pause/resume."})
                    return
                self._send_json({"ok": False, "error": f"Unknown action: {act}"}, 400)
                return

            if u.path == "/api/playback/screensaver":
                st = ve.save_state({
                    "screensaver_enabled": bool(body.get("screensaver_enabled")),
                    "screensaver_timeout_min": max(1, int(body.get("screensaver_timeout_min") or 10)),
                })
                if body.get("test"):
                    if st.get("mode") in ("video_single", "video_rotation"):
                        pyw = shutil.which("pythonw") or sys.executable
                        subprocess.Popen([pyw, os.path.join(HERE, "video_engine.py"), "screensaver"], creationflags=0x08000008)
                    else:
                        os.makedirs(RGB_DIR, exist_ok=True)
                        with open(os.path.join(RGB_DIR, "ss-trigger.txt"), "w", encoding="utf-8") as f:
                            f.write("1")
                    self._send_json({"ok": True, "message": "Triggered synced screensaver!"})
                    return
                self._send_json({"ok": True, "message": f"Saved screensaver settings ({'On, ' + str(st['screensaver_timeout_min']) + ' min' if st['screensaver_enabled'] else 'Off'})."})
                return

            if u.path == "/api/rgb/config":
                cfg = save_rgb_config(body)
                self._send_json({"ok": True, "config": cfg, "message": f"Saved RGB config (pastel {int(cfg['pastel_strength']*100)}%, fallback #{cfg['fallback_hex']})."})
                return

            if u.path == "/api/rgb/preview":
                view = (body.get("view") or "photos").strip()
                fdir = (body.get("folder") or "").strip()
                name = (body.get("name") or "").strip()
                cand = (body.get("path") or "").strip()
                if view == "photos":
                    cand = find_rendered_static_photo(fdir, name) or find_static_photo(fdir, name) or cand
                else:
                    out_v = os.path.join(video_output_dir(fdir), f"{name}_span.mp4")
                    cand = out_v if os.path.isfile(out_v) else (find_video_path(name, fdir) or cand)
                res = preview_rgb_for_file(cand)
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if u.path == "/api/rgb/override":
                name = os.path.basename((body.get("name") or "").strip())
                if not name:
                    self._send_json({"ok": False, "error": "Missing wallpaper name"}, 400)
                    return
                pals = load_rgb_palettes()
                existing = find_rgb_override(name)
                if body.get("clear"):
                    if existing and existing[0] in pals:
                        pals.pop(existing[0], None)
                        save_rgb_palettes(pals)
                    self._send_json({"ok": True, "message": f"Cleared custom RGB override for {name}."})
                    return
                cols = [str(c).strip().lstrip("#").lower() for c in (body.get("colours") or []) if str(c).strip()]
                if not cols:
                    self._send_json({"ok": False, "error": "No colours supplied"}, 400)
                    return
                shares = [0.55, 0.25, 0.20]
                key = existing[0] if existing else name
                pals[key] = {"strength": 5, "palette": [{"hex": c, "share": shares[i] if i < len(shares) else 0.1} for i, c in enumerate(cols[:3])]}
                save_rgb_palettes(pals)
                self._send_json({"ok": True, "message": f"Saved custom RGB override for {key}."})
                return

            if u.path == "/api/rgb/sync-now":
                ok_s, msg_s = trigger_rgb_hardware_sync((body.get("path") or "").strip())
                self._send_json({"ok": ok_s, "message": msg_s}, 200 if ok_s else 500)
                return

            if u.path == "/api/open-folder":
                which = (body.get("which") or "").strip().lower()
                if which == "win_bg":
                    subprocess.Popen(["cmd.exe", "/c", "start", "", "ms-settings:personalization-background"])
                    self._send_json({"ok": True, "message": "Opened Windows Background settings."})
                    return
                _lib, orig_dir, span_dir, arch_dir = get_dirs()
                view = (body.get("view") or "photos").strip().lower()
                raw_dir = (body.get("folder") or "").strip()
                sdir = raw_dir if view == "photos" else get_static_dir()
                vdir = (raw_dir if view == "videos" and raw_dir else get_videos_dir())
                if not sdir:
                    sdir = get_static_dir()
                mapping = {
                    "originals": orig_dir,
                    "custom_span": span_dir,
                    "archive": arch_dir,
                    "static_source": sdir,
                    "static_spanned": static_spanned_dir(sdir),
                    "active_source": sdir if view == "photos" else vdir,
                    "active_out": static_spanned_dir(sdir) if view == "photos" else video_output_dir(vdir),
                }
                target = mapping.get(which)
                if not target:
                    self._send_json({"ok": False, "error": "Unknown folder target"}, 400)
                    return
                os.makedirs(target, exist_ok=True)
                subprocess.Popen(["explorer.exe", target])
                self._send_json({"ok": True, "message": f"Opened {target}"})
                return

            self.send_error(404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)


def open_app_window(url):
    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LocalAppData", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1360,860"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    if is_editor_only():
        view = "photos"
    elif "--videos" in sys.argv:
        view = "videos"
    elif "--photos" in sys.argv:
        view = "photos"
    else:
        view = "videos" if sv.load_config().get("last_view") == "videos" else "photos"
    url = f"http://127.0.0.1:{port}/?view={view}"
    print(f"SpanWallpaper Studio running at {url}  (Ctrl+C or click Close in app to exit)", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.3, lambda: open_app_window(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
