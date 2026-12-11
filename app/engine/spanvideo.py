#!/usr/bin/env python3
"""
SpanVideo: physically aligned spanned VIDEO wallpapers (for Lively Wallpaper "Span" mode).

Same idea as Spanright (MIT, github.com/andresjmorales/spanright), applied to video with ffmpeg:
monitors are placed in real inches, the video is laid over that physical desk, each screen's
physical slice is cropped, scaled to the screen's native resolution, and pasted where Windows
puts that screen. The result is one video the size of the Windows virtual-desktop bounding box.

Commands (run "python spanvideo.py <command> -h" for options):
  detect    write layout.json from the current Windows monitor layout (+ diagonal, bezel gap)
  import    convert a Spanright Calibrate export (.json) into layout.json
  nudge     move one monitor physically by some mm (fine-tune alignment)
  show      print the layout
  preview   render one frame: physical overlay PNG + stitched PNG (check before a long encode)
  render    render the full spanned video
  pattern   make a grid test image (lines must continue straight across the bezels)

No dependencies except Python 3 and ffmpeg/ffprobe (bin\\ next to this file, or on PATH).
"""
import argparse, json, math, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LAYOUT = os.path.join(HERE, "layout.json")
CONFIG_PATH = os.path.join(HERE, "config.json")
LOCAL_CONFIG_PATH = os.path.join(HERE, "config.local.json")
MM = 25.4


def _detect_default_library():
    suite_wp = os.path.join(os.path.dirname(HERE), "wallpapers")
    if os.path.isdir(suite_wp):
        return suite_wp
    return os.path.join(os.path.expanduser("~"), "WallpaperSuite", "wallpapers")


def load_config():
    cfg = {}
    for p in (CONFIG_PATH, LOCAL_CONFIG_PATH):
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    cfg.update(data)
            except (OSError, ValueError):
                pass
    lib = cfg.get("library_dir") or _detect_default_library()
    cfg["library_dir"] = lib
    cfg.setdefault("photos_originals_dir", os.path.join(lib, "photos", "originals"))
    cfg.setdefault("photos_spanned_dir", os.path.join(lib, "photos", "spanned"))
    cfg.setdefault("videos_originals_dir", os.path.join(lib, "videos", "originals"))
    cfg.setdefault("videos_spanned_dir", os.path.join(lib, "videos", "spanned"))
    cfg.setdefault("ai_fill_dir", os.path.join(lib, "videos", "ai-fill"))
    cfg.setdefault("originals_dir", cfg["videos_originals_dir"])
    cfg.setdefault("custom_span_dir", cfg["videos_spanned_dir"])
    cfg.setdefault("archive_dir", os.path.join(lib, "archive"))
    cfg.setdefault("ai_provider", "none")
    cfg.setdefault("ai_model", "")
    cfg.setdefault("ai_api_key", "")
    cfg.setdefault("static_photos_dir", cfg["photos_originals_dir"])
    cfg.setdefault("videos_dir", cfg["videos_originals_dir"])
    cfg.setdefault("last_view", "photos")
    return cfg


def save_config(updates, local=False):
    path = LOCAL_CONFIG_PATH if local else CONFIG_PATH
    cur = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cur.update(data)
        except (OSError, ValueError):
            pass
    cur.update(updates)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
        f.write("\n")
    return cur


# ---------------------------------------------------------------- tools
def find_tool(name):
    for d in (HERE, os.path.dirname(HERE)):
        local = os.path.join(d, "bin", name + ".exe")
        if os.path.isfile(local):
            return local
    p = shutil.which(name)
    if p:
        return p
    # winget installs (Gyan.FFmpeg) put links here; a fresh shell may not have PATH yet
    links = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links", name + ".exe")
    if os.path.isfile(links):
        return links
    pk = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    if os.path.isdir(pk):
        for root, _dirs, files in os.walk(pk):
            if name + ".exe" in files:
                return os.path.join(root, name + ".exe")
    sys.exit(f"ERROR: {name}.exe not found. Put ffmpeg.exe and ffprobe.exe in {os.path.join(HERE, 'bin')} "
             f"or install it (winget install Gyan.FFmpeg).")


