# Wallpaper-Synced RGB Extra (`rgb-sync`)

Optional PowerShell + C# HID module that extracts dominant colours from the active desktop photo or video wallpaper (weighted to your primary monitor in `spanvideo\layout.json`) and syncs them across:
- **G.Skill / ENE SMBus DRAM** via [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB) (`Chase Fade`, all 8 LEDs set to the **primary colour**)
- **NuPhy Kick75 USB keyboard** (`VID_19F5&PID_1026&MI_03`): side accent strip = **primary colour**, front key backlight = **secondary colour**
- **MSI Mystic Light controller** (`VID_0DB0&PID_0076`, hardware Wave across `JARGB1` fans + `JARGB3` AIO pump cycling through **secondary colours**)

## Features
- **Studio RGB Lighting Tab:** Adjust **Pastel Strength**, pick a custom monochrome **Fallback Colour** (used when an image or frame is nearly black/grey/white), preview swatches live (`-PreviewOnly`), save per-wallpaper colour overrides (`rgb-palettes.json`), and trigger instant hardware sync from **SpanWallpaper Studio**.
- **Works with Photos & Videos:** Samples the active Windows wallpaper (or extracts a blended palette directly from the playing `video_engine.py` `.mp4` frame via `ffmpeg` when video mode is active).

## Setup
1. Install via `install.ps1 -WithRgbSync` (or `-All`), or via `Setup SpanWallpaper.cmd`. This compiles `RgbHid.dll` locally from `RgbHid.cs` using .NET `Add-Type`.
2. Download [OpenRGB](https://openrgb.org/) and place its files in `<InstallDir>\rgb\OpenRGB\`, and copy `OpenRGB.example.json` to `<InstallDir>\rgb\OpenRGB\config\OpenRGB.json` so OpenRGB only probes `ENE SMBus DRAM` (fast ~1 s updates).
3. Optional: copy `rgb-palettes.example.json` to `rgb-palettes.json` to define hand-picked palettes per wallpaper filename. Settings from the Studio UI are saved in `rgb-config.json`.
4. For RAM control (SMBus / PawnIO), run `rgb-sync.ps1` from an elevated Task Scheduler task. Without elevation, pass `-NoRam` to sync motherboard headers and keyboard only.
5. Main-screen colour weighting automatically reads `spanvideo\layout.json`, so adding or rearranging monitors keeps colour extraction focused on your main display.
