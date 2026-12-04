#!/usr/bin/env python3
"""
SpanVideo Studio (stdlib-only, zero dependencies).
Local web UI for framing wallpapers, managing AI gap-fill backdrops (manual or BYOK API),
calibrating multi-monitor layouts (including mixed monitor sizes), and rendering to Lively.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aifill
import spanvideo as sv

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".m4v")
META_CACHE = {}


def get_dirs():
    cfg = sv.load_config()
    return cfg["library_dir"], cfg["originals_dir"], cfg["custom_span_dir"], cfg["archive_dir"]


def load_framing():
    try:
        with open(sv.FRAMING, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_framing(data):
    with open(sv.FRAMING, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def load_kit():
    kp = os.path.join(sv.AIDIR, "kit.json")
    try:
        with open(kp, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def find_video_path(name):
    _lib, orig_dir, _span, _arch = get_dirs()
    for ext in VIDEO_EXTS:
        p = os.path.join(orig_dir, name + ext)
        if os.path.isfile(p):
            return p
    return None


def find_ai_file(name, kind="filled"):
    if kind == "extend":
        p = os.path.join(sv.AIDIR, name + "_extend.png")
        return p if os.path.isfile(p) else None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        p = os.path.join(sv.AIDIR, name + "_filled" + ext)
        if os.path.isfile(p):
            return p
    return None


def list_originals():
    items = []
    _lib, orig_dir, span_dir, _arch = get_dirs()
    if not os.path.isdir(orig_dir):
        return items
    fr = load_framing()
    for fn in sorted(os.listdir(orig_dir), key=str.lower):
        base, ext = os.path.splitext(fn)
        if ext.lower() not in VIDEO_EXTS:
            continue
        rendered = os.path.isfile(os.path.join(span_dir, base + "_span.mp4"))
        has_ai = sv.ai_backdrop(base) is not None
        has_extend = find_ai_file(base, "extend") is not None
        items.append({
            "name": base,
            "file": fn,
            "rendered": rendered,
            "has_ai": has_ai,
            "has_extend": has_extend,
            "framing": fr.get(base),
        })
    return items


def get_video_meta(name):
    if name in META_CACHE and os.path.isfile(META_CACHE[name]["path"]):
        return META_CACHE[name]
    p = find_video_path(name)
    if not p:
        return None
    vw, vh, fps, dur = sv.probe(p)
    meta = {"path": p, "vw": vw, "vh": vh, "fps": fps, "dur": dur}
    META_CACHE[name] = meta
    return meta


def enrich_layout():
    if not os.path.isfile(sv.DEFAULT_LAYOUT):
        try:
            ns = argparse.Namespace(diagonal=["27"], gap_mm=0.0, layout=sv.DEFAULT_LAYOUT)
            sv.cmd_detect(ns)
        except Exception:
            return {"monitors": [], "mainName": "", "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}
    lay = sv.load_layout(sv.DEFAULT_LAYOUT)
    out = []
    for m in lay["monitors"]:
        pw, ph = sv.phys_size(m)
        e = dict(m)
        e["physW"] = pw
        e["physH"] = ph
        e["ppi"] = round(sv.ppi(m), 1)
        out.append(e)
    mm = sv.main_monitor(lay)
    bx, by, bw, bh = sv.phys_bbox(lay)
    return {
        "monitors": out,
        "mainName": mm["name"],
        "bbox": {"x": bx, "y": by, "w": bw, "h": bh},
    }


def public_config():
    cfg = sv.load_config()
    return {
        "library_dir": cfg["library_dir"],
        "ai_provider": cfg.get("ai_provider", "none"),
        "ai_model": cfg.get("ai_model", ""),
        "has_api_key": bool(cfg.get("ai_api_key")),
        "default_models": aifill.DEFAULT_MODELS,
    }


def run_render_ps1(args):
    ps1 = os.path.join(HERE, "render_all.ps1")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, *args],
        capture_output=True, text=True
    )


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SpanVideo Studio</title>
<style>
  :root {
    --bg: #0f1117; --panel: #171a23; --card: #1e2230; --border: #2c3245;
    --text: #e6e9f2; --muted: #9aa3b8; --accent: #4c8dff; --ok: #2ecc71; --warn: #f5a623; --err: #ff5c6c;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: "Segoe UI", system-ui, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { display: flex; align-items: center; justify-content: space-between; padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); gap: 16px; }
  .brand { display: flex; align-items: center; gap: 14px; }
  header h1 { font-size: 15px; margin: 0; font-weight: 600; letter-spacing: 0.2px; white-space: nowrap; }
  .tabs { display: flex; gap: 6px; }
  .tab { background: transparent; border: 1px solid var(--border); color: var(--muted); padding: 6px 12px; border-radius: 6px; font-size: 13px; cursor: pointer; }
  .tab.active { background: #263659; border-color: #3f63a8; color: #fff; font-weight: 600; }
  .layout { flex: 1; display: flex; min-height: 0; }
  aside { width: 290px; background: var(--panel); border-right: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }
  .search { padding: 10px; border-bottom: 1px solid var(--border); }
  .search input { width: 100%; padding: 7px 10px; border-radius: 6px; border: 1px solid var(--border); background: var(--bg); color: var(--text); font-size: 13px; }
  .list { flex: 1; overflow-y: auto; padding: 6px; }
  .item { padding: 8px 10px; border-radius: 6px; cursor: pointer; display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 13px; margin-bottom: 2px; }
  .item:hover { background: var(--card); }
  .item.active { background: #263659; border: 1px solid #3f63a8; }
  .item .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badges { display: flex; gap: 4px; flex-shrink: 0; }
  .badge { font-size: 10px; padding: 2px 6px; border-radius: 99px; font-weight: 600; text-transform: uppercase; }
  .b-new { background: #4a3512; color: var(--warn); }
  .b-ai { background: #2b2152; color: #b99cff; }
  .b-fr { background: #193a2b; color: var(--ok); }
  .b-pl { background: #262a36; color: var(--muted); }
  main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .tab-pane { display: none; flex: 1; flex-direction: column; min-height: 0; }
  .tab-pane.active { display: flex; }
  .toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); font-size: 13px; }
  .ctrl { display: flex; align-items: center; gap: 6px; }
  .ctrl label { color: var(--muted); font-size: 12px; }
  select, button, input[type=text], input[type=password], input[type=number], textarea {
    background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; font-size: 13px;
  }
  button { cursor: pointer; }
  button:hover { border-color: #4f5b7d; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
  button.primary:hover { filter: brightness(1.08); }
  button.good { background: #1f7a4c; border-color: #289960; color: #fff; font-weight: 600; }
  button.danger { background: #3b1c24; border-color: #6b2b3a; color: #ff9aa5; }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input[type=range] { accent-color: var(--accent); cursor: pointer; }
  .stage { flex: 1; display: grid; grid-template-columns: 1fr 1fr; gap: 12px; padding: 12px 16px; min-height: 0; }
  .pane { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .pane-head { padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; }
  .canvas-wrap { flex: 1; position: relative; display: flex; align-items: center; justify-content: center; padding: 10px; min-height: 0; background: #090b0f; }
  canvas { max-width: 100%; max-height: 100%; display: block; }
  #srcCanvas { cursor: grab; }
  #srcCanvas:active { cursor: grabbing; }
  .scroll-page { flex: 1; overflow-y: auto; padding: 16px; display: grid; gap: 16px; align-content: start; }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; display: grid; gap: 12px; }
  .card h2 { margin: 0; font-size: 15px; font-weight: 600; }
  .card p { margin: 0; font-size: 13px; color: var(--muted); line-height: 1.45; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  .img-box { background: #090b0f; border: 1px solid var(--border); border-radius: 6px; padding: 8px; min-height: 180px; display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 8px; }
  .img-box img { max-width: 100%; max-height: 260px; border-radius: 4px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }
  .status { padding: 8px 16px; background: var(--panel); border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .warn-pill { color: var(--warn); font-weight: 600; }
  .ok-pill { color: var(--ok); font-weight: 600; }
  .err-pill { color: var(--err); font-weight: 600; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>SpanVideo Studio</h1>
    <div class="tabs">
      <button class="tab active" data-tab="framing" onclick="switchTab('framing', this)">Framing &amp; Library</button>
      <button class="tab" data-tab="aifill" onclick="switchTab('aifill', this)">AI Backdrops</button>
      <button class="tab" data-tab="monitors" onclick="switchTab('monitors', this)">Monitors &amp; Calibration</button>
      <button class="tab" data-tab="guide" onclick="switchTab('guide', this)">How to Use</button>
    </div>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;">
    <button onclick="openFolder('originals')" title="Open Originals folder to drop in new video downloads">Open Originals</button>
    <button onclick="openFolder('custom_span')" title="Open CustomSpan folder used by Lively Wallpaper">Open CustomSpan</button>
    <button onclick="refreshAll()">Refresh</button>
    <button class="danger" onclick="shutdownApp()">Close</button>
  </div>
</header>
<div class="layout">
  <aside>
    <div class="search"><input id="q" placeholder="Filter wallpapers..." oninput="renderList()"></div>
    <div class="list" id="list"></div>
  </aside>
  <main>
    <!-- TAB 1: FRAMING & LIBRARY -->
    <section id="tab-framing" class="tab-pane active">
      <div class="toolbar">
        <div class="ctrl">
          <label>Mode</label>
          <select id="mode" onchange="onModeChange()">
            <option value="plain">Plain physical span</option>
            <option value="mirror">Custom frame + Mirror fill</option>
            <option value="fade">Custom frame + Dark fade</option>
            <option value="blur">Custom frame + Soft blur</option>
            <option value="black">Custom frame + Black</option>
            <option value="ai">Custom frame + AI backdrop</option>
          </select>
        </div>
        <div class="ctrl">
          <label>Zoom <span id="zoomVal">0.56</span></label>
          <input id="zoom" type="range" min="0.35" max="0.95" step="0.005" value="0.563" oninput="onZoom(this.value)">
        </div>
        <div class="ctrl">
          <label>Time <span id="timeVal">3.0s</span></label>
          <input id="time" type="range" min="0" max="15" step="0.5" value="3" onchange="loadFrame()">
        </div>
        <div style="flex:1"></div>
        <button onclick="resetCenter()">Center</button>
        <button class="primary" id="btnSave" onclick="saveCurrent(false)">Save Framing</button>
        <button class="good" id="btnRender" onclick="saveCurrent(true)">Save &amp; Render</button>
        <button onclick="renderAllNew()">Render All New</button>
        <button class="danger" onclick="archiveCurrent()">Archive</button>
      </div>
      <div class="stage">
        <div class="pane">
          <div class="pane-head">
            <span id="srcLabel">Source Video (Gold = Main, Cyan = Side screens)</span>
            <span id="coordsText"></span>
          </div>
          <div class="canvas-wrap"><canvas id="srcCanvas"></canvas></div>
        </div>
        <div class="pane">
          <div class="pane-head">
            <span>Multi-Monitor Desk Preview</span>
            <span id="overflowHint"></span>
          </div>
          <div class="canvas-wrap"><canvas id="prevCanvas"></canvas></div>
        </div>
      </div>
    </section>

    <!-- TAB 2: AI BACKDROPS -->
    <section id="tab-aifill" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>AI Backdrop Studio &mdash; <span id="aiCurName">Select a wallpaper</span></h2>
          <p>Use either the <b>Free Manual</b> workflow (export the magenta template, paste into Gemini/ChatGPT web, upload the filled image) or configure your own <b>BYOK API Key</b> (saved locally in <code>config.local.json</code>, zero Antigravity credits used).</p>
          <div class="row">
            <button class="primary" onclick="exportAiTemplate()">1. Export Template (_extend.png)</button>
            <button onclick="copyAiPrompt()">Copy Prompt</button>
            <label style="display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--border);border-radius:6px;padding:6px 10px;cursor:pointer;">
              <span>2. Upload Filled PNG</span>
              <input id="aiUploadInput" type="file" accept="image/*" style="display:none" onchange="uploadAiFilled(this)">
            </label>
            <button class="good" onclick="generateAiOne(false)">Generate This Wallpaper (BYOK)</button>
            <button class="good" onclick="generateAiOne(true)">Generate &amp; Render This Wallpaper</button>
            <button class="primary" onclick="renderAiOne()">Render This Wallpaper</button>
            <button onclick="generateAiAll()">Regenerate All AI</button>
            <button onclick="applyAiFills()">Re-render All AI</button>
          </div>
          <textarea id="aiPrompt" rows="2" style="width:100%;font-family:inherit;"></textarea>
          <div class="grid2">
            <div class="img-box">
              <span style="font-size:12px;color:var(--muted);">Template (_extend.png)</span>
              <img id="aiExtImg" alt="No template yet">
            </div>
            <div class="img-box">
              <span style="font-size:12px;color:var(--muted);">Filled Backdrop (_filled.png)</span>
              <img id="aiFillImg" alt="No filled backdrop yet">
            </div>
          </div>
        </div>

        <div class="card">
          <h2>BYOK Image API Settings (Optional)</h2>
          <p>Stored strictly on your PC (<code>config.json</code> / gitignored <code>config.local.json</code>). Leave Provider on <code>Manual</code> if you prefer uploading images yourself for free. Gemini BYOK image generation requires pay-as-you-go billing in Google AI Studio (free tier has 0 image quota).</p>
          <div class="row">
            <div class="ctrl">
              <label>Provider</label>
              <select id="aiProvider" onchange="onProviderChange()">
                <option value="none">Manual only (free)</option>
                <option value="gemini">Google Gemini Image API</option>
                <option value="openai">OpenAI Images API</option>
              </select>
            </div>
            <div class="ctrl">
              <label>Model</label>
              <input id="aiModel" type="text" list="aiModelList" placeholder="gemini-2.5-flash-image" style="width:220px;">
              <datalist id="aiModelList">
                <option value="gemini-2.5-flash-image"></option>
                <option value="gemini-3.1-flash-image"></option>
                <option value="gemini-3-pro-image"></option>
                <option value="gpt-image-1"></option>
              </datalist>
            </div>
            <div class="ctrl">
              <label>API Key</label>
              <input id="aiKey" type="password" placeholder="Paste key to set/replace" style="width:240px;">
            </div>
            <button class="primary" onclick="saveAiSettings()">Save AI Settings</button>
            <button onclick="testAiSettings()">Test Key &amp; Model</button>
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 3: MONITORS & CALIBRATION -->
    <section id="tab-monitors" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>Monitors &amp; Physical Desk Layout</h2>
          <p>Arrange your screens in Windows Display Settings first, enter each screen's diagonal size (inches) and bezel gap (mm), then click <b>Detect &amp; Save Layout</b>. Use <b>Generate Alignment Grid</b> and nudge mm until diagonal lines run straight across bezels, then click <b>Re-render Entire Library</b>.</p>
          <table>
            <thead>
              <tr><th>Display</th><th>Resolution</th><th>Windows Pos</th><th>Primary</th><th>Diagonal (in)</th><th>Nudge (mm)</th></tr>
            </thead>
            <tbody id="monTable"></tbody>
          </table>
          <div class="row">
            <div class="ctrl">
              <label>Bezel Gap (mm)</label>
              <input id="gapMm" type="number" step="0.5" value="0" style="width:90px;">
            </div>
            <button class="primary" onclick="detectLayout()">Detect &amp; Save Layout</button>
            <button onclick="generatePattern()">Generate Alignment Grid</button>
            <button class="good" onclick="redoAllWallpapers()">Re-render Entire Library</button>
          </div>
          <div class="img-box" id="patternBox" style="display:none;">
            <span style="font-size:12px;color:var(--muted);">Alignment Pattern Preview (<code>pattern_spanned.png</code>)</span>
            <img id="patternImg" alt="Pattern preview">
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 4: HOW TO USE -->
    <section id="tab-guide" class="tab-pane">
      <div class="scroll-page">
        <div class="card">
          <h2>1. First-Time Setup &amp; Monitor Calibration</h2>
          <p>Do this once when you install SpanVideo (or right after moving/adding monitors). First arrange your screens in <b>Windows Display Settings</b>, then open the calibration tab, enter each monitor's real diagonal size in inches, and click <b>Detect &amp; Save Layout</b>. Use <b>Generate Alignment Grid</b> to check straight lines across bezels.</p>
          <div class="row">
            <button class="primary" onclick="openTab('monitors')">Open Monitors &amp; Calibration</button>
          </div>
        </div>

        <div class="card">
          <h2>2. Add New Video Wallpapers</h2>
          <p>Drop downloaded `.mp4` / `.mkv` / `.webm` videos into your <b>Originals</b> folder, click <b>Refresh</b> at top right, and select a video on the left. Click <b>Save &amp; Render</b> for one wallpaper, or <b>Render All New</b> to process every unrendered video straight into <b>CustomSpan</b> for Lively (with Placement set to <b>Span</b>).</p>
          <div class="row">
            <button onclick="openFolder('originals')">Open Originals Folder</button>
            <button onclick="openFolder('custom_span')">Open CustomSpan Folder</button>
            <button class="primary" onclick="openTab('framing')">Go to Framing &amp; Library</button>
          </div>
        </div>

        <div class="card">
          <h2>3. Frame a Video &amp; Fill Empty Side Screens</h2>
          <p>Drag the <b>Gold box</b> on the left preview and adjust the <b>Zoom</b> slider to pick which part sits on your Main display. Use <b>Mode</b> to choose how side screens are filled: <b>Plain</b> (full physical span), <b>Mirror</b>, <b>Dark fade</b>, <b>Soft blur</b>, <b>Black</b>, or <b>AI backdrop</b>.</p>
        </div>

        <div class="card">
          <h2>4. AI Backdrops (Free Manual vs Optional BYOK API)</h2>
          <p>Want seamless scenery extended onto a portrait side monitor? Open <b>AI Backdrops</b>. You can use the <b>Free Manual</b> workflow (export <code>_extend.png</code>, paste into Gemini/ChatGPT web with the copied prompt, upload <code>_filled.png</code>) or save your own Gemini/OpenAI API key locally.</p>
          <div class="row">
            <button class="primary" onclick="openTab('aifill')">Open AI Backdrops</button>
          </div>
        </div>

        <div class="card">
          <h2>5. Upgrading or Rearranging Monitors (e.g. 27&quot;/32&quot; + Vertical Side)</h2>
          <p>When you swap or add a monitor: (1) arrange screens in Windows Display Settings, (2) open <b>Monitors &amp; Calibration</b>, enter the new screen sizes, and click <b>Detect &amp; Save Layout</b>, (3) if you use AI backdrops, click <b>Regenerate All AI Backdrops</b> (or upload updated fills), and (4) click <b>Re-render Entire Library</b>. Your saved framing stays centered on your main screen.</p>
        </div>

        <div class="card">
          <h2>6. Removing / Archiving a Wallpaper</h2>
          <p>Select any wallpaper on the left and click <b>Archive</b> in the toolbar. That moves the original video to your <code>Archive</code> folder and removes its rendered span file from <code>CustomSpan</code> so Lively stops playing it without permanently deleting your file.</p>
        </div>
      </div>
    </section>
  </main>
</div>
<div class="status">
  <span id="statusMsg">Select a wallpaper on the left to begin.</span>
  <span id="resMsg"></span>
</div>

<script>
let STATE = {
  layout: null, items: [], cur: null, img: null, aiImg: null, kit: {}, config: {},
  vw: 3840, vh: 2160, dur: 15, x0: 0.22, y0: 0.25, w: 0.563, mode: 'plain'
};
let dragging = false, dragStart = null;

function switchTab(id, btn) {
  document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  if (!btn) btn = document.querySelector(`.tab[data-tab="${id}"]`);
  if (btn) btn.classList.add('active');
  document.getElementById('tab-' + id).classList.add('active');
  if (id === 'monitors') loadMonitorsTab();
  if (id === 'aifill') refreshAiTab();
}

function openTab(id) { switchTab(id, null); }

async function openFolder(which) {
  const { ok, data } = await postJson('/api/open-folder', { which });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Could not open folder'), 'err');
  else setStatus(data.message, 'ok');
}

async function init() {
  const r = await fetch('/api/init');
  const d = await r.json();
  STATE.layout = d.layout;
  STATE.items = d.items;
  STATE.kit = d.kit || {};
  STATE.config = d.config || {};
  document.getElementById('aiPrompt').value = d.prompt || '';
  syncAiConfigUI();
  renderList();
  updateSrcLabel();
  if (STATE.items.length) {
    const pick = STATE.items.find(i => !i.rendered) || STATE.items[0];
    selectItem(pick.name);
  }
}

async function refreshAll() {
  const curName = STATE.cur ? STATE.cur.name : null;
  const r = await fetch('/api/init');
  const d = await r.json();
  STATE.layout = d.layout;
  STATE.items = d.items;
  STATE.kit = d.kit || {};
  STATE.config = d.config || {};
  syncAiConfigUI();
  renderList();
  updateSrcLabel();
  if (curName) {
    const found = STATE.items.find(i => i.name === curName);
    if (found) STATE.cur = found;
  }
  refreshAiTab();
  drawAll();
}

function updateSrcLabel() {
  if (!STATE.layout) return;
  const mn = STATE.layout.mainName || 'MAIN';
  const others = (STATE.layout.monitors || []).filter(m => m.name !== mn).map(m => m.name).join(', ') || 'Side';
  document.getElementById('srcLabel').textContent = `Source Video (Gold = ${mn}, Cyan = ${others})`;
}

function syncAiConfigUI() {
  const c = STATE.config;
  document.getElementById('aiProvider').value = c.ai_provider || 'none';
  document.getElementById('aiModel').value = c.ai_model || '';
  document.getElementById('aiKey').placeholder = c.has_api_key ? '•••••••• (saved locally)' : 'Paste API key';
}

function onProviderChange() {
  const p = document.getElementById('aiProvider').value;
  const defs = STATE.config.default_models || {};
  const def = defs[p] || '';
  const m = document.getElementById('aiModel');
  const cur = m.value.trim();
  const knownDefs = Object.values(defs);
  if ((!cur || knownDefs.includes(cur)) && def) m.value = def;
  else if (p === 'none' && knownDefs.includes(cur)) m.value = '';
}

function renderList() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const el = document.getElementById('list');
  el.innerHTML = '';
  for (const it of STATE.items) {
    if (q && !it.name.toLowerCase().includes(q)) continue;
    const div = document.createElement('div');
    div.className = 'item' + (STATE.cur && STATE.cur.name === it.name ? ' active' : '');
    div.onclick = () => selectItem(it.name);
    let badges = '';
    if (!it.rendered) badges += '<span class="badge b-new">NEW</span>';
    if (it.framing) {
      if (it.framing.fill === 'ai') badges += '<span class="badge b-ai">AI</span>';
      else badges += `<span class="badge b-fr">${it.framing.fill || 'framed'}</span>`;
    } else {
      badges += '<span class="badge b-pl">plain</span>';
    }
    div.innerHTML = `<span class="nm" title="${it.name}">${it.name}</span><span class="badges">${badges}</span>`;
    el.appendChild(div);
  }
}

function selectItem(name) {
  const it = STATE.items.find(i => i.name === name);
  if (!it) return;
  STATE.cur = it;
  STATE.aiImg = null;
  renderList();
  if (it.framing && it.framing.main_window) {
    const parts = String(it.framing.main_window).split(',').map(Number);
    STATE.x0 = parts[0]; STATE.y0 = parts[1]; STATE.w = parts[2];
    STATE.mode = it.framing.fill || 'mirror';
  } else {
    STATE.mode = 'plain';
    STATE.x0 = 0.22; STATE.y0 = 0.25; STATE.w = 0.563;
  }
  syncControls();
  loadFrame();
  loadAiPreviewForCurrent();
  refreshAiTab();
}

function loadAiPreviewForCurrent() {
  if (!STATE.cur || !STATE.cur.has_ai) { STATE.aiImg = null; return; }
  const im = new Image();
  im.onload = () => { STATE.aiImg = im; drawAll(); };
  im.onerror = () => { STATE.aiImg = null; };
  im.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=filled&t=${Date.now()}`;
}

function refreshAiTab() {
  const nm = STATE.cur ? STATE.cur.name : 'Select a wallpaper';
  document.getElementById('aiCurName').textContent = nm;
  const extImg = document.getElementById('aiExtImg');
  const fillImg = document.getElementById('aiFillImg');
  if (STATE.cur && STATE.cur.has_extend) {
    extImg.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=extend&t=${Date.now()}`;
    extImg.style.display = 'block';
  } else {
    extImg.removeAttribute('src');
    extImg.style.display = 'none';
  }
  if (STATE.cur && STATE.cur.has_ai) {
    fillImg.src = `/api/aifill?name=${encodeURIComponent(STATE.cur.name)}&kind=filled&t=${Date.now()}`;
    fillImg.style.display = 'block';
  } else {
    fillImg.removeAttribute('src');
    fillImg.style.display = 'none';
  }
}

function syncControls() {
  document.getElementById('mode').value = STATE.mode;
  document.getElementById('zoom').value = STATE.w;
  document.getElementById('zoom').disabled = (STATE.mode === 'plain');
  document.getElementById('zoomVal').textContent = Number(STATE.w).toFixed(3);
}

function onModeChange() {
  STATE.mode = document.getElementById('mode').value;
  if (STATE.mode !== 'plain' && STATE.cur && !STATE.cur.framing) {
    const c = computeCrops('plain');
    const mm = c.find(x => x.m.name === STATE.layout.mainName);
    if (mm) {
      STATE.x0 = mm.cx / STATE.vw;
      STATE.y0 = mm.cy / STATE.vh;
      STATE.w = Math.min(0.95, Math.max(0.35, mm.cw / STATE.vw));
    }
  }
  syncControls();
  drawAll();
}

function onZoom(val) {
  const nw = parseFloat(val);
  const ow = STATE.w;
  const mm = STATE.layout.monitors.find(m => m.name === STATE.layout.mainName);
  const aspect = mm.physH / mm.physW;
  const cx = STATE.x0 + ow / 2;
  const cy = STATE.y0 + (ow * STATE.vw * aspect / STATE.vh) / 2;
  STATE.w = nw;
  STATE.x0 = cx - nw / 2;
  STATE.y0 = cy - (nw * STATE.vw * aspect / STATE.vh) / 2;
  document.getElementById('zoomVal').textContent = nw.toFixed(3);
  drawAll();
}

function resetCenter() {
  if (STATE.mode === 'plain') { STATE.mode = 'mirror'; syncControls(); }
  const mm = STATE.layout.monitors.find(m => m.name === STATE.layout.mainName);
  const aspect = mm.physH / mm.physW;
  const hFrac = (STATE.w * STATE.vw * aspect) / STATE.vh;
  STATE.x0 = (1 - STATE.w) / 2;
  STATE.y0 = (1 - hFrac) / 2;
  drawAll();
}

async function loadFrame() {
  if (!STATE.cur) return;
  const t = parseFloat(document.getElementById('time').value) || 0;
  document.getElementById('timeVal').textContent = t.toFixed(1) + 's';
  setStatus(`Loading frame for ${STATE.cur.name}...`);
  const resp = await fetch(`/api/frame?name=${encodeURIComponent(STATE.cur.name)}&at=${t}`);
  if (!resp.ok) { setStatus('Failed to load frame: ' + await resp.text(), 'err'); return; }
  STATE.vw = parseInt(resp.headers.get('X-Video-Width') || '3840', 10);
  STATE.vh = parseInt(resp.headers.get('X-Video-Height') || '2160', 10);
  STATE.dur = parseFloat(resp.headers.get('X-Video-Duration') || '15');
  document.getElementById('time').max = Math.max(1, Math.floor(STATE.dur));
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const img = new Image();
  img.onload = () => {
    STATE.img = img;
    URL.revokeObjectURL(url);
    document.getElementById('resMsg').textContent = `Source: ${STATE.vw}x${STATE.vh} (${STATE.dur.toFixed(1)}s)`;
    setStatus(`Ready: ${STATE.cur.name}`);
    drawAll();
  };
  img.src = url;
}

function computeCrops(modeOverride) {
  const mode = modeOverride || STATE.mode;
  const lay = STATE.layout;
  const vw = STATE.vw, vh = STATE.vh;
  const mm = lay.monitors.find(m => m.name === lay.mainName) || lay.monitors[0];
  let k, vx0, vy0;
  if (mode === 'plain') {
    k = Math.min(vw / lay.bbox.w, vh / lay.bbox.h);
    vx0 = lay.bbox.x + (lay.bbox.w - vw / k) / 2;
    vy0 = lay.bbox.y + (lay.bbox.h - vh / k) / 2;
  } else {
    k = STATE.w * vw / mm.physW;
    vx0 = mm.physicalX - STATE.x0 * vw / k;
    vy0 = mm.physicalY - STATE.y0 * vh / k;
  }
  return lay.monitors.map(m => ({
    m,
    cx: (m.physicalX - vx0) * k,
    cy: (m.physicalY - vy0) * k,
    cw: m.physW * k,
    ch: m.physH * k,
  }));
}

function drawAll() {
  if (!STATE.img || !STATE.layout || !STATE.layout.monitors.length) return;
  const crops = computeCrops();
  drawSource(crops);
  drawPreview(crops);
  document.getElementById('coordsText').textContent = STATE.mode === 'plain'
    ? 'Plain physical span'
    : `main_window: "${STATE.x0.toFixed(3)},${STATE.y0.toFixed(3)},${STATE.w.toFixed(3)}"`;
  const padL = Math.max(0, -Math.min(...crops.map(c => c.cx)));
  const padT = Math.max(0, -Math.min(...crops.map(c => c.cy)));
  const padR = Math.max(0, Math.max(...crops.map(c => c.cx + c.cw)) - STATE.vw);
  const padB = Math.max(0, Math.max(...crops.map(c => c.cy + c.ch)) - STATE.vh);
  const hint = document.getElementById('overflowHint');
  if (padL + padT + padR + padB > 4) {
    if (STATE.mode === 'ai' && !(STATE.cur && STATE.cur.has_ai)) {
      hint.innerHTML = `<span class="warn-pill">No AI fill yet &mdash; renders mirror fallback until generated in AI Backdrops</span>`;
    } else {
      hint.innerHTML = `<span class="warn-pill">Extends past source edge (${STATE.mode} fill active)</span>`;
    }
  } else {
    hint.innerHTML = `<span class="ok-pill">100% inside source video (no fill needed)</span>`;
  }
}

function drawSource(crops) {
  const cv = document.getElementById('srcCanvas');
  const ctx = cv.getContext('2d');
  const minX = Math.min(0, ...crops.map(c => c.cx)) - STATE.vw * 0.04;
  const minY = Math.min(0, ...crops.map(c => c.cy)) - STATE.vh * 0.04;
  const maxX = Math.max(STATE.vw, ...crops.map(c => c.cx + c.cw)) + STATE.vw * 0.04;
  const maxY = Math.max(STATE.vh, ...crops.map(c => c.cy + c.ch)) + STATE.vh * 0.04;
  const bw = maxX - minX, bh = maxY - minY;
  const W = 900, H = Math.round(W * bh / bw);
  cv.width = W; cv.height = H;
  const sx = W / bw, sy = H / bh;
  cv._tx = { minX, minY, sx, sy };

  ctx.fillStyle = '#0c0e14';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = '#1b2030'; ctx.lineWidth = 1;
  for (let x = 0; x < W; x += 24) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
  for (let y = 0; y < H; y += 24) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }

  ctx.drawImage(STATE.img, (0 - minX) * sx, (0 - minY) * sy, STATE.vw * sx, STATE.vh * sy);
  ctx.strokeStyle = 'rgba(255,255,255,0.25)'; ctx.lineWidth = 1.5;
  ctx.strokeRect((0 - minX) * sx, (0 - minY) * sy, STATE.vw * sx, STATE.vh * sy);

  for (const c of crops) {
    const isMain = c.m.name === STATE.layout.mainName;
    const rx = (c.cx - minX) * sx, ry = (c.cy - minY) * sy, rw = c.cw * sx, rh = c.ch * sy;
    ctx.strokeStyle = isMain ? '#ffcc33' : '#38d9ff';
    ctx.lineWidth = isMain ? 3 : 2.5;
    ctx.strokeRect(rx, ry, rw, rh);
    ctx.fillStyle = isMain ? 'rgba(255,204,51,0.10)' : 'rgba(56,217,255,0.08)';
    ctx.fillRect(rx, ry, rw, rh);
    if (isMain) {
      ctx.strokeStyle = 'rgba(255,204,51,0.32)'; ctx.lineWidth = 1;
      for (const f of [1/3, 2/3]) {
        ctx.beginPath(); ctx.moveTo(rx + rw * f, ry); ctx.lineTo(rx + rw * f, ry + rh); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(rx, ry + rh * f); ctx.lineTo(rx + rw, ry + rh * f); ctx.stroke();
      }
    }
    ctx.fillStyle = isMain ? '#ffcc33' : '#38d9ff';
    ctx.font = 'bold 13px Segoe UI, sans-serif';
    ctx.fillText(isMain ? `MAIN (${c.m.name})` : c.m.name, rx + 8, ry + 20);
  }
}

function drawPreview(crops) {
  const cv = document.getElementById('prevCanvas');
  const ctx = cv.getContext('2d');
  const lay = STATE.layout;
  const W = 900, H = Math.round(W * lay.bbox.h / lay.bbox.w);
  cv.width = W; cv.height = H;
  ctx.fillStyle = '#050608';
  ctx.fillRect(0, 0, W, H);

  const sx = W / lay.bbox.w, sy = H / lay.bbox.h;
  const iw = STATE.img.naturalWidth, ih = STATE.img.naturalHeight;
  const padL = Math.max(0, -Math.min(...crops.map(c => c.cx)));
  const padT = Math.max(0, -Math.min(...crops.map(c => c.cy)));
  const kitEntry = STATE.cur ? STATE.kit[STATE.cur.name] : null;

  for (const c of crops) {
    const dx = (c.m.physicalX - lay.bbox.x) * sx;
    const dy = (c.m.physicalY - lay.bbox.y) * sy;
    const dw = c.m.physW * sx;
    const dh = c.m.physH * sy;
    ctx.save();
    ctx.beginPath(); ctx.rect(dx, dy, dw, dh); ctx.clip();
    ctx.fillStyle = '#000'; ctx.fillRect(dx, dy, dw, dh);

    const toScreenX = x => dx + ((x - c.cx) / c.cw) * dw;
    const toScreenY = y => dy + ((y - c.cy) / c.ch) * dh;
    const imgX = toScreenX(0), imgY = toScreenY(0);
    const imgW = (STATE.vw / c.cw) * dw, imgH = (STATE.vh / c.ch) * dh;

    if (STATE.mode === 'mirror') {
      for (const tx of [-1, 0, 1]) {
        for (const ty of [-1, 0, 1]) {
          if (tx === 0 && ty === 0) continue;
          ctx.save();
          ctx.translate(imgX + (tx === 0 ? 0 : (tx < 0 ? 0 : 2 * imgW)), imgY + (ty === 0 ? 0 : (ty < 0 ? 0 : 2 * imgH)));
          ctx.scale(tx !== 0 ? -1 : 1, ty !== 0 ? -1 : 1);
          ctx.drawImage(STATE.img, 0, 0, iw, ih, 0, 0, imgW, imgH);
          ctx.restore();
        }
      }
    } else if (STATE.mode === 'blur') {
      ctx.save();
      ctx.filter = 'blur(18px) brightness(0.85)';
      ctx.drawImage(STATE.img, dx - 20, dy - 20, dw + 40, dh + 40);
      ctx.restore();
    } else if (STATE.mode === 'ai') {
      if (STATE.aiImg && kitEntry) {
        const ax = toScreenX(-(padL + kitEntry.off_x));
        const ay = toScreenY(-(padT + kitEntry.off_y));
        const aw = (kitEntry.kit_w / c.cw) * dw;
        const ah = (kitEntry.kit_h / c.ch) * dh;
        ctx.drawImage(STATE.aiImg, ax, ay, aw, ah);
      } else {
        ctx.fillStyle = '#251a3a';
        ctx.fillRect(dx, dy, dw, dh);
        ctx.fillStyle = '#c4a8ff';
        ctx.font = '13px Segoe UI, sans-serif';
        ctx.fillText('AI backdrop fills here', dx + 14, dy + 28);
      }
    }

    ctx.drawImage(STATE.img, imgX, imgY, imgW, imgH);

    if (STATE.mode === 'fade') {
      const fW = imgW * 0.15;
      const gL = ctx.createLinearGradient(imgX, 0, imgX + fW, 0);
      gL.addColorStop(0, 'rgba(0,0,0,1)'); gL.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = gL; ctx.fillRect(imgX, imgY, fW, imgH);
      const gR = ctx.createLinearGradient(imgX + imgW - fW, 0, imgX + imgW, 0);
      gR.addColorStop(0, 'rgba(0,0,0,0)'); gR.addColorStop(1, 'rgba(0,0,0,1)');
      ctx.fillStyle = gR; ctx.fillRect(imgX + imgW - fW, imgY, fW, imgH);
      const gT = ctx.createLinearGradient(0, imgY, 0, imgY + fW);
      gT.addColorStop(0, 'rgba(0,0,0,1)'); gT.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = gT; ctx.fillRect(imgX, imgY, imgW, fW);
      const gB = ctx.createLinearGradient(0, imgY + imgH - fW, 0, imgY + imgH);
      gB.addColorStop(0, 'rgba(0,0,0,0)'); gB.addColorStop(1, 'rgba(0,0,0,1)');
      ctx.fillStyle = gB; ctx.fillRect(imgX, imgY + imgH - fW, imgW, fW);
    }
    ctx.restore();

    ctx.strokeStyle = c.m.name === lay.mainName ? '#ffcc33' : '#38d9ff';
    ctx.lineWidth = 2;
    ctx.strokeRect(dx + 1, dy + 1, dw - 2, dh - 2);
  }
}

const srcCv = document.getElementById('srcCanvas');
srcCv.addEventListener('mousedown', e => {
  if (!STATE.img) return;
  if (STATE.mode === 'plain') {
    STATE.mode = 'mirror';
    const c = computeCrops('plain');
    const mm = c.find(x => x.m.name === STATE.layout.mainName);
    STATE.x0 = mm.cx / STATE.vw; STATE.y0 = mm.cy / STATE.vh; STATE.w = Math.min(0.95, Math.max(0.35, mm.cw / STATE.vw));
    syncControls();
  }
  dragging = true;
  dragStart = { mx: e.clientX, my: e.clientY, x0: STATE.x0, y0: STATE.y0 };
});
window.addEventListener('mousemove', e => {
  if (!dragging || !srcCv._tx) return;
  const rect = srcCv.getBoundingClientRect();
  const scaleX = srcCv.width / rect.width, scaleY = srcCv.height / rect.height;
  const dxSrc = ((e.clientX - dragStart.mx) * scaleX) / srcCv._tx.sx;
  const dySrc = ((e.clientY - dragStart.my) * scaleY) / srcCv._tx.sy;
  STATE.x0 = dragStart.x0 + dxSrc / STATE.vw;
  STATE.y0 = dragStart.y0 + dySrc / STATE.vh;
  drawAll();
});
window.addEventListener('mouseup', () => { dragging = false; });
srcCv.addEventListener('wheel', e => {
  e.preventDefault();
  if (STATE.mode === 'plain') onModeChange();
  const nw = Math.min(0.95, Math.max(0.35, STATE.w + (e.deltaY > 0 ? 0.015 : -0.015)));
  document.getElementById('zoom').value = nw;
  onZoom(nw);
}, { passive: false });

async function postJson(url, payload) {
  const r = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload || {})
  });
  return { ok: r.ok, data: await r.json() };
}

async function saveCurrent(alsoRender) {
  if (!STATE.cur) return;
  const payload = {
    name: STATE.cur.name, mode: STATE.mode,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`
  };
  setStatus(alsoRender ? `Saving & rendering ${STATE.cur.name}...` : `Saving framing for ${STATE.cur.name}...`);
  const { ok, data } = await postJson(alsoRender ? '/api/render' : '/api/save', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message || 'Done!', 'ok'); await refreshAll(); }
}

async function renderAllNew() {
  setStatus('Rendering all unrendered wallpapers from Originals...');
  const { ok, data } = await postJson('/api/render-new', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function archiveCurrent() {
  if (!STATE.cur) return;
  if (!confirm(`Archive "${STATE.cur.name}"? This moves the original to Archive/, removes its CustomSpan render, and deletes its framing entry.`)) return;
  setStatus(`Archiving ${STATE.cur.name}...`);
  const { ok, data } = await postJson('/api/archive', { name: STATE.cur.name });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { STATE.cur = null; setStatus(data.message, 'ok'); await refreshAll(); if (STATE.items.length) selectItem(STATE.items[0].name); }
}

async function exportAiTemplate() {
  if (!STATE.cur) return;
  setStatus(`Building _extend.png template for ${STATE.cur.name}...`);
  const payload = {
    name: STATE.cur.name,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`
  };
  const { ok, data } = await postJson('/api/ai/template', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

function copyAiPrompt() {
  const txt = document.getElementById('aiPrompt').value;
  navigator.clipboard.writeText(txt).then(() => setStatus('Copied outpaint prompt to clipboard.', 'ok'));
}

async function uploadAiFilled(input) {
  if (!STATE.cur || !input.files.length) return;
  const f = input.files[0];
  const b64 = await new Promise((res, rej) => {
    const rd = new FileReader();
    rd.onload = () => res(String(rd.result).split(',')[1]);
    rd.onerror = rej;
    rd.readAsDataURL(f);
  });
  setStatus(`Saving filled backdrop for ${STATE.cur.name}...`);
  const { ok, data } = await postJson('/api/ai/upload', { name: STATE.cur.name, b64 });
  input.value = '';
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function saveAiSettings() {
  const payload = {
    ai_provider: document.getElementById('aiProvider').value,
    ai_model: document.getElementById('aiModel').value.trim(),
    ai_api_key: document.getElementById('aiKey').value.trim(),
  };
  const { ok, data } = await postJson('/api/ai/settings', payload);
  document.getElementById('aiKey').value = '';
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function testAiSettings() {
  setStatus('Testing AI API key and model...');
  const payload = {
    ai_provider: document.getElementById('aiProvider').value,
    ai_model: document.getElementById('aiModel').value.trim(),
    ai_api_key: document.getElementById('aiKey').value.trim(),
  };
  const { ok, data } = await postJson('/api/ai/test', payload);
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Test failed'), 'err');
  else setStatus(data.message, 'ok');
}

async function generateAiOne(alsoRender) {
  if (!STATE.cur) return;
  setStatus(alsoRender
    ? `Generating AI backdrop & rendering ${STATE.cur.name}... (may take 30-90s)`
    : `Calling BYOK AI API for ${STATE.cur.name}... (may take 15-45s)`);
  const { ok, data } = await postJson('/api/ai/generate', {
    name: STATE.cur.name,
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
    prompt: document.getElementById('aiPrompt').value,
    render: !!alsoRender,
  });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function renderAiOne() {
  if (!STATE.cur) return;
  setStatus(`Rendering ${STATE.cur.name} with AI backdrop to CustomSpan...`);
  const { ok, data } = await postJson('/api/render', {
    name: STATE.cur.name,
    mode: 'ai',
    main_window: `${STATE.x0.toFixed(4)},${STATE.y0.toFixed(4)},${STATE.w.toFixed(4)}`,
  });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else {
    const kind = (data.message || '').includes('mirror fallback') ? 'err' : 'ok';
    setStatus(data.message || 'Done!', kind);
    await refreshAll();
  }
}

async function generateAiAll() {
  setStatus('Regenerating ALL AI backdrops via BYOK API...');
  const { ok, data } = await postJson('/api/ai/generate', { all: true, prompt: document.getElementById('aiPrompt').value });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); loadAiPreviewForCurrent(); }
}

async function applyAiFills() {
  setStatus('Re-rendering all AI-backdrop wallpapers to Lively...');
  const { ok, data } = await postJson('/api/ai/apply', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

async function loadMonitorsTab() {
  const r = await fetch('/api/monitors');
  const d = await r.json();
  const tbody = document.getElementById('monTable');
  tbody.innerHTML = '';
  const curByName = {};
  (d.layout.monitors || []).forEach(m => { curByName[m.name] = m; });
  for (const w of d.windows) {
    const cur = curByName[w.name] || {};
    const diag = cur.diagonal || 27;
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><b>${w.name}</b></td>
      <td>${w.resolutionX}x${w.resolutionY}</td>
      <td>(${w.pixelX}, ${w.pixelY})</td>
      <td>${w.primary ? 'Yes' : 'No'}</td>
      <td><input class="diag-in" data-name="${w.name}" type="number" step="0.1" value="${diag}" style="width:80px;"></td>
      <td>
        <button onclick="nudgeMon('${w.name}', -1, 0)">X -1</button>
        <button onclick="nudgeMon('${w.name}', 1, 0)">X +1</button>
        <button onclick="nudgeMon('${w.name}', 0, -1)">Y -1</button>
        <button onclick="nudgeMon('${w.name}', 0, 1)">Y +1</button>
      </td>`;
    tbody.appendChild(tr);
  }
}

async function detectLayout() {
  const diagonals = {};
  document.querySelectorAll('.diag-in').forEach(el => { diagonals[el.dataset.name] = parseFloat(el.value) || 27; });
  const gap_mm = parseFloat(document.getElementById('gapMm').value) || 0;
  setStatus('Detecting Windows monitors and saving layout.json...');
  const { ok, data } = await postJson('/api/layout/detect', { diagonals, gap_mm });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); await loadMonitorsTab(); }
}

async function nudgeMon(monitor, x_mm, y_mm) {
  const { ok, data } = await postJson('/api/layout/nudge', { monitor, x_mm, y_mm });
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); await loadMonitorsTab(); }
}

async function generatePattern() {
  setStatus('Generating physical alignment grid pattern_spanned.png...');
  const { ok, data } = await postJson('/api/layout/pattern', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else {
    document.getElementById('patternBox').style.display = 'flex';
    document.getElementById('patternImg').src = `/api/pattern?t=${Date.now()}`;
    setStatus(data.message, 'ok');
  }
}

async function redoAllWallpapers() {
  if (!confirm('Re-render EVERY wallpaper from Originals for the updated monitor layout? This can take several minutes.')) return;
  setStatus('Re-rendering entire library for new monitor layout... (please wait)');
  const { ok, data } = await postJson('/api/render-all-redo', {});
  if (!ok || !data.ok) setStatus('Error: ' + (data.error || 'Failed'), 'err');
  else { setStatus(data.message, 'ok'); await refreshAll(); }
}

function setStatus(msg, kind) {
  const el = document.getElementById('statusMsg');
  el.textContent = msg;
  el.className = kind === 'err' ? 'err-pill' : (kind === 'ok' ? 'ok-pill' : '');
}

let shuttingDown = false;
async function shutdownApp() {
  shuttingDown = true;
  try { await fetch('/api/shutdown', { method: 'POST' }); } catch {}
  window.close();
  document.body.innerHTML = '<div style="padding:40px;color:#9aa3b8;font-family:Segoe UI;">SpanVideo Studio closed. You can close this window.</div>';
}

window.addEventListener('beforeunload', () => {
  if (!shuttingDown) {
    try { navigator.sendBeacon('/api/shutdown'); } catch {}
  }
});

init();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _write_all(self, raw):
        self.wfile.write(raw)
        self.wfile.flush()

    def _send_json(self, obj, code=200):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self._write_all(raw)

    def _send_file(self, path, ctype):
        with open(path, "rb") as f:
            raw = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self._write_all(raw)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            raw = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self._write_all(raw)
            return
        if u.path == "/api/init":
            self._send_json({
                "layout": enrich_layout(),
                "items": list_originals(),
                "config": public_config(),
                "kit": load_kit(),
                "prompt": aifill.DEFAULT_PROMPT,
            })
            return
        if u.path == "/api/monitors":
            self._send_json({
                "windows": sv.windows_monitors(),
                "layout": enrich_layout(),
            })
            return
        if u.path == "/api/pattern":
            p = os.path.join(HERE, "pattern_spanned.png")
            if not os.path.isfile(p):
                self.send_error(404)
                return
            self._send_file(p, "image/png")
            return
        if u.path == "/api/aifill":
            qs = urllib.parse.parse_qs(u.query)
            name = os.path.basename((qs.get("name") or [""])[0])
            kind = (qs.get("kind") or ["filled"])[0]
            p = find_ai_file(name, kind)
            if not p:
                self.send_error(404)
                return
            ext = os.path.splitext(p)[1].lower()
            ctype = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            self._send_file(p, ctype)
            return
        if u.path == "/api/frame":
            qs = urllib.parse.parse_qs(u.query)
            name = (qs.get("name") or [""])[0]
            at = float((qs.get("at") or ["3"])[0])
            meta = get_video_meta(name)
            if not meta:
                self.send_error(404, "Video not found")
                return
            t = min(max(0.0, at), max(0.0, meta["dur"] - 0.1)) if meta["dur"] else 0.0
            ff = sv.find_tool("ffmpeg")
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", meta["path"],
                   "-vf", "scale='min(1280,iw)':-2", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "pipe:1"]
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode != 0 or not r.stdout:
                self.send_error(500, r.stderr.decode("utf-8", "ignore")[-300:])
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(r.stdout)))
            self.send_header("X-Video-Width", str(meta["vw"]))
            self.send_header("X-Video-Height", str(meta["vh"]))
            self.send_header("X-Video-Duration", f"{meta['dur']:.2f}")
            self.end_headers()
            self._write_all(r.stdout)
            return
        self.send_error(404)

    def _apply_save(self, body):
        name = body.get("name", "")
        mode = body.get("mode", "plain")
        mwin = body.get("main_window", "")
        if not name or not find_video_path(name):
            return False, "Video not found"
        fr = load_framing()
        if mode == "plain":
            fr.pop(name, None)
        else:
            entry = {"main_window": mwin, "fill": mode}
            if mode == "ai":
                entry["fallback"] = fr.get(name, {}).get("fallback", "mirror")
            fr[name] = entry
        save_framing(fr)
        return True, f"Saved framing for {name} ({mode})."

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/shutdown":
            ln = int(self.headers.get("Content-Length", "0"))
            if ln:
                self.rfile.read(ln)
            self._send_json({"ok": True})
            threading.Timer(0.05, self.server.shutdown).start()
            return
        ln = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}

        try:
            if u.path == "/api/save":
                ok, msg = self._apply_save(body)
                self._send_json({"ok": ok, "message": msg, "error": None if ok else msg}, 200 if ok else 400)
                return

            if u.path == "/api/render":
                ok, msg = self._apply_save(body)
                if not ok:
                    self._send_json({"ok": False, "error": msg}, 400)
                    return
                name = body["name"]
                r = run_render_ps1(["-Redo", "-Only", name])
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                if body.get("mode") == "ai" and sv.ai_backdrop(name) is None:
                    self._send_json({"ok": True, "message": f"Rendered {name}_span.mp4 using mirror fallback (no _filled.png yet — open AI Backdrops tab to generate or upload one)."})
                    return
                self._send_json({"ok": True, "message": f"Rendered {name}_span.mp4 to CustomSpan! Lively imports within ~15s."})
                return

            if u.path == "/api/render-new":
                r = run_render_ps1([])
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                self._send_json({"ok": True, "message": "Rendered all new wallpapers from Originals to CustomSpan."})
                return

            if u.path == "/api/render-all-redo":
                r = run_render_ps1(["-Redo"])
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                self._send_json({"ok": True, "message": "Re-rendered entire library for the current monitor layout."})
                return

            if u.path == "/api/archive":
                name = os.path.basename(body.get("name", ""))
                vp = find_video_path(name)
                if not vp:
                    self._send_json({"ok": False, "error": "Video not found"}, 404)
                    return
                _lib, _orig, span_dir, arch_dir = get_dirs()
                span_file = os.path.join(span_dir, name + "_span.mp4")
                ps_cmd = (
                    f"New-Item -ItemType Directory -Force -Path '{arch_dir}' | Out-Null; "
                    f"Move-Item -LiteralPath '{vp}' -Destination '{os.path.join(arch_dir, os.path.basename(vp))}' -Force; "
                    f"if (Test-Path -LiteralPath '{span_file}') {{ Remove-Item -LiteralPath '{span_file}' -Force }}"
                )
                r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True)
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                fr = load_framing()
                if name in fr:
                    fr.pop(name, None)
                    save_framing(fr)
                self._send_json({"ok": True, "message": f"Archived {name} (moved to Archive/ and removed CustomSpan render)."})
                return

            if u.path == "/api/ai/settings":
                prov = (body.get("ai_provider") or "none").strip().lower()
                mdl = (body.get("ai_model") or "").strip()
                key = (body.get("ai_api_key") or "").strip()
                sv.save_config({"ai_provider": prov, "ai_model": mdl}, local=False)
                if key:
                    sv.save_config({"ai_api_key": key}, local=True)
                self._send_json({"ok": True, "message": f"Saved AI settings (provider: {prov})."})
                return

            if u.path == "/api/ai/test":
                cfg = sv.load_config()
                prov = (body.get("ai_provider") or cfg.get("ai_provider") or "none").strip().lower()
                if prov not in ("gemini", "openai"):
                    self._send_json({"ok": False, "error": "Select Google Gemini or OpenAI provider first."}, 400)
                    return
                mdl = (body.get("ai_model") or cfg.get("ai_model") or aifill.DEFAULT_MODELS[prov]).strip()
                key = (body.get("ai_api_key") or cfg.get("ai_api_key") or "").strip()
                if not key:
                    self._send_json({"ok": False, "error": f"No API key provided or saved for '{prov}'."}, 400)
                    return
                try:
                    if prov == "gemini":
                        test_url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(mdl, safe='')}?key={urllib.parse.quote(key, safe='')}"
                        req = urllib.request.Request(test_url, headers={"User-Agent": "SpanVideo-Studio"})
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            resp.read()
                        self._send_json({
                            "ok": True,
                            "message": f"Connected! Gemini model '{mdl}' is valid. (Note: Gemini image generation requires billing enabled in Google AI Studio; free tier has 0 image quota.)"
                        })
                    else:
                        test_url = f"https://api.openai.com/v1/models/{urllib.parse.quote(mdl, safe='')}"
                        req = urllib.request.Request(test_url, headers={"Authorization": f"Bearer {key}", "User-Agent": "SpanVideo-Studio"})
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            resp.read()
                        self._send_json({"ok": True, "message": f"Connected! OpenAI model '{mdl}' is valid and ready."})
                except urllib.error.HTTPError as e:
                    err = e.read().decode("utf-8", "ignore").replace(key, "<REDACTED>")
                    if prov == "gemini" and e.code == 404:
                        self._send_json({"ok": False, "error": f"Gemini model '{mdl}' not found (404). Try 'gemini-2.5-flash-image' or 'gemini-3.1-flash-image'."}, 400)
                    elif prov == "openai" and e.code == 404:
                        self._send_json({"ok": False, "error": f"OpenAI model '{mdl}' not found (404). Try 'gpt-image-1'."}, 400)
                    elif e.code in (400, 401, 403):
                        self._send_json({"ok": False, "error": f"API key rejected (HTTP {e.code}): {err[:220]}"}, 400)
                    else:
                        self._send_json({"ok": False, "error": f"API test failed (HTTP {e.code}): {err[:220]}"}, 400)
                except Exception as e:
                    self._send_json({"ok": False, "error": f"API test failed: {str(e).replace(key, '<REDACTED>')}"}, 500)
                return

            if u.path == "/api/ai/template":
                name = os.path.basename(body.get("name", ""))
                mwin = body.get("main_window")
                out, entry, prompt = aifill.build_template(name, main_window=mwin)
                self._send_json({"ok": True, "message": f"Built template {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']}).", "prompt": prompt})
                return

            if u.path == "/api/ai/upload":
                name = os.path.basename(body.get("name", ""))
                b64 = body.get("b64", "")
                if not name or not b64:
                    self._send_json({"ok": False, "error": "Missing name or image data"}, 400)
                    return
                raw = base64.b64decode(b64)
                kit = load_kit()
                entry = kit.get(name)
                if not entry:
                    _, entry, _ = aifill.build_template(name)
                out = os.path.join(sv.AIDIR, name + "_filled.png")
                aifill._normalize_filled_image(raw, out, entry["kit_w"], entry["kit_h"])
                self._send_json({"ok": True, "message": f"Saved {name}_filled.png ({entry['kit_w']}x{entry['kit_h']})."})
                return

            if u.path == "/api/ai/generate":
                prompt = body.get("prompt")
                if body.get("all"):
                    fr = load_framing()
                    names = [k for k, v in fr.items() if not k.startswith("_") and v.get("fill") == "ai"]
                    if not names:
                        self._send_json({"ok": False, "error": "No wallpapers with fill='ai' in framing.json"}, 400)
                        return
                    for nm in names:
                        aifill.generate_ai_backdrop(nm, prompt=prompt)
                    self._send_json({"ok": True, "message": f"Generated {len(names)} AI backdrop(s) via BYOK API."})
                    return
                name = os.path.basename(body.get("name", ""))
                mwin = body.get("main_window")
                if mwin and find_video_path(name):
                    fr = load_framing()
                    fr[name] = {
                        "main_window": mwin,
                        "fill": "ai",
                        "fallback": fr.get(name, {}).get("fallback", "mirror"),
                    }
                    save_framing(fr)
                out, entry = aifill.generate_ai_backdrop(name, prompt=prompt, main_window=mwin)
                if body.get("render"):
                    r = run_render_ps1(["-Redo", "-Only", name])
                    if r.returncode != 0:
                        self._send_json({"ok": False, "error": f"Generated {os.path.basename(out)}, but render failed: {(r.stderr or r.stdout)[-300:]}"}, 500)
                        return
                    self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']}) and rendered {name}_span.mp4 to CustomSpan!"})
                    return
                self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)} ({entry['kit_w']}x{entry['kit_h']})."})
                return

            if u.path == "/api/ai/apply":
                fr = load_framing()
                names = [k for k, v in fr.items() if not k.startswith("_") and v.get("fill") == "ai"]
                if not names:
                    self._send_json({"ok": False, "error": "No AI-filled wallpapers found in framing.json."}, 400)
                    return
                r = run_render_ps1(["-Redo", "-Only", *names])
                if r.returncode != 0:
                    self._send_json({"ok": False, "error": (r.stderr or r.stdout)[-400:]}, 500)
                    return
                self._send_json({"ok": True, "message": f"Re-rendered {len(names)} AI wallpaper(s) to CustomSpan."})
                return

            if u.path == "/api/layout/detect":
                diags = body.get("diagonals") or {}
                gap_mm = float(body.get("gap_mm") or 0.0)
                diag_args = [f"{k}={float(v)}" for k, v in diags.items()] or ["27"]
                ns = argparse.Namespace(diagonal=diag_args, gap_mm=gap_mm, layout=sv.DEFAULT_LAYOUT)
                sv.cmd_detect(ns)
                self._send_json({"ok": True, "message": "Detected Windows monitors and saved layout.json."})
                return

            if u.path == "/api/layout/nudge":
                mon = body.get("monitor", "")
                x_mm = float(body.get("x_mm") or 0.0)
                y_mm = float(body.get("y_mm") or 0.0)
                ns = argparse.Namespace(monitor=mon, x_mm=x_mm, y_mm=y_mm, layout=sv.DEFAULT_LAYOUT)
                sv.cmd_nudge(ns)
                self._send_json({"ok": True, "message": f"Nudged {mon} by ({x_mm:+.1f}mm, {y_mm:+.1f}mm)."})
                return

            if u.path == "/api/layout/pattern":
                rc, out = sv.make_pattern(sv.DEFAULT_LAYOUT)
                if rc != 0:
                    self._send_json({"ok": False, "error": "Failed to generate pattern_spanned.png"}, 500)
                    return
                self._send_json({"ok": True, "message": f"Generated {os.path.basename(out)}. Set it as a spanned wallpaper to check bezel alignment."})
                return

            if u.path == "/api/open-folder":
                which = (body.get("which") or "").strip().lower()
                _lib, orig_dir, span_dir, arch_dir = get_dirs()
                mapping = {"originals": orig_dir, "custom_span": span_dir, "archive": arch_dir}
                target = mapping.get(which)
                if not target:
                    self._send_json({"ok": False, "error": "Unknown folder target"}, 400)
                    return
                os.makedirs(target, exist_ok=True)
                subprocess.Popen(["explorer.exe", target])
                self._send_json({"ok": True, "message": f"Opened {target}"})
                return

            self.send_error(404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)


def open_app_window(url):
    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LocalAppData", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1360,860"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    print(f"SpanVideo Studio running at {url}  (Ctrl+C or click Close in app to exit)", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.3, lambda: open_app_window(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
