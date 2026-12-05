#!/usr/bin/env python3
"""Local upload + automation server for Auto Video Studio.

The browser PUTs raw file bytes (no multipart — py3.14 removed `cgi`), so images
arrive at full quality. Binds 127.0.0.1 only: reach it through your own private
network or an authenticated reverse proxy, never straight from the internet.

Per-video flow: pick a story -> upload thumbnail / zip / images -> view the
Script -> Automate. Automate maps the uploaded Flow images onto scene slots
(using videos/<name>-imgmap.yml), copies them + the thumbnail into assets/,
commits with a [render <spec>] [publish] marker and pushes. GitHub Actions then
renders AND uploads a private YouTube draft. No GitHub token lives here; the
push uses the machine's own deploy key for the repo.
"""
import io
import json
import re
import shutil
import subprocess
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent          # repo root
UPLOADS = ROOT / "uploads"
VIDEOS = ROOT / "videos"
ASSETS = ROOT / "assets"
WEB = Path(__file__).resolve().parent / "index.html"
ANALYTICS_HTML = Path(__file__).resolve().parent / "analytics.html"
ANALYTICS_DATA = ROOT / "analytics" / "data.json"
HOST, PORT = "127.0.0.1", 8793
MAX = 60 * 1024 * 1024                                  # 60 MB per file
MAX_ZIP = 300 * 1024 * 1024                             # 300 MB per zip upload
MAX_FILES = 400                                         # per zip (anti zip-bomb)
MAX_TOTAL = 800 * 1024 * 1024                           # total extracted per zip
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
AUD_EXT = {".mp3", ".wav", ".m4a", ".ogg"}             # music beds + sound fx
OK_EXT = IMG_EXT | AUD_EXT | {".mp4", ".mov"}          # + Flow/Hailuo motion clips
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")     # story id allowlist
WPS = 2.63                                              # ~158 wpm at rate +5%, for script estimates

# sidecars/notes that live in videos/ but are not themselves renderable specs
NON_SPEC = ("-imgmap", "-storyboard", "-flow-prompts")


# ---------- path sanitising (uploads) --------------------------------------
def safe_rel(raw):
    p = urllib.parse.unquote(raw or "").strip().lstrip("/")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or ".." in parts or len(parts) > 4:
        return None
    clean = []
    for x in parts:
        x = re.sub(r"[^A-Za-z0-9._-]", "_", x).strip("_")
        if not x or x == ".":
            x = "file"
        clean.append(x)
    rel = "/".join(clean)
    if Path(rel).suffix.lower() not in OK_EXT:
        return None
    return rel


def safe_proj(raw):
    p = urllib.parse.unquote(raw or "").strip().lstrip("/")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if ".." in parts or len(parts) > 3:
        return None
    clean = [re.sub(r"[^A-Za-z0-9._-]", "_", x).strip("_") or "x" for x in parts]
    return "/".join(clean)


def safe_name(name):
    base = Path(name.replace("\\", "/")).name          # basename only -> no zip-slip
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("_")
    if not base or base.startswith(".") or Path(base).suffix.lower() not in OK_EXT:
        return None
    return base


def looks_like_image(data):
    return (data[:3] == b"\xff\xd8\xff"
            or data[:4] == b"\x89PNG"
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


# ---------- stories / specs ------------------------------------------------
def spec_path(name):
    return VIDEOS / f"{name}.yml"


def sidecar_path(name):
    return VIDEOS / f"{name}-imgmap.yml"


def is_story(name):
    return bool(NAME_RE.match(name)) and not any(name.endswith(s) for s in NON_SPEC) \
        and spec_path(name).exists() and sidecar_path(name).exists()


def list_stories():
    out = []
    if VIDEOS.exists():
        for f in sorted(VIDEOS.glob("*.yml")):
            name = f.stem
            if is_story(name):
                try:
                    spec = yaml.safe_load(f.read_text()) or {}
                except Exception:
                    spec = {}
                channel = spec.get("channel") or "main"
                out.append({"name": name, "title": spec.get("title", name),
                            "channel": str(channel).lower()})
    return out


def load_story(name):
    """Return (spec, sidecar) or raise ValueError for a bad/unknown name."""
    if not is_story(name):
        raise ValueError("unknown story")
    spec = yaml.safe_load(spec_path(name).read_text()) or {}
    side = yaml.safe_load(sidecar_path(name).read_text()) or {}
    return spec, side


def project_images(project):
    if not project:
        return []
    d = UPLOADS / project
    if not d.exists():
        return []
    return sorted(f.name for f in d.iterdir()
                  if f.is_file() and f.suffix.lower() in IMG_EXT)


def map_images(side):
    """Map uploaded images to slots using the sidecar substrings.
    Returns assigned{slot:filename}, missing[slots], unmatched[files]."""
    project = side.get("project", "")
    slots = side.get("slots", {}) or {}
    files = project_images(project)
    low = {f: f.lower() for f in files}
    assigned, used = {}, set()
    for slot, sub in slots.items():
        sub = str(sub).lower()
        hits = [f for f in files if sub in low[f] and f not in used]
        if hits:
            assigned[slot] = hits[0]
            used.add(hits[0])
    missing = [s for s in slots if s not in assigned]
    unmatched = [f for f in files if f not in used]
    return {"assigned": assigned, "missing": missing, "unmatched": unmatched,
            "total_slots": len(slots), "project": project}


def thumb_file(side):
    tid = side.get("thumbnail_id")
    if not tid:
        return None
    for ext in (".jpg", ".jpeg", ".png"):
        p = UPLOADS / "thumbnails" / f"{tid}{ext}"
        if p.exists():
            return p
    return None


def fmt_ts(sec):
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}"


