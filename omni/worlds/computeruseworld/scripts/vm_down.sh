#!/usr/bin/env bash
#stop and remove a ComputerUseWorld VM container at slot 21 to 29; the disk is never touched.
#
# Usage: scripts/vm_down.sh SLOT [--owner ID] [--force]
#SLOT 21 to 29.
#--owner ID must match the owner the VM was started with (vm_up.sh --owner); default $CUW_AGENT.
#--force remove it whoever started it: removes a VM another owner started.
# Only a container named cuw-vm-SLOT that carries the label cuw=1 is touched. A runtime VM's state lives only in
# the container, so removing it is a full reset. A provisioning VM (--provision) is powered off from inside first, so
# the guest flushes its writes into the disk; build_image.py finalize does that and also freezes the disk.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail

export DOCKER_HOST="${DOCKER_HOST:-unix:///var/run/docker.sock}"
usage() { sed -n '2,11p' "$0"; }
[ $# -ge 1 ] || { usage >&2; exit 2; }
case "$1" in -h|--help) usage; exit 0 ;; esac
K="$1"; shift
case "$K" in ''|*[!0-9]*) echo "vm_down: SLOT must be a number" >&2; exit 2 ;; esac
if [ "$K" -lt 21 ] || [ "$K" -gt 29 ]; then echo "vm_down: SLOT must be 21 to 29" >&2; exit 2; fi
OWNER="$(printf '%s' "${CUW_AGENT:-$(id -un)}" | tr 'A-Z' 'a-z')"
FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --owner) OWNER="$(printf '%s' "$2" | tr 'A-Z' 'a-z')"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) echo "vm_down: unknown argument $1" >&2; exit 2 ;;
  esac
done
NAME="cuw-vm-$K"

LOCK_DIR="${CUW_LOCK_DIR:-$DWO_ROOT/var/cuw/locks}"
mkdir -p "$LOCK_DIR"
exec 9>"$LOCK_DIR/slot_${K}.lock"
flock -w 30 9 || { echo "vm_down: slot $K is busy (a vm_up holds its lock)" >&2; exit 75; }

label_of() { docker inspect -f "{{index .Config.Labels \"$1\"}}" "$NAME" 2>/dev/null || true; }
if ! docker inspect "$NAME" >/dev/null 2>&1; then echo "vm_down: no container $NAME" >&2; exit 0; fi
if [ "$(label_of cuw)" != "1" ]; then echo "vm_down: $NAME lacks the label cuw=1; not touching it" >&2; exit 3; fi
have_owner="$(label_of cuw.owner)"
if [ "$FORCE" != 1 ] && [ -n "$have_owner" ] && [ "$have_owner" != "$OWNER" ]; then
  echo "vm_down: $NAME belongs to $have_owner, not $OWNER; use --owner $have_owner or --force" >&2; exit 3
fi
if [ "$(label_of cuw.mode)" = "provision" ]; then
  url="http://127.0.0.1:$((15100 + K))"
  echo "vm_down: provisioning VM: powering the guest off first" >&2
  curl -s -m 10 -X POST "$url/execute" -H 'Content-Type: application/json' \
    -d '{"command": "sync; echo password | sudo -S -p \"\" systemctl poweroff", "shell": true}' >/dev/null 2>&1 || true
  for _ in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null)" = "running" ] || break
    sleep 2
  done
fi
docker stop -t 30 "$NAME" >/dev/null 2>&1 || true
docker rm -f "$NAME" >/dev/null
echo "vm_down: removed $NAME (owner ${have_owner:-none}; disk kept)" >&2
