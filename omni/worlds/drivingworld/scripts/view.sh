#!/usr/bin/env bash
#serve experiments/ on 127.0.0.1:5331 (the map page is at /world/map2d/); forward the port to view it
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
dir="${CALIFORNIAWORLD_EXPERIMENTS:-$here/experiments}"
port="${CALIFORNIAWORLD_VIEW_PORT:-5331}"
py="${PY:-python3}"
echo "California World viewer: http://127.0.0.1:$port/world/map2d/"
exec $py -m http.server --bind 127.0.0.1 "$port" --directory "$dir"
