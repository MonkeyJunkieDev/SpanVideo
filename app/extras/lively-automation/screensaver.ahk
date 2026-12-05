#Requires AutoHotkey v2.0
#NoTrayIcon
#SingleInstance Ignore   ; started at sign-in + by the "Lively Hotkeys watchdog" scheduled task every 10 min; extra starts just exit.
                         ; To reload after editing: AutoHotkey64_UIA.exe /restart "<this file>"
#UseHook true
InstallKeybdHook true, true
InstallMouseHook true, true

; Lively wallpaper hotkeys + folder sync (rewritten 27 Nov 2026)
;   Win+Home         screensaver
;   Win+Shift+Home   put the PC to sleep (S3: RAM stays powered, wakes in seconds)
;   Win+PgUp         next video now + auto-change every 30 min (on by default)
; PC lights follow the wallpaper: fans + RAM = its main colour, AIO pump = its second colour (rgb-sync.ps1)
;   Win+PgDn         auto-change off
; Simplified 29 Nov 2026: EVERYTHING spans across all screens.
;   Rotation: every video wallpaper in Lively's library, shuffled (each once per round), one every 30 min, always in span layout.
;   "CustomSpan" folder (Lively Wallpapers\CustomSpan) = the physically aligned renders made by the SpanVideo editor
;   (Lively Wallpapers\SpanVideo). Drop a video there -> imported into Lively once; delete it there -> its library entry goes.
;   Videos you add in the Lively app yourself are rotated too and never removed by the script.
;   "Originals" = stockpile of source downloads; not scanned. Old Horizontal/Span/Portrait folders are no longer used.