def probe(path):
    out = subprocess.run([find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=width,height,r_frame_rate:format=duration,bit_rate",
                          "-of", "json", path], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit("ERROR: ffprobe could not read " + path + "\n" + out.stderr[-500:])
    j = json.loads(out.stdout)
    s = j["streams"][0]
    dur = float(j.get("format", {}).get("duration", 0) or 0)
    global LAST_BITRATE
    LAST_BITRATE = float(j.get("format", {}).get("bit_rate", 0) or 0)
    return int(s["width"]), int(s["height"]), s.get("r_frame_rate", "30/1"), dur


LAST_BITRATE = 0.0


# ---------------------------------------------------------------- layout
def ppi(m):
    return math.hypot(m["resolutionX"], m["resolutionY"]) / m["diagonal"]


def phys_size(m):
    p = ppi(m)
    return m["resolutionX"] / p, m["resolutionY"] / p


def load_layout(path):
    if not os.path.isfile(path):
        sys.exit(f"ERROR: no layout at {path}. Run: python spanvideo.py detect --diagonal 27")
    with open(path, encoding="utf-8") as f:
        lay = json.load(f)
    for m in lay["monitors"]:
        for k in ("name", "resolutionX", "resolutionY", "diagonal", "pixelX", "pixelY", "physicalX", "physicalY"):
            if k not in m:
                sys.exit(f"ERROR: monitor entry missing '{k}' in {path}")
    return lay


def save_layout(lay, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(lay, f, indent=2)
    print("Saved", path)


def windows_monitors():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2: real pixels
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]
    mons = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        mons.append({"name": mi.szDevice.replace("\\\\.\\", ""), "pixelX": r.left, "pixelY": r.top,
                     "resolutionX": r.right - r.left, "resolutionY": r.bottom - r.top,
                     "primary": bool(mi.dwFlags & 1)})
        return 1
    user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    return sorted(mons, key=lambda m: (m["pixelX"], m["pixelY"]))


def cmd_detect(a):
    mons = windows_monitors()
    diags = {}
    for d in a.diagonal:
        if "=" in d:
            k, v = d.split("=", 1)
            diags[k.upper()] = float(v)
        else:
            diags["*"] = float(d)
    prim = next((m for m in mons if m["primary"]), mons[0])
    for m in mons:
        m["diagonal"] = diags.get(m["name"].upper(), diags.get("*", 27.0))
    pref = ppi(prim)
    gap = a.gap_mm / MM
    for m in mons:
        w, h = phys_size(m)
        x, y, pw, ph = m["pixelX"], m["pixelY"], m["resolutionX"], m["resolutionY"]
        # place the edge nearest the primary using primary PPI, size with the monitor's own PPI
        px = x / pref if x >= 0 else (x + pw) / pref - w
        py = y / pref if y >= 0 else (y + ph) / pref - h
        if m is not prim:
            if x + pw <= prim["pixelX"]:
                px -= gap
            elif x >= prim["pixelX"] + prim["resolutionX"]:
                px += gap
            if y + ph <= prim["pixelY"]:
                py -= gap
            elif y >= prim["pixelY"] + prim["resolutionY"]:
                py += gap
        m["physicalX"], m["physicalY"] = round(px, 4), round(py, 4)
    lay = {"note": "physicalX/Y in inches (top-left of the visible screen area); pixelX/Y = Windows layout",
           "monitors": mons}
    save_layout(lay, a.layout)
    cmd_show(a)


def cmd_import(a):
    with open(a.file, encoding="utf-8") as f:
        j = json.load(f)
    cfg = j[0] if isinstance(j, list) else j
    arr = cfg.get("windowsArrangement")
    win = windows_monitors() if not arr else None
    out = []
    for i, m in enumerate(cfg["monitors"]):
        p = m.get("preset", {})
        rx = m.get("resolutionX", p.get("resolutionX"))
        ry = m.get("resolutionY", p.get("resolutionY"))
        diag = m.get("diagonal", p.get("diagonal"))
        if m.get("rotation") in (90, 270):
            rx, ry = ry, rx
        e = {"name": m.get("displayName") or p.get("name") or f"M{i+1}", "resolutionX": rx, "resolutionY": ry,
             "diagonal": diag, "physicalX": m["physicalX"], "physicalY": m["physicalY"]}
        if arr:
            e["pixelX"], e["pixelY"] = arr[i]["pixelX"], arr[i]["pixelY"]
        else:  # match to a live Windows monitor of the same resolution, in left-to-right order
            cand = [w for w in win if (w["resolutionX"], w["resolutionY"]) == (rx, ry)]
            if not cand:
                sys.exit("ERROR: export has no virtual layout and no Windows monitor matches "
                         f"{rx}x{ry}. Re-export from Calibrate with 'Include virtual layout' ticked.")
            w = cand[0]
            win.remove(w)
            e["pixelX"], e["pixelY"] = w["pixelX"], w["pixelY"]
        out.append(e)
    save_layout({"note": "imported from Spanright Calibrate; physical inches", "monitors": out}, a.layout)
    cmd_show(a)


def cmd_nudge(a):
    lay = load_layout(a.layout)
    m = next((m for m in lay["monitors"] if m["name"].upper() == a.monitor.upper()), None)
    if not m:
        sys.exit("ERROR: no monitor named " + a.monitor + ". Names: " + ", ".join(x["name"] for x in lay["monitors"]))
    m["physicalX"] = round(m["physicalX"] + a.x_mm / MM, 4)
    m["physicalY"] = round(m["physicalY"] + a.y_mm / MM, 4)
    save_layout(lay, a.layout)
    cmd_show(a)


def cmd_show(a):
    lay = load_layout(a.layout)
    print(f"{'name':10} {'pixels':>11} {'windows pos':>14} {'diag':>5} {'ppi':>6} {'phys size in':>14} {'phys pos in':>16}")
    for m in lay["monitors"]:
        w, h = phys_size(m)
        print(f"{m['name']:10} {m['resolutionX']:>5}x{m['resolutionY']:<5} {m['pixelX']:>6},{m['pixelY']:<7} "
              f"{m['diagonal']:>5} {ppi(m):6.1f} {w:6.2f}x{h:<7.2f} {m['physicalX']:7.2f},{m['physicalY']:<8.2f}")
    W, H = canvas(lay)[2:]
    print(f"Output canvas (Windows virtual desktop bounding box): {W}x{H}")


# ---------------------------------------------------------------- geometry
def canvas(lay):
    ms = lay["monitors"]
    x0 = min(m["pixelX"] for m in ms); y0 = min(m["pixelY"] for m in ms)
    x1 = max(m["pixelX"] + m["resolutionX"] for m in ms); y1 = max(m["pixelY"] + m["resolutionY"] for m in ms)
    return x0, y0, x1 - x0, y1 - y0


def phys_bbox(lay):
    ms = lay["monitors"]
    x0 = min(m["physicalX"] for m in ms); y0 = min(m["physicalY"] for m in ms)
    x1 = max(m["physicalX"] + phys_size(m)[0] for m in ms); y1 = max(m["physicalY"] + phys_size(m)[1] for m in ms)
    return x0, y0, x1 - x0, y1 - y0


def main_monitor(lay):
    for m in lay["monitors"]:
        if m["pixelX"] == 0 and m["pixelY"] == 0:   # Windows primary sits at 0,0
            return m
    return max(lay["monitors"], key=lambda m: m["resolutionX"] * m["resolutionY"])


def even(v):
    return max(2, int(round(v / 2.0)) * 2)


def plan(lay, vw, vh, a):
    """Map the video onto the physical desk; return crops (source px) and placements (output px)."""
    bx, by, bw, bh = phys_bbox(lay)
    # k = video pixels per inch. Fewer px/inch = video covers more desk.
    if a.fit == "cover":
        k = min(vw / bw, vh / bh)          # video covers the whole desk bbox
    else:  # contain
        k = max(vw / bw, vh / bh)          # whole video visible inside the bbox
    k *= a.zoom
    vpw, vph = vw / k, vh / k             # video size in inches
    vx0 = bx + (bw - vpw) / 2 + a.shift_x / MM   # video top-left in inches
    vy0 = by + (bh - vph) / 2 + a.shift_y / MM
    mwin = getattr(a, "main_window", None)
    if mwin:
        # Subject framing: the MAIN screen shows exactly this window of the source
        # (x0, y0 = its top-left as fractions of the source; w = its width as a fraction of the source width).
        # Side screens continue the picture physically; anything beyond the source edge gets the fill.
        x0, y0, w = (float(t) for t in str(mwin).split(","))
        mm = main_monitor(lay)
        mw, _mh = phys_size(mm)
        k = w * vw / mw
        vx0 = mm["physicalX"] - x0 * vw / k
        vy0 = mm["physicalY"] - y0 * vh / k
    cx0, cy0, CW, CH = canvas(lay)
    if a.scale in (None, "auto"):
        # Output only as many pixels as the source really has on the densest screen:
        # same sharpness after Lively stretches it, but no more decode work than the original.
        s = min(1.0, k / max(ppi(m) for m in lay["monitors"]))
    else:
        s = float(a.scale)
    crops = []
    for m in lay["monitors"]:
        w, h = phys_size(m)
        crops.append({
            "m": m,
            "cx": (m["physicalX"] - vx0) * k, "cy": (m["physicalY"] - vy0) * k, "cw": w * k, "ch": h * k,
            "ox": int(round((m["pixelX"] - cx0) * s)), "oy": int(round((m["pixelY"] - cy0) * s)),
            "ow": even(m["resolutionX"] * s), "oh": even(m["resolutionY"] * s),
            "upscale": ppi(m) * s / k,
        })
    # pad the source if any crop falls outside it
    ev = lambda v: max(0, int(math.ceil(v / 2.0)) * 2)   # even pads (4:2:0 video can't be cut at odd sizes)
    padL = ev(-min(c["cx"] for c in crops))
    padT = ev(-min(c["cy"] for c in crops))
    padR = ev(max(c["cx"] + c["cw"] for c in crops) - vw)
    padB = ev(max(c["cy"] + c["ch"] for c in crops) - vh)
    for c in crops:
        c["cx"] += padL; c["cy"] += padT
    return {"k": k, "crops": crops, "pad": (padL, padT, padR, padB), "out": (even(CW * s), even(CH * s)),
            "src": (vw, vh)}


def src_graph(p, fill, inp="0:v", out="src"):
    """Source padded out to every screen's crop; ends in [out]. fill = a colour, or 'blur'
    (a heavily blurred, slightly dimmed stretch of the video itself, so the edges carry on softly)."""
    padL, padT, padR, padB = p["pad"]
    vw, vh = p["src"]
    if not any(p["pad"]):
        return f"[{inp}]null[{out}]"
    up = lambda v: int(math.ceil(v / 2.0)) * 2
    PW, PH = up(vw + padL + padR), up(vh + padT + padB)
    if fill == "mirror" and (padL > vw or padR > vw or padT > vh or padB > vh):
        fill = "black"
    if fill == "mirror" and padL <= vw and padR <= vw and padT <= vh and padB <= vh:
        # Seamless inset + overlap + smoothstep feathering so mirrored regions blend naturally without a crease
        ev2 = lambda v: max(0, (int(v) // 2) * 2)
        insetX = ev2(min(64, max(8, vw * 0.01)))
        insetX = ev2(min(insetX, max(0, vw - max(padL, padR))))
        fx = ev2(max(48, vw * 0.05))
        ovL = ev2(min(fx, vw // 3, max(0, vw - padL - insetX))) if padL else 0
        ovR = ev2(min(fx, vw // 3, max(0, vw - padR - insetX))) if padR else 0

        insetY = ev2(min(64, max(8, vh * 0.01)))
        insetY = ev2(min(insetY, max(0, vh - max(padT, padB))))
        fy = ev2(max(48, vh * 0.05))
        ovT = ev2(min(fy, vh // 3, max(0, vh - padT - insetY))) if padT else 0
        ovB = ev2(min(fy, vh // 3, max(0, vh - padB - insetY))) if padB else 0

        g, n = [], 0
        def lab():
            nonlocal n
            n += 1
            return f"{out}m{n}"

        orig, cur = lab(), lab()
        g.append(f"[{inp}]split=2[{orig}][{cur}]")
        if padL or padR:
            parts = []
            midW = vw - ovL - ovR
            src = lab(); g.append(f"[{cur}]split=3[{src}a][{src}b][{src}c]")
            if padL:
                l = lab(); g.append(f"[{src}a]crop={padL + ovL}:ih:{insetX}:0,hflip[{l}]"); parts.append(l)
            else:
                g.append(f"[{src}a]nullsink")
            c_h = lab(); g.append(f"[{src}b]crop={midW}:ih:{ovL}:0[{c_h}]"); parts.append(c_h)
            if padR:
                r = lab(); g.append(f"[{src}c]crop={padR + ovR}:ih:{vw - insetX - (padR + ovR)}:0,hflip[{r}]"); parts.append(r)
            else:
                g.append(f"[{src}c]nullsink")
            cur = lab(); g.append("".join(f"[{p_}]" for p_ in parts) + f"hstack=inputs={len(parts)}[{cur}]")
        if padT or padB:
            parts = []
            midH = vh - ovT - ovB
            src = lab(); g.append(f"[{cur}]split=3[{src}a][{src}b][{src}c]")
            if padT:
                t = lab(); g.append(f"[{src}a]crop=iw:{padT + ovT}:0:{insetY},vflip[{t}]"); parts.append(t)
            else:
                g.append(f"[{src}a]nullsink")
            c_v = lab(); g.append(f"[{src}b]crop=iw:{midH}:0:{ovT}[{c_v}]"); parts.append(c_v)
            if padB:
                b = lab(); g.append(f"[{src}c]crop=iw:{padB + ovB}:0:{vh - insetY - (padB + ovB)},vflip[{b}]"); parts.append(b)
            else:
                g.append(f"[{src}c]nullsink")
            cur = lab(); g.append("".join(f"[{p_}]" for p_ in parts) + f"vstack=inputs={len(parts)}[{cur}]")
        bg = lab(); g.append(f"[{cur}]pad={PW}:{PH}:0:0:black[{bg}]")

        if ovL or ovR or ovT or ovB:
            mw, mh = max(2, vw // 8), max(2, vh // 8)
            big = "1e9"
            dl = f"(X/{max(1.0, ovL / 8.0):.2f})" if ovL else big
            dr = f"(({mw}-X)/{max(1.0, ovR / 8.0):.2f})" if ovR else big
            dt = f"(Y/{max(1.0, ovT / 8.0):.2f})" if ovT else big
            db = f"(({mh}-Y)/{max(1.0, ovB / 8.0):.2f})" if ovB else big
            expr = f"st(0,clip(min(min({dl},{dr}),min({dt},{db})),0,1));255*ld(0)*ld(0)*(3-2*ld(0))"
            mk, mv, mva = lab(), lab(), lab()
            g.append(
                f"color=c=black:s={mw}x{mh}:d=1,format=gray,geq=lum='{expr}',"
                f"scale={vw}:{vh}:flags=bicubic,loop=loop=-1:size=1[{mk}]"
            )
            g.append(f"[{orig}]format=rgba[{mv}];[{mv}][{mk}]alphamerge[{mva}];[{bg}][{mva}]overlay={padL}:{padT}:shortest=1[{out}]")
        else:
            g.append(f"[{orig}]nullsink;[{bg}]null[{out}]")
        return ";".join(g)
    if fill.startswith("image:"):
        # AI-made still backdrop (see aifill.py) behind the video; the video's edges are feathered into it
        _, img, kw, kh, ox, oy = fill.split("|")[0], *fill.split("|")[1:]
        kw, kh, ox, oy = int(kw), int(kh), int(ox), int(oy)
        d = 8
        mw, mh = max(2, vw // d), max(2, vh // d)
        F = max(3.0, 0.06 * vw / d)            # seam width: 6 % of the picture
        big = "1e9"
        dl = "X" if padL else big
        dr = f"({mw}-X)" if (PW - vw - padL) > 0 else big
        dt = "Y" if padT else big
        db = f"({mh}-Y)" if (PH - vh - padT) > 0 else big
        expr = f"255*clip(min(min({dl},{dr}),min({dt},{db}))/{F:.2f},0,1)"
        if ox < 0 or oy < 0 or ox + PW > kw or oy + PH > kh:
            bg_filt = f"[1:v]scale={PW}:{PH}:flags=lanczos:force_original_aspect_ratio=increase,crop={PW}:{PH},setsar=1,format=yuv420p[{out}bg];"
        else:
            bg_filt = f"[1:v]scale={kw}:{kh}:flags=lanczos,crop={PW}:{PH}:{ox}:{oy},setsar=1,format=yuv420p[{out}bg];"
        return (bg_filt +
                f"color=c=black:s={mw}x{mh}:d=1,format=gray,geq=lum='{expr}',scale={vw}:{vh}:flags=bicubic,"
                f"loop=loop=-1:size=1[{out}mk];"
                f"[{inp}]format=yuva420p[{out}v];[{out}v][{out}mk]alphamerge[{out}va];"
                f"[{out}bg][{out}va]overlay={padL}:{padT}:shortest=1[{out}]")
    if fill == "fade":
        # For dark studio-style shots: the picture fades softly into black where it runs out (no hard edge).
        d = 8
        sw, sh = max(2, PW // d), max(2, PH // d)
        L, T, R, B = padL / d, padT / d, (padL + vw) / d, (padT + vh) / d
        F = max(4.0, 0.15 * vw / d)            # fade width: 15 % of the picture
        big = "1e9"
        dl = f"(X-{L:.2f})" if padL else big
        dr = f"({R:.2f}-X)" if (PW - vw - padL) > 0 else big
        dt = f"(Y-{T:.2f})" if padT else big
        db = f"({B:.2f}-Y)" if (PH - vh - padT) > 0 else big
        a_expr = f"255*clip(1-min(min({dl},{dr}),min({dt},{db}))/{F:.2f},0,1)"
        return (f"[{inp}]pad={PW}:{PH}:{padL}:{padT}:black[{out}p];"
                f"color=c=black:s={sw}x{sh}:d=1,format=rgba,geq=r=0:g=0:b=0:a='{a_expr}',"
                f"scale={PW}:{PH}:flags=bicubic,loop=loop=-1:size=1[{out}g];"
                f"[{out}p][{out}g]overlay=0:0:shortest=1[{out}]")
    if fill == "blur":
        # Ambient continuation: smear the video's own edge pixels outwards (at 1/8 size, cheap), blur heavily,
        # dim slightly, then lay the sharp video back on top. Colours match at the edge, so there is no hard seam.
        d = 8
        sw, sh = max(2, vw // d), max(2, vh // d)
        l, t, r, b = (max(0, math.ceil(v / d)) for v in (padL, padT, PW - vw - padL, PH - vh - padT))
        return (f"[{inp}]split[{out}fg][{out}bs];[{out}bs]scale={sw}:{sh},"
                f"pad={sw + l + r}:{sh + t + b}:{l}:{t}:black,"
                f"fillborders=left={l}:right={r}:top={t}:bottom={b}:mode=smear,"
                f"boxblur=luma_radius=40:luma_power=3:chroma_radius=40:chroma_power=3,"
                f"eq=brightness=-0.05:saturation=0.9,scale={PW}:{PH}:flags=bicubic[{out}bb];"
                f"[{out}bb][{out}fg]overlay={padL}:{padT}[{out}]")
    return f"[{inp}]pad={PW}:{PH}:{padL}:{padT}:{fill}[{out}]"


def canvas_colour(fill):
    return "black" if (fill in ("blur", "mirror", "fade") or fill.startswith("image:")) else fill


def extra_inputs(fill):
    """The AI backdrop image is a second ffmpeg input (looped still)."""
    if fill.startswith("image:"):
        return ["-loop", "1", "-i", fill.split("|")[1]]
    return []


def stitch_graph(p, fps, fill):
    n = len(p["crops"])
    # the black canvas is derived from the video itself, so it always has the same timestamps (a separate
    # colour source could get ahead after a seek and give an all-black first frame)
    g = [src_graph(p, fill), "[src]split=" + str(n + 1) + "".join(f"[s{i}]" for i in range(n)) + "[sbg]"]
    for i, c in enumerate(p["crops"]):
        sharp = ",cas=0.25" if c["upscale"] > 1.05 else ""
        g.append(f"[s{i}]crop={max(2, round(c['cw']))}:{max(2, round(c['ch']))}:{round(c['cx'])}:{round(c['cy'])},"
                 f"scale={c['ow']}:{c['oh']}:flags=lanczos{sharp},setsar=1[m{i}]")
    W, H = p["out"]
    # setsar=1 matters: without it the canvas inherits a stretched pixel shape from the 16x16 step, the file
    # says 16:9 instead of the desktop's shape, and Lively draws it shifted (black notches on the side screen)
    g.append(f"[sbg]scale=16:16,drawbox=color={canvas_colour(fill)}:t=fill,scale={W}:{H},setsar=1[bg]")
    last = "bg"
    for i, c in enumerate(p["crops"]):
        nxt = f"o{i}" if i < n - 1 else "pre"
        g.append(f"[{last}][m{i}]overlay={c['ox']}:{c['oy']}[{nxt}]")
        last = nxt
    g.append("[pre]format=yuv420p,setsar=1[out]")
    return ";".join(g)


def physical_graph(p, fill):
    boxes = ",".join(f"drawbox=x={round(c['cx'])}:y={round(c['cy'])}:w={round(c['cw'])}:h={round(c['ch'])}:color=red@0.9:t=8"
                     for c in p["crops"])
    return f"{src_graph(p, fill)};[src]{boxes},scale=1920:-2[out]"


def report(p):
    print(f"Video {p['src'][0]}x{p['src'][1]} mapped at {p['k']:.1f} px/inch. Output {p['out'][0]}x{p['out'][1]}.")
    for c in p["crops"]:
        warn = "  (upscaled; a higher-res source would be sharper)" if c["upscale"] > 1.05 else ""
        print(f"  {c['m']['name']:10} crop {round(c['cw'])}x{round(c['ch'])}+{round(c['cx'])}+{round(c['cy'])}"
              f" -> {c['ow']}x{c['oh']} at {c['ox']},{c['oy']}  x{c['upscale']:.2f}{warn}")
    if any(p["pad"]):
        print("  Note: parts of the screens fall outside the video and are filled.")


def run(cmd):
    print(">", " ".join(f'"{x}"' if " " in x else x for x in cmd[:6]), "...")
    r = subprocess.run(cmd)
    return r.returncode


# ---------------------------------------------------------------- commands
_CFG0 = load_config()
FRAMING = os.path.join(_CFG0["videos_spanned_dir"], "framing.json") if os.path.isdir(_CFG0["videos_spanned_dir"]) else os.path.join(HERE, "framing.json")


def apply_framing(a, video):
    """Per-video framing saved in framing.json (keyed by the original's name without extension) is used
    unless framing options were given on the command line."""
    if getattr(a, "no_framing", False) or a.main_window or a.zoom != 1.0 or a.shift_x or a.shift_y:
        return
    try:
        with open(FRAMING, encoding="utf-8") as f:
            fr = json.load(f)
    except (OSError, ValueError):
        return
    e = fr.get(os.path.splitext(os.path.basename(video))[0])
    if not e:
        return
    for k, v in e.items():
        if k in ("main_window", "fill", "zoom", "shift_x", "shift_y"):
            setattr(a, k, v)
    if a.fill == "ai":
        a.fill = ai_backdrop(os.path.splitext(os.path.basename(video))[0]) or e.get("fallback", "mirror")
    print("Using saved framing:", e, "->", a.fill.split("|")[0] + ("" if "|" not in a.fill else " " + os.path.basename(a.fill.split("|")[1])))


AIDIR = load_config().get("ai_fill_dir") or os.path.join(HERE, "AI-fill")


def ai_backdrop(name):
    """The ChatGPT-filled still for this video, if it has been made: AI-fill\\<name>_filled.(png|jpg|webp)."""
    try:
        with open(os.path.join(AIDIR, "kit.json"), encoding="utf-8") as f:
            kit = json.load(f)[name]
    except (OSError, ValueError, KeyError):
        return None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        pth = os.path.join(AIDIR, name + "_filled" + ext)
        if os.path.isfile(pth):
            return f"image:|{pth}|{kit['kit_w']}|{kit['kit_h']}|{kit['off_x']}|{kit['off_y']}"
    return None


def cmd_preview(a):
    apply_framing(a, a.video)
    lay = load_layout(a.layout)
    vw, vh, fps, dur = probe(a.video)
    p = plan(lay, vw, vh, a)
    report(p)
    base = os.path.splitext(a.out or os.path.join(HERE, "preview"))[0]
    ff = find_tool("ffmpeg")
    seek = ["-ss", str(a.at)] if a.at and dur else []
    xi = extra_inputs(a.fill)
    rc = run([ff, "-hide_banner", "-loglevel", "error", "-y", *seek, "-i", a.video, *xi, "-filter_complex",
              physical_graph(p, a.fill), "-map", "[out]", "-frames:v", "1", "-update", "1", base + "_physical.png"])
    rc |= run([ff, "-hide_banner", "-loglevel", "error", "-y", *seek, "-i", a.video, *xi, "-filter_complex",
               stitch_graph(p, "25", a.fill), "-map", "[out]", "-frames:v", "1", "-update", "1", base + "_stitched.png"])
    if rc == 0:
        print("Wrote", base + "_physical.png (red boxes = what each screen shows)")
        print("Wrote", base + "_stitched.png (what Lively will display)")
    sys.exit(rc)


def encoders(ff):
    r = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True)
    return r.stdout


def cmd_render(a):
    apply_framing(a, a.video)
    lay = load_layout(a.layout)
    vw, vh, fps, dur = probe(a.video)
    p = plan(lay, vw, vh, a)
    report(p)
    if not a.out:
        os.makedirs(os.path.join(HERE, "Ready"), exist_ok=True)
    out = a.out or os.path.join(HERE, "Ready", os.path.splitext(os.path.basename(a.video))[0] + "_span.mp4")
    ff = find_tool("ffmpeg")
    enc = a.encoder
    if enc == "auto":
        have = encoders(ff)
        enc = "hevc_amf" if " hevc_amf " in have else ("hevc_nvenc" if " hevc_nvenc " in have else "libx265")
    br = a.bitrate
    if br == "auto":
        # HEVC needs roughly 70% of the H.264 bitrate for the same quality; scale by output/source pixels
        ratio = (p["out"][0] * p["out"][1]) / float(vw * vh)
        mbps = (LAST_BITRATE / 1e6 or 15) * 0.9 * ratio
        br = f"{max(6, min(80, round(mbps)))}M"
        print(f"Bitrate CQP18 (source {LAST_BITRATE/1e6:.1f} Mbps)")
        amf_rc = ["-rc", "cqp", "-qp_i", "18", "-qp_p", "18"]
    else:
        amf_rc = ["-rc", "vbr_peak", "-b:v", br, "-maxrate", br]
    opts = {
        "hevc_amf": ["-c:v", "hevc_amf", "-quality", "quality", *amf_rc],
        "hevc_nvenc": ["-c:v", "hevc_nvenc", "-preset", "p6", "-rc", "vbr", "-b:v", br, "-maxrate", br],
        "libx265": ["-c:v", "libx265", "-preset", "medium", "-crf", str(a.crf)],
    }
    def go(e):
        # always cap at the video's length: a looped AI backdrop is an endless input and would never let ffmpeg finish
        t = ["-t", str(a.duration or dur)] if (a.duration or dur) else []
        return run([ff, "-hide_banner", "-loglevel", "warning", "-stats", "-y", "-i", a.video, *extra_inputs(a.fill), *t,
                    "-filter_complex", stitch_graph(p, fps, a.fill), "-map", "[out]", "-an",
                    *opts[e], "-tag:v", "hvc1", "-movflags", "+faststart", out])
    print(f"Encoding with {enc} -> {out}")
    rc = go(enc)
    if rc != 0 and enc != "libx265":
        print(f"{enc} failed (the GPU encoder may not take a {p['out'][0]}x{p['out'][1]} frame). Retrying with libx265 (slower).")
        rc = go("libx265")
    if rc == 0:
        print("Done:", out)
        print("Use it in Lively with the layout set to Span (put it in your 'CustomSpan' folder).")
    sys.exit(rc)


def make_pattern(layout_path=DEFAULT_LAYOUT, out=None, density=80, fill="black"):
    """Physical grid: 1-inch lines, bold every 5 in, 45-degree diagonals. Straight across bezels = aligned."""
    lay = load_layout(layout_path)
    bx, by, bw, bh = phys_bbox(lay)
    d = float(density)
    W, H = int(bw * d), int(bh * d)
    img = bytearray([24]) * (W * H)
    def hline(y, v, t):
        for yy in range(max(0, y - t), min(H, y + t + 1)):
            img[yy * W:(yy + 1) * W] = bytes([v]) * W
    for i in range(int(bh) + 1):
        hline(int(i * d), 255 if i % 5 == 0 else 110, 2 if i % 5 == 0 else 0)
    vx = [(int(i * d), 255 if i % 5 == 0 else 110, 2 if i % 5 == 0 else 0) for i in range(int(bw) + 1)]
    step = 5 * d
    nd = int((W + H) / step) + 2
    for y in range(H):
        row = y * W
        for x, v, t in vx:
            for xx in range(max(0, x - t), min(W, x + t + 1)):
                img[row + xx] = v
        for j in range(-nd, nd):
            for x in (int(j * step + y), int(j * step - y)):
                for xx in range(x - 2, x + 3):
                    if 0 <= xx < W:
                        img[row + xx] = 200
    pgm = os.path.join(HERE, "pattern_source.pgm")
    with open(pgm, "wb") as f:
        f.write(f"P5 {W} {H} 255\n".encode()); f.write(img)
    ns = argparse.Namespace(fit="cover", zoom=1.0, shift_x=0.0, shift_y=0.0, scale="auto", fill=fill, main_window=None)
    p = plan(lay, W, H, ns)
    out_path = out or os.path.join(HERE, "pattern_spanned.png")
    rc = run([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-i", pgm, "-filter_complex",
              stitch_graph(p, "1", fill).replace("format=yuv420p", "format=rgb24"), "-map", "[out]",
              "-frames:v", "1", out_path])
    if os.path.isfile(pgm):
        os.remove(pgm)
    return rc, out_path


def cmd_pattern(a):
    """Physical grid: 1-inch lines, bold every 5 in, 45-degree diagonals. Straight across bezels = aligned."""
    rc, out = make_pattern(a.layout, a.out, a.density, a.fill)
    if rc == 0:
        print("Wrote", out, "- set it as a spanned wallpaper; lines should run straight across the gap.")
    sys.exit(rc)


def render_image(src_path, out_path, layout_path=DEFAULT_LAYOUT, fit="cover", zoom=1.0,
                 shift_x=0.0, shift_y=0.0, fill="black", main_window=None, scale="1",
                 sync_windows_pixels=True, quality=2):
    """Render a physically aligned spanned static image wallpaper atomically via local temp."""
    lay = load_layout(layout_path)
    if sync_windows_pixels:
        try:
            win_by_name = {w["name"].upper(): w for w in windows_monitors()}
            for m in lay["monitors"]:
                w = win_by_name.get(m["name"].upper())
                if w:
                    m["pixelX"] = w["pixelX"]
                    m["pixelY"] = w["pixelY"]
        except Exception:
            pass
    vw, vh, _fps, _dur = probe(src_path)
    ns = argparse.Namespace(
        fit=fit, zoom=float(zoom), shift_x=float(shift_x), shift_y=float(shift_y),
        scale=scale, fill=fill, main_window=main_window,
    )
    p = plan(lay, vw, vh, ns)
    graph = "[0:v]format=rgb24[r0];" + stitch_graph(p, "1", fill).replace("[0:v]", "[r0]").replace("format=yuv420p", "format=rgb24")
    ext = os.path.splitext(out_path)[1].lower() or ".jpg"
    q_args = ["-q:v", str(int(quality))] if ext in (".jpg", ".jpeg") else []
    ff = find_tool("ffmpeg")
    fd, tmp_path = tempfile.mkstemp(prefix="spanimg_", suffix=ext)
    os.close(fd)
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-i", src_path,
             *extra_inputs(fill), "-filter_complex", graph, "-map", "[out]",
             "-frames:v", "1", "-update", "1", *q_args, tmp_path],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            return r.returncode, p, (r.stderr or r.stdout)[-500:]
        out_dir = os.path.dirname(os.path.abspath(out_path))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        shutil.copy2(tmp_path, out_path)
        return 0, p, ""
    finally:
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def cmd_render_image(a):
    """Render a physically aligned spanned static image (JPEG/PNG)."""
    out = a.out or (os.path.splitext(a.image)[0] + "_span.jpg")
    rc, p, err = render_image(
        a.image, out, layout_path=a.layout, fit=a.fit, zoom=a.zoom,
        shift_x=a.shift_x, shift_y=a.shift_y, fill=a.fill,
        main_window=a.main_window, scale=a.scale,
        sync_windows_pixels=not a.no_sync_pixels, quality=a.quality,
    )
    report(p)
    if rc != 0:
        sys.exit(f"ERROR rendering image:\n{err}")
    print("Wrote", out)


def main():
    ap = argparse.ArgumentParser(description="Physically aligned spanned video wallpapers.")
    ap.add_argument("--layout", default=DEFAULT_LAYOUT, help="layout file (default: layout.json next to this script)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("detect", help="build layout.json from the current Windows layout")
    d.add_argument("--diagonal", nargs="+", default=["27"], help="inches, e.g. 27 or DISPLAY1=27 DISPLAY2=24")
    d.add_argument("--gap-mm", type=float, default=0.0, help="physical gap between screens incl. both bezels (mm)")
    d.set_defaults(f=cmd_detect)

    i = sub.add_parser("import", help="import a Spanright Calibrate export")
    i.add_argument("file"); i.set_defaults(f=cmd_import)

    n = sub.add_parser("nudge", help="move a monitor physically (mm; +x right, +y down)")
    n.add_argument("monitor"); n.add_argument("--x-mm", type=float, default=0); n.add_argument("--y-mm", type=float, default=0)
    n.set_defaults(f=cmd_nudge)

    s = sub.add_parser("show", help="print the layout"); s.set_defaults(f=cmd_show)

    def place(q):
        q.add_argument("--fit", choices=["cover", "contain"], default="cover",
                       help="cover = fill every screen (crops video edges); contain = show whole video")
        q.add_argument("--zoom", type=float, default=1.0, help="extra zoom, e.g. 1.1")
        q.add_argument("--shift-x", type=float, default=0.0, help="move the video right (mm on the desk)")
        q.add_argument("--shift-y", type=float, default=0.0, help="move the video down (mm on the desk)")
        q.add_argument("--scale", default="1",
                       help="output size factor. 1 (default) = full native desktop resolution; auto = match the source's "
                            "real detail so Lively decodes no more pixels than the original")
        q.add_argument("--fill", default="black", help="colour for areas with no video, or 'blur'")
        q.add_argument("--main-window", help="subject framing 'x0,y0,w': the main screen shows this part of the "
                                             "source (fractions). Saved per video in framing.json")
        q.add_argument("--no-framing", action="store_true", help="ignore framing.json for this run")
        q.add_argument("--out")

    p = sub.add_parser("preview", help="one-frame preview PNGs"); p.add_argument("video")
    p.add_argument("--at", type=float, default=5.0, help="seconds into the video"); place(p); p.set_defaults(f=cmd_preview)

    r = sub.add_parser("render", help="render the spanned video"); r.add_argument("video"); place(r)
    r.add_argument("--encoder", default="auto", choices=["auto", "hevc_amf", "hevc_nvenc", "libx265"])
    r.add_argument("--bitrate", default="auto", help="GPU encoder bitrate, e.g. 20M (auto = based on the source)")
    r.add_argument("--crf", type=int, default=17, help="libx265 quality (lower = better)")
    r.add_argument("--duration", type=float, help="only render the first N seconds (testing)")
    r.set_defaults(f=cmd_render)

    t = sub.add_parser("pattern", help="grid test image"); place(t)
    t.add_argument("--density", type=float, default=80, help="pattern pixels per inch")
    t.set_defaults(f=cmd_pattern)

    ri = sub.add_parser("render-image", help="render a spanned static wallpaper image"); ri.add_argument("image"); place(ri)
    ri.add_argument("--quality", type=int, default=2, help="JPEG quality 1-31 (lower = better, default 2)")
    ri.add_argument("--no-sync-pixels", action="store_true", help="keep layout.json pixelX/Y without syncing live Windows coordinates")
    ri.set_defaults(f=cmd_render_image)

    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
