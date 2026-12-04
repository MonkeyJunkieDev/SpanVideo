# SpanVideo

**Physically aligned multi-monitor video wallpapers for Windows & [Lively Wallpaper](https://github.com/rocksdanister/lively).**

Windows normally stretches spanned wallpapers by raw pixel count instead of real-world monitor size and desk height. When you mix monitor sizes (for example, a 27" or 32" horizontal main screen + a 27" vertical side monitor), lines step up/down and jump across bezels.

**SpanVideo** fixes that using the physical-space math of [Spanright](https://github.com/andresjmorales/spanright) combined with hardware-accelerated **FFmpeg** encoding (`hevc_amf` / `hevc_nvenc` / `libx265`), packaged with a beginner-friendly **Setup Wizard GUI** and **SpanVideo Studio** desktop app.

---

## Which File Do I Click?

Everything you need to run the app is right here in the main folder. All internal scripts live tucked away inside `app\`:

| Item in Main Folder | What It Does | When to Click It |
|---|---|---|
| **`Setup SpanVideo.cmd`** | Opens the **SpanVideo Setup GUI** (installs Python/FFmpeg if needed, lets you pick folders with Browse, creates a Desktop shortcut, installs optional add-ons, or uninstalls cleanly) | **First-time setup**, updates, or changing optional add-ons |
| **`Launch SpanVideo Studio.cmd`** | Opens the **SpanVideo Studio** desktop app (calibrate monitors, frame wallpapers, add AI side-screen backdrops, render to Lively, open folders) | **Everyday use** (adding/framing/removing videos, changing monitors) |
| **`README.md`** | These step-by-step instructions | Whenever you want a guide for a specific goal |
| **`app\`** | Internal scripts, launchers, and optional extras | Leave as-is — handled automatically by the two buttons above |

---

## What You Need Before Starting

- **Windows 10 or Windows 11**
- **[Lively Wallpaper](https://rocksdanister.github.io/lively/)** installed (free, open-source)
- **Python 3.10+** and **FFmpeg** — *if you don't have them, `Setup SpanVideo.cmd` can install both automatically via `winget`!*

---

## Step-by-Step Guides by Goal

Every goal below shows **Option A (Point & Click GUI)** first, plus **Option B (Manual / Direct Shortcut)** if you ever want to run steps yourself without a GUI.

---

### Goal 1: First-Time Installation

#### Option A — Using the Setup GUI (Recommended)
1. Download or clone this folder to your PC and open it.
2. Double-click **`Setup SpanVideo.cmd`**.
3. In the **SpanVideo Setup** window:
   - Check that **Lively Wallpapers Folder** points to your Lively library (auto-detected by default).
   - Leave **Create Desktop shortcut ('SpanVideo Studio')** ticked.
   - *(Optional)* Tick **Lively Automation** (10-minute auto-rotation, game auto-pause, screensaver hotkeys) or **Wallpaper-Synced PC RGB**.
4. Click **Install / Update** and wait until the log finishes.
5. Click **Launch Studio** (or use your new Desktop shortcut **`SpanVideo Studio`**).

#### Option B — Manual Command Line (No GUI)
Run this in PowerShell inside the `SpanVideo` folder:
```powershell
powershell -ExecutionPolicy Bypass -File .\app\setup\install.ps1 -CreateDesktopShortcut
```
*(Add `-WithLivelyAutomation`, `-WithRgbSync`, or `-All` to include optional add-ons.)*

---

### Goal 2: Calibrate Your Monitors (Do Once, or After Moving Screens)

1. First, arrange your screens accurately in **Windows Display Settings** (drag monitors so their relative heights and left/right order match your desk, then click Apply).
2. Open **SpanVideo Studio** (via the Desktop shortcut or **`Launch SpanVideo Studio.cmd`**).
3. Click the **Monitors & Calibration** tab at the top.
4. Type each monitor's real **Diagonal (in)** size (e.g., `32` for horizontal main, `27` for side vertical) and **Bezel Gap (mm)** (`0` if monitors sit angled/edge-to-edge).
5. Click **Detect & Save Layout**.
6. *(Optional fine-tuning)* Click **Generate Alignment Grid**, set `pattern_spanned.png` as a spanned wallpaper in Windows/Lively, and use the **X / Y nudge (mm)** buttons until diagonal lines cross bezels smoothly.
7. Open **Lively Wallpaper** → **Settings / Placement** → set wallpaper placement to **Span** (Across all displays).

---

### Goal 3: Add & Render New Video Wallpapers

#### Option A — Inside SpanVideo Studio GUI
1. Open **SpanVideo Studio**.
2. Click **Open Originals** at the top right (opens `Lively Wallpapers\Originals`), and drop your downloaded `.mp4`, `.mkv`, or `.webm` videos into that folder.
3. Click **Refresh** at top right in Studio. New unrendered videos appear with a `NEW` badge.
4. To process them all at once with default spanning, click **Render All New** — **or** frame each one individually first (Goal 4) and click **Save & Render**.
5. Rendered `<name>_span.mp4` files go into `Lively Wallpapers\CustomSpan`. Lively picks them up cleanly, and if Lively Automation is installed, imports them automatically within ~15 seconds.

#### Option B — Drag-and-Drop / Folder Shortcut (No GUI)
1. Save new video downloads into `Lively Wallpapers\Originals`.
2. Open `Lively Wallpapers\SpanVideo Editor\` and double-click **`2 - Render all new from Originals.cmd`** (or drag one video directly onto **`1 - Make span video (drag videos here).cmd`**).

---

### Goal 4: Choose What Appears on Main vs Side Screens (Framing & Fill Mode)

When a standard 16:9 widescreen video spans across a tall portrait side monitor, parts can feel cropped or empty.

1. Open **SpanVideo Studio → Framing & Library**.
2. Select a wallpaper on the left list.
3. Choose a **Mode** at the top:
   - **Plain physical span:** Scales the whole video across all monitors at true physical size (no custom box).
   - **Custom frame + Mirror fill:** Fits your chosen area on the Main screen and fills side areas with a seamless mirror.
   - **Custom frame + Dark fade:** Fits your chosen area and fades edges smoothly toward black.
   - **Custom frame + Soft blur:** Fits your chosen area on a blurred ambient version of the video.
   - **Custom frame + Black:** Solid black outside your main frame.
   - **Custom frame + AI backdrop:** Uses a matching extended scene on side monitors (see Goal 5).
4. Drag the **Gold box** on the left video preview (and adjust the **Zoom** slider) so your main subject sits centered on your Main monitor preview on the right.
5. Click **Save & Render**.

---

### Goal 5: Extend Narrow Videos Onto Side Monitors with AI Backdrops

#### Option A — Free Manual Workflow (Works with Any Web AI Tool, Zero API Fees)
1. In **SpanVideo Studio**, open the **Framing & Library** tab, select your wallpaper, pick **Mode → Custom frame + AI backdrop**, and click **Save Framing**.
2. Switch to the **AI Backdrops** tab.
3. Click **1. Export Template (_extend.png)** and **Copy Prompt**.
4. Open Gemini, ChatGPT, or any image editor on the web, attach `<name>_extend.png` from `AI-fill\`, paste the prompt, and save the returned image.
5. Back in SpanVideo Studio, click **2. Upload Filled PNG**, select your saved image, then click **Apply AI Fills to Lively**.

#### Option B — Automatic BYOK API Workflow (Optional)
1. In **AI Backdrops → BYOK Image API Settings**, choose **Google Gemini Image API** or **OpenAI Images API**, paste your own API key, and click **Save AI Settings** *(keys stay strictly on your own PC in gitignored `config.local.json`)*.
2. Click **Generate via BYOK API** (for the selected video) or **Regenerate All AI Backdrops** (for all AI wallpapers after a monitor change), then click **Apply AI Fills to Lively**.

---

### Goal 6: Upgrade, Add, or Rearrange Monitors

For example: buying a 27"/32" horizontal main monitor and rotating your old horizontal monitor onto the right side vertically.

1. Connect the new monitor and arrange all screens properly in **Windows Display Settings**.
2. Open **SpanVideo Studio → Monitors & Calibration**.
3. Update the **Diagonal (in)** numbers for each screen and click **Detect & Save Layout**.
4. *(Only if you use AI Backdrops)* Open **AI Backdrops → Regenerate All AI Backdrops** (or re-export & upload updated fills for the new screen shape).
5. Return to **Monitors & Calibration** and click **Re-render Entire Library**. Every saved framing automatically re-anchors to your Main display!

*(Shortcut alternative without Studio UI: double-click `3 - Redo everything after a monitor change.cmd` inside `Lively Wallpapers\SpanVideo Editor\`.)*

---

### Goal 7: Remove / Archive a Wallpaper

1. Open **SpanVideo Studio**, select the wallpaper on the left, and click **Archive** in the toolbar.
2. This moves the original video to `Lively Wallpapers\Archive` and removes the rendered `<name>_span.mp4` from `CustomSpan` so Lively stops playing it — without permanently deleting your download.

*(Manual alternative: move the file out of `Originals\` and delete `<name>_span.mp4` from `CustomSpan\`.)*

---

### Goal 8: Optional Add-Ons (`app\extras\`)

* **Lively Automation (`app\extras\lively-automation`):** Installs an AutoHotkey v2 script (`screensaver.ahk`) for automatic 30-minute wallpaper rotation, auto-syncing new files in `CustomSpan`, freeing Lively RAM/VRAM automatically while real games run (plus daily 24h VRAM refresh), audio-playback screensaver prevention, and hotkeys (`Win+Home` screensaver, `Win+Shift+Home` sleep, `Win+PgUp` next + rotation ON, `Win+PgDn` rotation OFF). See [lively-automation README](app/extras/lively-automation/README.md).
* **Wallpaper-Synced PC RGB (`app\extras\rgb-sync`):** Extracts your primary subject colour and secondary palette colours from the active wallpaper (weighted dynamically to your Main monitor in `layout.json`) and syncs G.Skill RAM + NuPhy Kick75 Side Light to the primary colour, and MSI Mystic Light Fans/AIO + NuPhy Kick75 Backlight to the secondary colours. See [rgb-sync README](app/extras/rgb-sync/README.md).

---

### Goal 9: Reinstall on a Fresh Windows PC or Uninstall

* **Moving to a new Windows PC:** Back up your `Lively Wallpapers\Originals\`, `framing.json`, and (if used) `rgb-palettes.json`. On the fresh PC, install Lively Wallpaper, run **`Setup SpanVideo.cmd`**, copy `framing.json` back into your `spanvideo\` folder, open **SpanVideo Studio → Monitors & Calibration**, click **Detect & Save Layout**, then **Re-render Entire Library**.
* **Uninstalling:** Double-click **`Setup SpanVideo.cmd`** and click **Uninstall...** *(or run `powershell -ExecutionPolicy Bypass -File .\app\setup\uninstall.ps1`)*. Your wallpaper videos in `Originals`, `CustomSpan`, and `Archive` are **never deleted**.

---

## Credits & Acknowledgements

- **[Spanright](https://github.com/andresjmorales/spanright)** (MIT License) by Andres J. Morales — the physical desk coordinate and PPI alignment concept that inspired SpanVideo.
- **[Lively Wallpaper](https://github.com/rocksdanister/lively)** — live video wallpaper engine & CLI (`Livelycu.exe`).
- **[FFmpeg](https://ffmpeg.org/)** — video probing, filtering, scaling, and hardware-accelerated HEVC encoding.
- **[OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB)** — open-source SMBus DRAM lighting control used by the optional RGB sync module.

---

## License

Released under the [MIT License](LICENSE).
