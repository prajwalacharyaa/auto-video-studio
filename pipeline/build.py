#!/usr/bin/env python3
"""Turn a video spec (videos/*.yml) into a finished mp4.

Deterministic, no AI at runtime: the text is written by a human (helped offline),
and this only does text-to-speech, caption timing, and ffmpeg composition.

Runs in GitHub Actions, never on the small server. Steps per segment:
  1. edge-tts      -> narration mp3 (free Microsoft neural voice)
  2. faster-whisper -> word timestamps for the narration (so captions line up)
  3. ffmpeg        -> background + burned captions + narration = one clip
Then all clips are concatenated into out/<name>.mp4.
"""
import argparse
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml
from faster_whisper import WhisperModel

ROOT = Path(__file__).resolve().parent.parent
SIZES = {"short": (1080, 1920), "wide": (1920, 1080)}
BG = "0x0b1020"  # near-black navy
FPS = 30  # int for frame math; run() stringifies it for ffmpeg args


def kenburns(w, h, frames, zoom_in=True):
    """Smooth, flicker-free slow zoom over a still.

    The "shaking/flickering" on thick-outline art is edge-crawl: as the image
    scales, hard edges alias frame to frame. Killing it needs heavy
    anti-aliasing, measured on these images (temporal-flicker metric, static
    floor ~0.015): the old 2x+lanczos scored ~0.78; this scores ~0.21.

    Recipe: pre-scale the source to 6x with lanczos, do the centred zoom there
    (so zoompan's whole-pixel rounding is sub-px at output), render the move at
    2x, then downscale to target with the AREA filter (a proper low-pass, which
    lanczos is not). The zoom is gentle and eased off the output frame `on`.

    6x is the measured floor: 8x scored ~0.21 on the flicker metric, 6x ~0.23
    (still smooth), the old 2x+lanczos a bad ~0.78. 6x cuts ~45% of the per-
    frame pixels vs 8x, which roughly halves render time on a 2-core runner.
    The leading `format=yuv420p` converts the JPEG's full-range yuvj420p right
    after decode, which also silences swscaler's "deprecated pixel format" spam."""
    bw, bh = w * 6, h * 6                       # big source: sub-pixel rounding
    sw, sh = w * 2, h * 2                       # render the move at 2x, then AA
    z = ("min(1.0+0.00035*on,1.065)" if zoom_in
         else "max(1.065-0.00035*on,1.0)")
    return (
        f"format=yuv420p,"
        f"scale={bw}:{bh}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={bw}:{bh},"
        f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={sw}x{sh}:fps={FPS},"
        f"scale={w}:{h}:flags=area"
    )

# How to *say* things the voice mangles. Acronyms become spaced letters so it
# spells them ("A P I") instead of reading punctuation. Extend per-video with a
# `pronounce:` map in the spec (e.g. to fix how a name is said).
# NB: no periods — this voice reads "." aloud as "dot". Spaced capitals get
# spelled as letters. These are best-guess defaults; hear a render and tune.
DEFAULT_PRONOUNCE = {
    "AI": "A I",  "API": "A P I",  "FastAPI": "Fast A P I",
    "CPU": "C P U", "GB": "gigabytes", "URL": "U R L", "OS": "O S",
}

def run(cmd):
    subprocess.run([str(c) for c in cmd], check=True)


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def ts(t):
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}".replace(".", ",")


def caption_lines(words, offset=0.0, max_words=4):
    """Group whisper words into short caption lines as (start, end, text),
    shifted by `offset` seconds (so a segment's captions land at the right
    place in the full video)."""
    groups, chunk = [], []
    for w in words:
        chunk.append(w)
        if len(chunk) >= max_words or w.word.strip().endswith((".", "!", "?", ",")):
            groups.append(chunk)
            chunk = []
    if chunk:
        groups.append(chunk)
    out = []
    for g in groups:
        text = "".join(w.word for w in g).strip()
        if text:
            out.append((g[0].start + offset, g[-1].end + offset, text))
    return out


