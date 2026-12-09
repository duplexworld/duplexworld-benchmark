#!/usr/bin/env bash
#list the ComputerUseWorld VMs on the private docker daemon: slot, owner, disk, mode, state and age.
#
# Usage: scripts/vm_list.sh
# Every VM container is named cuw-vm-SLOT (one name per slot, docs/VM.md section 2); who holds it is the label
# cuw.owner, which `docker ps` does not show by default. This prints one line per VM with the owner first, so a
# slot nobody's build log covers is easy to see. Read only: it never starts, stops or changes a container.
set -euo pipefail
export DOCKER_HOST="${DOCKER_HOST:-unix:///var/run/docker.sock}"

printf '%-5s %-6s %-14s %-9s %-8s %s\n' slot owner disk mode state since
docker ps -a --filter label=cuw=1 --filter name=cuw-vm- \
  --format '{{.Label "cuw.slot"}}|{{.Label "cuw.owner"}}|{{.Label "cuw.disk"}}|{{.Label "cuw.mode"}}|{{.State}}|{{.RunningFor}}' |
  sort -n | while IFS='|' read -r slot owner disk mode state since; do
    printf '%-5s %-6s %-14s %-9s %-8s %s\n' "$slot" "${owner:-?}" "$disk" "$mode" "$state" "$since"
  done