SuiteDir := RegExReplace(A_ScriptDir, "\\(scripts|extras\\lively-automation)$", "")
DetectLibraryDir(suite) {
    cfg := suite "\spanvideo\config.json"
    try {
        txt := FileRead(cfg, "UTF-8")
        if RegExMatch(txt, '"library_dir"\s*:\s*"([^"]+)"', &m)
            return StrReplace(m[1], "\\", "\")
    }
    return A_MyDocuments "\Lively Wallpapers"
}
DetectLivelyDir() {
    store := EnvGet("LOCALAPPDATA") "\Packages\12030rocksdanister.LivelyWallpaper_97hta09mmv6hy\LocalCache\Local\Lively Wallpaper"
    if DirExist(store)
        return store
    return EnvGet("LOCALAPPDATA") "\Lively Wallpaper"
}
WallpaperFolder := DetectLibraryDir(SuiteDir)
TmpDir      := WallpaperFolder "\SaveData\wptmp"
DataDir     := WallpaperFolder "\SaveData\wpdata"
LivelyCli   := FileExist(SuiteDir "\bin\Livelycu.exe") ? SuiteDir "\bin\Livelycu.exe" : "Livelycu.exe"
LivelyDir   := DetectLivelyDir()
LayoutFile  := LivelyDir "\WallpaperLayout.json"
VideoExts   := "mp4,webm,mkv,mov,avi,wmv,m4v"
LogFile     := SuiteDir "\rgb\sync.log"
SpanDir     := WallpaperFolder "\CustomSpan"   ; the only synced folder (aligned span renders)
KnownFile   := SuiteDir "\rgb\known-videos.txt"
SettingsFile := LivelyDir "\Settings.json"
LivelyAppId := "shell:AppsFolder\12030rocksdanister.LivelyWallpaper_97hta09mmv6hy!App"
Switching := false
ScreensaverActive := false
SSWatchArmed := false
SSMouseX := 0
SSMouseY := 0
SSStartTick := 0
SSStopTick := 0
LastAudioTick := 0
AudioHeldAwake := false
LivelyClosedForGame := false
LivelyStartTick := A_TickCount

Pending := Map()      ; video name -> tick when import was started
LastSize := Map()     ; video name -> size seen at previous check (to wait for copies to finish)

DirCreate SuiteDir "\rgb"
; keep the log small
try if (FileGetSize(LogFile) > 1000000) {
    FileMove LogFile, LogFile ".old", true
}
; never show error pop-ups: log the problem and carry on (the timers keep running)
OnError LogError
LogError(e, mode) {
    Log("ERROR " e.Message " (" e.What " line " e.Line ")")
    return 1
}
Log("script started")
try DirCreate SpanDir
Known := LoadKnown()  ; videos the script has seen in the folders
if (A_Args.Length && A_Args[1] = "rotate-once") {   ; test hook: run one rotation step and quit
    RotateMyWallpapers()
    ExitApp
}
SetTimer RotateMyWallpapers, 1800000
SetTimer SyncLibrary, 15000
SetTimer () => LightsFromCurrent(), -45000   ; match the PC lights to the current wallpaper once MSI Center has finished starting
global LastLightsKey := ""
SetTimer LightsWatch, 500     ; lights follow ANY manual wallpaper change within 0.5 s (mtime-gated, 0% CPU idle)
; after sleep/hibernate MSI's lighting service can put its own lighting back: re-apply ours 30 s after waking
OnMessage 0x218, OnPowerEvent
OnPowerEvent(wParam, lParam, msg, hwnd) {
    global ScreensaverActive, SSWatchArmed, SSStopTick, LastAudioTick, AudioHeldAwake
    if (wParam = 0x7 || wParam = 0x12) {    ; PBT_APMRESUMESUSPEND / PBT_APMRESUMEAUTOMATIC
        ScreensaverActive := false
        SSWatchArmed := false
        SSStopTick := A_TickCount
        LastAudioTick := 0
        AudioHeldAwake := false
        DllCall("kernel32\SetThreadExecutionState", "UInt", 0x80000000)
        SetTimer ArmScreensaverWatch, 0
        SetTimer ScreensaverDismissWatch, 0
        InstallKeybdHook true, true
        InstallMouseHook true, true
        SetTimer () => LightsFromCurrent(), -30000
    }
}
SetTimer GameWatch, 3000
SetTimer ScreensaverAutoGuard, 2000
SetTimer AudioKeepAwake, 15000
SetTimer DailyLivelyRefresh, 900000
Cli("app --play true")   ; in case the script was restarted while a game had paused everything
SyncLibrary()

; Games: close Lively cleanly during real games to free 100% of RAM & VRAM, or pause for brief fullscreen apps.
GameWatch() {
    global LivelyClosedForGame
    static paused := false, realHits := 0, clearHits := 0
    real := IsRealGameRunning()
    if (real != "") {
        clearHits := 0
        realHits += 1
        if (!LivelyClosedForGame && realHits >= 2) {
            paused := false
            SuspendLivelyForGame(real)
        }
        return
    }
    realHits := 0
    if LivelyClosedForGame {
        clearHits += 1
        if (clearHits >= 2) {
            clearHits := 0
            ResumeLivelyAfterGame()
        }
        return
    }
    clearHits := 0
    g := GameRunning()
    if (g != "" && !paused) {
        Cli("app --play false", true)
        paused := true
        Log("fullscreen app (" g ") - wallpapers paused")
    } else if (g = "" && paused) {
        Cli("app --play true", true)
        paused := false
        Log("fullscreen ended - wallpapers playing again")
    }
}

LoadKnown() {
    global KnownFile
    k := Map()
    try Loop Parse, FileRead(KnownFile, "UTF-8"), "`n", "`r"
        if (A_LoopField != "")
            k[A_LoopField] := true
    return k
}

SaveKnown() {
    global KnownFile, Known
    s := ""
    for name in Known
        s .= name "`n"
    try {
        f := FileOpen(KnownFile, "w", "UTF-8")
        f.Write(s)
        f.Close()
    }
}

Log(msg) {
    global LogFile
    try FileAppend FormatTime(, "yyyy-MM-dd HH:mm:ss") "  " msg "`n", LogFile
}

; Returns true while Windows or Lively's screensaver is active (prevents rotation / stray-player cleanup from killing the screensaver's mpv).
ScreensaverRunning() {
    static livelyPid := 0, lastPidCheck := 0
    running := 0
    try DllCall("user32\SystemParametersInfoW", "UInt", 0x0072, "UInt", 0, "Int*", &running, "UInt", 0) ; SPI_GETSCREENSAVERRUNNING
    if running
        return true
    now := A_TickCount
    if (!livelyPid || (now - lastPidCheck > 10000)) {
        livelyPid := ProcessExist("Lively.exe")
        lastPidCheck := now
    }
    ; Also catch Lively screensaver started via Win+Home (fullscreen Lively.exe overlay/blank window)
    if livelyPid {
        try {
            for hwnd in WinGetList("ahk_pid " livelyPid) {
                if !DllCall("user32\IsWindowVisible", "Ptr", hwnd)
                    continue
                WinGetPos &x, &y, &w, &h, hwnd
                if (w >= A_ScreenWidth && h >= A_ScreenHeight)
                    return true
            }
        }
    }
    return false
}

; App-agnostic check: returns true if ANY active Windows audio output device is playing sound (Zoom/Teams, browser, media player, etc.).
AnyAudioOutputPlaying() {
    static CLSID_MMDeviceEnumerator := "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
    static IID_IMMDeviceEnumerator  := "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
    static IID_IAudioMeterInfo      := "{C02216F6-8C67-4B5B-9D00-D008E73E0064}"
    static guidMeter := 0
    if !guidMeter {
        guidMeter := Buffer(16)
        DllCall("ole32\CLSIDFromString", "WStr", IID_IAudioMeterInfo, "Ptr", guidMeter)
    }
    try {
        enum := ComObject(CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator)
        ComCall(3, enum, "UInt", 0, "UInt", 1, "Ptr*", &collPtr := 0) ; EnumAudioEndpoints(eRender=0, DEVICE_STATE_ACTIVE=1)
        coll := ComValue(13, collPtr)
        ComCall(3, coll, "UInt*", &count := 0)
        Loop count {
            ComCall(4, coll, "UInt", A_Index - 1, "Ptr*", &devPtr := 0)
            dev := ComValue(13, devPtr)
            meterPtr := 0
            try ComCall(3, dev, "Ptr", guidMeter, "UInt", 23, "Ptr", 0, "Ptr*", &meterPtr)
            if meterPtr {
                meter := ComValue(13, meterPtr)
                peak := 0.0
                try ComCall(3, meter, "Float*", &peak)
                if (peak > 0.0005)
                    return true
            }
        }
    }
    return false
}