def script_view(name):
    spec, _ = load_story(name)
    t = 0.0
    rows = []
    for i, seg in enumerate(spec.get("segments", []), start=1):
        say = seg.get("say", "")
        secs = max(len(say.split()) / WPS, 1.2) + 0.25
        vis = seg.get("visual", [])
        if isinstance(vis, str):
            vis = [vis]
        shots = []
        for v in vis:
            p = v.get("img") if isinstance(v, dict) else v
            if p:
                shots.append(Path(str(p)).stem)
        rows.append({"idx": i, "start": fmt_ts(t), "end": fmt_ts(t + secs),
                     "secs": round(secs, 1), "say": say, "shots": shots})
        t += secs
    return {"name": name, "title": spec.get("title", name),
            "total": fmt_ts(t), "rows": rows}


# ---------- automate -------------------------------------------------------
def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args],
                          check=True, capture_output=True, text=True)


def automate_preflight(name):
    spec, side = load_story(name)
    m = map_images(side)
    yt = spec.get("youtube") or {}
    return {
        "name": name,
        "title": yt.get("title") or spec.get("title", name),
        "project": m["project"],
        "matched": len(m["assigned"]),
        "total_slots": m["total_slots"],
        "missing": m["missing"],
        "unmatched": m["unmatched"],
        "thumbnail": bool(thumb_file(side)),
        "ready": len(m["assigned"]) > 0,
    }


def automate_run(name):
    spec, side = load_story(name)
    m = map_images(side)
    if not m["assigned"]:
        raise ValueError("no images matched — nothing to publish")
    project = m["project"]
    dst = ASSETS / project
    dst.mkdir(parents=True, exist_ok=True)
    placed = []
    for slot, fname in m["assigned"].items():
        shutil.copy2(UPLOADS / project / fname, dst / f"{slot}.jpg")
        placed.append(f"{project}/{slot}.jpg")
    tf = thumb_file(side)
    if tf:
        (ASSETS / "thumbnails").mkdir(parents=True, exist_ok=True)
        shutil.copy2(tf, ASSETS / "thumbnails" / f"{side['thumbnail_id']}.jpg")
        placed.append(f"thumbnails/{side['thumbnail_id']}.jpg")

    spec_rel = str(spec_path(name).relative_to(ROOT))
    git("add", "-A", str((ASSETS / project).relative_to(ROOT)),
        str((ASSETS / "thumbnails").relative_to(ROOT)))
    msg = (f"{name}: automate render + publish\n\n"
           f"Placed {len(m['assigned'])} images via {name}-imgmap.yml.\n"
           f"[render {spec_rel}] [publish]")
    git("commit", "-m", msg)
    head = git("rev-parse", "--short", "HEAD").stdout.strip()
    git("push", "origin", "main")
    return {"ok": True, "commit": head, "placed": len(placed),
            "matched": len(m["assigned"]), "missing": m["missing"]}


