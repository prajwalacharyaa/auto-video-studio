# shorts3d: animated 3D story shorts

Flat 2D cartoon characters in a painted 3D world with ink outlines, lens blur, gliding cameras and synthesised
sound, rendered frame by frame with three.js inside [Remotion](https://www.remotion.dev).

Adapted from [mromidev/claude-animated-shorts](https://github.com/mromidev/claude-animated-shorts) (MIT, by Mr omi;
licence in `LICENSE.upstream`). `src/videos/bridge/` is that project's example short, kept as the starting template.

- One folder per video under `src/videos/<name>/` (story.ts = shots, cameras and timing; build.ts = the world;
  cast.ts / toon.ts = characters; the rest is look and post).
- `scripts/pick.sh <name>` chooses the video; `scripts/stills.mjs` renders look-check stills.
- `audio/` builds the sound design and music from an event table (Python, numpy + scipy).
- Workflow **3D preview stills** renders stills of a public example on GitHub's runners; private videos go
  through **Render private job** like everything else.

Remotion is free for individuals and small teams; larger companies need a Remotion company licence.