AudioKeepAwake() {
    global ScreensaverActive, LastAudioTick, AudioHeldAwake
    if (ScreensaverActive || ScreensaverRunning()) {
        if AudioHeldAwake {
            DllCall("kernel32\SetThreadExecutionState", "UInt", 0x80000000) ; ES_CONTINUOUS
            AudioHeldAwake := false
        }
        return
    }
    if AnyAudioOutputPlaying()
        LastAudioTick := A_TickCount ? A_TickCount : 1
    if (LastAudioTick > 0 && (A_TickCount - LastAudioTick < 60000)) {
        DllCall("kernel32\SetThreadExecutionState", "UInt", 0x80000003) ; ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        AudioHeldAwake := true
        if (A_TimeIdle > 30000)
            Send("{vkE8}")
    } else if AudioHeldAwake {
        DllCall("kernel32\SetThreadExecutionState", "UInt", 0x80000000) ; ES_CONTINUOUS
        AudioHeldAwake := false
    }
}

; Returns the name of a running game (or fullscreen app), "" if none.
GameRunning() {
    global LivelyDir
    if ScreensaverRunning()
        return ""
    try {
        txt := FileRead(LivelyDir "\AppRules.json", "UTF-8")
        pos := 1
        while pos := RegExMatch(txt, 's)"AppName"\s*:\s*"([^"]+)"\s*,\s*"Rule"\s*:\s*(\d)', &m, pos) {
            if (m[2] != "1" && ProcessExist(m[1] ".exe"))
                return m[1]
            pos += m.Len
        }
    }
    try {
        hwnd := WinExist("A")
        ; ignore the desktop, taskbar, Explorer, Windows overlays, and Lively's own players
        if hwnd && !(WinGetClass(hwnd) ~= "^(Progman|WorkerW|Shell_TrayWnd|Shell_SecondaryTrayWnd)$")
            && !(WinGetProcessName(hwnd) ~= "i)^(explorer|mpv|Lively.*|SnippingTool|ScreenClippingHost|LockApp|SearchHost|ShellExperienceHost|StartMenuExperienceHost)\.(exe|scr)$")
            && !InStr(WinGetProcessPath(hwnd), "LivelyWallpaper") {
            WinGetPos &x, &y, &w, &h, hwnd
            Loop MonitorGetCount() {
                MonitorGet A_Index, &l, &t, &r, &b
                if (x <= l && y <= t && x + w >= r && y + h >= b)
                    return WinGetProcessName(hwnd) " (fullscreen)"
            }
        }
    }
    return ""
}

; Detects real games (AppRules, game library paths like Steam/Epic/Xbox/Games, or unknown non-media fullscreen apps >15s — catches Adrenalin launches).
IsRealGameRunning() {
    global LivelyDir
    static unknownExe := "", unknownSince := 0
    if ScreensaverRunning() {
        unknownExe := ""
        return ""
    }
    try {
        txt := FileRead(LivelyDir "\AppRules.json", "UTF-8")
        pos := 1
        while pos := RegExMatch(txt, 's)"AppName"\s*:\s*"([^"]+)"\s*,\s*"Rule"\s*:\s*(\d)', &m, pos) {
            if (m[2] != "1" && ProcessExist(m[1] ".exe")) {
                unknownExe := ""
                return m[1]
            }
            pos += m.Len
        }
    }
    try {
        hwnd := WinExist("A")
        if hwnd && !(WinGetClass(hwnd) ~= "^(Progman|WorkerW|Shell_TrayWnd|Shell_SecondaryTrayWnd)$") {
            pname := WinGetProcessName(hwnd)
            ppath := ""
            try ppath := WinGetProcessPath(hwnd)
            if !(pname ~= "i)^(explorer|mpv|Lively.*|SnippingTool|ScreenClippingHost|LockApp|SearchHost|ShellExperienceHost|StartMenuExperienceHost)\.(exe|scr)$")
                && !InStr(ppath, "LivelyWallpaper") {
                isFull := false
                WinGetPos &x, &y, &w, &h, hwnd
                Loop MonitorGetCount() {
                    MonitorGet A_Index, &l, &t, &r, &b
                    if (x <= l && y <= t && x + w >= r && y + h >= b) {
                        isFull := true
                        break
                    }
                }
                if isFull {
                    if RegExMatch(ppath, "i)\\(steamapps|Epic Games|XboxGames|GOG Galaxy|EA Games|Ubisoft|Riot Games|Battle\.net|Games)\\") {
                        unknownExe := ""
                        return pname
                    }
                    nonGame := "i)^(chrome|msedge|firefox|brave|opera|vlc|mpv|Stremio|Zoom|ms-teams|Teams|Discord|Spotify|Antigravity|Code|ApplicationFrameHost|RadeonSoftware|Taskmgr|mstsc)\.exe$"
                    if !(pname ~= nonGame) {
                        if (unknownExe != pname) {
                            unknownExe := pname
                            unknownSince := A_TickCount
                        } else if (A_TickCount - unknownSince >= 15000) {
                            return pname
                        }
                        return ""
                    }
                }
            }
        }
    }
    unknownExe := ""
    return ""
}

