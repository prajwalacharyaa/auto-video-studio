#!/usr/bin/env python3
"""Upload a rendered video to YouTube as a PRIVATE draft, with captions + thumbnail.

Runs ONLY in GitHub Actions (same place as the render). Reads an OAuth refresh
token + client id/secret from env (GitHub secrets), so no credential ever
touches the server or this repo. The channel owner flips the draft to public
in YouTube Studio when they're happy with it.

Does three things:
  1. videos.insert   -> upload the mp4 (private draft)
  2. captions.insert -> attach out/<name>.srt as an English subtitle track
  3. thumbnails.set  -> set a custom thumbnail (if one is provided)

Metadata comes from the spec's optional `youtube:` block:

    youtube:
      title: "..."            # defaults to the spec `title:`
      description: |
        ...
      tags: [lighthouses, mystery]
      category: "27"          # YouTube categoryId, 27 = Education
      privacy: private        # public (default) | unlisted | private
      thumbnail: assets/thumbnails/h001.jpg   # optional; also auto-detected

All three calls need the youtube.force-ssl scope on the refresh token.

Usage: python pipeline/publish_youtube.py videos/demo-lighthouse.yml
"""
import os
import re
import sys
from pathlib import Path

import yaml
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent.parent
# force-ssl is the superset scope that covers videos.insert, captions.insert
# and thumbnails.set in one grant.
SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


def channel_of(spec, name):
    """Which channel this spec publishes to: the spec's `channel:` label, if any."""
    return str(spec.get("channel") or "").lower()


def token_env_for(channel):
    """One OAuth app, one refresh token per channel: `channel: foo` uses the
    secret YT_REFRESH_TOKEN_FOO; no label (or no such secret) uses YT_REFRESH_TOKEN."""
    named = "YT_REFRESH_TOKEN_" + re.sub(r"[^A-Z0-9]", "_", channel.upper()) if channel else ""
    return named if named and os.environ.get(named) else "YT_REFRESH_TOKEN"


def credentials(channel=""):
    token_env = token_env_for(channel)
    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", token_env)
               if not os.environ.get(k)]
    if missing:
        sys.exit("Missing secrets: " + ", ".join(missing))
    return Credentials(
        token=None,
        refresh_token=os.environ[token_env].strip(),
        client_id=os.environ["YT_CLIENT_ID"].strip(),
        client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )


def find_thumbnail(yt, name):
    """Thumbnail path from the spec, else auto-detect assets/thumbnails/<name>.*"""
    p = yt.get("thumbnail")
    if p:
        fp = ROOT / p
        return fp if fp.exists() else None
    for ext in (".jpg", ".jpeg", ".png"):
        fp = ROOT / "assets" / "thumbnails" / f"{name}{ext}"
        if fp.exists():
            return fp
    return None


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: publish_youtube.py <spec.yml>")
    spec_path = Path(sys.argv[1])
    spec = yaml.safe_load(spec_path.read_text())
    name = spec_path.stem

    mp4 = ROOT / "out" / f"{name}.mp4"
    if not mp4.exists():
        sys.exit(f"rendered video not found: {mp4} (run build.py first)")

    yt = spec.get("youtube") or {}
    privacy = str(yt.get("privacy", "public")).lower()
    if privacy not in ("private", "unlisted", "public"):
        privacy = "public"

    body = {
        "snippet": {
            "title": (yt.get("title") or spec.get("title") or name)[:100],
            "description": yt.get("description", ""),
            "tags": yt.get("tags", []),
            "categoryId": str(yt.get("category", "27")),
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    channel = channel_of(spec, name)
    print(f"Publishing to the '{channel or 'default'}' channel.")
    service = build("youtube", "v3", credentials=credentials(channel))

    # 1. upload the video (resumable) ----------------------------------------
    media = MediaFileUpload(str(mp4), chunksize=4 * 1024 * 1024, resumable=True,
                            mimetype="video/mp4")
    req = service.videos().insert(part="snippet,status", body=body, media_body=media)
    print(f"Uploading {mp4.name} ({mp4.stat().st_size/1e6:.1f} MB) as {privacy} draft...")
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status:
            print(f"  {int(status.progress() * 100)}%")
    vid = resp["id"]
    print(f"Video uploaded. videoId={vid}")

    # 2. attach captions from the .srt ----------------------------------------
    srt = ROOT / "out" / f"{name}.srt"
    if srt.exists():
        try:
            service.captions().insert(
                part="snippet",
                body={"snippet": {"videoId": vid, "language": "en",
                                  "name": "English", "isDraft": False}},
                media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
            ).execute()
            print("Captions attached (English).")
        except HttpError as e:
            print(f"  (caption upload failed, skipped: {e})")
    else:
        print("  (no .srt found, captions skipped)")

    # 3. set a custom thumbnail ------------------------------------------------
    thumb = find_thumbnail(yt, name)
    if thumb:
        try:
            mt = "image/png" if thumb.suffix.lower() == ".png" else "image/jpeg"
            service.thumbnails().set(
                videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype=mt),
            ).execute()
            print(f"Thumbnail set from {thumb.relative_to(ROOT)}.")
        except HttpError as e:
            print(f"  (thumbnail set failed, skipped: {e})")
    else:
        print("  (no thumbnail provided, skipped)")

    print(f"\nDone. Review the draft:")
    print(f"  https://studio.youtube.com/video/{vid}/edit")
    print(f"  https://youtu.be/{vid}")


if __name__ == "__main__":
    main()
