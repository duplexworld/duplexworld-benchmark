#!/usr/bin/env bash
# Clone the open-model code the bridge loads, at the commits the benchmark was run with, into baselines/<Repo>.
#bash baselines/env_setup/clone_model_repos.sh all four
#bash baselines/env_setup/clone_model_repos.sh Gander one
set -euo pipefail
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
declare -A URL=(
  [DuplexOmni]=https://github.com/MuyeHuang/DuplexOmni.git
  [Gander]=https://github.com/Omni-Interaction-Gander/Omni-Interaction-Agent.git
  [Realtime-Venus]=https://github.com/inclusionAI/Realtime-Venus.git
  [MiniCPM-o-Demo]=https://github.com/OpenBMB/MiniCPM-o-Demo.git
)
declare -A REV=(
  [DuplexOmni]=33bfba1a821b09c5aa66790944f9098584979d34
  [Gander]=847ad12f7c6d4d0f1768fcd5b89a9628576d5f24
  [Realtime-Venus]=e53ae8d5bde92b30364b26f2e4c13c9db7a8ffea
  [MiniCPM-o-Demo]=50b0865c819c2f0ca24ec7994e05044e5f39d451
)
for name in "${@:-DuplexOmni Gander Realtime-Venus MiniCPM-o-Demo}"; do
  for n in $name; do
    d="$DWO_ROOT/baselines/$n"
    [ -d "$d/.git" ] || git clone "${URL[$n]}" "$d"
    git -C "$d" fetch -q origin && git -C "$d" checkout -q "${REV[$n]}"
    echo "$n at $(git -C "$d" rev-parse HEAD)"
  done
done