CloseLivelyClean() {
    Loop 10 {
        if !ProcessExist("Lively.exe")
            break
        ProcessClose "Lively.exe"
        Sleep 150
    }
    Loop 8 {
        if !ProcessExist("mpv.exe")
            break
        ProcessClose "mpv.exe"
        Sleep 100
    }
}

SuspendLivelyForGame(why) {
    global LivelyClosedForGame
    LivelyClosedForGame := true
    CloseLivelyClean()
    Log("real game running (" why ") - closed Lively to free RAM/VRAM")
}

ResumeLivelyAfterGame() {
    global LivelyClosedForGame, LivelyAppId, LivelyStartTick, Switching
    Switching := true
    try {
        LivelyClosedForGame := false
        Run 'explorer.exe "' LivelyAppId '"'
        ProcessWait "Lively.exe", 30
        WaitLivelyReady()
        Cli("app --showApp false", true)
        LivelyStartTick := A_TickCount
        LightsFromCurrent()
        Log("game closed - restarted Lively cleanly")
    } finally {
        Switching := false
    }
}

RestartLivelyClean(why) {
    global LivelyAppId, LivelyStartTick, Switching
    if Switching
        return
    Switching := true
    try {
        CloseLivelyClean()
        Sleep 400
        Run 'explorer.exe "' LivelyAppId '"'
        ProcessWait "Lively.exe", 30
        WaitLivelyReady()
        Cli("app --showApp false", true)
        LivelyStartTick := A_TickCount
        LightsFromCurrent()
        Log(why)
    } finally {
        Switching := false
    }
}

DailyLivelyRefresh() {
    global LivelyStartTick, Switching, LivelyClosedForGame, ScreensaverActive
    if Switching || LivelyClosedForGame || ScreensaverActive || ScreensaverRunning()
        return
    if (GameRunning() != "" || AnyAudioOutputPlaying())
        return
    if (A_TickCount - LivelyStartTick >= 86400000)
        RestartLivelyClean("daily 24h VRAM/RAM refresh")
}

; Start Lively if it isn't running (e.g. it crashed or was closed). Returns true if it had to start it.
EnsureLively() {
    global LivelyAppId, Switching
    if Switching || ProcessExist("Lively.exe")
        return false
    Log("Lively was not running - starting it")
    Run 'explorer.exe "' LivelyAppId '"'
    ProcessWait "Lively.exe", 30
    Sleep 8000
    return true
}

Cli(args, wait := false) {
    global LivelyCli
    if wait
        RunWait '"' LivelyCli '" ' args, , "Hide"
    else
        Run '"' LivelyCli '" ' args, , "Hide"
}

; ---------- library helpers ----------
IsVideo(name) {
    global VideoExts
    SplitPath name, , , &ext
    return ext != "" && InStr("," VideoExts ",", "," ext ",")
}

ListVideos() {
    global SpanDir
    vids := Map()
    Loop Files, SpanDir "\*.*"
        if IsVideo(A_LoopFileName)
            vids[A_LoopFileName] := A_LoopFileFullPath
    return vids
}

; Map: video file name -> array of {Dir, Time} library packages holding it
ListPackages() {
    global TmpDir
    pk := Map()
    if !DirExist(TmpDir)
        return pk
    Loop Files, TmpDir "\*", "D" {
        info := A_LoopFileFullPath "\LivelyInfo.json"
        if !FileExist(info)
            continue
        try txt := FileRead(info, "UTF-8")
        catch
            continue
        if !RegExMatch(txt, '"FileName"\s*:\s*"([^"]*)"', &m) || !IsVideo(m[1])
            continue
        if !pk.Has(m[1])
            pk[m[1]] := []
        pk[m[1]].Push({Dir: A_LoopFileFullPath, Time: A_LoopFileTimeModified})
    }
    return pk
}

