#!/usr/bin/env python3
"""
Lightweight native mpv video wallpaper & screensaver engine (stdlib-only).
Attaches a hardware-decoded D3D11 mpv child window behind desktop icons (WorkerW),
handles zero-gap IPC video switching, fullscreen/game VRAM release, RGB triggers,
and synced fullscreen video screensaver.
"""
import ctypes
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
SUITE_DIR = os.path.dirname(HERE)
CFG_FILE = os.path.join(HERE, "config.json")
CFG_LOCAL_FILE = os.path.join(HERE, "config.local.json")
STATE_FILE = os.path.join(HERE, "playback-state.json")
PID_FILE = os.path.join(HERE, "video-engine.pid")
CMD_FILE = os.path.join(HERE, "video-cmd.json")
PIPE_NAME = r"\\.\pipe\spanwallpaper-mpv"
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4v")

DEFAULT_STATE = {
    "mode": "photo_slideshow",
    "photo_folder": "",
    "photo_interval_min": 1,
    "photo_shuffle": True,
    "photo_fit": 5,
    "video_folder": "",
    "video_active": "",
    "video_interval_min": 30,
    "video_shuffle": True,
    "video_paused": False,
    "pause_on_fullscreen": True,
    "free_vram_on_game": True,
    "screensaver_enabled": False,
    "screensaver_timeout_min": 10,
}


def load_merged_config():
    cfg = {}
    for p in (CFG_FILE, CFG_LOCAL_FILE):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                cfg.update(d)
        except (OSError, ValueError):
            pass
    return cfg


def default_video_spanned_dir():
    cfg = load_merged_config()
    vspan = (cfg.get("videos_spanned_dir") or "").strip()
    if vspan and os.path.isdir(vspan):
        return vspan
    vdir = (cfg.get("videos_dir") or cfg.get("videos_originals_dir") or "").strip()
    if vdir:
        base_orig = os.path.normcase(os.path.abspath(cfg.get("videos_originals_dir") or ""))
        if base_orig and os.path.normcase(os.path.abspath(vdir)) == base_orig and vspan:
            return vspan
        return os.path.join(vdir, "Spanned")
    return os.path.join(SUITE_DIR, "wallpapers", "videos", "spanned")


def default_photo_spanned_dir():
    cfg = load_merged_config()
    pspan = (cfg.get("photos_spanned_dir") or "").strip()
    sdir = (cfg.get("static_photos_dir") or cfg.get("photos_originals_dir") or "").strip()
    if sdir:
        base_orig = os.path.normcase(os.path.abspath(cfg.get("photos_originals_dir") or ""))
        if base_orig and os.path.normcase(os.path.abspath(sdir)) == base_orig and pspan:
            return pspan
        sp = os.path.join(sdir, "Spanned")
        if os.path.isdir(sp):
            return sp
        return sdir
    return pspan or os.path.join(SUITE_DIR, "wallpapers", "photos", "spanned")


def load_state():
    st = dict(DEFAULT_STATE)
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            st.update(d)
    except (OSError, ValueError):
        pass
    if not st.get("photo_folder"):
        st["photo_folder"] = default_photo_spanned_dir()
    if not st.get("video_folder"):
        st["video_folder"] = default_video_spanned_dir()
    return st


def save_state(patch):
    st = load_state()
    st.update(patch)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)
        f.write("\n")
    os.replace(tmp, STATE_FILE)
    return st


def find_mpv():
    which = shutil.which("mpv")
    if which and os.path.isfile(which):
        return which
    local_bin = os.path.join(SUITE_DIR, "bin", "mpv.exe")
    if os.path.isfile(local_bin):
        return local_bin
    winget_root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet")
    for sub in ("Links\\mpv.exe", "Packages\\*mpv*\\**\\mpv.exe"):
        hits = glob.glob(os.path.join(winget_root, sub), recursive=True)
        for h in hits:
            if os.path.isfile(h):
                return h
    for pf in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        if pf:
            cand = os.path.join(pf, "mpv", "mpv.exe")
            if os.path.isfile(cand):
                return cand
    return None


def list_videos(folder):
    if not folder or not os.path.isdir(folder):
        return []
    out = []
    for fn in sorted(os.listdir(folder), key=str.lower):
        if fn.startswith("."):
            continue
        p = os.path.join(folder, fn)
        if os.path.isfile(p) and os.path.splitext(fn)[1].lower() in VIDEO_EXTS:
            out.append(p)
    return out


