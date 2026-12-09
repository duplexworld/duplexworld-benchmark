#!/usr/bin/env bash
#bring up a ComputerUseWorld VM at slot 21 to 29 on the private docker daemon, loopback ports only, idempotent.
#
# Usage: scripts/vm_up.sh SLOT|any [--disk NAME] [--owner ID] [--provision] [--fresh] [--force] [--ram 8G] [--cpus 4]
#[--timeout S]
#SLOT 21 to 29 (ComputerUseWorld's slots; SheetsWorld uses 0 to 9). Ports, all on 127.0.0.1:
#OSWorld server 15100+SLOT, noVNC 18100+SLOT, Chrome DevTools 19300+SLOT, VLC HTTP 18200+SLOT,
#desktop sound stream 18300+SLOT (src/vm/desktop_audio.py; read by the harness when it is on).
#any the first free slot of the shared pool ($CUW_VM_POOL, default 22 to 28): one with no VM. The slot
#is the server port minus 15100 (the URL on the last line), and is yours until vm_down.sh.
#--disk NAME the ComputerUseWorld disk under $CUW_VM_DIR (default: the name in $CUW_VM_DIR/CURRENT).
#--owner ID who uses the slot: any name (letters, digits, dot, dash, underscore; default $CUW_AGENT, else your
#user name), stored as the label cuw.owner. A VM started by another owner is never reused,
#reset or removed (vm_up.sh and vm_down.sh refuse). The container is always named
#cuw-vm-SLOT; the label says who holds it (docs/VM.md 2).
#--provision boot the disk READ-WRITE (only provisioner does this): writes land in the disk itself.
#Refused when the disk is frozen or when any other container uses it.
#--fresh remove this slot's container first, so the VM starts from the pristine disk (a reset).
#--force reuse or reset a VM another owner started: needs the owner's name or this flag.
#--ram, --cpus the VM's memory and cores (default 8G and 4).
#--timeout S how long to wait for the OSWorld server (default 300).
# Prints the VM server base URL (http://127.0.0.1:<port>) on its last line.
#
# How the disk works (docs/VM.md): every ComputerUseWorld disk is a qcow2 overlay whose chain ends at OSWorld's
# Ubuntu.qcow2. A normal (runtime) VM mounts the disk read only as /System.qcow2; the image's entry script then makes
# a throwaway overlay (/boot.qcow2) inside the container, so the VM never writes the disk and removing the container
# is a full reset. The disk's backing chain is mounted read only at its host paths so qemu can resolve it.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail

export DOCKER_HOST="${DOCKER_HOST:-unix:///var/run/docker.sock}"
CUW_VM_DIR="${CUW_VM_DIR:-$DWO_ROOT/var/vm}"
BASE="${CUW_VM_BASE:-$DWO_ROOT/var/vm_images/Ubuntu.qcow2}"
#OSWorld's VM runtime, pinned by digest (the local image of): a re-pull of:latest cannot change it
PINNED_IMAGE="happysixd/osworld-docker@sha256:0e6497a9295647cf05bf2b2af522fdd79bdeba2737595259cab310a3bcf6baa9"
IMAGE="${CUW_VM_IMAGE:-$PINNED_IMAGE}"

usage() { sed -n '2,22p' "$0"; }
[ $# -ge 1 ] || { usage >&2; exit 2; }
case "$1" in -h|--help) usage; exit 0 ;; esac
K="$1"; shift
if [ "$K" != any ]; then
  case "$K" in ''|*[!0-9]*) echo "vm_up: SLOT must be a number or any" >&2; exit 2 ;; esac
  if [ "$K" -lt 21 ] || [ "$K" -gt 29 ]; then echo "vm_up: SLOT must be 21 to 29" >&2; exit 2; fi
fi

DISK_NAME=""
OWNER="${CUW_AGENT:-$(id -un)}"
MODE=runtime
FRESH=0
FORCE=0
RAM="${CUW_VM_RAM:-8G}"
CPUS="${CUW_VM_CPUS:-4}"
TIMEOUT=300
while [ $# -gt 0 ]; do
  case "$1" in
    --disk) DISK_NAME="$2"; shift 2 ;;
    --owner) OWNER="$2"; shift 2 ;;
    --provision) MODE=provision; shift ;;
    --fresh) FRESH=1; shift ;;
    --force) FORCE=1; shift ;;
    --ram) RAM="$2"; shift 2 ;;
    --cpus) CPUS="$2"; shift 2 ;;
    --timeout) TIMEOUT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "vm_up: unknown argument $1" >&2; exit 2 ;;
  esac
