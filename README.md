# SpanWallpaper Studio (SpanVideo)

**Physically aligned multi-monitor photo & video wallpapers for Windows — with a built-in lightweight `mpv` wallpaper & screensaver engine, seamless Mirror framing, Desktop & Screensaver controls, and PC RGB sync.**

Windows normally scales spanned wallpapers by raw pixel count instead of real-world monitor size and desk height. Mixing monitor sizes or orientations (for example, a horizontal main screen + a vertical side monitor) makes lines step up/down and break across bezels.

**SpanWallpaper Studio** combines physical-space alignment inspired by [Spanright](https://github.com/andresjmorales/spanright) with **FFmpeg** (`hevc_amf` / `hevc_nvenc` / `libx265` / high-res JPG) and a built-in **`mpv` (`D3D11`)** desktop & screensaver engine—giving you full control over framing, transitions, VRAM usage, Windows slideshows, screensavers, and RGB lighting without needing third-party wallpaper apps.

---

## Which File Do I Click?

| Item in Main Folder | What It Does | When to Click It |
|---|---|---|
| **`Setup SpanWallpaper.cmd`** | Opens the **SpanWallpaper Studio Setup** GUI (installs Python, FFmpeg, and portable `mpv` via `winget`, sets up folders, creates a Desktop shortcut, installs optional automation/RGB extras, or uninstalls cleanly) | **First-time setup**, updates, or changing optional extras |
| **`Launch SpanWallpaper Studio.cmd`** | Opens the **SpanWallpaper Studio** web app (Photos, Videos, Desktop & Screensaver, RGB Lighting, Monitors & Calibration) | **Everyday use** |
| **`README.md`** | Step-by-step guide | Whenever you need instructions |
| **`app\`** | Core engine (`spanvideo.py`, `framing_picker.py`, `video_engine.py`, `aifill.py`), setup wizard, and optional extras | Handled automatically by Studio & Setup |

---

## Requirements

- **Windows 10 or Windows 11**
- **Python 3.10+**, **FFmpeg**, and **mpv** (`mpv-player.mpv-CI.MSVC`) — installed automatically via `winget` when you run **`Setup SpanWallpaper.cmd`**.

---

## Quick Start

1. Download or clone this repository, then double-click **`Setup SpanWallpaper.cmd`**.
2. Choose your **Install Folder** (defaults to `%USERPROFILE%\WallpaperSuite`) and **Wallpapers Folder** (defaults to `<InstallDir>\wallpapers`).
   - Your library uses paired folders under `wallpapers\`:
     - `photos\originals\` and `photos\spanned\`
     - `videos\originals\`, `videos\spanned\`, and `videos\ai-fill\`
3. *(Optional)* Enable **Desktop Automation** (AutoHotkey v2 hotkeys, idle screensaver, RGB watcher) or **Wallpaper-Synced PC RGB**, then click **Install / Update**.
4. Click **Launch Studio** (or open `<InstallDir>\SpanWallpaper Studio.cmd`).

---

## Key Features Inside Studio

### 1. Monitors & Calibration
- Detects your Windows display layout and computes real-world PPI alignment from each monitor's physical **Diagonal (in)** and **Bezel Gap (mm)**.
- Generates calibration test grids (`pattern_spanned.png`) with X/Y millimeter nudging and lets you **Re-render Entire Library** cleanly if you move or upgrade displays.

### 2. Photos & Videos Framing
- **Photos tab** and **Videos tab** share the same interactive canvas:
  - Choose default `wallpapers\` folders or browse to any custom source folder (auto-creating a clean `Spanned\` output subfolder alongside your originals).
  - Pick your fill mode: **Plain physical span**, **Mirror fill** (with edge trim + smoothstep-feathered seamless blending), **Dark fade**, **Soft blur**, **Black**, or **AI backdrop** (`aifill.py`, supporting free manual export/upload or optional BYOK Gemini/OpenAI API keys stored only in gitignored `config.local.json`).
  - Drag the gold box & zoom slider to center the subject on your main monitor, preview live, and click **Save & Render**.

### 3. Desktop & Screensaver (Built-In `mpv` Engine)
- **Static Photos:** Apply a single spanned photo or configure a shuffled Windows Span slideshow folder + change interval right inside Studio.
- **Video Wallpapers (`video_engine.py`):**
  - Embeds hardware-accelerated `mpv` (`D3D11`) directly behind Windows desktop icons (`Play Single Video` or `Start Video Rotation`).
  - Swaps videos seamlessly over a local named pipe without spawning new player processes, automatically pauses when fullscreen apps/games run (releasing VRAM for games), and recovers cleanly if Explorer restarts.
- **Synced Screensaver:** Enable, adjust timeout, and test a fullscreen screensaver that matches whatever is on your desktop (matching static photo/slideshow or live `mpv` video loop).

### 4. RGB Lighting (`app\extras\rgb-sync`)
- Samples the active photo or playing video wallpaper weighted toward your main monitor in `layout.json` and syncs G.Skill/ENE DRAM (via OpenRGB), NuPhy Kick75 USB keyboard, and MSI Mystic Light headers.
- Adjust **Pastel Strength**, set the monochrome **Fallback Colour** (used when scenes are mostly black/grey/white), preview extracted palettes live, or save per-wallpaper colour overrides right inside Studio.

### 5. Optional Desktop Automation (`app\extras\desktop-automation`)
- AutoHotkey v2 helper (`screensaver.ahk`) with `Win+Home` synced screensaver, `Win+Shift+Home` sleep, `Win+PgUp` next photo/video, `Win+PgDn` pause/resume video rotation, Core Audio keep-awake during calls/media, and automatic RGB sync on changes.

---

## Credits & Acknowledgements

- **[Spanright](https://github.com/andresjmorales/spanright)** (MIT License) by Andres J. Morales — physical desk coordinate and PPI alignment concept.
- **[mpv](https://mpv.io/)** — hardware-accelerated playback for desktop video wallpapers and screensavers.
- **[FFmpeg](https://ffmpeg.org/)** — probing, filtering, seamless mirror blending, and HEVC/JPG encoding.
- **[OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB)** — open-source SMBus DRAM lighting control used by the optional RGB sync module.

---

## License

Released under the [MIT License](LICENSE).