def resolve_video_path(st, target=""):
    vdir = st.get("video_folder") or default_video_spanned_dir()
    vids = list_videos(vdir)
    if not vids:
        return None
    want = (target or st.get("video_active") or "").strip()
    if want:
        if os.path.isfile(want):
            return want
        wnorm = want.lower()
        for v in vids:
            bn = os.path.basename(v).lower()
            stem = os.path.splitext(bn)[0]
            if bn == wnorm or stem == wnorm or stem == (wnorm + "_span"):
                return v
    return vids[0]


# ---------- Win32 / Desktop WorkerW / Monitor Helpers ----------
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32

try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_monitors():
    mons = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        mons.append({
            "l": int(r.left), "t": int(r.top), "r": int(r.right), "b": int(r.bottom),
            "primary": bool(mi.dwFlags & 1),
        })
        return 1

    user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    mons.sort(key=lambda m: (not m["primary"], m["l"], m["t"]))
    return mons


def virtual_bbox():
    ms = get_monitors()
    if not ms:
        return 0, 0, 1920, 1080
    x0 = min(m["l"] for m in ms)
    y0 = min(m["t"] for m in ms)
    x1 = max(m["r"] for m in ms)
    y1 = max(m["b"] for m in ms)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def _get_class_name(hwnd):
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def find_desktop_workerw():
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return 0
    res = ctypes.c_ulonglong(0)
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 1, 0, 1000, ctypes.byref(res))
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))

    # Win11 24H2+: WorkerW exists directly as child of Progman alongside SHELLDLL_DefView
    found_child = []
    C_PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)

    def child_cb(hwnd, _lp):
        if _get_class_name(hwnd) == "WorkerW":
            found_child.append(hwnd)
        return 1

    user32.EnumChildWindows(progman, C_PROC(child_cb), 0)
    if found_child:
        return found_child[0]

    # Classic Win10 / Win11 23H2: top-level WorkerW sibling after the window holding SHELLDLL_DefView
    workerw = [0]
    E_PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)

    def enum_cb(hwnd, _lp):
        shell = user32.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None)
        if shell:
            ww = user32.FindWindowExW(0, hwnd, "WorkerW", None)
            if ww:
                workerw[0] = ww
                return 0
        return 1

    user32.EnumWindows(E_PROC(enum_cb), 0)
    return workerw[0] or progman


def trigger_rgb_sync(media_path, style=5):
    rgb_dir = os.path.join(SUITE_DIR, "rgb")
    req_file = os.path.join(rgb_dir, "rgb-request.txt")
    rgb_ps1 = os.path.join(rgb_dir, "rgb-sync.ps1")
    lines = [f"STYLE:{style}"]
    for m in get_monitors():
        lines.append(f"MON:{m['l']},{m['t']},{m['r']},{m['b']},{1 if m['primary'] else 0}")
    lines.append(media_path)
    try:
        os.makedirs(rgb_dir, exist_ok=True)
        with open(req_file, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except OSError:
        return
    try:
        r = subprocess.run(
            ["schtasks.exe", "/run", "/tn", "Lively RGB sync"],
            capture_output=True, text=True, creationflags=0x08000000,
        )
        if r.returncode == 0:
            return
    except OSError:
        pass
    if os.path.isfile(rgb_ps1):
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
             "-File", rgb_ps1, "-RequestFile", req_file, "-NoRam"],
            creationflags=0x08000000,
        )


def mpv_ipc(cmd_list, retries=4):
    payload = (json.dumps({"command": cmd_list}) + "\n").encode("utf-8")
    for _ in range(retries):
        try:
            with open(PIPE_NAME, "r+b", buffering=0) as f:
                f.write(payload)
                line = f.readline()
                if line:
                    try:
                        return json.loads(line.decode("utf-8", "ignore"))
                    except ValueError:
                        return {"error": "bad json"}
                return {"error": "ok"}
        except OSError:
            time.sleep(0.15)
    return None


def _read_pid():
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 0


def is_pid_alive(pid):
    if pid <= 0:
        return False
    h = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == 259  # STILL_ACTIVE
        return False
    finally:
        kernel32.CloseHandle(h)


def _get_exe_path(pid):
    h = kernel32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return ""
    try:
        sz = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