# ---------- http -----------------------------------------------------------
class H(BaseHTTPRequestHandler):
    def _send(self, code, body=b"", ctype="text/plain"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode(); ctype = "application/json"
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _q(self, u):
        return urllib.parse.parse_qs(u.query)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            self._send(200, WEB.read_bytes(), "text/html; charset=utf-8")
        elif u.path == "/analytics":
            self._send(200, ANALYTICS_HTML.read_bytes(), "text/html; charset=utf-8")
        elif u.path == "/analytics-data":
            # best-effort pull of the latest committed analytics, then serve it
            try:
                subprocess.run(["git", "-C", str(ROOT), "pull", "--ff-only"],
                               capture_output=True, timeout=25)
            except Exception:
                pass
            if ANALYTICS_DATA.exists():
                self._send(200, ANALYTICS_DATA.read_bytes(), "application/json")
            else:
                self._send(200, {"videos": [], "note": "No analytics yet — the daily "
                                 "job writes this once a video is public (or run the "
                                 "'Fetch analytics' workflow manually)."})
        elif u.path == "/stories":
            self._send(200, list_stories())
        elif u.path == "/story":
            name = (self._q(u).get("name") or [""])[0]
            try:
                spec, side = load_story(name)
            except ValueError:
                self._send(404, {"error": "unknown story"}); return
            m = map_images(side)
            self._send(200, {
                "name": name, "title": spec.get("title", name),
                "project": side.get("project", ""),
                "thumbnail_id": side.get("thumbnail_id"),
                "thumbnail": bool(thumb_file(side)),
                "images": project_images(side.get("project", "")),
                "matched": len(m["assigned"]), "total_slots": m["total_slots"],
            })
        elif u.path == "/script":
            name = (self._q(u).get("name") or [""])[0]
            try:
                self._send(200, script_view(name))
            except ValueError:
                self._send(404, {"error": "unknown story"})
        elif u.path == "/list":
            files = []
            if UPLOADS.exists():
                for f in sorted(UPLOADS.rglob("*")):
                    if f.is_file():
                        files.append({"path": str(f.relative_to(UPLOADS)),
                                      "size": f.stat().st_size})
            self._send(200, files)
        else:
            self._send(404, b"not found")

    def do_DELETE(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/delete":
            self._send(404, b"not found"); return
        rel = safe_rel((self._q(u).get("path") or [""])[0])
        if not rel:
            self._send(400, b"bad path"); return
        f = UPLOADS / rel
        if f.exists() and f.is_file():
            f.unlink()
            self._send(200, {"ok": True, "deleted": rel})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/automate":
            self._send(404, b"not found"); return
        q = self._q(u)
        name = (q.get("name") or [""])[0]
        confirm = (q.get("confirm") or ["0"])[0] == "1"
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n:
            self.rfile.read(n)                           # drain any body
        try:
            self._send(200, automate_run(name) if confirm else automate_preflight(name))
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except subprocess.CalledProcessError as e:
            self._send(500, {"error": "git failed",
                             "detail": (e.stderr or e.stdout or "")[-500:]})

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/upload-zip":
            self._handle_zip(u); return
        if u.path != "/upload":
            self._send(404, b"not found"); return
        rel = safe_rel((self._q(u).get("path") or [""])[0])
        if not rel:
            self._send(400, b"bad path or unsupported type"); return
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0 or n > MAX:
            self._send(413, b"empty or too large (max 60MB)"); return
        data = self.rfile.read(n)
        if Path(rel).suffix.lower() in IMG_EXT and not looks_like_image(data):
            self._send(415, b"not a valid image file"); return
        dst = UPLOADS / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        self._send(200, {"ok": True, "path": rel, "size": n})

    def _handle_zip(self, u):
        proj = safe_proj((self._q(u).get("path") or [""])[0])
        if proj is None:
            self._send(400, b"bad project folder"); return
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0 or n > MAX_ZIP:
            self._send(413, b"empty or zip too large (max 300MB)"); return
        raw = self.rfile.read(n)
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            self._send(400, b"not a valid .zip file"); return
        saved, skipped, total = [], [], 0
        destdir = UPLOADS / proj
        for info in zf.infolist():
            if info.is_dir():
                continue
            if len(saved) >= MAX_FILES:
                skipped.append("(file limit reached)"); break
            name = safe_name(info.filename)
            if not name:
                skipped.append(info.filename); continue
            if info.file_size > MAX or total + info.file_size > MAX_TOTAL:
                skipped.append(info.filename + " (too large)"); continue
            try:
                data = zf.read(info)
            except Exception:
                skipped.append(info.filename); continue
            if Path(name).suffix.lower() in IMG_EXT and not looks_like_image(data):
                skipped.append(name + " (not an image)"); continue
            destdir.mkdir(parents=True, exist_ok=True)
            (destdir / name).write_bytes(data)
            total += len(data); saved.append(f"{proj}/{name}")
        self._send(200, {"ok": True, "extracted": saved, "skipped": skipped})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    UPLOADS.mkdir(parents=True, exist_ok=True)
    print(f"Auto Video Studio uploader on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
