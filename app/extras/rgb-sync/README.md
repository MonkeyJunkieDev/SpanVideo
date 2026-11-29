# Wallpaper-Synced RGB Extra (`rgb-sync`)

Optional PowerShell + C# HID module that extracts dominant subject colours from the active Lively Wallpaper and syncs them across:
- **G.Skill / ENE SMBus DRAM** via [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB) (`Chase Fade`, all 8 LEDs set to the **primary subject colour**, `2.0 / 2.4 / 2.0` RGB calibration)
- **NuPhy Kick75 USB keyboard** (`VID_19F5&PID_1026&MI_03`): side accent strip = **primary subject colour**, front key backlight = **secondary colour** (`1.0` true sRGB pass-through for NuPhyIO firmware)
- **MSI Mystic Light controller** (`VID_0DB0&PID_0076`, hardware Wave across `JARGB1` fans + `JARGB3` AIO pump cycling through **secondary colours**, `2.2` linear LED gamma calibration)

## Setup
1. Install via `install.ps1 -WithRgbSync` (or `-All`). This compiles `RgbHid.dll` locally from `RgbHid.cs` using .NET `Add-Type`.
2. Download [OpenRGB](https://openrgb.org/) and place its files in `<InstallDir>\rgb\OpenRGB\`, and copy `OpenRGB.example.json` to `<InstallDir>\rgb\OpenRGB\config\OpenRGB.json` so OpenRGB only probes `ENE SMBus DRAM` (fast ~0.9 s updates).
3. Optional: copy `rgb-palettes.example.json` to `rgb-palettes.json` to define hand-picked palettes per video filename.
4. For RAM control (SMBus / PawnIO), run `rgb-sync.ps1` from an elevated Task Scheduler task (`"Lively RGB sync"`). Without elevation, pass `-NoRam` to sync motherboard headers and keyboard only.
5. Main-screen colour weighting automatically reads `spanvideo\layout.json`, so adding or rearranging monitors keeps colour extraction focused on your primary display.