GAME_PATH_HINTS = (
    "\\steam\\steamapps\\", "\\epic games\\", "\\xboxgames\\", "\\windowsapps\\",
    "\\riot games\\", "\\battle.net\\", "\\ubisoft\\", "\\ea games\\", "\\games\\",
)
BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
IGNORE_FULLSCREEN_EXES = {"explorer.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe", "applicationframehost.exe"}


def detect_foreground_state(host_hwnd):
    fg = user32.GetForegroundWindow()
    if not fg or fg == host_hwnd:
        return "none"
    cls = _get_class_name(fg)
    if cls in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return "none"
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
    exe_full = _get_exe_path(pid.value).lower()
    exe_name = os.path.basename(exe_full)
    if exe_name in IGNORE_FULLSCREEN_EXES or exe_name == "mpv.exe":
        return "none"

    rc = wintypes.RECT()
    if not user32.GetWindowRect(fg, ctypes.byref(rc)):
        return "none"
    hmon = user32.MonitorFromWindow(fg, 2)  # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    mr = mi.rcMonitor
    is_fs = (rc.left <= mr.left + 2 and rc.top <= mr.top + 2 and rc.right >= mr.right - 2 and rc.bottom >= mr.bottom - 2)
    if not is_fs:
        return "none"

    if any(h in exe_full for h in GAME_PATH_HINTS):
        return "game"
    if exe_name in BROWSER_EXES:
        return "fullscreen"
    return "nonbrowser_fs"


# ---------- Daemon Host Window & Runner ----------
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t


def _create_host_window(workerw):
    vx0, vy0, vw, vh = virtual_bbox()
    pt = POINT(vx0, vy0)
    user32.ScreenToClient(workerw, ctypes.byref(pt))
    hinst = kernel32.GetModuleHandleW(None)
    cls_name = f"SpanWallpaperHost_{os.getpid()}"

    @WNDPROC
    def wnd_proc(hwnd, msg, wp, lp):
        if msg == 0x0010:  # WM_CLOSE
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = 0x0003
    wc.lpfnWndProc = wnd_proc
    wc.hInstance = hinst
    wc.hbrBackground = gdi32.GetStockObject(4)  # BLACK_BRUSH
    wc.lpszClassName = cls_name
    user32.RegisterClassExW(ctypes.byref(wc))

    WS_CHILD = 0x40000000
    WS_VISIBLE = 0x10000000
    WS_CLIPSIBLINGS = 0x04000000
    hwnd = user32.CreateWindowExW(
        0, cls_name, "SpanWallpaperHost", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS,
        pt.x, pt.y, vw, vh, workerw, 0, hinst, None
    )
    return hwnd, wnd_proc, (pt.x, pt.y, vw, vh)


def _refresh_desktop():
    # Notify Windows Explorer to repaint the native wallpaper layer after WorkerW child exits
    user32.SystemParametersInfoW(0x0014, 0, None, 0x0002)
    progman = user32.FindWindowW("Progman", None)
    if progman and user32.IsWindow(progman):
        # RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN | RDW_UPDATENOW
        user32.RedrawWindow(progman, None, 0, 0x0585)
    user32.InvalidateRect(0, None, True)
    user32.UpdateWindow(0)


def write_cmd(action, payload=None):
    tmp = CMD_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"action": action, "payload": payload or {}, "ts": time.time()}, f)
    os.replace(tmp, CMD_FILE)


def read_and_clear_cmd():
    if not os.path.isfile(CMD_FILE):
        return None
    try:
        with open(CMD_FILE, encoding="utf-8") as f:
            d = json.load(f)
        os.remove(CMD_FILE)
        return d
    except (OSError, ValueError):
        return None


def _pick_next_video(vids, current_path, shuffle=True):
    if not vids:
        return None
    if len(vids) == 1:
        return vids[0]
    norm_cur = os.path.normcase(os.path.abspath(current_path)) if current_path else ""
    others = [v for v in vids if os.path.normcase(os.path.abspath(v)) != norm_cur]
    if shuffle:
        return random.choice(others or vids)
    for i, v in enumerate(vids):
        if os.path.normcase(os.path.abspath(v)) == norm_cur:
            return vids[(i + 1) % len(vids)]
    return vids[0]