def write_srt_file(lines, out):
    """Write a .srt from a list of (start, end, text) — for YouTube upload."""
    with open(out, "w") as f:
        for i, (start, end, text) in enumerate(lines, 1):
            f.write(f"{i}\n{ts(start)} --> {ts(end)}\n{text}\n\n")


def say_text(text, pronounce):
    """Normalize whitespace and apply whole-word pronunciation fixes."""
    text = " ".join(text.split())
    for word, spoken in pronounce.items():
        text = re.sub(rf"\b{re.escape(word)}\b", spoken, text)
    return text


def gemini_tts(text, out, voice_name, rate, style, tries=6):
    """Gemini TTS (e.g. voice 'Gacrux'). Needs GEMINI_API_KEY (GitHub secret).
    Returns 24 kHz mono PCM -> mp3 via ffmpeg; `rate` like "+6%" becomes atempo.
    The key goes in a header, never in the URL, so it can't leak into logs."""
    import base64
    import requests
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("voice is gemini:* but GEMINI_API_KEY is not set")
    model = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = f"{style}: {text}" if style else text
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}}}}
    m = re.match(r"^([+-]?\d+)%$", str(rate or "").strip())
    tempo = 1 + int(m.group(1)) / 100 if m else 1.0
    # Per-line cache: a rerun (or a retry after a quota error) never re-spends
    # quota on a line that already succeeded. Key covers everything that changes the audio.
    import hashlib
    ck = hashlib.sha1(f"{model}|{voice_name}|{tempo:.3f}|{prompt}".encode()).hexdigest()
    cache = ROOT / ".ttscache" / f"{ck}.mp3"
    if cache.exists() and cache.stat().st_size > 0:
        shutil.copyfile(cache, out)
        print("  (gemini-tts: cached line)")
        return
    last = ""
    for attempt in range(1, tries + 1):
        try:
            r = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=120)
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                pcm = base64.b64decode(next(x["inlineData"]["data"] for x in parts if "inlineData" in x))
                if pcm:
                    af = f"atempo={tempo:.3f}" if abs(tempo - 1) > 0.005 else "anull"
                    p = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", "24000",
                                        "-ac", "1", "-i", "-", "-af", af, "-b:a", "128k", str(out)],
                                       input=pcm, capture_output=True)
                    if p.returncode == 0 and os.path.getsize(out) > 0:
                        cache.parent.mkdir(exist_ok=True)
                        shutil.copyfile(out, cache)
                        return
                    last = p.stderr.decode()[-200:]
            else:
                last = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:   # network / odd response shape
            last = f"{type(e).__name__}: {e}"
        print(f"  (gemini-tts attempt {attempt}/{tries} failed: {last}; retrying)")
        time.sleep(min(8 * attempt, 40))     # free tier is rate limited
    raise RuntimeError(f"gemini-tts failed after {tries} attempts: {last}")


def tts(text, out, voice, rate, pitch, tries=8, style=""):
    if str(voice).startswith("gemini:"):
        return gemini_tts(text, out, str(voice).split(":", 1)[1], rate, style)
    # --rate=/--pitch= joined with '=' so a leading '-' (e.g. -3Hz) isn't parsed
    # as another option by edge-tts's argparse.
    #
    # edge-tts talks to Azure's public endpoint, which intermittently drops the
    # connection or returns no audio (exit 1, or exit 0 with an empty file).
    # One hiccup must not kill a whole render, so retry with backoff and treat
    # an empty output as failure.
    cmd = ["edge-tts", "--voice", voice, f"--rate={rate}", f"--pitch={pitch}",
           "--text", text, "--write-media", out]
    # Lines that already succeeded (this or an earlier run) are reused from the
    # cache, so a flaky run only re-asks for what is missing.
    import hashlib
    ck = hashlib.sha1(f"edge|{voice}|{rate}|{pitch}|{text}".encode()).hexdigest()
    cache = ROOT / ".ttscache" / f"{ck}.mp3"
    if cache.exists() and cache.stat().st_size > 0:
        shutil.copyfile(cache, out)
        print("  (edge-tts: cached line)")
        return
    last = ""
    for attempt in range(1, tries + 1):
        try:
            if os.path.exists(out):
                os.remove(out)
        except OSError:
            pass
        time.sleep(1.5)        # the endpoint answers "no audio" to rapid-fire requests
        p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
        if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            cache.parent.mkdir(exist_ok=True)
            shutil.copyfile(out, cache)
            return
        last = (p.stderr or p.stdout or f"exit {p.returncode}").strip().splitlines()[-1:] or [""]
        last = last[0]
        print(f"  (edge-tts attempt {attempt}/{tries} failed: {last}; retrying)")
        time.sleep(min(6 * attempt, 30))     # failures cluster; waiting ~20s cleared them in testing
    raise RuntimeError(f"edge-tts failed after {tries} attempts: {last}")


