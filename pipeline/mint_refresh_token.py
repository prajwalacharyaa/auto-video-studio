#!/usr/bin/env python3
"""Mint a YouTube refresh token with ALL scopes this project uses.

Run this on YOUR OWN computer (not the server) when a channel's refresh token
is missing a scope — e.g. the analytics fetch fails with `invalid_scope`. It
opens a browser, you pick the channel, and it prints a refresh token. Paste
that token into the matching GitHub Actions secret. The token is printed only
on your machine; it never goes through the server or chat.

Scopes granted (one token covers both publishing and analytics):
  youtube.force-ssl      videos.insert / captions.insert / thumbnails.set
  youtube.readonly       list the channel's uploads (analytics discovery)
  yt-analytics.readonly  reach + retention metrics

Prereqs on your machine:
  pip install google-auth-oauthlib
  export YT_CLIENT_ID=...        # same values as the GitHub secrets
  export YT_CLIENT_SECRET=...

Then:
  python pipeline/mint_refresh_token.py

Do it ONCE PER CHANNEL. At Google's "Choose an account / brand channel"
screen pick the channel you want the token for:
  - your main channel   -> GitHub secret  YT_REFRESH_TOKEN
  - any other channel   -> GitHub secret  YT_REFRESH_TOKEN_<LABEL>, and put
                           `channel: <label>` in that channel's video specs

Your OAuth client must be a "Desktop app" type (loopback redirect). If it is a
"Web application" client instead, run_local_server will fail — create a Desktop
client in the same Google Cloud project and use its id/secret here (the client
used for auth doesn't have to match the one stored elsewhere).
"""
import os
import sys

try:
    from google_auth_oauthlib.flow import InstalledAppFlow
except ImportError:
    sys.exit("Install the dep first:  pip install google-auth-oauthlib")

SCOPES = [
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def main():
    cid = os.environ.get("YT_CLIENT_ID")
    secret = os.environ.get("YT_CLIENT_SECRET")
    if not cid or not secret:
        sys.exit("Set YT_CLIENT_ID and YT_CLIENT_SECRET in your environment first.")

    client_config = {
        "installed": {
            "client_id": cid,
            "client_secret": secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }
    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    # access_type=offline + prompt=consent guarantees a refresh_token every run
    creds = flow.run_local_server(
        port=0, access_type="offline", prompt="consent",
        authorization_prompt_message="Opening a browser — sign in and PICK THE CHANNEL you want this token for.",
    )
    if not creds.refresh_token:
        sys.exit("No refresh token returned — re-run (it needs prompt=consent).")

    print("\n" + "=" * 64)
    print("REFRESH TOKEN (paste into the GitHub secret for THIS channel):\n")
    print(creds.refresh_token)
    print("=" * 64)
    print("\nGranted scopes:", " ".join(creds.scopes or SCOPES))
    print("main channel  -> secret YT_REFRESH_TOKEN")
    print("other channel -> secret YT_REFRESH_TOKEN_<LABEL>")


if __name__ == "__main__":
    main()
