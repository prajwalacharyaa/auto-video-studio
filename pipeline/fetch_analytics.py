#!/usr/bin/env python3
"""Pull YouTube analytics for the channel's videos and write analytics/data.json.

Deterministic, no AI. Runs in GitHub Actions (same OAuth secrets as publish, plus
the read-only yt-analytics scope). Discovers videos via the Data API, queries the
Analytics API for reach + retention, applies plain diagnosis rules, and writes a
JSON the local dashboard (uploader/) renders.

Scopes needed on the refresh token:
  https://www.googleapis.com/auth/youtube.readonly        (or youtube.force-ssl)
  https://www.googleapis.com/auth/yt-analytics.readonly
"""
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "analytics" / "data.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]


# Which channels to pull: YT_REFRESH_TOKEN (label "main") plus every
# YT_REFRESH_TOKEN_<LABEL> secret that is set, one per channel.
CHANNELS = [("main", "YT_REFRESH_TOKEN")] + sorted(
    (k[len("YT_REFRESH_TOKEN_"):].lower(), k) for k in os.environ if k.startswith("YT_REFRESH_TOKEN_"))


def secret(name):
    """A GitHub secret, without the spaces or line breaks a paste can leave around it."""
    return (os.environ.get(name) or "").strip()


def check_secrets():
    """One safe line about the OAuth secrets (never their values) for the run log: catches a mismatched or badly
    pasted secret. The client id's start names the Google project; a normal secret starts GOCSPX- and is 35 long."""
    cid, sec = secret("YT_CLIENT_ID"), secret("YT_CLIENT_SECRET")
    raw = os.environ.get("YT_CLIENT_SECRET") or ""
    print(f"secrets: client id {cid.split('-')[0] or '(empty)'}-… "
          f"({'ok' if cid.endswith('.apps.googleusercontent.com') else 'NOT a web/desktop client id'}), "
          f"secret {len(sec)} chars, {'starts GOCSPX-' if sec.startswith('GOCSPX-') else 'does NOT start GOCSPX-'}"
          f"{', had spaces/newlines around it (trimmed)' if raw != sec else ''}", flush=True)


def creds(token_env):
    for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", token_env):
        if not secret(k):
            raise RuntimeError(f"missing secret {k}")
    return Credentials(
        token=None, refresh_token=secret(token_env),
        client_id=secret("YT_CLIENT_ID"), client_secret=secret("YT_CLIENT_SECRET"),
        token_uri="https://oauth2.googleapis.com/token", scopes=SCOPES)


def iso_seconds(dur):
    """PT4M42S -> 282 seconds."""
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def discover(yt):
    ch = yt.channels().list(part="contentDetails,snippet", mine=True).execute()
    if not ch.get("items"):
        return "", []
    me = ch["items"][0]
    up = me["contentDetails"]["relatedPlaylists"]["uploads"]
    vids, tok = [], None
    while True:
        pl = yt.playlistItems().list(part="contentDetails", playlistId=up,
                                     maxResults=50, pageToken=tok).execute()
        vids += [it["contentDetails"]["videoId"] for it in pl.get("items", [])]
        tok = pl.get("nextPageToken")
        if not tok:
            break
    out = []
    for i in range(0, len(vids), 50):
        vl = yt.videos().list(part="snippet,status,statistics,contentDetails",
                              id=",".join(vids[i:i + 50])).execute()
        for v in vl.get("items", []):
            out.append({
                "id": v["id"], "title": v["snippet"]["title"],
                "privacy": v["status"]["privacyStatus"],
                "publishedAt": v["snippet"]["publishedAt"][:10],
                "duration": iso_seconds(v["contentDetails"]["duration"]),
                "views_total": int(v.get("statistics", {}).get("viewCount", 0)),
            })
    return me["snippet"]["title"], out


def q(ya, vid, start, metrics, dimensions=None):
    try:
        kw = dict(ids="channel==MINE", startDate=start, endDate=date.today().isoformat(),
                  metrics=metrics, filters=f"video=={vid}")
        if dimensions:
            kw["dimensions"] = dimensions
        return ya.reports().query(**kw).execute()
    except HttpError as e:
        print(f"  (analytics query failed for {vid} [{metrics}]: {e})")
        return None


