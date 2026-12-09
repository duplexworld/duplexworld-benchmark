#!/usr/bin/env bash
# Copy the built Computer use VM disk from another machine (or a mounted backup) into this package, point it at the
# local base image, and verify it. Rebuilding the disk from scratch is possible (SETUP.md section 5); copying it is the
# fast path. The disk is one qcow2 overlay named cuw.qcow2 on top of OSWorld's Ubuntu.qcow2. To make it from a chain of
# overlays: qemu-img convert -O qcow2 -F qcow2 -B Ubuntu.qcow2 <last overlay> cuw.qcow2
#bash scripts/fetch_vm_disks.sh <dir with cuw.qcow2> <path to Ubuntu.qcow2> [<kit dir>]
# Needs qemu-img (apt-get install qemu-utils).
set -euo pipefail
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$DWO_ROOT"
SRC="${1:?disk folder}"; BASE="${2:?Ubuntu.qcow2}"; KIT="${3:-}"
mkdir -p var/vm var/vm_images
rsync -a --info=progress2 "$BASE" var/vm_images/Ubuntu.qcow2
rsync -a --info=progress2 "$SRC"/cuw.qcow2 var/vm/
[ -n "$KIT" ] && rsync -a "$KIT"/ var/vm/kit/
# the overlay names its backing file by absolute path: point it at the new copy (metadata only, -u)
qemu-img rebase -u -F qcow2 -b "$DWO_ROOT/var/vm_images/Ubuntu.qcow2" var/vm/cuw.qcow2
echo cuw.qcow2 > var/vm/CURRENT
qemu-img info --backing-chain var/vm/cuw.qcow2 | grep -E "^image:|^backing file:"
qemu-img check var/vm/cuw.qcow2 && echo "disk ok; CURRENT is $(cat var/vm/CURRENT)"
