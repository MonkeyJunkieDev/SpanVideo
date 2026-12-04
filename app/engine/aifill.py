"""Make and optionally fill AI gap-fill backdrops for SpanVideo.

For every video whose framing.json fill is "ai", extracts one still frame placed where it
sits on your physical desk layout, with missing areas painted solid bright magenta (#FF00FF),
padded to a 3:2 or 2:3 canvas so AI image editors align seamlessly.

Usage:
  python aifill.py                      -> build AI-fill\\<name>_extend.png + AI-fill\\kit.json
  python aifill.py --only cat           -> build template for one wallpaper
  python aifill.py --generate           -> build templates & call configured BYOK API (Gemini/OpenAI)
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import types
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import spanvideo as sv

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".m4v")
DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash-image",
    "openai": "gpt-image-1",
}
DEFAULT_PROMPT = (
    "Seamlessly outpaint and extend this scene into all solid bright magenta (#FF00FF) areas. "
    "Keep the original central picture, subject, colors, lighting, and perspective completely unchanged. "
    "Remove every trace of magenta and produce a natural, continuous extension with no visible border or seam."
)


def find_video(name, originals_dir=None):
    src = originals_dir or sv.load_config()["originals_dir"]
    for ext in VIDEO_EXTS:
        p = os.path.join(src, name + ext)
        if os.path.isfile(p):
            return p
    return None


def _load_framing():
    if not os.path.isfile(sv.FRAMING):
        return {}
    with open(sv.FRAMING, encoding="utf-8") as f:
        return json.load(f)


def _load_kit():
    kp = os.path.join(sv.AIDIR, "kit.json")
    if os.path.isfile(kp):
        try:
            with open(kp, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    return {}


def _save_kit(kit):
    os.makedirs(sv.AIDIR, exist_ok=True)
    kp = os.path.join(sv.AIDIR, "kit.json")
    with open(kp, "w", encoding="utf-8") as f:
        json.dump(kit, f, indent=2)
        f.write("\n")


def build_template(name, at_frac=0.3, main_window=None):
    """Build AI-fill\\<name>_extend.png and update kit.json for one video."""
    cfg = sv.load_config()
    v = find_video(name, cfg["originals_dir"])
    if not v:
        raise FileNotFoundError(f"Original video not found for '{name}' in {cfg['originals_dir']}")
    if not main_window:
        fr = _load_framing()
        e = fr.get(name, {})
        main_window = e.get("main_window")
    if not main_window:
        raise ValueError(f"No main_window framing set for '{name}'. Frame it first in SpanVideo Studio.")

    lay = sv.load_layout(sv.DEFAULT_LAYOUT)
    ff = sv.find_tool("ffmpeg")
    vw, vh, _fps, dur = sv.probe(v)
    a = types.SimpleNamespace(
        fit="cover", zoom=1.0, shift_x=0.0, shift_y=0.0,
        scale="auto", main_window=main_window, fill="black"
    )
    p = sv.plan(lay, vw, vh, a)
    padL, padT, padR, padB = p["pad"]
    up = lambda x: int((x + 1) // 2 * 2)
    PW, PH = up(vw + padL + padR), up(vh + padT + padB)
    if PW / PH >= 1:
        KW, KH = max(PW, round(PH * 1.5)), max(PH, round(PW / 1.5))
    else:
        KW, KH = max(PW, round(PH / 1.5)), max(PH, round(PW * 1.5))
    KW, KH = up(KW), up(KH)
    ox, oy = (KW - PW) // 2, (KH - PH) // 2

    os.makedirs(sv.AIDIR, exist_ok=True)
    out = os.path.join(sv.AIDIR, name + "_extend.png")
    seek = f"{dur * at_frac:.2f}" if dur else "0"
    subprocess.run([
        ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", seek, "-i", v,
        "-vf", f"pad={KW}:{KH}:{ox + padL}:{oy + padT}:color=0xFF00FF,scale='min(2048,iw)':-2",
        "-frames:v", "1", "-update", "1", out
    ], check=True)

    kit = _load_kit()
    entry = {"kit_w": KW, "kit_h": KH, "off_x": ox, "off_y": oy, "PW": PW, "PH": PH}
    kit[name] = entry
    _save_kit(kit)
    return out, entry, DEFAULT_PROMPT


def _normalize_filled_image(raw_bytes, out_path, kw, kh):
    ff = sv.find_tool("ffmpeg")
    fd, tmp_in = tempfile.mkstemp(suffix=".img")
    try:
        os.write(fd, raw_bytes)
        os.close(fd)
        subprocess.run([
            ff, "-hide_banner", "-loglevel", "error", "-y", "-i", tmp_in,
            "-vf", f"scale={kw}:{kh}:flags=lanczos,cas=0.35", "-frames:v", "1", "-update", "1", out_path
        ], check=True)
    finally:
        if os.path.isfile(tmp_in):
            os.remove(tmp_in)


def _call_gemini(extend_path, prompt, model, api_key):
    with open(extend_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inlineData": {"mimeType": "image/png", "data": b64}},
            ]
        }],
        "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "ignore").replace(api_key, "<REDACTED>")
        if e.code == 429 and ("limit: 0" in err or "free_tier" in err):
            raise RuntimeError(
                "Gemini API HTTP 429: Your Google AI Studio key is on the Free Tier (image generation quota = 0). "
                "Enable pay-as-you-go billing in Google AI Studio (https://aistudio.google.com) to use BYOK image generation, "
                "OR use the Free Manual workflow (1. Export Template -> paste into Gemini/ChatGPT web -> 2. Upload Filled PNG)."
            ) from None
        if e.code == 404:
            raise RuntimeError(
                f"Gemini API HTTP 404: Model '{model}' was not found. "
                "Try 'gemini-2.5-flash-image' or 'gemini-3.1-flash-image'."
            ) from None
        raise RuntimeError(f"Gemini API HTTP {e.code}: {err[:400]}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Gemini API network error: {str(e.reason).replace(api_key, '<REDACTED>')}") from None

    for cand in data.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError(f"Gemini API returned no image data: {json.dumps(data)[:400]}")


def _call_openai(extend_path, prompt, model, api_key, kw, kh):
    boundary = "----SpanVideoBoundary" + uuid.uuid4().hex
    size = "1536x1024" if kw >= kh else "1024x1536"
    with open(extend_path, "rb") as f:
        img_bytes = f.read()

    parts = []
    for k, v in (("model", model), ("prompt", prompt), ("size", size)):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"extend.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + img_bytes + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        "https://api.openai.com/v1/images/edits",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "ignore")
        raise RuntimeError(f"OpenAI API HTTP {e.code}: {err[:400]}") from e

    item = (data.get("data") or [{}])[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=120) as r2:
            return r2.read()
    raise RuntimeError(f"OpenAI API returned no image data: {json.dumps(data)[:400]}")


def generate_ai_backdrop(name, provider=None, model=None, api_key=None, prompt=None, main_window=None):
    """Build _extend.png and generate AI-fill\\<name>_filled.png via configured BYOK API."""
    cfg = sv.load_config()
    prov = (provider or cfg.get("ai_provider") or "none").lower().strip()
    key = (api_key if api_key is not None else cfg.get("ai_api_key") or "").strip()
    if prov not in ("gemini", "openai"):
        raise ValueError("AI provider is set to manual ('none'). Configure Gemini or OpenAI BYOK key, or upload manually.")
    if not key:
        raise ValueError(f"No API key saved for provider '{prov}'. Save your key in AI Backdrops settings first.")

    mdl = (model or cfg.get("ai_model") or DEFAULT_MODELS[prov]).strip()
    pr = (prompt or DEFAULT_PROMPT).strip()
    extend_path, entry, _ = build_template(name, main_window=main_window)
    if prov == "gemini":
        raw = _call_gemini(extend_path, pr, mdl, key)
    else:
        raw = _call_openai(extend_path, pr, mdl, key, entry["kit_w"], entry["kit_h"])

    filled_path = os.path.join(sv.AIDIR, name + "_filled.png")
    _normalize_filled_image(raw, filled_path, entry["kit_w"], entry["kit_h"])
    return filled_path, entry


def main():
    ap = argparse.ArgumentParser(description="Build or generate SpanVideo AI-fill backdrops.")
    ap.add_argument("--only", help="Process only this wallpaper base name")
    ap.add_argument("--generate", action="store_true", help="Call configured BYOK API to generate _filled.png")
    ap.add_argument("--provider", choices=["gemini", "openai"], help="Override configured AI provider")
    ap.add_argument("--model", help="Override configured AI model")
    a = ap.parse_args()

    fr = _load_framing()
    names = [a.only] if a.only else [
        k for k, v in fr.items() if not k.startswith("_") and v.get("fill") == "ai"
    ]
    if not names:
        print("No wallpapers with fill='ai' in framing.json.")
        return

    for name in names:
        if a.generate:
            out, entry = generate_ai_backdrop(name, provider=a.provider, model=a.model)
            print("generated", out, f"{entry['kit_w']}x{entry['kit_h']}")
        else:
            out, entry, _ = build_template(name)
            print("made", out, f"{entry['kit_w']}x{entry['kit_h']}")


if __name__ == "__main__":
    main()
