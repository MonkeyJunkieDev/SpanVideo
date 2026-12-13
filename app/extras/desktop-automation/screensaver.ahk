#Requires AutoHotkey v2.0
#NoTrayIcon
#SingleInstance Ignore
#UseHook true
InstallKeybdHook true, true
InstallMouseHook true, true

; Unified Wallpaper + Screensaver + RGB Hotkeys (Photo & Built-in mpv Video Engine)
;   Win+Home         screensaver showing the active photo or video wallpaper
;   Win+Shift+Home   put the PC to sleep (S3)
;   Win+PgUp         next photo/video wallpaper (or force RGB re-sync if single static item)
;   Win+PgDn         pause/resume automatic video rotation
;   F3               open/toggle Windows Task View (App Exposé)
;   Esc / mouse / key dismisses the screensaver and frees memory immediately
;
; Standalone desktop automation with no Lively dependency.
; Watches Windows desktop wallpaper & built-in video engine state for changes, triggers rgb-sync.ps1,
; keeps screensaver off during audio playback, and runs periodic resource cleanup.

DllCall("user32\SetProcessDpiAwarenessContext", "Ptr", -4) ; DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2

SplitPath A_ScriptDir, , &SuiteDir
LogFile  := SuiteDir "\rgb\sync.log"
ReqFile  := SuiteDir "\rgb\rgb-request.txt"
RgbPs1   := SuiteDir "\rgb\rgb-sync.ps1"
PlaybackStateFile := SuiteDir "\spanvideo\playback-state.json"
VideoEnginePy     := SuiteDir "\spanvideo\video_engine.py"
TranscodedPath := EnvGet("APPDATA") "\Microsoft\Windows\Themes\TranscodedWallpaper"

global DesktopWpObj := 0
global LastLightsSig := ""
global ChangesSincePurge := 0
global ScreensaverActive := false
global SSWatchArmed := false
global SSMouseX := 0
global SSMouseY := 0
global SSStartTick := 0
global SSStopTick := 0
global SSGUIs := []
global SSPics := []
global SSBitmaps := []

DirCreate SuiteDir "\rgb"
try if (FileGetSize(LogFile) > 1000000) {
    FileMove LogFile, LogFile ".old", true
}

OnError LogError
LogError(e, mode) {
    Log("ERROR " e.Message " (" e.What " line " e.Line ")")
    return 1
}

; Test hook: query IDesktopWallpaper and exit cleanly (used for verification)
if (A_Args.Length && A_Args[1] = "test-query") {
    st := GetDesktopState()
    out := "pos=" st.pos " status=" st.status " bg=#" st.bgHex " monitors=" st.monitors.Length "`n"
    for m in st.monitors
        out .= Format("  [{}] primary={} rect=({},{},{},{}) path={}`n", m.index, m.primary, m.l, m.t, m.r, m.b, m.path)
    out .= "sig=" st.sig "`n"
    try FileAppend out, "*"
    ExitApp
}

Log("unified wallpaper hotkey script started")

; Ensure native video engine starts on logon if playback-state mode is video_single/video_rotation
if IsVideoMode() {
    try Run 'pythonw "' VideoEnginePy '" start', , "Hide"
}

; Initial RGB sync shortly after start, plus a boot-time re-apply 45 s after Windows boot
; so motherboard/vendor lighting services starting at logon don't overwrite our colours.
SetTimer () => LightsWatch(true), -2000
if (A_TickCount < 180000)
    SetTimer () => LightsWatch(true), -45000

SetTimer () => LightsWatch(false), 1000
SetTimer IdleScreensaverCheck, 15000
SetTimer ResourcePurgeCheck, 1800000

OnMessage 0x218, OnPowerEvent
OnPowerEvent(wParam, lParam, msg, hwnd) {
    global SSStopTick
    if (wParam = 0x7 || wParam = 0x12) { ; PBT_APMRESUMESUSPEND / PBT_APMRESUMEAUTOMATIC
        StopScreensaverNow("resume")
        SSStopTick := A_TickCount
        InstallKeybdHook true, true
        InstallMouseHook true, true
        SetTimer () => LightsWatch(true), -30000
    }
}

