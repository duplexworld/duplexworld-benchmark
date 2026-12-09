#!/usr/bin/env bash
#stop and remove the CalcWorld OSWorld VM container; keeps the disk copy.
#
# Usage: scripts/calcworld/vm_down.sh
# Only the container named $CALCWORLD_VM_NAME (default tau2av-calcworld-vm) that carries the label
# org.tau2av.calcworld=vm is touched, so containers of other work on the same daemon are never stopped.
set -euo pipefail

export DOCKER_HOST="${DOCKER_HOST:-unix:///var/run/docker.sock}"
NAME="${CALCWORLD_VM_NAME:-tau2av-calcworld-vm}"

label="$(docker inspect -f '{{index .Config.Labels "org.tau2av.calcworld"}}' "$NAME" 2>/dev/null || true)"
if [ -z "$label" ]; then
  if docker inspect "$NAME" >/dev/null 2>&1; then
    echo "vm_down: $NAME exists but lacks the org.tau2av.calcworld label; not touching it" >&2
    exit 3
  fi
  echo "vm_down: no container $NAME" >&2
  exit 0
fi
# the image's entry script shuts QEMU down on SIGTERM; give it time before the kill
docker stop -t 60 "$NAME" >/dev/null || true
docker rm -f "$NAME" >/dev/null
echo "vm_down: removed $NAME (disk copy kept)" >&2
