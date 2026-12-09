#!/usr/bin/env bash
#bring up the desktop-VM worlds' OSWorld docker VM on the private daemon, loopback ports only, idempotent.
#
# Usage: scripts/calcworld/vm_up.sh [--world NAME_OR_PATH] [--setup SEED] [--no-prep] [--timeout S]
#--world W the world whose seed --setup runs (a name under the worlds folder or a world folder);
#exported as DWO_WORLD for vm_probe.py. Default: $DWO_WORLD, else calcworld.
#--setup SEED after boot, run (scripts/calcworld/vm_probe.py) prep, the sidecar setup for SEED
#(CalcWorld s0, s0n, s1..s5 or ComputerUseWorld w1, w2: uploads the workbook, calc_ops.py, notify.py,
#starts soffice with the UNO acceptor) and settle. prep and settle are candidate steps
#(prep fixes the server's X client leak, stops snap-store and
#clears standing banners; settle moves the pointer inside the Calc window so LibreOffice 7.3's
#coordinates are right.
#--no-prep with --setup: run only the sidecar setup, exactly as the sidecar specifies it.
# Prints the VM server base URL (http://127.0.0.1:<server port>) on its last line.
#
# Why the container is started here and not through OSWorld's DockerProvider: the provider allocates
# ports dynamically and (unpatched) publishes them on all interfaces. Here every port is bound to
# 127.0.0.1 and fixed, so the harness and the probes know the URL. The disk is the private copy under
# $CALCWORLD_VM_DIR, mounted read only exactly as the provider does: the image's entry script makes a
# qcow2 overlay (/boot.qcow2) inside the container, so the copy is never written and removing the
# container is a full reset to the pristine disk.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail

export DOCKER_HOST="${DOCKER_HOST:-unix:///var/run/docker.sock}"
NAME="${CALCWORLD_VM_NAME:-tau2av-calcworld-vm}"
IMAGE="${CALCWORLD_VM_IMAGE:-happysixd/osworld-docker:latest}"
VM_DIR="${CALCWORLD_VM_DIR:-$DWO_ROOT/var/tau2av_vm}"
DISK="$VM_DIR/Ubuntu.qcow2"
SRC_DISK="${CALCWORLD_VM_SRC_DISK:-$DWO_ROOT/var/vm_images/Ubuntu.qcow2}"
SERVER_PORT="${CALCWORLD_VM_SERVER_PORT:-15000}"
VNC_PORT="${CALCWORLD_VM_VNC_PORT:-18006}"
CHROMIUM_PORT="${CALCWORLD_VM_CHROMIUM_PORT:-19222}"
VLC_PORT="${CALCWORLD_VM_VLC_PORT:-18080}"
RAM="${CALCWORLD_VM_RAM:-4G}"
CPUS="${CALCWORLD_VM_CPUS:-4}"
TIMEOUT=300
SETUP_SEED=""
PREP=1
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OSW_PY="${CALCWORLD_OSWORLD_PY:-$DWO_ROOT/var/envs/osworld-calc/bin/python}"

while [ $# -gt 0 ]; do
  case "$1" in
    --setup) SETUP_SEED="$2"; shift 2 ;;
    --no-prep) PREP=0; shift ;;
    --timeout) TIMEOUT="$2"; shift 2 ;;
    --world) export DWO_WORLD="$2"; shift 2 ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "vm_up: unknown argument $1" >&2; exit 2 ;;
  esac
done

URL="http://127.0.0.1:${SERVER_PORT}"

server_ok() {
  curl -s -o /dev/null -m 10 -w '%{http_code}' "$URL/screenshot" 2>/dev/null | grep -q '^200$'
}

# 1. the private disk copy (the source disk belongs to other work: read it, never write it)
mkdir -p "$VM_DIR"
if [ ! -s "$DISK" ]; then
  echo "vm_up: copying $SRC_DISK to $DISK" >&2
  cp --reflink=auto "$SRC_DISK" "$DISK.partial"
  mv "$DISK.partial" "$DISK"
fi

# 2. the container (reuse a running one, replace a stopped one so its overlay is fresh)
state="$(docker inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null || true)"
if [ "$state" = "running" ]; then
  echo "vm_up: container $NAME already running" >&2
else
  if [ -n "$state" ]; then
    echo "vm_up: removing stopped container $NAME (state $state)" >&2
    docker rm -f "$NAME" >/dev/null
  fi
  devices=()
  [ -e /dev/kvm ] && devices=(--device /dev/kvm)
  docker run -d --name "$NAME" \
    --label org.tau2av.calcworld=vm \
    -e DISK_SIZE=32G -e RAM_SIZE="$RAM" -e CPU_CORES="$CPUS" \
    --cap-add NET_ADMIN "${devices[@]}" \
    -v "$DISK:/System.qcow2:ro" \
    -p "127.0.0.1:${SERVER_PORT}:5000" \
    -p "127.0.0.1:${VNC_PORT}:8006" \
    -p "127.0.0.1:${CHROMIUM_PORT}:9222" \
    -p "127.0.0.1:${VLC_PORT}:8080" \
    "$IMAGE" >/dev/null
  echo "vm_up: started $NAME" >&2
fi

# 3. refuse to continue if anything was published beyond loopback
if docker port "$NAME" | grep -vq '127\.0\.0\.1:'; then
  echo "vm_up: a port of $NAME is not bound to 127.0.0.1:" >&2
  docker port "$NAME" >&2
  exit 3
fi

# 4. wait for the OSWorld server, as DockerProvider._wait_for_vm_ready does (GET /screenshot)
t0=$(date +%s)
until server_ok; do
  if [ $(( $(date +%s) - t0 )) -ge "$TIMEOUT" ]; then
    echo "vm_up: server at $URL not ready after ${TIMEOUT}s" >&2
    exit 4
  fi
  sleep 2
done
echo "vm_up: server ready after $(( $(date +%s) - t0 ))s" >&2

# 5. optional setup: prep, the sidecar config, settle (each prints one JSON line; any failure stops here)
probe() {
  PYTHONNOUSERSITE=1 PYTHONPATH="$REPO/third_party/OSWorld" "$OSW_PY" -s "$REPO/scripts/calcworld/vm_probe.py" \
    --url "$URL" "$@" 2>/dev/null | tail -1
}
if [ -n "$SETUP_SEED" ]; then
  steps=(kit)
  [ "$PREP" = 1 ] && steps+=(prep)
  steps+=("setup --seed $SETUP_SEED")
  [ "$PREP" = 1 ] && steps+=("settle --seed $SETUP_SEED")
  for step in "${steps[@]}"; do
    # a step right after boot can fail once while the desktop is still settling: one retry after 5 s
    for try in 1 2; do
      # shellcheck disable=SC2086
      line="$(probe $step)" && rc=0 || rc=$?
      case "$line" in *'"ok": false'*|"") ok=0 ;; *) ok=1 ;; esac
      [ "$rc" = 0 ] && [ "$ok" = 1 ] && break
      echo "vm_up: $step: attempt $try failed (exit $rc): ${line:-no output}" >&2
      [ "$try" = 1 ] && sleep 5
    done
    echo "vm_up: $step: $line" >&2
    if [ "$rc" != 0 ] || [ "$ok" != 1 ]; then
      echo "vm_up: step '$step' failed; run it by hand to see why: vm_probe.py --url $URL $step" >&2
      exit 5
    fi
  done
fi
echo "$URL"
