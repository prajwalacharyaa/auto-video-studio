#!/usr/bin/env python3
"""Pre-generate a spec's edge-tts voice lines into .ttscache (committed to git).

GitHub's runners get "NoAudioReceived" from Microsoft's voice endpoint far more
often than a normal machine does. Run this where the endpoint is reliable (the
server), commit .ttscache, and the CI render finds every line already cached
(build.py checks the cache before it calls the voice service).

    python pipeline/pretts.py videos/<spec>.yml     (needs `edge-tts` on PATH)
Uses build.py's own tts() so the cache keys match exactly. Gemini lines skipped.
"""
import sys
import types
from pathlib import Path

import yaml

sys.modules.setdefault("faster_whisper", types.SimpleNamespace(WhisperModel=None))  # build.py imports it; unused here
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

spec = yaml.safe_load(open(sys.argv[1]))
pron = spec.get("pronounce", {})
done = skipped = 0
for seg in spec["segments"]:
    voice = seg.get("voice", spec.get("voice", "en-GB-RyanNeural"))
    if str(voice).startswith("gemini:"):
        skipped += 1
        continue
    out = Path("/tmp") / "pretts-one.mp3"
    build.tts(build.say_text(seg["say"], pron), out, voice,
              seg.get("rate", spec.get("rate", "+0%")), seg.get("pitch", spec.get("pitch", "+0Hz")))
    done += 1
print(f"cached {done} lines ({skipped} gemini lines skipped)")
