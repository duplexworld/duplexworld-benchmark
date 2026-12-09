#!/usr/bin/env bash
# a set of live MinecraftWorld calls, PAR at a time (billed). A task already recorded under
# the same call name (its outcome.json exists) is skipped, so a stopped set can be restarted.
#bash scripts/run_set.sh ../../tasks/minecraft.txt <run> 5
# SETS adds settings to every call (SETS="--set video=false --set zoom=false" is the blind ablation). With VIDEO_DIR set, each finished call's video (page/call.mp4) is also copied to $VIDEO_DIR/<task>.mp4.
set -uo pipefail
cd "$(dirname "$0")/.."
LIST="$1"; NAME="$2"; PAR="${3:-4}"
mkdir -p experiments/logs/"$NAME"
run_one() {
  local id="$1"
  if ls experiments/scenarios/"$id"/*/"$NAME"/record/outcome.json >/dev/null 2>&1; then echo "skip $id"; return; fi
  echo "start $id $(date +%T)"
  scripts/run_call.sh "$id" --live --name "$NAME" ${SETS:-} > experiments/logs/"$NAME"/"$id".log 2>&1; local rc=$?
  if [ -n "${VIDEO_DIR:-}" ]; then
    for v in experiments/scenarios/"$id"/*/"$NAME"/page/call.mp4; do [ -f "$v" ] && mkdir -p "$VIDEO_DIR" && cp "$v" "$VIDEO_DIR/$id.mp4"; done
  fi
  echo "done  $id $(date +%T) rc=$rc $(grep -h '^{' experiments/logs/"$NAME"/"$id".log | tail -1 | cut -c1-200)"
}
export -f run_one; export NAME VIDEO_DIR="${VIDEO_DIR:-}" SETS="${SETS:-}"
grep -v '^\s*#' "$LIST" | grep -v '^\s*$' | xargs -P "$PAR" -I{} bash -c 'run_one {}'