def mix_sfx(narration, sfx_list, work, idx):
    """Mix per-segment sound effects over the narration.

    Spec: each segment may carry `sfx: [{file, at, gain}, ...]` where `at` is
    seconds into the segment and `gain` scales volume (1.0 = as-is). Missing
    files are skipped with a note, so a render still works before every sound
    is in place. The mix is clipped to the narration length (duration=first),
    and normalize=0 keeps the voice at full level."""
    items = []
    for s in (sfx_list or []):
        p = ROOT / s["file"]
        if p.exists():
            items.append((p, float(s.get("at", 0)), float(s.get("gain", 1.0))))
        else:
            print(f"  (sfx missing, skipped: {s['file']})")
    if not items:
        return narration
    inputs = ["-i", str(narration)]
    for p, _, _ in items:
        inputs += ["-i", str(p)]
    parts, labels = [], ["[0:a]"]
    for i, (_, at, gain) in enumerate(items, start=1):
        ms = int(at * 1000)
        parts.append(f"[{i}:a]adelay={ms}|{ms},volume={gain}[s{i}]")
        labels.append(f"[s{i}]")
    fc = ";".join(parts) + ";" + "".join(labels) + \
        f"amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.97[a]"
    out = work / f"mix{idx}.m4a"
    run(["ffmpeg", "-y", *inputs, "-filter_complex", fc,
         "-map", "[a]", "-c:a", "aac", "-b:a", "160k", out])
    return out


IMG_SUF = (".jpg", ".jpeg", ".png", ".webp")


def visual_source(vpath, w, h, sub_idx, frames):
    """(ffmpeg input args, filter) for one visual: still -> Ken Burns,
    video clip -> cover the frame, None -> clean dark background."""
    if vpath and vpath.suffix.lower() in IMG_SUF:
        return (["-loop", "1", "-i", str(vpath)],
                kenburns(w, h, frames, zoom_in=(sub_idx % 2 == 0)))
    if vpath:
        return (["-stream_loop", "-1", "-i", str(vpath)],
                f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},fps={FPS}")
    return (["-f", "lavfi", "-i", f"color=c={BG}:s={w}x{h}:r={FPS}"],
            f"scale={w}:{h}")


def resolve_visuals(seg):
    """Normalize a segment's `visual` to a list of (path|None, secs|None).

    `visual` may be a single path (as before) or a LIST to cut between within
    the one narration line (the explainer/doodle look: scene still, then an
    annotated insert, etc). List items are a path string, or {img, secs} to pin
    how long that insert holds. Missing files are dropped with a note, so you
    can add inserts a few at a time and the main scene just fills the gap."""
    raw = seg.get("visual")
    if raw is None:
        return [(None, None)]
    if isinstance(raw, (str, dict)):
        raw = [raw]
    items = []
    for it in raw:
        if isinstance(it, dict):
            p, secs = (it.get("img") or it.get("file")), it.get("secs")
        else:
            p, secs = it, None
        if p:
            vp = ROOT / p
            if not vp.exists():
                print(f"  (visual missing, skipped: {p})")
                continue
            items.append((vp, secs))
        else:
            items.append((None, secs))
    return items or [(None, None)]


