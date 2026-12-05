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