def run_daemon():
    mutex = kernel32.CreateMutexW(None, True, "Local\\SpanWallpaperVideoEngine")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return 0
    mpv_exe = find_mpv()
    if not mpv_exe:
        sys.exit("mpv.exe not found")

    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass

    st = load_state()
    vdir = st.get("video_folder") or default_video_spanned_dir()
    current_video = resolve_video_path(st)
    if not current_video:
        return 0

    workerw = find_desktop_workerw()
    host_hwnd, _keep_proc, _dims = _create_host_window(workerw)
    mpv_proc = None
    running = True
    last_rotate = time.time()
    fs_since = 0.0
    vram_released = False
    ipc_paused = False
    external_pause = False

    def start_mpv(video_path):
        nonlocal mpv_proc, ipc_paused
        stop_mpv()
        args = [
            mpv_exe,
            f"--wid={host_hwnd}",
            "--no-config",
            "--vo=gpu",
            "--gpu-api=d3d11",
            "--hwdec=d3d11va",
            "--loop-file=inf",
            "--mute=yes",
            "--no-audio",
            "--no-osd-bar",
            "--no-input-default-bindings",
            "--keep-open=yes",
            "--panscan=1.0",
            "--background-color=#000000",
            "--idle=yes",
            f"--input-ipc-server={PIPE_NAME}",
            video_path,
        ]
        mpv_proc = subprocess.Popen(args, creationflags=0x08000000)
        ipc_paused = False
        if st.get("video_paused"):
            time.sleep(0.35)
            mpv_ipc(["set_property", "pause", True])
            ipc_paused = True

    def stop_mpv():
        nonlocal mpv_proc
        if mpv_proc and mpv_proc.poll() is None:
            try:
                mpv_ipc(["quit"], retries=1)
                mpv_proc.wait(timeout=1.5)
            except Exception:
                try:
                    mpv_proc.terminate()
                except Exception:
                    pass
        mpv_proc = None

    def switch_video(target_path):
        nonlocal current_video, last_rotate
        if not target_path or not os.path.isfile(target_path):
            return
        current_video = target_path
        last_rotate = time.time()
        save_state({"video_active": os.path.basename(target_path)})
        if not vram_released:
            if not mpv_proc or mpv_proc.poll() is not None:
                start_mpv(current_video)
            else:
                res = mpv_ipc(["loadfile", current_video, "replace"])
                if res is None:
                    start_mpv(current_video)
        trigger_rgb_sync(current_video, 5)

    save_state({"video_active": os.path.basename(current_video)})
    start_mpv(current_video)
    trigger_rgb_sync(current_video, 5)

    msg = MSG()
    last_tick = 0.0
    try:
        while running:
            while user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            now = time.time()
            if now - last_tick >= 0.4:
                last_tick = now
                cmd = read_and_clear_cmd()
                if cmd:
                    act = cmd.get("action")
                    pl = cmd.get("payload") or {}
                    if act == "stop":
                        running = False
                        break
                    elif act == "reload":
                        st = load_state()
                        vdir = st.get("video_folder") or default_video_spanned_dir()
                        tgt = resolve_video_path(st, pl.get("video") or "")
                        if tgt and os.path.normcase(tgt) != os.path.normcase(current_video or ""):
                            switch_video(tgt)
                        elif not vram_released and mpv_proc and mpv_proc.poll() is None:
                            want_pause = bool(st.get("video_paused")) or external_pause
                            if want_pause != ipc_paused:
                                mpv_ipc(["set_property", "pause", want_pause])
                                ipc_paused = want_pause
                    elif act == "play":
                        tgt = resolve_video_path(st, pl.get("video") or "")
                        if tgt:
                            switch_video(tgt)
                    elif act == "next":
                        vids = list_videos(vdir)
                        nxt = _pick_next_video(vids, current_video, bool(st.get("video_shuffle", True)))
                        if nxt:
                            switch_video(nxt)
                    elif act == "toggle-pause":
                        new_paused = not bool(st.get("video_paused"))
                        st = save_state({"video_paused": new_paused})
                        if not vram_released and mpv_proc and mpv_proc.poll() is None:
                            mpv_ipc(["set_property", "pause", new_paused or external_pause])
                            ipc_paused = new_paused or external_pause
                    elif act == "pause":
                        external_pause = True
                        if not vram_released and mpv_proc and mpv_proc.poll() is None and not ipc_paused:
                            mpv_ipc(["set_property", "pause", True])
                            ipc_paused = True
                    elif act == "resume":
                        external_pause = False
                        if not vram_released and mpv_proc and mpv_proc.poll() is None:
                            want = bool(st.get("video_paused"))
                            if ipc_paused != want:
                                mpv_ipc(["set_property", "pause", want])
                                ipc_paused = want

                # Rotation timer
                if st.get("mode") == "video_rotation" and not st.get("video_paused") and not external_pause and not vram_released:
                    iv_sec = max(15.0, float(st.get("video_interval_min", 30)) * 60.0)
                    if now - last_rotate >= iv_sec:
                        vids = list_videos(vdir)
                        nxt = _pick_next_video(vids, current_video, bool(st.get("video_shuffle", True)))
                        if nxt and os.path.normcase(nxt) != os.path.normcase(current_video or ""):
                            switch_video(nxt)
                        else:
                            last_rotate = now

                # Fullscreen / Game detection
                fkind = detect_foreground_state(host_hwnd)
                if fkind in ("game", "nonbrowser_fs") and st.get("free_vram_on_game", True):
                    if fkind == "game":
                        fs_since = fs_since or (now - 6.0)
                    else:
                        fs_since = fs_since or now
                    if (now - fs_since) >= 5.0:
                        if not vram_released:
                            stop_mpv()
                            vram_released = True
                    elif st.get("pause_on_fullscreen", True) and not ipc_paused and not vram_released:
                        mpv_ipc(["set_property", "pause", True])
                        ipc_paused = True
                elif fkind == "fullscreen" and st.get("pause_on_fullscreen", True):
                    fs_since = 0.0
                    if not vram_released and not ipc_paused:
                        mpv_ipc(["set_property", "pause", True])
                        ipc_paused = True
                else:
                    fs_since = 0.0
                    if vram_released:
                        vram_released = False
                        start_mpv(current_video)
                    else:
                        want_pause = bool(st.get("video_paused")) or external_pause
                        if mpv_proc and mpv_proc.poll() is not None and st.get("mode") in ("video_single", "video_rotation"):
                            start_mpv(current_video)
                        elif mpv_proc and ipc_paused != want_pause:
                            mpv_ipc(["set_property", "pause", want_pause])
                            ipc_paused = want_pause

                # Explorer restart recovery
                if not user32.IsWindow(workerw) or user32.GetParent(host_hwnd) != workerw:
                    new_ww = find_desktop_workerw()
                    if new_ww and user32.IsWindow(new_ww):
                        workerw = new_ww
                        user32.SetParent(host_hwnd, workerw)
                        vx0, vy0, vw, vh = virtual_bbox()
                        pt = POINT(vx0, vy0)
                        user32.ScreenToClient(workerw, ctypes.byref(pt))
                        user32.MoveWindow(host_hwnd, pt.x, pt.y, vw, vh, True)

            time.sleep(0.08)
    finally:
        stop_mpv()
        if host_hwnd and user32.IsWindow(host_hwnd):
            user32.DestroyWindow(host_hwnd)
        _refresh_desktop()
        try:
            if os.path.isfile(PID_FILE):
                os.remove(PID_FILE)
        except OSError:
            pass
        if mutex:
            kernel32.CloseHandle(mutex)
    return 0


