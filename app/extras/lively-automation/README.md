# Lively Automation Extra (`lively-automation`)

Optional [AutoHotkey v2](https://www.autohotkey.com/) script (`screensaver.ahk`) that automates Lively Wallpaper in Span mode:
- **Folder sync:** Watches `Lively Wallpapers\CustomSpan` every 15s and automatically imports new renders or removes deleted ones from Lively's library.
- **Shuffle-bag rotation:** Rotates through every library video once every 10 minutes without repeats until the round finishes.
- **Fullscreen / game auto-pause:** Pauses all screens when a game or fullscreen app is active and resumes when closed.
- **Screensaver guard & dismiss failsafe:** `ScreensaverRunning()` prevents rotation/cleanup from interrupting an active screensaver, and `ScreensaverAutoGuard` auto-arms mouse/keyboard/`Esc` dismissal for both manual (`Win+Home`) and Lively idle screensavers even over elevated windows.
- **Audio playback keep-awake:** Polls all active Windows audio output devices (`Core Audio` `IAudioMeterInformation`) every 15s (with a 60s silent-gap grace hold) so Zoom/Teams calls and movies never trigger the idle screensaver, while manual `Win+Home` still works anytime.
- **RGB sync trigger:** Calls `rgb-sync.ps1` immediately on rotation (`LightsForPackage`) and within 500 ms on manual wallpaper picks (`LightsWatch`), plus re-applies after sleep/wake.
- **Hotkeys:**
  - `Win+Home` — start Lively screensaver
  - `Win+Shift+Home` — sleep PC (S3)
  - `Win+PgUp` — next wallpaper + enable 10-minute rotation
  - `Win+PgDn` — pause automatic rotation

## Requirements
- Windows 10/11 + AutoHotkey v2
- [Lively Wallpaper](https://rocksdanister.github.io/lively/) + `Livelycu.exe` CLI (placed in `<InstallDir>\bin\Livelycu.exe` or on `PATH`)