Log(msg) {
    global LogFile
    try FileAppend FormatTime(, "yyyy-MM-dd HH:mm:ss") "  " msg "`n", LogFile
}

ShowBanner(msg) {
    ToolTip msg
    SetTimer () => ToolTip(), -2500
}

; ---------- Windows desktop state via IDesktopWallpaper COM ----------
EnsureDesktopWallpaperObj() {
    global DesktopWpObj
    if DesktopWpObj
        return DesktopWpObj
    try {
        DesktopWpObj := ComObject("{C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD}", "{B92B56A9-8B55-4E14-9A89-0199BBB6F93B}")
        return DesktopWpObj
    } catch {
        DesktopWpObj := 0
        return 0
    }
}

GetDesktopState() {
    global DesktopWpObj, TranscodedPath
    state := { pos: 4, status: 0, bgColor: 0, bgHex: "000000", monitors: [], sig: "" }
    dw := EnsureDesktopWallpaperObj()
    if !dw
        return state
    try {
        pos := 4, bg := 0, st := 0, count := 0
        try ComCall(11, dw, "Int*", &pos)      ; GetPosition
        try ComCall(9, dw, "UInt*", &bg)       ; GetBackgroundColor (COLORREF 0x00BBGGRR)
        try ComCall(17, dw, "Int*", &st)       ; GetStatus
        ComCall(6, dw, "UInt*", &count)        ; GetMonitorDevicePathCount

        r := bg & 0xFF, g := (bg >> 8) & 0xFF, b := (bg >> 16) & 0xFF
        state.pos := pos
        state.status := st
        state.bgColor := bg
        state.bgHex := Format("{:02x}{:02x}{:02x}", r, g, b)

        raw := []
        rectBuf := Buffer(16, 0)
        Loop count {
            idx := A_Index - 1
            idPtr := 0
            try ComCall(5, dw, "UInt", idx, "Ptr*", &idPtr) ; GetMonitorDevicePathAt
            if !idPtr
                continue
            devId := StrGet(idPtr, "UTF-16")
            DllCall("ole32\CoTaskMemFree", "Ptr", idPtr)

            l := 0, t := 0, rct := 0, btm := 0
            try {
                ComCall(7, dw, "WStr", devId, "Ptr", rectBuf) ; GetMonitorRECT
                l := NumGet(rectBuf, 0, "Int")
                t := NumGet(rectBuf, 4, "Int")
                rct := NumGet(rectBuf, 8, "Int")
                btm := NumGet(rectBuf, 12, "Int")
            }

            wp := ""
            wpPtr := 0
            try {
                ComCall(4, dw, "WStr", devId, "Ptr*", &wpPtr) ; GetWallpaper
                if wpPtr {
                    wp := StrGet(wpPtr, "UTF-16")
                    DllCall("ole32\CoTaskMemFree", "Ptr", wpPtr)
                }
            }

            isPrim := (l = 0 && t = 0)
            raw.Push({ index: idx, id: devId, primary: isPrim, l: l, t: t, r: rct, b: btm, path: wp })
        }

        ; Order primary monitor first so its colours lead in RGB sync
        hasPrim := false
        for m in raw {
            if m.primary {
                state.monitors.Push(m)
                hasPrim := true
            }
        }
        for m in raw {
            if !m.primary
                state.monitors.Push(m)
        }
        if (!hasPrim && state.monitors.Length)
            state.monitors[1].primary := true

        sig := state.pos "|" state.bgHex "|"
        for m in state.monitors {
            fp := m.path
            if (fp != "" && FileExist(fp)) {
                sz := 0, mt := ""
                try sz := FileGetSize(fp)
                try mt := FileGetTime(fp, "M")
                sig .= fp ":" sz ":" mt "|"
            } else if FileExist(TranscodedPath) {
                sz := 0, mt := ""
                try sz := FileGetSize(TranscodedPath)
                try mt := FileGetTime(TranscodedPath, "M")
                sig .= TranscodedPath ":" sz ":" mt "|"
            } else {
                sig .= "COLOR:" state.bgHex "|"
            }
        }
        state.sig := sig
    } catch {
        DesktopWpObj := 0 ; force clean COM reconnect on next poll
    }
    return state
}

