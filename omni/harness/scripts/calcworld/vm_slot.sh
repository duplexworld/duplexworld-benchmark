#!/usr/bin/env bash
#run a command against VM slot K, so several CalcWorld VMs can run side by side.
#
# Usage: scripts/calcworld/vm_slot.sh K <command> [args...]
#e.g. scripts/calcworld/vm_slot.sh 2 scripts/calcworld/vm_up.sh --setup w1
#scripts/calcworld/vm_slot.sh 2 scripts/calcworld/vm_down.sh
#scripts/calcworld/vm_slot.sh 2 scripts/calcworld/run_live_episode.sh <name>...
#
# Slot 0 is the original VM (name tau2av-calcworld-vm, server port 15000), so existing commands are unchanged.
# Slot K >= 1 gets its own container name and its own loopback ports; every slot mounts the same private disk
# copy read only and boots its own qcow2 overlay inside the container, so slots never share state.
# Each VM uses CALCWORLD_VM_CPUS (default 4) cores and CALCWORLD_VM_RAM (default 4G).
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
K="${1:?usage: vm_slot.sh K command...}"; shift
case "$K" in ''|*[!0-9]*) echo "vm_slot: K must be a number" >&2; exit 2 ;; esac
if [ "$K" -gt 9 ]; then echo "vm_slot: at most 10 slots (0..9)" >&2; exit 2; fi
if [ "$K" -eq 0 ]; then
  export CALCWORLD_VM_NAME="tau2av-calcworld-vm"
  export CALCWORLD_VM_SERVER_PORT=15000 CALCWORLD_VM_VNC_PORT=18006 CALCWORLD_VM_CHROMIUM_PORT=19222 CALCWORLD_VM_VLC_PORT=18080
else
  export CALCWORLD_VM_NAME="tau2av-calcworld-vm-$K"
  export CALCWORLD_VM_SERVER_PORT=$((15100 + K)) CALCWORLD_VM_VNC_PORT=$((18100 + K))
  export CALCWORLD_VM_CHROMIUM_PORT=$((19300 + K)) CALCWORLD_VM_VLC_PORT=$((18200 + K))
fi
export CALCWORLD_VM_URL="http://127.0.0.1:${CALCWORLD_VM_SERVER_PORT}"
export CALC_VM_URLS="$CALCWORLD_VM_URL"
export CALCWORLD_VM_SLOT="$K"
# one command per slot at a time (code review I1): the lock is held through exec for the whole command, so a second
# launch on a busy slot is refused instead of resetting the running call's VM. Set VM_SLOT_NO_LOCK=1 only for a
# read-only probe of a slot that is in use. The locks live in CALCWORLD_LOCK_DIR (default: the project's VM).
if [ "${VM_SLOT_NO_LOCK:-0}" != "1" ]; then
  LOCK_DIR="${CALCWORLD_LOCK_DIR:-$DWO_ROOT/var/tmp}"
  mkdir -p "$LOCK_DIR"
  exec 9>"$LOCK_DIR/calcworld_slot_${K}.lock"
  if ! flock -n 9; then echo "vm_slot: slot $K is busy (another command holds its lock)" >&2; exit 75; fi
fi
exec "$@"