ActivePackages() {
    global LayoutFile
    act := Map()
    try txt := FileRead(LayoutFile, "UTF-8")
    catch
        return act
    pos := 1
    ; value = Lively's screen number the wallpaper is on (DISPLAYn -> n)
    while pos := RegExMatch(txt, 's)"DeviceName"\s*:\s*"[^"]*?DISPLAY(\d+)".*?"LivelyInfoPath"\s*:\s*"((?:[^"\\]|\\.)*)"', &m, pos) {
        act[StrReplace(m[2], "\\", "\")] := Integer(m[1])
        pos += m.Len
    }
    return act
}

FindPackage(name) {
    pk := ListPackages()
    if !pk.Has(name)
        return ""
    act := ActivePackages()
    for p in pk[name]
        if act.Has(p.Dir)
            return p.Dir
    return pk[name][1].Dir
}

; True once a dropped file has stopped growing and nobody is still writing it
FileReady(name, path) {
    global LastSize
    size := FileGetSize(path)
    prev := LastSize.Has(name) ? LastSize[name] : -1
    LastSize[name] := size
    if (size = 0 || size != prev)
        return false
    try {
        f := FileOpen(path, "r-wd")
        f.Close()
        return true
    }
    return false
}

RemovePackage(dir, why) {
    global DataDir
    act := ActivePackages()
    if act.Has(dir) {
        ; it's on screen: put something else on that same screen first so Lively lets go of the file
        other := ""
        for name, list in ListPackages()
            for p in list
                if (p.Dir != dir) {
                    other := p.Dir
                    break 2
                }
        if (other != "")
            Cli('setwp --file "' other '"', true)
        else
            Cli("closewp --monitor -1", true)
        Sleep 3000
    }
    SplitPath dir, &id
    try {
        DirDelete dir, true
        try DirDelete DataDir "\" id, true
        Log("removed " id " (" why ")")
        return true
    } catch {
        Log("could not remove " id " yet (in use), will retry")
        return false
    }
}

; ---------- folder sync ----------
SyncLibrary() {
    global WallpaperFolder, TmpDir, Pending, Known
    global Switching, LivelyClosedForGame
    static busy := false
    if busy || Switching || LivelyClosedForGame || ScreensaverRunning() || GameRunning() != ""
        return
    busy := true
    try {
        if !DirExist(WallpaperFolder)
            return
        vids := ListVideos()
        pk := ListPackages()
        act := ActivePackages()

        ; 1. Entries whose video was deleted from the folder, and duplicates
        ; (safety: if the folder looks empty, e.g. OneDrive not ready, do not remove anything)
        ; Only videos the script has seen in the folders count: anything you add yourself
        ; in the Lively app (never in the folders) is left alone.
        changed := false
        for name in vids
            if !Known.Has(name) {
                Known[name] := true
                changed := true
            }
        if (vids.Count > 0) {
            for name, list in pk {
                if !vids.Has(name) {
                    if Known.Has(name)
                        for p in list
                            RemovePackage(p.Dir, "video deleted from folder")
                    continue
                }
                if (list.Length > 1) {
                    keep := list[1]
                    for p in list
                        if act.Has(p.Dir) || (!act.Has(keep.Dir) && p.Time > keep.Time)
                            keep := p
                    for p in list
                        if (p.Dir != keep.Dir)
                            RemovePackage(p.Dir, "duplicate of " name)
                }
            }
            ; forget deleted videos once their library entry is gone
            pk2 := ListPackages()
            for name in Known.Clone()
                if !vids.Has(name) && !pk2.Has(name) {
                    Known.Delete(name)
                    changed := true
                }
        }
        if changed
            SaveKnown()

        ; 2. Empty leftover folders older than 10 minutes
        Loop Files, TmpDir "\*", "D" {
            if FileExist(A_LoopFileFullPath "\LivelyInfo.json")
                continue
            empty := true
            Loop Files, A_LoopFileFullPath "\*", "FD" {
                empty := false
                break
            }
            if empty && DateDiff(A_Now, A_LoopFileTimeModified, "Minutes") >= 10
                try DirDelete A_LoopFileFullPath
        }

        ; 3. New videos -> import once (one per pass; Lively shows it straight away)
        pk := ListPackages()
        for name in Pending.Clone()
            if pk.Has(name) || (A_TickCount - Pending[name] > 120000)
                Pending.Delete(name)
        for name, path in vids {
            if pk.Has(name) || Pending.Has(name)
                continue
            if !FileReady(name, path)
                continue
            Pending[name] := A_TickCount
            Log("importing " name)
            Cli('setwp --file "' path '"')
            SetTimer CloseStrayPlayers, -20000
            break
        }
    } finally {
        busy := false
    }
}

; ---------- rotation ----------
; Every video wallpaper in Lively's library (CustomSpan imports + anything added in the Lively app)
LibraryVideos() {
    names := []
    for name in ListPackages()
        names.Push(name)
    return names
}

; Screens as Lively numbers them (DISPLAYn -> n): {Index, Primary, Portrait}
ListScreens() {
    screens := []
    prim := MonitorGetPrimary()
    Loop MonitorGetCount() {
        MonitorGet A_Index, &l, &t, &r, &b
        idx := RegExMatch(MonitorGetName(A_Index), "(\d+)$", &m) ? Integer(m[1]) : A_Index
        screens.Push({Index: idx, Primary: (A_Index = prim), Portrait: (b - t) > (r - l)})
    }
    return screens
}

Shuffle(arr) {
    i := arr.Length
    while (i > 1) {
        j := Random(1, i)
        t := arr[i], arr[i] := arr[j], arr[j] := t
        i -= 1
    }
    return arr
}

CurrentVideoName() {
    for dir in ActivePackages() {
        try txt := FileRead(dir "\LivelyInfo.json", "UTF-8")
        catch
            continue
        if RegExMatch(txt, '"FileName"\s*:\s*"([^"]*)"', &m) && IsVideo(m[1])
            return m[1]
    }
    return ""
}

InRecent(recent, name) {
    for r in recent
        if (r = name)
            return true
    return false
}

; Shuffle bag: every library video comes up once per round in random order; then a new random round starts.
; Avoids repeating the current wallpaper or last few recent wallpapers when possible.
NextTurn(names, curName := "") {
    static bag := [], recent := []
    if (curName != "" && (recent.Length = 0 || recent[recent.Length] != curName))
        recent.Push(curName)
    have := Map()
    for name in names
        have[name] := true
    chosen := ""
    Loop 2 {
        deferred := ""
        while (bag.Length > 0) {
            k := bag.Pop()
            if !have.Has(k)
                continue
            if (k = curName && names.Length > 1 && bag.Length > 0 && deferred = "") {
                deferred := k
                continue
            }
            if (deferred != "")
                bag.InsertAt(1, deferred)
            chosen := k
            break
        }
        if (chosen = "" && deferred != "" && have.Has(deferred))
            chosen := deferred
        if (chosen != "")
            break
        for k in have
            bag.Push(k)
        Shuffle(bag)
        ; don't repeat the current or last few turns straight after a new round starts
        if (bag.Length > 1) {
            top := bag[bag.Length]
            if (top = curName || InRecent(recent, top)) {
                Loop bag.Length - 1 {
                    cand := bag[A_Index]
                    if (cand != curName && !InRecent(recent, cand)) {
                        bag[A_Index] := top
                        bag[bag.Length] := cand
                        break
                    }
                }
            }
        }
    }
    if (chosen != "") {
        recent.Push(chosen)
        maxRec := names.Length > 1 ? Min(5, names.Length - 1) : 1
        while (recent.Length > maxRec)
            recent.RemoveAt(1)
    }
    return chosen
}

RotateMyWallpapers(force := false) {
    global Switching, LivelyClosedForGame, ScreensaverActive, SSWatchArmed, SSStopTick
    static lastGame := ""
    if Switching || LivelyClosedForGame
        return
    wasSS := ScreensaverActive || ScreensaverRunning()
    ; while a game runs (outside screensaver): skip automatic rotation (manual Win+PgUp forces switch)
    if !force && !wasSS {
        g := GameRunning()
        if (g != "") {
            lastGame := g
            return
        }
    }
    lastGame := ""
    EnsureLively()
    name := NextTurn(LibraryVideos(), CurrentVideoName())
    if (name = "")
        return
    pkg := FindPackage(name)
    if (pkg = "")
        return
    SetArrangement(1)   ; always span (only restarts Lively if something switched it to per-screen)
    if wasSS {
        Switching := true
        try {
            SetTimer ArmScreensaverWatch, 0
            SetTimer ScreensaverDismissWatch, 0
            SSWatchArmed := false
            Log("rotate (screensaver) -> span: " name)
            LightsForPackage(pkg)
            Cli("screensaver --show false", true)
            Sleep 400
            Cli('setwp --file "' pkg '"', true)
            Sleep 1500
            if (A_TimeIdlePhysical < 2500) {
                ScreensaverActive := false
                SSStopTick := A_TickCount
                Log("user input during screensaver rotate - staying awake")
                return
            }
            try WinActivate "ahk_class Progman"
            Sleep 100
            ScreensaverActive := true
            SSWatchArmed := false
            Cli("screensaver --show true")
            SetTimer ArmScreensaverWatch, -1500
        } finally {
            Switching := false
        }
        return
    }
    Log("rotate -> span: " name)
    LightsForPackage(pkg)   ; sync lights immediately as the new wallpaper starts (zero delay!)
    SetTimer CloseStrayPlayers, -20000
    Cli('setwp --file "' pkg '"')
}

; Lively sometimes leaves the previous wallpaper's mpv player running after a switch (hidden, but it still
; decodes video). Close any mpv whose video folder is not one of the wallpapers Lively says is active.
CloseStrayPlayers() {
    global Switching, LivelyClosedForGame
    if Switching || LivelyClosedForGame || ScreensaverRunning()
        return
    act := ActivePackages()
    if (act.Count = 0)
        return
    try {
        for p in ComObjGet("winmgmts:").ExecQuery("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='mpv.exe'") {
            cmd := p.CommandLine
            keep := false
            for dir in act
                if InStr(cmd, dir)
                    keep := true
            if !keep {
                ProcessClose p.ProcessId
                Log("closed stray wallpaper player (pid " p.ProcessId ")")
            }
        }
    }
}

; 0 = one wallpaper per screen, 1 = span across screens. Restarts Lively only when it actually changes.
GetArrangement() {
    global SettingsFile
    try txt := FileRead(SettingsFile, "UTF-8")
    catch
        return -1
    return RegExMatch(txt, '"WallpaperArrangement"\s*:\s*(\d+)', &m) ? Integer(m[1]) : -1
}

SetArrangement(mode) {
    global SettingsFile, LivelyAppId, Switching, LayoutFile
    cur := GetArrangement()
    if (cur = mode || cur = -1)
        return
    Switching := true
    try {
        ShowBanner(mode ? "Switching to span layout..." : "Switching to per-screen layout...")
        ; Lively only reads this setting at start, so close it, change it, start it again
        Loop 10 {
            if !ProcessExist("Lively.exe")
                break
            ProcessClose "Lively.exe"
            Sleep 150
        }
        Sleep 400
        ; empty Lively's saved wallpaper list so it restarts blank instead of briefly showing
        ; the previous wallpaper stretched into the new layout (the "wrong span for a few seconds" flash)
        try {
            lf := FileOpen(LayoutFile, "w", "UTF-8-RAW")
            lf.Write("[]")
            lf.Close()
        }
        txt := FileRead(SettingsFile, "UTF-8")
        txt := RegExReplace(txt, '("WallpaperArrangement"\s*:\s*)\d+', "${1}" mode, , 1)
        f := FileOpen(SettingsFile, "w", "UTF-8-RAW")
        f.Write(txt)
        f.Close()
        Run 'explorer.exe "' LivelyAppId '"'
        ProcessWait "Lively.exe", 30
        WaitLivelyReady()
        Cli("app --showApp false", true)
        Log("layout -> " (mode ? "span" : "per screen"))
    } finally {
        Switching := false
    }
}

; ---------- PC lights ----------
; Thumbnail image of a Lively wallpaper package folder ("" if none)
ThumbOf(pkgDir) {
    try {
        txt := FileRead(pkgDir "\LivelyInfo.json", "UTF-8")
        if RegExMatch(txt, '"Thumbnail"\s*:\s*"([^"]+)"', &m) && FileExist(pkgDir "\" m[1])
            return pkgDir "\" m[1]
    }
    return ""
}

; PC lights + keyboard follow the wallpapers on ALL screens: rgb-sync.ps1 merges their most prominent colours.
; Writes every active wallpaper folder (one per line) to rgb-request.txt, then runs the "Lively RGB sync" admin task
; (needed for the RAM); without the task it runs the script directly for fans, AIO and keyboard only. Never waits on it.
; Which wallpapers are showing now (sorted folder list); LightsWatch re-syncs the lights when it changes
LightsKey() {
    arr := []
    for dir, mon in ActivePackages()
        arr.Push(dir)
    k := ""
    for d in arr
        k .= d "|"
    return k
}
LightsWatch() {
    global LastLightsKey, LayoutFile, LivelyClosedForGame
    static lastMtime := ""
    if LivelyClosedForGame
        return
    try mt := FileGetTime(LayoutFile, "M")
    catch
        return
    if (mt = lastMtime && LastLightsKey != "")
        return
    lastMtime := mt
    k := LightsKey()
    if (k != "" && k != LastLightsKey)
        LightsFromCurrent()
}
LightsTrigger(dirs) {
    global SuiteDir
    if (dirs = "")
        return
    req := SuiteDir "\rgb\rgb-request.txt"
    try {
        f := FileOpen(req, "w", "UTF-8-RAW")
        f.Write(RTrim(dirs, "`n"))
        f.Close()
    }
    code := RunWait('schtasks.exe /run /tn "Lively RGB sync"', , "Hide")
    if (code != 0)
        Run 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' SuiteDir '\rgb\rgb-sync.ps1" -RequestFile "' req '" -NoRam', , "Hide"
}
LightsForPackage(pkgDir) {
    global LastLightsKey
    if (pkgDir = "" || !FileExist(pkgDir "\LivelyInfo.json"))
        return
    LastLightsKey := pkgDir "|"
    LightsTrigger(pkgDir)
}
LightsFromCurrent() {
    global LastLightsKey
    LastLightsKey := LightsKey()
    prim := 0
    for sc in ListScreens()
        if sc.Primary
            prim := sc.Index
    first := "", others := ""   ; main screen's wallpaper first: its subject colour leads
    for dir, mon in ActivePackages()
        if FileExist(dir "\LivelyInfo.json")
            (mon = prim && first = "") ? (first := dir "`n") : (others .= dir "`n")
    LightsTrigger(first others)
}

; Wait until Lively's command line can reach it (it prints "not running" until then), at most 15 s,
; plus a short margin so it has finished starting before wallpapers are set. Usually about 2 s in total.
WaitLivelyReady() {
    global LivelyCli
    out := A_Temp "\lively_ready.txt"
    start := A_TickCount
    while (A_TickCount - start < 15000) {
        try FileDelete out
        RunWait A_ComSpec ' /c ""' LivelyCli '" app --showApp false > "' out '" 2>&1"', , "Hide"
        txt := ""
        try txt := FileRead(out)
        if !InStr(txt, "not running")
            break
        Sleep 250
    }
    Sleep 1000
}

ShowBanner(msg) {
    ToolTip msg
    SetTimer () => ToolTip(), -2500
}

; ---------- hotkeys ----------
WaitKeysUp() {
    KeyWait "LWin", "T2"
    KeyWait "RWin", "T2"
    KeyWait "LShift", "T2"
    KeyWait "RShift", "T2"
    KeyWait "Home", "T2"
    Sleep 350
}

$#PgUp:: {
    Log("hotkey: Win+PgUp -> next wallpaper + auto-switch ON (30 min)")
    SetTimer RotateMyWallpapers, 1800000
    ShowBanner("Wallpaper rotation: ON (next video, 30 min)")
    RotateMyWallpapers(true)
}

$#PgDn:: {
    Log("hotkey: Win+PgDn -> auto-switch OFF")
    SetTimer RotateMyWallpapers, 0
    ShowBanner("Wallpaper rotation: OFF")
}

