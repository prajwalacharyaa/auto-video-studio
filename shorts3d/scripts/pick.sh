#!/bin/bash
# pick.sh <video folder name under src/videos>: point src/current.ts at it
set -euo pipefail
n=${1:-bridge}; [[ $n =~ ^[a-z0-9_-]+$ ]] && [ -d "src/videos/$n" ] || { echo "no src/videos/$n"; exit 1; }
printf 'export { BridgeShort as Short } from "./videos/%s/Bridge";\nexport { TOTAL, FPS } from "./videos/%s/story";\n' "$n" "$n" > src/current.ts
echo "picked $n"