def split_durations(items, dur):
    """Spread `dur` across visuals: honour any pinned `secs`, split the rest
    evenly, then scale so the parts sum to exactly the segment length."""
    out = [float(s) if s else 0.0 for _, s in items]
    free = [i for i, (_, s) in enumerate(items) if not s]
    rem = max(dur - sum(out), 0.0)
    if free:
        for i in free:
            out[i] = rem / len(free)
    total = sum(out)
    if total <= 0:
        return [dur] + [0.0] * (len(items) - 1)
    return [o * dur / total for o in out]


def mix_transitions(narration, cut_times, work, idx, tfile, vol):
    """Lay a soft transition sound at each picture-change time (`cut_times`,
    seconds into the segment). Very low volume so it never covers the voice."""
    p = ROOT / tfile
    cut_times = [t for t in cut_times if t is not None]
    if not p.exists() or not cut_times:
        return narration
    inputs = ["-i", str(narration)]
    parts, labels = [], ["[0:a]"]
    for k, t in enumerate(cut_times, start=1):
        inputs += ["-i", str(p)]
        ms = int(max(t, 0) * 1000)
        parts.append(f"[{k}:a]adelay={ms}|{ms},volume={vol}[t{k}]")
        labels.append(f"[t{k}]")
    fc = ";".join(parts) + ";" + "".join(labels) + \
        f"amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.97[a]"
    out = work / f"trn{idx}.m4a"
    run(["ffmpeg", "-y", *inputs, "-filter_complex", fc,
         "-map", "[a]", "-c:a", "aac", "-b:a", "160k", out])
    return out


