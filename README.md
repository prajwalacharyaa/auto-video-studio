# Auto Video Studio

An automated short-video generation and posting platform. A video is written as
data (a YAML spec); GitHub Actions turns it into a finished, captioned, mixed
mp4 and can upload it to YouTube as a private draft for a human to review.

- **Script as data.** One spec = the whole video: spoken lines, voices, scenes
  or images, music, captions, YouTube title and tags.
- **Deterministic rendering, no AI at runtime.** Text-to-speech (edge-tts),
  word timings (faster-whisper), coded scenes (Pillow), sound effects
  synthesised in code, composition with ffmpeg.
- **Renders in CI, not on your machine.** A small server only edits specs and
  pushes; GitHub's runners do the heavy work.
- **A human publishes.** Uploads go up as private drafts; the owner reviews and
  flips them public.

## Try it

Actions → **Render demo** → Run workflow. It renders
[`videos/demo-lighthouse.yml`](videos/demo-lighthouse.yml), a 30-second
vertical short drawn entirely in code, and attaches the mp4 to the run.

Locally (Python 3.12, ffmpeg on PATH):

```sh
pip install -r pipeline/requirements.txt
python pipeline/sound_lib.py
python pipeline/build.py videos/demo-lighthouse.yml   # -> out/demo-lighthouse.mp4
```

## Writing a video

Copy the demo spec and change `title`, `cast` and `segments`. Each segment is
one spoken line plus either a coded `scene:` (see `pipeline/scenes.py`) or a
`visual:` (an image, a list of images to cut between, or a clip). Per-segment
`voice`, `rate` and `pitch` give each character their own voice; `pronounce:`
fixes how the voice says names.

## Private content

The engine is public; real channel content does not have to be. The
**Render private job** workflow checks out a private content repository with a
read key, renders without printing the script to the public log, and hands back
the result encrypted with [age](https://age-encryption.org) so only the owner's
machines can open it. See [`docs/PRIVATE_CONTENT.md`](docs/PRIVATE_CONTENT.md).

## Publishing to YouTube

`pipeline/publish_youtube.py` uploads a rendered spec as a private draft (title,
description, tags, captions, thumbnail). One OAuth app; one refresh token per
channel (`YT_REFRESH_TOKEN`, or `YT_REFRESH_TOKEN_<LABEL>` for a spec with
`channel: <label>`). `pipeline/mint_refresh_token.py` creates a token, run on
your own computer. `pipeline/fetch_analytics.py` pulls per-video retention
numbers for the local dashboard in `uploader/`.

## Local tools

- `uploader/`: a small web page to pick a story, upload images and a
  thumbnail, read the script and press Automate (commit + push = render).
- `voicepicker/`: audition narrator voices with your own sentence.

Both bind to 127.0.0.1 only. Put them behind your own private network.

## Credits

Built on other people's open work; see [CREDITS.md](CREDITS.md). Code is MIT
licensed ([LICENSE](LICENSE)).