; ---------- Playback state helpers ----------
ReadPlaybackState() {
    global PlaybackStateFile
    res := { mode: "photo_slideshow", ssEnabled: false, ssTimeoutMs: 600000 }
    if !FileExist(PlaybackStateFile)
        return res
    try {
        txt := FileRead(PlaybackStateFile, "UTF-8")
        if RegExMatch(txt, '"mode"\s*:\s*"([^"]+)"', &m)
            res.mode := m[1]
        if RegExMatch(txt, '"screensaver_enabled"\s*:\s*(true|false)', &m2)
            res.ssEnabled := (m2[1] = "true")
        if RegExMatch(txt, '"screensaver_timeout_min"\s*:\s*(\d+(?:\.\d+)?)', &m3)
            res.ssTimeoutMs := Max(60000, Round(Float(m3[1]) * 60000))
    }
    return res
}

IsVideoMode() {
    m := ReadPlaybackState().mode
    return (m = "video_single" || m = "video_rotation")
}

ForegroundIsFullscreen() {
    hwnd := WinGetID("A")
    if !hwnd
        return false
    cls := ""
    try cls := WinGetClass("ahk_id " hwnd)
    if (cls = "Progman" || cls = "WorkerW" || cls = "Shell_TrayWnd")
        return false
    try {
        WinGetPos &wx, &wy, &ww, &wh, "ahk_id " hwnd
        Loop MonitorGetCount() {
            MonitorGet A_Index, &ml, &mt, &mr, &mb
            if (wx <= ml + 2 && wy <= mt + 2 && (wx + ww) >= mr - 2 && (wy + wh) >= mb - 2)
                return true
        }
    }
    return false
}

LaunchSyncedScreensaver() {
    global VideoEnginePy
    if IsVideoMode() {
        Log("launching synced video screensaver")
        try Run 'pythonw "' VideoEnginePy '" screensaver', , "Hide"
        return
    }
    ShowStaticScreensaver()
}

IdleScreensaverCheck() {
    global ScreensaverActive, SSStopTick
    if ScreensaverActive
        return
    if (A_TickCount - SSStopTick < 15000)
        return
    ps := ReadPlaybackState()
    if !ps.ssEnabled
        return
    if (A_TimeIdlePhysical < ps.ssTimeoutMs)
        return
    if ForegroundIsFullscreen()
        return
    LaunchSyncedScreensaver()
}

; ---------- RGB sync (change-only) ----------
LightsWatch(force := false) {
    global LastLightsSig, ChangesSincePurge, ScreensaverActive, SuiteDir
    if FileExist(SuiteDir "\rgb\ss-trigger.txt") {
        try FileDelete SuiteDir "\rgb\ss-trigger.txt"
        LaunchSyncedScreensaver()
        return
    }
    if IsVideoMode()
        return ; video_engine.py triggers RGB sync in video modes
    st := GetDesktopState()
    if (st.sig = "")
        return
    if (!force && st.sig = LastLightsSig)
        return
    prevSig := LastLightsSig
    LastLightsSig := st.sig
    ChangesSincePurge += 1
    LightsTriggerFromState(st)
    if (ScreensaverActive && prevSig != "" && prevSig != st.sig) {
        Log("wallpaper changed while screensaver active -> refreshing screensaver image")
        ShowStaticScreensaver(st)
    }
}