def make_clip(seg, idx, work, model, voice, rate, pitch, size, pronounce, trans=None, tts_style=""):
    w, h = size
    audio = work / f"a{idx}.mp3"
    tts(say_text(seg["say"], pronounce), audio, seg.get("voice", voice),
        seg.get("rate", rate), seg.get("pitch", pitch), style=seg.get("tts_style", tts_style))
    if seg.get("scene"):                  # coded scene -> a still, then the normal pipeline
        from scenes import render_scene   # (pipeline/ is on sys.path when run as a script)
        sp = work / f"scene{idx}.jpg"
        render_scene(seg["scene"], sp, size)
        seg = {**seg, "visual": str(sp)}
    dur = duration(audio)

    segments, _ = model.transcribe(str(audio), word_timestamps=True)
    words = [word for s in segments for word in (s.words or [])]
    lines = caption_lines(words)          # (start, end, text), offset added in main()

    # narration is clean; now layer any sound effects
    audio = mix_sfx(audio, seg.get("sfx"), work, idx)

    # No burned-in captions (the owner uploads the .srt to YouTube separately).
    items = resolve_visuals(seg)
    out = work / f"clip{idx}.mp4"
    tf = (trans or {}).get("file")
    tv = (trans or {}).get("vol", 0.18)

    if len(items) == 1:
        if tf:
            audio = mix_transitions(audio, [0.0], work, idx, tf, tv)
        vin, src = visual_source(items[0][0], w, h, idx, int(dur * FPS) + 1)
        run(["ffmpeg", "-y", *vin, "-i", audio, "-t", f"{dur:.3f}",
             "-vf", src, "-r", FPS,
             "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-shortest", out])
        return out, dur, lines

    # multiple visuals: build a silent track that cuts between them, then just
    # add the single narration (video copied, no re-encode).
    durs = split_durations(items, dur)
    if tf:
        cut, acc = [], 0.0
        for d in durs:
            if d > 0.05:
                cut.append(acc)
            acc += d
        audio = mix_transitions(audio, cut, work, idx, tf, tv)
    parts = []
    for j, (vp, _) in enumerate(items):
        d = durs[j]
        if d <= 0.05:
            continue
        vin, src = visual_source(vp, w, h, idx + j, int(d * FPS) + 1)
        sp = work / f"v{idx}_{j}.mp4"
        run(["ffmpeg", "-y", *vin, "-t", f"{d:.3f}", "-vf", src, "-an",
             "-r", FPS, "-c:v", "libx264", "-preset", "medium",
             "-crf", "18", "-pix_fmt", "yuv420p", sp])
        parts.append(sp)
    listf = work / f"vlist{idx}.txt"
    listf.write_text("".join(f"file '{p}'\n" for p in parts))
    track = work / f"vtrack{idx}.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listf,
         "-c", "copy", track])
    run(["ffmpeg", "-y", "-i", track, "-i", audio, "-t", f"{dur:.3f}",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", out])
    return out, dur, lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", help="path to a videos/*.yml spec")
    ap.add_argument("--model", default="small.en", help="faster-whisper model")
    ap.add_argument("--out", default=str(ROOT / "out"))
    args = ap.parse_args()

    spec = yaml.safe_load(Path(args.spec).read_text())
    if spec.get("cast"):                  # a spec's own coded-scene characters
        from scenes import add_cast
        add_cast(spec["cast"])
    size = SIZES[spec.get("format", "short")]
    voice = spec.get("voice", "en-GB-RyanNeural")
    rate = spec.get("rate", "+0%")
    pitch = spec.get("pitch", "+0Hz")
    pronounce = {**DEFAULT_PRONOUNCE, **(spec.get("pronounce") or {})}
    trans = {"file": spec.get("transition"),
             "vol": float(spec.get("transition_volume", 0.18))}

    model = WhisperModel(args.model, device="cpu", compute_type="int8")

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    name = Path(args.spec).stem

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        clips, srt_lines, offset = [], [], 0.0
        for i, seg in enumerate(spec["segments"]):
            clip, dur, lines = make_clip(seg, i, work, model, voice, rate,
                                         pitch, size, pronounce, trans,
                                         tts_style=spec.get("tts_style", ""))
            clips.append(clip)
            for start, end, text in lines:              # shift into full-video time
                srt_lines.append((start + offset, end + offset, text))
            offset += dur
        # captions for YouTube (upload this .srt; it is NOT burned into the video)
        write_srt_file(srt_lines, outdir / f"{name}.srt")
        listfile = work / "concat.txt"
        listfile.write_text("".join(f"file '{c}'\n" for c in clips))
        final = outdir / f"{name}.mp4"

        music = spec.get("music")
        mpath = ROOT / music if music else None
        if mpath and mpath.exists():
            joined = work / "joined.mp4"
            run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listfile,
                 "-c", "copy", joined])
            # mix the track in quietly under the narration; stop at video end
            vol = spec.get("music_volume", 0.12)
            run(["ffmpeg", "-y", "-i", joined, "-stream_loop", "-1", "-i", mpath,
                 "-filter_complex",
                 f"[1:a]volume={vol}[m];[0:a][m]amix=inputs=2:duration=first:"
                 "dropout_transition=0,alimiter=limit=0.97[a]",
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                 "-c:a", "aac", "-b:a", "128k", "-shortest", final])
        else:
            run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listfile,
                 "-c", "copy", final])

        # Burn captions into the video (Shorts are watched muted). Defaults ON
        # for the vertical `short` format, OFF for wide (wide uploads the .srt
        # to YouTube instead). Override per-spec with `burn_captions` and style
        # with `caption_style` (libass force_style).
        burn = spec.get("burn_captions", spec.get("format", "short") == "short")
        srt = outdir / f"{name}.srt"
        if burn and srt.exists():
            style = spec.get("caption_style",
                             "FontName=DejaVu Sans,Fontsize=18,Bold=1,"
                             "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                             "BorderStyle=1,Outline=3,Shadow=1,Alignment=2,MarginV=320")
            capped = outdir / f"{name}.capped.mp4"
            run(["ffmpeg", "-y", "-i", final,
                 "-vf", f"subtitles={srt}:force_style='{style}'",
                 "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
                 "-c:a", "copy", capped])
            os.replace(capped, final)

    print(f"\nRendered: {final}")
    print(f"Captions: {outdir / f'{name}.srt'}  (burned in: {burn})")


if __name__ == "__main__":
    main()
