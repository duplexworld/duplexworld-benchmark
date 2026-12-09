#!/usr/bin/env bash
# The package's offline check run: no keys, no VM, no AI2-THOR, nothing billed. Run from anywhere:
#   bash scripts/run_offline_checks.sh            the harness tests, the metrics tests, the live bridge tests and each world's tests
#   bash scripts/run_offline_checks.sh harness    only one part: harness, metrics, bridge, or a world folder name (homeworld, ...)
# Needs var/envs/tau2av (SETUP.md section 3). Tests that need a key, a GPU, a VM or a game install are skipped by the
# tests themselves, with the reason shown by pytest's -rs. The bridge tests start the bridge in the minicpmo env
# (LIVE_BRIDGE_PYTHON names another interpreter).
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; cd "$ROOT"
PYBIN="$ROOT/var/envs/tau2av/bin/python"
if [ ! -f "$ROOT/worlds/homeworld/config/scenarios/home_e01_cold_morning.yaml" ]; then
  echo "the task files are not in place: run  python scripts/fetch_tasks.py  first (see README.md, The task set)" >&2; exit 2
fi
export PYTHONNOUSERSITE=1 TMPDIR="$ROOT/var/tmp"; mkdir -p "$TMPDIR"
# litellm fetches its price table from the internet when imported; use the copy pinned with it (nothing leaves the machine)
export LITELLM_LOCAL_MODEL_COST_MAP=True
export LIVE_BRIDGE_PYTHON="${LIVE_BRIDGE_PYTHON:-$ROOT/var/envs/minicpmo/bin/python}"
WHAT="${1:-all}"
fail=0
step() { printf '\n== %s\n' "$*"; }
want() { [ "$WHAT" = all ] || [ "$WHAT" = "$1" ]; }
if want harness; then
  step "harness tests"
  (cd harness && "$PYBIN" -s -m pytest tests -q -p no:cacheprovider -rs) || fail=1
fi
if want metrics; then
  step "metrics tests"
  (cd metrics && PYTHONPATH="$ROOT/harness/src" "$PYBIN" -s -m pytest -q -p no:cacheprovider -rs) || fail=1
fi
if want bridge; then
  step "live bridge tests"
  (cd baselines && PYTHONPATH="$ROOT/harness/src:$ROOT/baselines" "$PYBIN" -s -m pytest live_bridge/tests -q -p no:cacheprovider -rs) || fail=1
fi
for w in worlds/*/; do
  n=$(basename "$w")
  [ -d "$w/tests" ] && want "$n" || continue
  step "$n tests"
  (cd harness && PYTHONPATH="$ROOT/harness/src:$ROOT/$w" "$PYBIN" -s -m pytest "../$w/tests" -q -p no:cacheprovider -rs) || fail=1
done
if [ "$fail" = 0 ]; then echo; echo "OFFLINE CHECKS: PASS"; else echo; echo "OFFLINE CHECKS: FAIL"; fi
exit $fail