LightsTriggerFromState(st) {
    global ReqFile, RgbPs1, TranscodedPath
    lines := "STYLE:" st.pos "`n"
    for m in st.monitors
        lines .= Format("MON:{},{},{},{},{}`n", m.l, m.t, m.r, m.b, m.primary ? 1 : 0)
    seen := Map()
    added := 0
    for m in st.monitors {
        target := ""
        if (m.path != "" && FileExist(m.path))
            target := m.path
        else if FileExist(TranscodedPath)
            target := TranscodedPath
        else
            target := "COLOR:#" st.bgHex

        if !seen.Has(target) {
            seen[target] := true
            lines .= target "`n"
            added += 1
        }
    }
    if (added = 0)
        lines .= "COLOR:#" st.bgHex "`n"

    try {
        f := FileOpen(ReqFile, "w", "UTF-8-RAW")
        f.Write(RTrim(lines, "`n"))
        f.Close()
    } catch as e {
        Log("failed writing rgb-request.txt: " e.Message)
        return
    }
    code := RunWait('schtasks.exe /run /tn "Lively RGB sync"', , "Hide")
    if (code != 0)
        Run 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' RgbPs1 '" -RequestFile "' ReqFile '" -NoRam', , "Hide"
    Log("rgb sync triggered (style=" st.pos ", items=" added ")")
}

; ---------- 30-min change-only resource purge ----------
ResourcePurgeCheck() {
    global ChangesSincePurge, DesktopWpObj, SuiteDir
    if (ChangesSincePurge <= 0)
        return ; nothing changed -> nothing to purge

    killed := 0
    try {
        for p in ComObjGet("winmgmts:").ExecQuery("SELECT ProcessId, CreationDate FROM Win32_Process WHERE Name='OpenRGB.exe'") {
            ; Only terminate orphaned OpenRGB instances older than 60 s (never interrupt an active sync)
            try {
                c := SubStr(p.CreationDate, 1, 14)
                if (DateDiff(A_Now, c, "Seconds") >= 60) {
                    ProcessClose p.ProcessId
                    killed += 1
                }
            }
        }
    }

    try DirDelete A_Temp "\lively-rgb-frames", true
    logDir := SuiteDir "\rgb\OpenRGB\config\logs"
    if DirExist(logDir) {
        files := []
        Loop Files logDir "\*" {
            files.Push({ path: A_LoopFileFullPath, time: A_LoopFileTimeModified })
        }
        if (files.Length > 5) {
            ; sort newest first
            i := 1
            while (i <= files.Length) {
                j := i + 1
                while (j <= files.Length) {
                    if (files[j].time > files[i].time) {
                        tmp := files[i], files[i] := files[j], files[j] := tmp
                    }
                    j += 1
                }
                i += 1
            }
            Loop files.Length - 5 {
                try FileDelete files[A_Index + 5].path
            }
        }
    }

    DesktopWpObj := 0
    DllCall("kernel32\SetProcessWorkingSetSize", "Ptr", -1, "Ptr", -1, "Ptr", -1)
    n := ChangesSincePurge
    ChangesSincePurge := 0
    Log("resource purge completed after " n " change(s) (orphaned OpenRGB closed=" killed ")")
}

; ---------- Current-wallpaper static screensaver ----------
ClearScreensaverGraphics() {
    global SSGUIs, SSPics, SSBitmaps
    for g in SSGUIs {
        try g.Destroy()
    }
    SSGUIs := []
    SSPics := []
    for hBmp in SSBitmaps {
        if hBmp
            try DllCall("gdi32\DeleteObject", "Ptr", hBmp)
    }
    SSBitmaps := []
}

