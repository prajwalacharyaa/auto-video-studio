# Rendering private content on public runners

The engine lives in this public repository; a channel's real videos (scripts,
art, thumbnails, analytics) can stay in a private repository. GitHub's runners
for public repositories do the rendering, and nothing about the video shows up
in public:

1. **The job.** The owner's machine pushes the `jobs` branch: `main` plus one
   commit adding `job.json` with a commit id from the private repo. That id is
   the only thing the public side sees.
2. **The content.** The workflow fetches exactly that commit with a read key
   (`CONTENT_KEY` secret = a deploy key on the private repo). The commit's
   message names the spec, `[render videos/<name>.yml]`, plus `[publish]` if it
   should go to YouTube.
3. **The render.** This repo's `pipeline/` renders it (files of the same name in
   the private repo's own `pipeline/` take precedence, so a channel can keep its tweaks). The log goes to a file,
   not the public log.
4. **The result.** mp4, captions and log are packed and encrypted with
   [age](https://age-encryption.org) to every public key in `keys/`, then
   attached to the `outputs` pre-release. Anyone can download the file; only
   the owner's private keys can open it. The newest six are kept.
5. **Publishing.** With `[publish]`, the workflow writes
   `publish-queue/<run>.json` into the private repo. A workflow there decrypts
   the result with its own key and uploads the YouTube draft, so YouTube tokens
   never touch this repository.

Settings this needs here: variable `CONTENT_REPO` (owner/name), secret
`CONTENT_KEY`. Workflows here only run on pushes by people with write access,
never on pull requests from forks, so the secret is never exposed to strangers.

## 3D shorts, split across machines

A 3D short (`shorts3d/`) renders far slower than the 2D pipeline, so it is split:

1. **The job.** Same as above, pushed to the `jobs3d` branch. The private commit's
   message names a project folder, `[render3d shorts3d/<name>]`, holding `src/`
   (scene code, installed as `shorts3d/src/videos/<name>`), `voice/` (voice.wav,
   words.json) and `audio/mix.py` (the soundtrack, built with `shorts3d/audio/`).
2. **The render.** `render3d-private.yml` runs 20 machines at once, each
   rendering an equal slice of the frames (`shorts3d/scripts/render-range.mjs`);
   one more machine mixes the sound. Public logs show only frame counts.
3. **The result.** Every slice, its log and the soundtrack are encrypted with age
   to `keys/` and attached to a pre-release `r3d-<run id>` (the newest three runs
   are kept). The owner's machine downloads them, decrypts, joins the slices
   without re-encoding and adds the sound.