def diagnose(m):
    """Plain rules -> list of {level, code, msg}. No AI.

    NB: impressions / clickThroughRate are NOT available from the YouTube
    Analytics query API (they're Studio / Reporting-API only), so we judge
    reach by views and quality by retention. Read CTR off YouTube Studio if
    you need it.
    """
    f = []
    apv, early = m.get("avg_pct_viewed"), m.get("early_retention")
    views = m.get("views", m.get("views_total", 0)) or 0
    # Too few views to mean anything yet — don't cry "weak hook" on 15 views.
    if views < 100:
        f.append(("info", "LOW_SAMPLE", f"Only {views} views — too early to judge; keep publishing."))
        return f
    if early is not None and early < 70:
        f.append(("warn", "WEAK_HOOK", f"Only {early:.0f}% remain at 0:30 (<70%): the hook is losing people — tighten the first seconds."))
    if apv is not None and apv < 20:
        f.append(("warn", "DEAD_OPEN", f"Avg view only {apv:.0f}% — viewers leave almost immediately; check the first 10s for a slow intro / silence / render issue."))
    if m.get("dip_sec") is not None:
        f.append(("info", "MID_DROP", f"Biggest mid-video drop around {m['dip_sec']//60}:{m['dip_sec']%60:02d} — cut filler / add shots there."))
    if (apv is not None and apv >= 40) and views < 500:
        f.append(("info", "GOOD_LOW_REACH", "Good retention but low views: content works, reach is the limiter — bigger topics, Shorts, SEO titles, keep publishing."))
    if not f:
        f.append(("ok", "HEALTHY", "No red flags — within healthy ranges."))
    return f


def pull_channel(label, token_env):
    """Pull every video + its analytics for one channel. Returns (title, rows)."""
    c = creds(token_env)
    yt = build("youtube", "v3", credentials=c)
    ya = build("youtubeAnalytics", "v2", credentials=c)
    channel, vids = discover(yt)
    rows = []
    for v in vids:
        start = v["publishedAt"]
        m = {"views_total": v["views_total"]}
        core = q(ya, v["id"], start,
                 "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained")
        if core and core.get("rows"):
            r = core["rows"][0]
            m.update(views=r[0], minutes=r[1], avg_duration=r[2],
                     avg_pct_viewed=r[3], subs_gained=r[4])
        # NB: impressions / impressionClickThroughRate are NOT queryable via the
        # Analytics API (returns "Unknown identifier (impressions)") — they're
        # Studio / Reporting-API only. Read CTR off YouTube Studio manually.
        # retention curve (elapsedVideoTimeRatio 0..1 -> audienceWatchRatio)
        curve = q(ya, v["id"], start, "audienceWatchRatio", dimensions="elapsedVideoTimeRatio")
        pts = []
        if curve and curve.get("rows"):
            pts = [[float(a), float(b)] for a, b in curve["rows"]]
            pts.sort()
            if v["duration"] and pts:
                target = min(0.999, 30.0 / v["duration"])     # retention at ~0:30
                near = min(pts, key=lambda p: abs(p[0] - target))
                m["early_retention"] = near[1] * 100
                # biggest drop between consecutive samples after the first 10%
                body = [p for p in pts if p[0] >= 0.1]
                if len(body) > 2:
                    drops = [(body[i - 1][1] - body[i][1], body[i][0]) for i in range(1, len(body))]
                    worst = max(drops, key=lambda d: d[0])
                    if worst[0] > 0.03:
                        m["dip_sec"] = int(worst[1] * v["duration"])
        m["retention"] = pts
        m["flags"] = diagnose(m)
        rows.append({"channel": label, "channel_title": channel, **v, **m})
    return channel, rows


def main():
    check_secrets()
    rows, titles, pulled = [], {}, []
    for label, token_env in CHANNELS:
        if not os.environ.get(token_env):
            print(f"skip {label}: {token_env} not set")
            continue
        try:
            title, chan_rows = pull_channel(label, token_env)
        except Exception as e:                      # one channel failing (e.g. bad
            print(f"channel {label} failed: {e}")   # scope) must not sink the rest
            continue
        titles[label] = title
        rows += chan_rows
        pulled.append(label)
        print(f"  {label}: {len(chan_rows)} videos ({title})")
    if not pulled:
        sys.exit("No channels pulled — check YT_REFRESH_TOKEN / scope.")

    rows.sort(key=lambda r: r["publishedAt"], reverse=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "channel": " + ".join(titles.get(l, l) for l in pulled),
        "channels": titles,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "videos": rows,
    }, indent=2))
    print(f"wrote {OUT} — {len(rows)} videos across {len(pulled)} channel(s)")


if __name__ == "__main__":
    main()
# propagation retry 2026-10-28T14:28:56Z






# (touch to re-run analytics after enabling YouTube Analytics API)
