#!/usr/bin/env bash
# Stop the Fish Drama 3 server started by serve.sh (SIGTERM to its own pid only).
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
P=$DWO_ROOT/baselines/fish_drama3/serve.pid
[ -f "$P" ] && kill -TERM "$(cat "$P")" && echo "sent SIGTERM to $(cat "$P")"