done
case "$OWNER" in *[!A-Za-z0-9_.-]*|'') echo "vm_up: --owner must be letters, digits, dot, dash or underscore" >&2; exit 2 ;; esac
OWNER="$(printf '%s' "$OWNER" | tr 'A-Z' 'a-z')"
if [ "$IMAGE" != "$PINNED_IMAGE" ]; then
  echo "vm_up: WARNING: CUW_VM_IMAGE replaces the pinned runtime: $IMAGE (recorded as the label cuw.image)" >&2
fi

if [ -z "$DISK_NAME" ]; then
  [ -s "$CUW_VM_DIR/CURRENT" ] || { echo "vm_up: no --disk and no $CUW_VM_DIR/CURRENT" >&2; exit 2; }
  DISK_NAME="$(tr -d ' \n' < "$CUW_VM_DIR/CURRENT")"
fi
case "$DISK_NAME" in */*|'') echo "vm_up: --disk is a file name under $CUW_VM_DIR" >&2; exit 2 ;; esac
DISK="$CUW_VM_DIR/$DISK_NAME"
[ -s "$DISK" ] || { echo "vm_up: no disk $DISK" >&2; exit 2; }
[ -s "$BASE" ] || { echo "vm_up: no base image $BASE" >&2; exit 2; }

label_of() { docker inspect -f "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null || true; }

# one vm_up per slot at a time
LOCK_DIR="${CUW_LOCK_DIR:-$DWO_ROOT/var/cuw/locks}"
mkdir -p "$LOCK_DIR"
if [ "$K" = any ]; then
  # the first pool slot with no container, taken under its lock (two callers never get the same slot)
  got=""
  for k in ${CUW_VM_POOL:-22 23 24 25 26 27 28}; do
    exec 9>"$LOCK_DIR/slot_${k}.lock"
    if flock -n 9; then
      if ! docker inspect "cuw-vm-$k" >/dev/null 2>&1; then got="$k"; break; fi
      flock -u 9
    fi
  done
  [ -n "$got" ] || { echo "vm_up: no free slot in the pool (${CUW_VM_POOL:-22 23 24 25 26 27 28})" >&2; exit 75; }
  K="$got"
  echo "vm_up: slot $K" >&2
else
  exec 9>"$LOCK_DIR/slot_${K}.lock"
  flock -n 9 || { echo "vm_up: slot $K is busy (another vm_up or vm_down holds its lock)" >&2; exit 75; }
fi
NAME="cuw-vm-$K"
SERVER_PORT=$((15100 + K)); VNC_PORT=$((18100 + K)); CDP_PORT=$((19300 + K)); VLC_PORT=$((18200 + K))
AUDIO_PORT=$((18300 + K))  # the VM's desktop sound, raw PCM from the VM's port 5055 (src/vm/desktop_audio.py)
URL="http://127.0.0.1:${SERVER_PORT}"
server_ok() { curl -s -o /dev/null -m 10 -w '%{http_code}' "$URL/screenshot" 2>/dev/null | grep -q '^200$'; }

# 1. a container of that name that is not ours is never touched
state="$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null || true)"
if [ -n "$state" ] && [ "$(label_of "$NAME" cuw)" != "1" ]; then
  echo "vm_up: $NAME exists without the label cuw=1; not touching it" >&2; exit 3
fi
# ... nor one another owner started (it may be in the middle of their work)
have_owner="$(label_of "$NAME" cuw.owner)"
if [ -n "$state" ] && [ "$FORCE" != 1 ] && [ -n "$have_owner" ] && [ "$have_owner" != "$OWNER" ]; then
  echo "vm_up: slot $K is in use by $have_owner (not $OWNER); take another slot (vm_up.sh any) or ask $have_owner" >&2
  exit 3
fi
if [ -n "$state" ] && [ "$FRESH" = 1 ]; then
  echo "vm_up: --fresh: removing $NAME (state $state)" >&2
  docker stop -t 30 "$NAME" >/dev/null 2>&1 || true
  docker rm -f "$NAME" >/dev/null; state=""
fi
if [ "$state" = "running" ]; then
  have_disk="$(label_of "$NAME" cuw.disk)"; have_mode="$(label_of "$NAME" cuw.mode)"
  if [ "$have_disk" != "$DISK_NAME" ] || [ "$have_mode" != "$MODE" ]; then
    echo "vm_up: $NAME runs disk $have_disk ($have_mode), not $DISK_NAME ($MODE); use --fresh or vm_down.sh first" >&2
    exit 3
  fi
  echo "vm_up: container $NAME already running (owner $(label_of "$NAME" cuw.owner))" >&2
else
  if [ -n "$state" ]; then
    echo "vm_up: removing stopped container $NAME (state $state)" >&2
    docker rm -f "$NAME" >/dev/null
  fi
  # 2. a disk is written by one provisioning VM, or read by any number of runtime VMs, never both
  users="$(docker ps -a --filter label=cuw=1 --filter "label=cuw.disk=$DISK_NAME" --format '{{.Names}} {{.Label "cuw.mode"}}' | grep -v "^$NAME " || true)"
  if [ "$MODE" = provision ]; then
    if [ -n "$users" ]; then echo "vm_up: --provision refused, $DISK_NAME is in use: $users" >&2; exit 3; fi
    if [ -e "$DISK.frozen" ] || [ ! -w "$DISK" ]; then echo "vm_up: --provision refused, $DISK_NAME is frozen" >&2; exit 3; fi
  elif printf '%s\n' "$users" | grep -q ' provision$'; then
    echo "vm_up: $DISK_NAME is being provisioned ($users); wait for it" >&2; exit 3
  fi
  if [ "$MODE" = provision ]; then
    disk_mount=(-v "$DISK:/boot.qcow2")
  else
    disk_mount=(-v "$DISK:/System.qcow2:ro")
  fi
  devices=()
  [ -e /dev/kvm ] && devices=(--device /dev/kvm)
  docker run -d --name "$NAME" \
    --label cuw=1 --label "cuw.slot=$K" --label "cuw.disk=$DISK_NAME" --label "cuw.mode=$MODE" \
    --label "cuw.owner=$OWNER" --label "cuw.image=$IMAGE" \
    -e DISK_SIZE=32G -e RAM_SIZE="$RAM" -e CPU_CORES="$CPUS" \
    --cap-add NET_ADMIN "${devices[@]}" \
    "${disk_mount[@]}" \
    -v "$CUW_VM_DIR:$CUW_VM_DIR:ro" -v "$BASE:$BASE:ro" \
    -p "127.0.0.1:${SERVER_PORT}:5000" \
    -p "127.0.0.1:${VNC_PORT}:8006" \
    -p "127.0.0.1:${CDP_PORT}:9222" \
    -p "127.0.0.1:${VLC_PORT}:8080" \
    -p "127.0.0.1:${AUDIO_PORT}:5055" \
    "$IMAGE" >/dev/null
  echo "vm_up: started $NAME ($MODE, disk $DISK_NAME, owner $OWNER)" >&2
fi

# 3. refuse to continue if anything was published beyond loopback
if docker port "$NAME" | grep -vq '127\.0\.0\.1:'; then
  echo "vm_up: a port of $NAME is not bound to 127.0.0.1:" >&2
  docker port "$NAME" >&2
  exit 3
fi

# 4. wait for the OSWorld server, as OSWorld's DockerProvider does (GET /screenshot)
t0=$(date +%s)
until server_ok; do
  if [ "$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null)" != "running" ]; then
    echo "vm_up: $NAME stopped while booting; last log lines:" >&2
    docker logs --tail 20 "$NAME" >&2 || true
    exit 4
  fi
  if [ $(( $(date +%s) - t0 )) -ge "$TIMEOUT" ]; then
    echo "vm_up: server at $URL not ready after ${TIMEOUT}s" >&2
    exit 4
  fi
  sleep 2
done
echo "vm_up: server ready after $(( $(date +%s) - t0 ))s" >&2
echo "$URL"