def run_screensaver():
    mutex = kernel32.CreateMutexW(None, True, "Local\\SpanWallpaperVideoScreensaver")
    if kernel32.GetLastError() == 183:
        return 0
    mpv_exe = find_mpv()
    if not mpv_exe:
        return 1
    st = load_state()
    video = resolve_video_path(st)
    if not video:
        if mutex:
            kernel32.CloseHandle(mutex)
        return 1

    engine_running = is_pid_alive(_read_pid())
    if engine_running:
        write_cmd("pause")

    vx0, vy0, vw, vh = virtual_bbox()
    geom = f"{vw}x{vh}{vx0:+d}{vy0:+d}"
    proc = subprocess.Popen(
        [
            mpv_exe, "--no-config", "--vo=gpu", "--gpu-api=d3d11", "--hwdec=d3d11va",
            "--loop-file=inf", "--mute=yes", "--no-audio", "--no-osd-bar",
            "--no-input-default-bindings", "--panscan=1.0", "--background-color=#000000",
            "--no-border", "--ontop", f"--geometry={geom}", video,
        ],
        creationflags=0x08000000,
    )

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    p0 = POINT()
    user32.ShowCursor(False)
    try:
        time.sleep(0.6)
        user32.GetCursorPos(ctypes.byref(p0))
        user32.GetLastInputInfo(ctypes.byref(lii))
        base_input = lii.dwTime
        while proc.poll() is None:
            time.sleep(0.06)
            p1 = POINT()
            user32.GetCursorPos(ctypes.byref(p1))
            if abs(p1.x - p0.x) > 15 or abs(p1.y - p0.y) > 15:
                break
            user32.GetLastInputInfo(ctypes.byref(lii))
            if lii.dwTime != base_input:
                break
            if user32.GetAsyncKeyState(0x1B) & 0x8000:  # VK_ESCAPE
                break
    finally:
        user32.ShowCursor(True)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except Exception:
                proc.kill()
        if engine_running:
            write_cmd("resume")
        if mutex:
            kernel32.CloseHandle(mutex)
    return 0