BuildMonitorBitmap(imgPath, pos, bgColor, mon, vx0, vy0, vw, vh) {
    global TranscodedPath
    mw := mon.r - mon.l, mh := mon.b - mon.t
    if (mw <= 0 || mh <= 0)
        return 0

    r := bgColor & 0xFF, g := (bgColor >> 8) & 0xFF, b := (bgColor >> 16) & 0xFF
    argb := 0xFF000000 | (r << 16) | (g << 8) | b

    pCanvas := 0, pGfx := 0, pImg := 0, hBmp := 0
    try {
        DllCall("gdiplus\GdipCreateBitmapFromScan0", "Int", mw, "Int", mh, "Int", 0, "Int", 0x26200A, "Ptr", 0, "Ptr*", &pCanvas)
        if !pCanvas
            return 0
        DllCall("gdiplus\GdipGetImageGraphicsContext", "Ptr", pCanvas, "Ptr*", &pGfx)
        if !pGfx
            return 0
        DllCall("gdiplus\GdipGraphicsClear", "Ptr", pGfx, "UInt", argb)
        DllCall("gdiplus\GdipSetInterpolationMode", "Ptr", pGfx, "Int", 7) ; HighQualityBicubic

        usePath := (imgPath != "" && FileExist(imgPath)) ? imgPath : (FileExist(TranscodedPath) ? TranscodedPath : "")
        if (usePath != "") {
            st := DllCall("gdiplus\GdipCreateBitmapFromFile", "WStr", usePath, "Ptr*", &pImg)
            if (st != 0 || !pImg) {
                if (usePath != TranscodedPath && FileExist(TranscodedPath))
                    DllCall("gdiplus\GdipCreateBitmapFromFile", "WStr", TranscodedPath, "Ptr*", &pImg)
            }
        }

        if pImg {
            iw := 0, ih := 0
            DllCall("gdiplus\GdipGetImageWidth", "Ptr", pImg, "UInt*", &iw)
            DllCall("gdiplus\GdipGetImageHeight", "Ptr", pImg, "UInt*", &ih)
            if (iw > 0 && ih > 0) {
                if (pos = 1) { ; Tile
                    ty := 0
                    while (ty < mh) {
                        tx := 0
                        while (tx < mw) {
                            DllCall("gdiplus\GdipDrawImageRectRectI", "Ptr", pGfx, "Ptr", pImg, "Int", tx, "Int", ty, "Int", iw, "Int", ih, "Int", 0, "Int", 0, "Int", iw, "Int", ih, "Int", 2, "Ptr", 0, "Ptr", 0, "Ptr", 0)
                            tx += iw
                        }
                        ty += ih
                    }
                } else {
                    if (pos = 0) { ; Center
                        dw := iw, dh := ih
                        dx := (mw - dw) // 2, dy := (mh - dh) // 2
                    } else if (pos = 2) { ; Stretch
                        dx := 0, dy := 0, dw := mw, dh := mh
                    } else if (pos = 3) { ; Fit
                        sc := Min(mw / iw, mh / ih)
                        dw := Round(iw * sc), dh := Round(ih * sc)
                        dx := (mw - dw) // 2, dy := (mh - dh) // 2
                    } else if (pos = 5) { ; Span across virtual desktop
                        sc := Max(vw / iw, vh / ih)
                        dw := Round(iw * sc), dh := Round(ih * sc)
                        dx := Round((vx0 - mon.l) + (vw - dw) / 2)
                        dy := Round((vy0 - mon.t) + (vh - dh) / 2)
                    } else { ; 4 = Fill (default)
                        sc := Max(mw / iw, mh / ih)
                        dw := Round(iw * sc), dh := Round(ih * sc)
                        dx := (mw - dw) // 2, dy := (mh - dh) // 2
                    }
                    DllCall("gdiplus\GdipDrawImageRectRectI", "Ptr", pGfx, "Ptr", pImg, "Int", dx, "Int", dy, "Int", dw, "Int", dh, "Int", 0, "Int", 0, "Int", iw, "Int", ih, "Int", 2, "Ptr", 0, "Ptr", 0, "Ptr", 0)
                }
            }
        }
        DllCall("gdiplus\GdipCreateHBITMAPFromBitmap", "Ptr", pCanvas, "Ptr*", &hBmp, "UInt", argb)
    } finally {
        if pImg
            DllCall("gdiplus\GdipDisposeImage", "Ptr", pImg)
        if pGfx
            DllCall("gdiplus\GdipDeleteGraphics", "Ptr", pGfx)
        if pCanvas
            DllCall("gdiplus\GdipDisposeImage", "Ptr", pCanvas)
    }
    return hBmp
}