StopScreensaverNow(why := "input") {
    global ScreensaverActive, SSWatchArmed, SSStopTick
    ScreensaverActive := false
    SSWatchArmed := false
    SSStopTick := A_TickCount
    SetTimer ArmScreensaverWatch, 0
    SetTimer ScreensaverDismissWatch, 0
    Cli("screensaver --show false")
    Log("screensaver dismissed (" why ")")
}

ArmScreensaverWatch() {
    global ScreensaverActive, SSWatchArmed, SSMouseX, SSMouseY, SSStartTick
    if !ScreensaverActive
        return
    CoordMode "Mouse", "Screen"
    MouseGetPos &SSMouseX, &SSMouseY
    SSStartTick := A_TickCount
    SSWatchArmed := true
    SetTimer ScreensaverDismissWatch, 100
}

ScreensaverAutoGuard() {
    global ScreensaverActive, SSWatchArmed, SSStartTick, SSStopTick, LivelyClosedForGame, Switching
    if LivelyClosedForGame || Switching
        return
    if (A_TickCount - SSStopTick < 2500)
        return
    active := ScreensaverRunning()
    if (active && !ScreensaverActive) {
        ScreensaverActive := true
        SSWatchArmed := false
        Log("screensaver detected (auto-arming dismiss watcher)")
        SetTimer ArmScreensaverWatch, -1200
    } else if (!active && ScreensaverActive && SSWatchArmed && (A_TickCount - SSStartTick > 3000)) {
        ScreensaverActive := false
        SSWatchArmed := false
        SetTimer ScreensaverDismissWatch, 0
    }
}

