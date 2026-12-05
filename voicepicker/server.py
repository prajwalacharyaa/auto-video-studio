#!/usr/bin/env python3
"""Local voice picker for Auto Video Studio.

Lets the owner audition edge-tts narrator voices (with the actual hard names
from the script) and pick one. Samples are synthesised on demand via the
edge-tts CLI from the project venv — a lightweight network call to Microsoft,
no local model — and cached as mp3. No external deps beyond the venv. Binds
127.0.0.1 only: reach it through your own private network.
"""
import hashlib
import json
import re
import subprocess
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # repo root
EDGE = ROOT / ".venv" / "bin" / "edge-tts"
CACHE = Path(__file__).resolve().parent / "cache"
WEB = Path(__file__).resolve().parent / "index.html"
HOST, PORT = "127.0.0.1", 8794
MAX_TEXT = 500

# Curated narrator candidates. The ★ voices are Microsoft's newer, smoothest
# "natural"/multilingual ones — best flow, least robotic pausing. en-IN voices
# often say South Asian names most faithfully.
VOICES = [
    {"id": "en-US-AndrewMultilingualNeural", "label": "★ Andrew — smooth, warm documentary", "tag": "US"},
    {"id": "en-US-BrianMultilingualNeural",  "label": "★ Brian — smooth, natural storyteller", "tag": "US"},
    {"id": "en-US-AvaMultilingualNeural",    "label": "★ Ava — smooth natural female",      "tag": "US"},
    {"id": "en-US-EmmaMultilingualNeural",   "label": "★ Emma — smooth natural female",     "tag": "US"},
    {"id": "en-US-AndrewNeural",       "label": "Andrew — US male, conversational",   "tag": "US"},
    {"id": "en-US-BrianNeural",        "label": "Brian — US male, warm",              "tag": "US"},
    {"id": "en-US-GuyNeural",          "label": "Guy — US male, documentary",         "tag": "US"},
    {"id": "en-US-ChristopherNeural",  "label": "Christopher — US male, deep",        "tag": "US"},
    {"id": "en-US-EricNeural",         "label": "Eric — US male, steady",             "tag": "US"},
    {"id": "en-US-RogerNeural",        "label": "Roger — US male, newsy",             "tag": "US"},
    {"id": "en-GB-RyanNeural",         "label": "Ryan — British male",                "tag": "UK"},
    {"id": "en-GB-ThomasNeural",       "label": "Thomas — British male, measured",    "tag": "UK"},
    {"id": "en-GB-SoniaNeural",        "label": "Sonia — British female",             "tag": "UK"},
    {"id": "en-IN-PrabhatNeural",      "label": "Prabhat — Indian English (best names)", "tag": "IN"},
    {"id": "en-IN-NeerjaNeural",       "label": "Neerja — Indian English female",     "tag": "IN"},
    {"id": "en-AU-WilliamNeural",      "label": "William — Australian male",          "tag": "AU"},
]
VOICE_IDS = {v["id"] for v in VOICES}
# A realistic multi-sentence sample (names + a dash + periods) so the flow and
# any robotic pausing between words is audible — not just one short line.
DEFAULT_TEXT = ("Just before dawn, the harbour bell rang three times. Nobody had "
                "rung it in forty years — and the lighthouse keeper swore he was "
                "asleep. So who climbed the tower in the dark? The answer was "
                "stranger than anyone guessed.")


def synth(voice, rate, pitch, text):
    """Return mp3 bytes for (voice, rate, pitch, text), cached on disk."""
    key = hashlib.sha256(f"{voice}|{rate}|{pitch}|{text}".encode()).hexdigest()[:24]
    out = CACHE / f"{key}.mp3"
    if out.exists() and out.stat().st_size > 0:
        return out.read_bytes()
    CACHE.mkdir(parents=True, exist_ok=True)
    # '=' form so a leading '-' (e.g. -3Hz) isn't parsed as another option
    cmd = [str(EDGE), "--voice", voice, f"--rate={rate}", f"--pitch={pitch}",
           "--text", text, "--write-media", str(out)]
    try:
        subprocess.run(cmd, check=True, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        if out.exists():
            out.unlink()
        return None
    return out.read_bytes() if out.exists() and out.stat().st_size > 0 else None


class H(BaseHTTPRequestHandler):
    def _send(self, code, body=b"", ctype="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            self._send(200, WEB.read_bytes(), "text/html; charset=utf-8")
        elif u.path == "/voices":
            self._send(200, json.dumps(VOICES).encode(), "application/json")
        elif u.path == "/tts":
            q = urllib.parse.parse_qs(u.query)
            voice = (q.get("voice") or [""])[0]
            rate = (q.get("rate") or ["+0%"])[0]
            pitch = (q.get("pitch") or ["+0Hz"])[0]
            text = (q.get("text") or [DEFAULT_TEXT])[0]
            if voice not in VOICE_IDS:
                self._send(400, b"unknown voice"); return
            if not re.fullmatch(r"[+-]\d{1,3}%", rate):
                self._send(400, b"bad rate"); return
            if not re.fullmatch(r"[+-]\d{1,3}Hz", pitch):
                self._send(400, b"bad pitch"); return
            text = text.strip()[:MAX_TEXT]
            if not text or not re.fullmatch(r"[\w\s.,!?;:'\"()\-–—]+", text):
                self._send(400, b"empty or unsupported characters in text"); return
            mp3 = synth(voice, rate, pitch, text)
            if mp3 is None:
                self._send(502, b"synthesis failed"); return
            self._send(200, mp3, "audio/mpeg")
        else:
            self._send(404, b"not found")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"Auto Video Studio voice picker on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