ShowStaticScreensaver(st := "") {
    global ScreensaverActive, SSWatchArmed, SSGUIs, SSPics, SSBitmaps, ChangesSincePurge

    if !IsObject(st)
        st := GetDesktopState()
    if !st.monitors.Length
        return

    vx0 := st.monitors[1].l, vy0 := st.monitors[1].t
    vx1 := st.monitors[1].r, vy1 := st.monitors[1].b
    for m in st.monitors {
        vx0 := Min(vx0, m.l), vy0 := Min(vy0, m.t)
        vx1 := Max(vx1, m.r), vy1 := Max(vy1, m.b)
    }
    vw := Max(1, vx1 - vx0), vh := Max(1, vy1 - vy0)

    validMons := []
    for m in st.monitors {
        if ((m.r - m.l) > 0 && (m.b - m.t) > 0)
            validMons.Push(m)
    }
    if !validMons.Length
        return

    newBmps := []
    hGdip := DllCall("LoadLibrary", "Str", "gdiplus", "Ptr")
    token := 0
    si := Buffer(24, 0)
    NumPut("UInt", 1, si, 0)
    if (DllCall("gdiplus\GdiplusStartup", "Ptr*", &token, "Ptr", si, "Ptr", 0) = 0) {
        try {
            for m in validMons
                newBmps.Push(BuildMonitorBitmap(m.path, st.pos, st.bgColor, m, vx0, vy0, vw, vh))
        } finally {
            DllCall("gdiplus\GdiplusShutdown", "Ptr", token)
        }
    }
    if hGdip
        DllCall("FreeLibrary", "Ptr", hGdip)

    ; Seamless in-place bitmap swap when screensaver is already active (zero desktop flash)
    if (ScreensaverActive && SSGUIs.Length = validMons.Length && SSPics.Length = validMons.Length && newBmps.Length = validMons.Length) {
        Loop newBmps.Length {
            idx := A_Index
            newBmp := newBmps[idx]
            if newBmp {
                oldBmp := SSBitmaps[idx]
                SendMessage(0x0172, 0, newBmp, SSPics[idx].Hwnd) ; STM_SETIMAGE, IMAGE_BITMAP
                SSBitmaps[idx] := newBmp
                if oldBmp
                    try DllCall("gdi32\DeleteObject", "Ptr", oldBmp)
            }
        }
        ChangesSincePurge += 1
        Log("static screensaver updated seamlessly (" SSGUIs.Length " monitor(s))")
        return
    }

    SetTimer ArmScreensaverWatch, 0
    SetTimer ScreensaverDismissWatch, 0
    oldGuis := SSGUIs
    oldBmps := SSBitmaps
    SSGUIs := []
    SSPics := []
    SSBitmaps := []

    bgHex := st.bgHex
    Loop validMons.Length {
        idx := A_Index
        m := validMons[idx]
        mw := m.r - m.l, mh := m.b - m.t
        hBmp := (idx <= newBmps.Length) ? newBmps[idx] : 0
        g := Gui("-Caption +AlwaysOnTop +ToolWindow -DPIScale")
        g.BackColor := bgHex
        g.MarginX := 0, g.MarginY := 0
        if hBmp {
            SSBitmaps.Push(hBmp)
            pic := g.AddPicture("x0 y0 w" mw " h" mh " +0xE") ; SS_BITMAP
            SendMessage(0x0172, 0, hBmp, pic.Hwnd) ; STM_SETIMAGE, IMAGE_BITMAP
            SSPics.Push(pic)
        }
        g.Show(Format("x{} y{} w{} h{} NoActivate", m.l, m.t, mw, mh))
        SSGUIs.Push(g)
    }

    for og in oldGuis
        try og.Destroy()
    for ob in oldBmps {
        if ob
            try DllCall("gdi32\DeleteObject", "Ptr", ob)
    }

    if !SSGUIs.Length
        return
    try WinActivate "ahk_id " SSGUIs[1].Hwnd
    Loop 10 {
        if (DllCall("user32\ShowCursor", "Int", 0) < 0)
            break
    }
    ScreensaverActive := true
    SSWatchArmed := false
    ChangesSincePurge += 1
    SetTimer ArmScreensaverWatch, -600
    Log("static screensaver started (" SSGUIs.Length " monitor(s))")
}

