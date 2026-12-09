#!/usr/bin/env bash
# Read config/paths.env once and create var/<name> for each location: a link when a path is set, else a folder.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
declare -A MAP=([CUW_ENV_DIR]=envs [CUW_VM_DIR]=vm [CUW_VM_IMAGE_DIR]=vm_images [CUW_RUNS_DIR]=runs
                [CUW_TMP_DIR]=tmp [CUW_MODELS_DIR]=models [CUW_HF_CACHE_DIR]=hf_cache [CUW_CACHE_DIR]=cache
                [HW_THOR_HOME_DIR]=homeworld_home)
declare -A SET=()
while IFS= read -r line; do
  line="${line%%#*}"; line="$(echo "$line" | xargs || true)"; [ -z "$line" ] && continue
  key="${line%%=*}"; val="${line#*=}"
  [ -n "${MAP[$key]:-}" ] && [ -n "$val" ] && SET[$key]="$val"
done < config/paths.env
mkdir -p var
for key in "${!MAP[@]}"; do
  dest="var/${MAP[$key]}"; val="${SET[$key]:-}"
  if [ -n "$val" ]; then
    mkdir -p "$val"
    if [ -e "$dest" ] && [ ! -L "$dest" ]; then echo "keep existing folder $dest"; continue; fi
    ln -sfn "$val" "$dest"; echo "$dest is a link to $val"
  else
    mkdir -p "$dest"; echo "$dest (folder)"
  fi
done
mkdir -p var/cuw var/keys var/docker var/external var/pages var/lab var/shared var/home var/homeworld var/locks
# Code paths are relative to the package root. Scripts that run from harness/ or from the world folder find the
# same folders through these links (var/ everywhere, worlds/ and baselines/ from harness/).
link() { [ -e "$1" ] || [ -L "$1" ] || ln -s "$2" "$1"; }
link harness/var ../var; link harness/worlds ../worlds; link harness/baselines ../baselines
link worlds/computeruseworld/var ../../var; link baselines/live_bridge/var ../../var
link worlds/homeworld/var ../../var   # HomeWorld's config/world.yaml paths are relative to its folder
# ComputerUseWorld's call records and pages live under worlds/computeruseworld/experiments/: on the runs disk too
mkdir -p var/runs/computeruseworld/scenarios; link worlds/computeruseworld/experiments ../../var/runs/computeruseworld
# HomeWorld writes each call under worlds/homeworld/experiments/: keep that on the runs disk
mkdir -p var/runs/homeworld_experiments/world; link worlds/homeworld/experiments ../../var/runs/homeworld_experiments
# the bridge runs with baselines/ as its working folder: give it the same view of the package
link baselines/var ../var; link baselines/harness ../harness; link baselines/worlds ../worlds; link baselines/baselines .
echo "linked var/ into harness/, the world folder and the bridge folder"
