# Desktop Automation Extra (`desktop-automation`)

Optional [AutoHotkey v2](https://www.autohotkey.com/) script (`screensaver.ahk`) that integrates **SpanWallpaper Studio** with Windows desktop slideshows, the built-in `mpv` video wallpaper engine (`video_engine.py`), synced screensavers, and RGB lighting:
- **Unified video + photo playback & screensaver:** Reads `spanvideo\playback-state.json` and launches either the built-in fullscreen `mpv` video screensaver or a matching static spanned photo screensaver (`Win+Home` or after your configured idle timeout), freeing memory immediately on mouse movement or key press.
- **Audio keep-awake:** Polls active Windows audio devices (`Core Audio` `IAudioMeterInformation`) so meetings, videos, or music playback prevent the idle screensaver from interrupting while `Win+Home` still works anytime.
- **Auto-start & RGB watcher:** Restores active video engine playback on Windows login, watches Windows wallpaper / `video_engine.py` transitions, triggers `rgb-sync.ps1` on changes, and re-syncs lighting after sleep/wake.
- **Hotkeys:**
  - `Win+Home` — toggle synced photo or video screensaver
  - `Win+Shift+Home` — sleep PC (S3)
  - `Win+PgUp` — advance to the next slideshow photo or video wallpaper (or force RGB re-sync)
  - `Win+PgDn` — pause/resume automatic video rotation

## Requirements
- Windows 10/11 + AutoHotkey v2
- Python 3.10+ and `mpv` (for video wallpaper/screensaver mode, installed automatically by `install.ps1`)