def _mpv_mem_mb(pid):
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command",
             f"$p=Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue; if($p){{[Math]::Round($p.WorkingSet64/1MB,1)}}"],
            text=True, creationflags=0x08000000,
        ).strip()
        return float(out) if out else 0.0
    except Exception:
        return 0.0


def _find_running_mpv_wallpaper_pid():
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='mpv.exe'\" | Where-Object { $_.CommandLine -like '*spanwallpaper-mpv*' } | Select-Object -First 1 -ExpandProperty ProcessId"],
            text=True, creationflags=0x08000000,
        ).strip()
        return int(out) if out else 0
    except Exception:
        return 0


def cmd_start(target_video=""):
    if target_video:
        save_state({"video_active": target_video})
    pid = _read_pid()
    if is_pid_alive(pid):
        write_cmd("reload", {"video": target_video} if target_video else {})
        return {"ok": True, "pid": pid, "already_running": True}
    pyw = shutil.which("pythonw") or sys.executable
    p = subprocess.Popen(
        [pyw, os.path.abspath(__file__), "daemon"],
        creationflags=0x00000008 | 0x08000000,  # DETACHED_PROCESS | CREATE_NO_WINDOW
    )
    return {"ok": True, "pid": p.pid, "already_running": False}


def cmd_stop():
    pid = _read_pid()
    if is_pid_alive(pid):
        write_cmd("stop")
        for _ in range(25):
            if not is_pid_alive(pid):
                break
            time.sleep(0.12)
    # Safety cleanup for any lingering wallpaper mpv processes
    mpid = _find_running_mpv_wallpaper_pid()
    if mpid:
        subprocess.run(["taskkill.exe", "/F", "/PID", str(mpid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
    if os.path.isfile(PID_FILE):
        try:
            os.remove(PID_FILE)
        except OSError:
            pass
    _refresh_desktop()
    return {"ok": True}


def get_status():
    st = load_state()
    pid = _read_pid()
    running = is_pid_alive(pid)
    mpid = _find_running_mpv_wallpaper_pid() if running else 0
    mb = _mpv_mem_mb(mpid) if mpid else 0.0
    return {
        "running": running,
        "pid": pid if running else 0,
        "mpv_pid": mpid,
        "mpv_mb": mb,
        "mode": st.get("mode"),
        "active": st.get("video_active"),
        "paused": bool(st.get("video_paused")),
        "mpv_installed": find_mpv() is not None,
    }


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "daemon":
        sys.exit(run_daemon())
    elif cmd == "start":
        tgt = sys.argv[2] if len(sys.argv) > 2 else ""
        print(json.dumps(cmd_start(tgt)))
    elif cmd == "stop":
        print(json.dumps(cmd_stop()))
    elif cmd == "next":
        if is_pid_alive(_read_pid()):
            write_cmd("next")
            print(json.dumps({"ok": True}))
        else:
            print(json.dumps(cmd_start()))
    elif cmd == "toggle-pause":
        if is_pid_alive(_read_pid()):
            write_cmd("toggle-pause")
        else:
            st = load_state()
            save_state({"video_paused": not bool(st.get("video_paused"))})
        print(json.dumps({"ok": True}))
    elif cmd == "screensaver":
        sys.exit(run_screensaver())
    elif cmd == "status":
        print(json.dumps(get_status(), indent=2))
    else:
        sys.exit(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