ScreensaverDismissWatch() {
    global ScreensaverActive, SSWatchArmed, SSMouseX, SSMouseY, SSStartTick
    if !ScreensaverActive {
        SetTimer ScreensaverDismissWatch, 0
        return
    }
    active := ScreensaverRunning()
    if (!active && SSWatchArmed && (A_TickCount - SSStartTick > 3000)) {
        ; Lively already dismissed it cleanly on its own
        ScreensaverActive := false
        SSWatchArmed := false
        SetTimer ScreensaverDismissWatch, 0
        return
    }
    CoordMode "Mouse", "Screen"
    MouseGetPos &mx, &my
    moved := (Abs(mx - SSMouseX) > 15 || Abs(my - SSMouseY) > 15)
    if (moved || A_TimeIdlePhysical < 200) {
        StopScreensaverNow(moved ? "mouse move" : "key/click")
    }
}

$#Home:: {
    global ScreensaverActive, SSWatchArmed
    if (ScreensaverActive || ScreensaverRunning()) {
        StopScreensaverNow("Win+Home toggle")
        return
    }
    Log("hotkey: Win+Home -> screensaver")
    WaitKeysUp()
    try WinActivate "ahk_class Progman"
    Sleep 100
    ScreensaverActive := true
    SSWatchArmed := false
    Cli("screensaver --show true")
    SetTimer ArmScreensaverWatch, -1200
}

; Win+Shift+Home: sleep (not hibernate). Waits for keys to be released so they don't wake it straight back up.
$#+Home:: {
    global ScreensaverActive, SSWatchArmed, SSStopTick, LastAudioTick, AudioHeldAwake
    ScreensaverActive := false
    SSWatchArmed := false
    SSStopTick := A_TickCount
    LastAudioTick := 0
    if AudioHeldAwake {
        DllCall("kernel32\SetThreadExecutionState", "UInt", 0x80000000)
        AudioHeldAwake := false
    }
    SetTimer ArmScreensaverWatch, 0
    SetTimer ScreensaverDismissWatch, 0
    Log("hotkey: Win+Shift+Home -> sleep (S3)")
    WaitKeysUp()
    Sleep 400
    DllCall("PowrProf\SetSuspendState", "Int", 0, "Int", 0, "Int", 0)
}

#HotIf ScreensaverActive
~Escape:: StopScreensaverNow("Esc")
#HotIf