StopScreensaverNow(why := "input") {
    global ScreensaverActive, SSWatchArmed, SSStopTick
    if !ScreensaverActive
        return
    ScreensaverActive := false
    SSWatchArmed := false
    SSStopTick := A_TickCount
    SetTimer ArmScreensaverWatch, 0
    SetTimer ScreensaverDismissWatch, 0
    Loop 10 {
        if (DllCall("user32\ShowCursor", "Int", 1) >= 0)
            break
    }
    ClearScreensaverGraphics()
    DllCall("kernel32\SetProcessWorkingSetSize", "Ptr", -1, "Ptr", -1, "Ptr", -1)
    Log("static screensaver dismissed (" why ") & bitmap memory freed")
}

ArmScreensaverWatch() {
    global ScreensaverActive, SSWatchArmed, SSMouseX, SSMouseY, SSStartTick
    if !ScreensaverActive
        return
    CoordMode "Mouse", "Screen"
    MouseGetPos &SSMouseX, &SSMouseY
    SSStartTick := A_TickCount
    SSWatchArmed := true
    SetTimer ScreensaverDismissWatch, 80
}

ScreensaverDismissWatch() {
    global ScreensaverActive, SSWatchArmed, SSMouseX, SSMouseY
    if (!ScreensaverActive || !SSWatchArmed) {
        SetTimer ScreensaverDismissWatch, 0
        return
    }
    CoordMode "Mouse", "Screen"
    MouseGetPos &mx, &my
    moved := (Abs(mx - SSMouseX) > 15 || Abs(my - SSMouseY) > 15)
    if (moved || A_TimeIdlePhysical < 200)
        StopScreensaverNow(moved ? "mouse move" : "key/click")
}

; ---------- Hotkeys ----------
WaitKeysUp() {
    KeyWait "LWin", "T2"
    KeyWait "RWin", "T2"
    KeyWait "LShift", "T2"
    KeyWait "RShift", "T2"
    KeyWait "Home", "T2"
    Sleep 250
}

$#Home:: {
    global ScreensaverActive
    if ScreensaverActive {
        StopScreensaverNow("Win+Home toggle")
        return
    }
    Log("hotkey: Win+Home -> synced screensaver")
    WaitKeysUp()
    LaunchSyncedScreensaver()
}

$#+Home:: {
    global LastLightsSig
    StopScreensaverNow("Win+Shift+Home sleep")
    Log("hotkey: Win+Shift+Home -> sleep (S3)")
    WaitKeysUp()
    Sleep 400
    DllCall("PowrProf\SetSuspendState", "Int", 0, "Int", 0, "Int", 0)
}

$#PgUp:: {
    global VideoEnginePy
    if IsVideoMode() {
        try Run 'pythonw "' VideoEnginePy '" next', , "Hide"
        ShowBanner("Next video wallpaper")
        Log("hotkey: Win+PgUp -> next video")
        return
    }
    st := GetDesktopState()
    if (st.status & 2) { ; DSS_SLIDESHOW
        dw := EnsureDesktopWallpaperObj()
        if dw {
            try {
                ComCall(16, dw, "Ptr", 0, "Int", 0) ; AdvanceSlideshow(NULL, DSD_FORWARD)
                ShowBanner("Next wallpaper (Windows slideshow)")
                Log("hotkey: Win+PgUp -> next slideshow wallpaper")
                SetTimer () => LightsWatch(false), -400
                return
            }
        }
    }
    ShowBanner("RGB synced to current wallpaper")
    Log("hotkey: Win+PgUp -> manual RGB re-sync")
    LightsWatch(true)
}

$#PgDn:: {
    global VideoEnginePy
    if IsVideoMode() {
        try Run 'pythonw "' VideoEnginePy '" toggle-pause', , "Hide"
        ShowBanner("Toggled video pause/resume")
        Log("hotkey: Win+PgDn -> toggle video pause")
    }
}

$F3:: {
    global ScreensaverActive
    if ScreensaverActive {
        StopScreensaverNow("F3")
        return
    }
    Log("hotkey: F3 -> Task View (Win+Tab)")
    Send "#{Tab}"
}

#HotIf ScreensaverActive
~Escape:: StopScreensaverNow("Esc")
#HotIf
