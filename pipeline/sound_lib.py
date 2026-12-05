#!/usr/bin/env python3
"""Procedurally synthesise the sound library with ffmpeg — no downloads, 100%
royalty-free. Runs in CI before build.py so assets/music + assets/sfx exist at
render time (the files are NOT committed; they are regenerated every render).

Everything is stylised synth, which suits the stickman cartoon look. Swap any
file for a real royalty-free track later and build.py will just use it.

Outputs (referenced by the video specs):
  assets/music/tension.mp3   dark A-minor drone bed (loopable)
  assets/sfx/boom.mp3                deep impact for shocks
  assets/sfx/whoosh.mp3              transition / text-card swipe
  assets/sfx/riser.mp3              rising tension into a reveal
  assets/sfx/heartbeat.mp3           ECG monitor beeps (coma)
  assets/sfx/flatline.mp3            ECG flatline tone (death)
  assets/sfx/thunder.mp3             low rumble / storm
  assets/sfx/crowd.mp3               protest / angry-crowd murmur
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUSIC = ROOT / "assets" / "music"
SFX = ROOT / "assets" / "sfx"

LIM = "alimiter=limit=0.9"

# name -> (list of lavfi source strings, single-input filter `af` OR multi `fc`)
JOBS = {
    MUSIC / "tension.mp3": (
        ["sine=f=55:d=60", "sine=f=110:d=60", "sine=f=130.81:d=60", "sine=f=164.81:d=60"],
        ("fc", "[0][1][2][3]amix=inputs=4:normalize=1,tremolo=f=0.15:d=0.35,"
               f"lowpass=f=600,aecho=0.9:0.85:900:0.35,volume=1.3,{LIM}")),
    # Subtle scene-change transitions — the default edit style. Kept soft and
    # short so they sit well under the narration without ever covering it.
    SFX / "swish.mp3": (
        ["anoisesrc=d=0.3:c=pink:a=0.3"],
        ("af", "highpass=f=800,lowpass=f=6000,afade=t=in:st=0:d=0.05,"
               "afade=t=out:st=0.08:d=0.2,volume=0.8,alimiter=limit=0.6")),
    SFX / "click.mp3": (
        ["anoisesrc=d=0.05:c=white:a=0.5"],
        ("af", "highpass=f=1500,afade=t=out:st=0:d=0.05,volume=0.6,"
               "alimiter=limit=0.5")),
    SFX / "boom.mp3": (
        ["sine=f=60:d=1.4", "anoisesrc=d=0.3:c=pink:a=0.6"],
        ("fc", "[0]volume=2.2,afade=t=out:st=0.12:d=1.28[t];"
               "[1]highpass=f=150,lowpass=f=2000,afade=t=out:st=0:d=0.3[n];"
               f"[t][n]amix=inputs=2:normalize=0,aecho=0.8:0.6:60:0.25,{LIM}")),
    SFX / "whoosh.mp3": (
        ["anoisesrc=d=0.7:c=pink:a=0.6"],
        ("af", "bandpass=f=1500:width_type=h:w=1200,afade=t=in:st=0:d=0.3,"
               f"afade=t=out:st=0.35:d=0.35,volume=2.0,{LIM}")),
    SFX / "riser.mp3": (
        ["aevalsrc=exprs='sin(2*PI*(150+120*t)*t)':d=2.6"],
        ("af", "volume='0.1+0.9*t/2.6':eval=frame,highpass=f=120,"
               f"afade=t=out:st=2.4:d=0.2,{LIM}")),
    SFX / "heartbeat.mp3": (
        # ffmpeg's expression eval has no '<' operator — use lt(); commas inside
        # the expression are escaped so aevalsrc doesn't read them as options.
        [r"aevalsrc=exprs='sin(2*PI*1000*t)*lt(mod(t\,0.9)\,0.12)':d=8"],
        ("af", f"volume=0.6,{LIM}")),
    SFX / "flatline.mp3": (
        ["sine=f=1000:d=4"],
        ("af", f"volume=0.5,afade=t=in:st=0:d=0.05,afade=t=out:st=3.8:d=0.2,{LIM}")),
    SFX / "thunder.mp3": (
        ["anoisesrc=d=2.5:c=brown:a=0.9"],
        ("af", "lowpass=f=300,afade=t=in:st=0:d=0.8,afade=t=out:st=1.2:d=1.3,"
               f"aecho=0.9:0.8:200:0.4,volume=2.0,{LIM}")),
    SFX / "crowd.mp3": (
        ["anoisesrc=d=3:c=pink:a=0.6"],
        ("af", "bandpass=f=700:width_type=h:w=800,tremolo=f=7:d=0.5,"
               "afade=t=in:st=0:d=0.5,afade=t=out:st=2.4:d=0.6,"
               f"volume=1.6,{LIM}")),
}


def gen(out, inputs, mode, flt):
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for src in inputs:
        cmd += ["-f", "lavfi", "-i", src]
    cmd += (["-filter_complex", flt] if mode == "fc" else ["-af", flt])
    cmd += ["-c:a", "libmp3lame", "-b:a", "160k", "-ar", "44100", str(out)]
    subprocess.run(cmd, check=True)
    print(f"  wrote {out.relative_to(ROOT)} ({out.stat().st_size//1024} KB)")


def main():
    print("Synthesising sound library...")
    for out, (inputs, (mode, flt)) in JOBS.items():
        gen(out, inputs, mode, flt)
    print("Sound library ready.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"ffmpeg failed: {e}")
