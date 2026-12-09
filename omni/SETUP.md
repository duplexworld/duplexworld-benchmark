# Setting up the five worlds on a fresh machine

The benchmark is 360 tasks in five worlds: Computer use (134 tasks), Smart home (68), Minecraft (68), Pedestrian (45) and
In-car assistance (45). The task ids are listed one per line in `tasks/<world>.txt`. This guide sets up the machine; each
world's own README (`worlds/<world>/README.md`) then validates, runs and scores that world's tasks.

> In-car assistance (in-car voice assistant, San Francisco and Oakland) has its own setup guide: `worlds/drivingworld/SETUP.md`.

**In plain words.** This guide sets up a new machine in order, the way you would fit out a new workshop: first the
building (OS, virtualisation, docker, disks), then the tools (Python environments), then the heavy materials that are
fetched rather than shipped (model weights and VM disks), then the keys to the doors (API keys). After that you start
the services each agent needs and run one task, then a batch.

One line to say out loud: the package carries the code and the tasks; this guide fetches and builds everything big,
then runs one task per agent before any batch.

Every command runs from the package root (the folder that holds this file) unless a step says otherwise. Every
server binds `127.0.0.1` only; reach pages and services through an SSH tunnel or a port forward.

Contents:

1. Machine prerequisites
2. Folders and links
3. Python environments
4. Model code and weights
5. VM images
6. Keys
7. Services and health checks
8. Run one task, then a batch, per agent
9. Results, rescoring, pages, spend
10. Troubleshooting
11. Smart home world
12. Metrics that run beside the worlds (TOR@2, S_BC, response latency, dead air, stage time, cue reaction, UTMOSv2, voice flip)
13. Pedestrian world
14. Minecraft world
15. In-car assistance world

Sections 1 to 10 are Computer use world's. The other worlds share sections 1 to 3 (tools, folders, the harness env), 6 (keys)
and 7 (the sidecar and the bridges), then sections 11, 13, 14 and 15 add what each needs. Smart home world needs no KVM, docker or
VM images, and no GPU.

## 1. Machine prerequisites

| item | what is needed | how to check |
|---|---|---|
| OS | Linux x86_64, Ubuntu 22.04 or 24.04 | `lsb_release -a` |
| KVM | hardware virtualisation on, `/dev/kvm` usable by your user. On a cloud VM, pick a size with nested virtualisation (the desktop VM is a QEMU guest inside docker inside your machine) | `ls -l /dev/kvm` and `kvm-ok` (package `cpu-checker`) |
| docker | docker engine, your user in the `docker` group. The scripts use `$DOCKER_HOST` if set, else `unix:///var/run/docker.sock` | `docker run --rm hello-world` |
| CPU | about 4 cores per parallel VM slot plus 8 for the harness | `nproc` |
| RAM | 32 GB for one slot; 64 GB or more for 4 slots; DuplexOmni and the vLLM servers add host RAM while loading | `free -g` |
| disk | about 30 GB for the VM base image and disks, 5 GB per call record batch, and the weights below (up to 330 GB if you fetch every open model). Use a fast local SSD | `df -h` |
| GPU | only for the open models (A1, Gander, Venus, DuplexOmni). Gemini Live, GPT Live, GPT-Realtime and A2 need no GPU | `nvidia-smi` |
| tools | `git`, `curl`, `rsync`, `ffmpeg`, `sox`, `portaudio19-dev`, `qemu-utils`, and `uv` | `uv --version` |

**GPUs.** DuplexOmni's authors serve it on 8 GPUs (thinker on 4, talker on 4). On one H100 its voice ran slower than
real time, which makes calls drift and fail. Use at least 2 GPUs of 80 GB or more: one for DuplexOmni alone, the other
for Gander, Venus or the A1 servers. `duplexomni_stack.sh` puts its three servers on the GPU named by
`DUPLEXOMNI_GPU` (default 0); the other open models pick their GPU through `CUDA_VISIBLE_DEVICES`. Run one open model per
GPU at a time.

Install the tools:

```bash
sudo apt-get update && sudo apt-get install -y git curl rsync ffmpeg sox portaudio19-dev qemu-utils cpu-checker
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## 2. Folders and links

Everything machine-local lives under `var/`. To put the big parts on another disk, set the paths in
`config/paths.env` first (VM disks, venvs, run records, weights, Hugging Face cache), then:

```bash
bash scripts/setup_paths.sh
```

This makes each `var/` folder (or a link to the place you chose) and links `var/` into `harness/`, the world folder
and `baselines/`, so scripts that change folder still find the same paths.

### Fetch the tasks

The 360 task files and everything they use (inputs, media, maps, models, audio) live in the Hugging Face dataset's
`benchmark/` folder, not in git. Fetch them once (about 700 MB; every file is checked against the dataset's manifest):

```bash
pip install huggingface_hub
python scripts/fetch_tasks.py                    # or --world <folder> for one world, --check to verify
```

## 3. Python environments

Each environment is built under `var/envs/<name>` from a pinned file in `requirements/`. `uv` fetches the right Python
version by itself.

| env | Python | requirements | what it is for | needed by |
|---|---|---|---|---|
| tau2av | 3.12 | `harness/requirements-cuw.txt` (same as `requirements/tau2av.txt`) | the harness: runner, user simulator, scoring, pages; also runs Gander's ASR server | everything |
| osworld-calc | 3.11 | `requirements/osworld-calc.txt` (torch cu124) | OSWorld's VM driver and the office-file metrics used by scoring (docx, charts) | every live call and its scoring |
| maai | 3.11 | `requirements/maai.txt` (torch CPU) plus MaAI from git | the VAP listener sidecar (turn-taking model for the user simulator), CPU only | every live call |
| minicpmo | 3.10 | `requirements/minicpmo.txt`, built by `baselines/env_setup/setup_minicpmo_env.sh` | the live bridge server for every non-Gemini agent; runs Gander and Venus in process | GPT Live, GPT-Realtime, A1, A2, Gander, Venus, DuplexOmni |
| duplexomni | 3.11 | `requirements/duplexomni.txt`, built by `baselines/env_setup/setup_duplexomni_env.sh` (vLLM 0.16.0 plus DuplexOmni's fork, torch cu128) | DuplexOmni's own thinker, talker and orchestrator servers | DuplexOmni |
| asr-whisper | 3.12 | `requirements/asr-whisper.txt` | CUDA libraries for faster-whisper (Gander's ASR server loads them) | Gander |
| cascade-vllm | 3.12 | `requirements/cascade-vllm.txt`, built by `baselines/cascade/build_env.sh` (vLLM 0.32.0) | the A1 ASR and brain servers | A1 |
| fish-drama3 | 3.12 | `requirements/fish-drama3.txt` (torch cu130) plus sglang-omni from git | the local Fish Drama 3 voice of A1 | A1 |
| homeworld | 3.10.13 | `requirements/homeworld.txt` (ai2thor 5.0.0) | the AI2-THOR sidecar of Smart home world, CPU only; built with plain `uv` (section 11.3) | Smart home world |
| qwen3omni | 3.11 | `requirements/qwen3omni.txt` (torch cu132) | Qwen3-Omni backend, optional | not in the current lineup |
| metrics-audio | 3.11 | `requirements/metrics-audio.txt` (torch 2.8.0) plus UTMOSv2 from git, then `metrics/fetch_models.sh` | the audio metrics: UTMOSv2 and the other MOS predictors, the voice flip (section 12) | UTMOSv2, voice flip |

Build them:

```bash
bash baselines/env_setup/setup_envs.sh tau2av          # always
bash baselines/env_setup/setup_envs.sh osworld-calc    # always
bash baselines/env_setup/setup_envs.sh maai            # always
bash baselines/env_setup/clone_model_repos.sh          # before minicpmo and duplexomni (section 4)
bash baselines/env_setup/setup_envs.sh minicpmo        # any bridge agent
bash baselines/env_setup/setup_envs.sh duplexomni      # DuplexOmni
bash baselines/env_setup/setup_envs.sh asr-whisper     # Gander
bash baselines/env_setup/setup_envs.sh cascade-vllm    # A1
bash baselines/env_setup/setup_envs.sh fish-drama3     # A1
```

Check the harness env with the offline tests (no keys, no VM, nothing billed; tests that need a key, a GPU, a VM or a game
install skip themselves and say why):

```bash
bash scripts/run_offline_checks.sh            # harness, metrics, live bridge and every world's tests
bash scripts/run_offline_checks.sh harness    # one part: harness, metrics, bridge, or a world folder name
```

## 4. Model code and weights

Weights are not shipped. The code of each open model is cloned at the commit the benchmark used, into
`baselines/<Repo>`:

```bash
bash baselines/env_setup/clone_model_repos.sh
```

| repo | upstream | commit |
|---|---|---|
| DuplexOmni | github.com/MuyeHuang/DuplexOmni | 33bfba1a821b09c5aa66790944f9098584979d34 |
| Gander | github.com/Omni-Interaction-Gander/Omni-Interaction-Agent | 847ad12f7c6d4d0f1768fcd5b89a9628576d5f24 |
| Realtime-Venus | github.com/inclusionAI/Realtime-Venus | e53ae8d5bde92b30364b26f2e4c13c9db7a8ffea |
| MiniCPM-o-Demo | github.com/OpenBMB/MiniCPM-o-Demo | 50b0865c819c2f0ca24ec7994e05044e5f39d451 |

Weights, by Hugging Face id and revision, into the cache `var/hf_cache` (VAP models into `var/cache/hf`):

| model | Hugging Face id | revision | disk | used by |
|---|---|---|---|---|
| Gander | `Gander-Omni/Gander` | 24fc4cc8543f95daf99be53b6199403a7732688f | 19 GB | Gander |
| Realtime-Venus | `inclusionAI/Realtime-Venus` | ad42af5f6c77936377626e016cccb7147b6a723f | 37 GB | Venus |
| DuplexOmni | `MuyeHuang/DuplexOmni` | b8a5ff6395ae51460d0402424fbd3359614a901a | 66 GB | DuplexOmni |
| faster-whisper | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | 0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf | 1.6 GB | Gander's ASR |
| Qwen3-ASR | `Qwen/Qwen3-ASR-1.7B` | 7278e1e70fe206f11671096ffdd38061171dd6e5 | 4.4 GB | A1 |
| Qwen3.8 27B FP8 | `Qwen/Qwen3.8-27B-FP8` | 017b9c7af6b5689d5dd426a76e0bc077eb5ca20a | 29 GB | A1 |
| Fish Drama 3 | `fishaudio/drama-3` | 78e5ab79e49aa9a25abe8799eff2c4d73a1c3216 | 39 GB | A1 voice |
| VAP (turn-taking) | `maai-kyoto/vap_en_kyoto`, `maai-kyoto/vap_bc_en`, `maai-kyoto/continuous-mimi-onnx`, `maai-kyoto/vap_en`, `maai-kyoto/vap_tri` | pinned in the script | small | every live call |

```bash
bash baselines/env_setup/download_weights.sh vap         # always (the user simulator's listener)
bash baselines/env_setup/download_weights.sh gander      # also fetches faster-whisper
bash baselines/env_setup/download_weights.sh venus
bash baselines/env_setup/download_weights.sh duplexomni
bash baselines/env_setup/download_weights.sh a1
```

Two small turn-detection files used by the A1 and A2 cascades go in `var/models/turn_models/`:
`silero_vad_v6.2.3.onnx` (Silero VAD 6.2.3, MIT) and `smart-turn-v3.2-cpu.onnx` (Hugging Face
`pipecat-ai/smart-turn-v3`, revision f766f81d). The voices of the local Fish TTS ship in
`baselines/fish_drama3/voices/`.

## 5. VM images

The desktop is OSWorld's Ubuntu image with one Computer use overlay on top, `var/vm/cuw.qcow2`, which adds the apps and
settings. Runs use the disk named in `var/vm/CURRENT`.

**Base image** (23 GB unpacked):

```bash
curl -L -o var/vm_images/Ubuntu.qcow2.zip https://huggingface.co/datasets/xlangai/ubuntu_osworld/resolve/main/Ubuntu.qcow2.zip
(cd var/vm_images && unzip Ubuntu.qcow2.zip && rm Ubuntu.qcow2.zip)
docker pull happysixd/osworld-docker@sha256:0e6497a9295647cf05bf2b2af522fdd79bdeba2737595259cab310a3bcf6baa9
```

**The Computer use disks, fast path: copy them** from a machine that has them (about 9 GB, plus the 0.5 GB app
bundle kit). The script copies, points the overlay at its new backing file, and checks it:

```bash
bash scripts/fetch_vm_disks.sh <folder with cuw.qcow2> <path to Ubuntu.qcow2> [<kit folder>]
```

**The Computer use disks, slow path: build them.** `worlds/computeruseworld/src/vm/provision/image_spec.yaml` describes the
current version; the bundles it installs (AppImages, debs, wheels) go in `var/vm/kit/` and are checked against
`worlds/computeruseworld/src/vm/provision/kit_SHA256SUMS`. The build steps are in
`worlds/computeruseworld/docs/VM.md` section 10 (create, provision, firstrun, layouts, finalize).

**Verify** (needs KVM and docker, no keys, nothing billed):

```bash
bash worlds/computeruseworld/scripts/vm_up.sh 21 --owner me --fresh
curl -sf http://127.0.0.1:15121/ >/dev/null && echo "slot 21 answers"
var/envs/tau2av/bin/python worlds/computeruseworld/scripts/vm_smoke.py --slot 21
bash worlds/computeruseworld/scripts/run_text_episode.sh calc_e1 oracle_check --slot 21 --agent oracle
bash worlds/computeruseworld/scripts/vm_down.sh 21 --owner me
```

Slot K listens on `127.0.0.1:151K` (slot 21 is port 15121). Slots run from 21 to 29.

## 6. Keys

Copy the template and fill in the values. Never commit or print the filled files.

```bash
cp .env.example harness/.env.calcworld
mkdir -p var/keys && chmod 700 var/keys
```

| key | where | needed by |
|---|---|---|
| `AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION` | `harness/.env.calcworld` | every live call: GPT-6 Luna runs the user simulator's lines and its auxiliary LLM; GPT-5.6 Luna is the user simulator's fallback; GPT-6 Astra is the brain of the open models and of GPT Live (Azure); GPT-Realtime runs on the same Azure resource |
| `CALC_LUNA_AZURE_DEPLOYMENT` | `harness/.env.calcworld` | the Azure deployment name of GPT-6 Luna |
| `GEMINI_API_KEY` | `harness/.env.calcworld` | Gemini Live |
| `ELEVENLABS_API_KEY` | `harness/.env.calcworld` | every live call (the user's voice); A2 also uses it for ASR and its own voice |
| `S2S_OPENAI_LIVE_API_KEY` | `var/keys/openai_live.env` | GPT Live (both bridges) |
| `OPENROUTER_API_KEY` | `var/keys/openrouter.env` | A2 (Claude Sonnet 5.5 brain) |

The `AZURE_OPENAI_*` names in `.env.example` are accepted as aliases of the `AZURE_*` names.

**What the Azure fields mean** (no value is shipped; every one comes from your own Azure resource, in the Azure portal
under the resource's "Keys and Endpoint" and "Deployments"):

| field | what it is | format |
|---|---|---|
| `AZURE_API_KEY` | the resource's key | a long string; never print it |
| `AZURE_API_BASE` | the resource's endpoint URL | `https://<your-resource>.openai.azure.com` (or `.services.ai.azure.com` for an AI Foundry resource) |
| `AZURE_API_VERSION` | the API version the resource accepts | a dated string such as `2025-04-01-preview` |
| `CALC_LUNA_AZURE_DEPLOYMENT` | the deployment name you gave GPT-6 Luna | often the model's own name, `gpt-6-luna`; the worlds call it as `azure/responses/<deployment>` |
| `AZURE_LUNA_API_BASE` | only when GPT-6 Luna is deployed on a second resource that takes the same key | `https://<your-resource>.services.ai.azure.com`; empty means `AZURE_API_BASE` |

`worlds/computeruseworld/config/world.yaml` (`screen_user` `api_base: "${AZURE_LUNA_API_BASE}"`) and Smart home world's user
simulator read `AZURE_LUNA_API_BASE` when a call is made; nothing in the package names a real resource.

## 7. Services and health checks

Start only what the agent under test needs. Each start script binds `127.0.0.1`, writes its PID next to itself and
logs under `var/runs/` or `var/tmp/`.

| service | start | health check | needed by |
|---|---|---|---|
| VAP listener sidecar (CPU) | `bash harness/duplex_user/listener/start_sidecar.sh` (port 8890; `run_full.sh --go` also starts it when down) | `curl -sf http://127.0.0.1:8890/healthz` | every live call |
| GPT Live bridge, Astra on OpenAI | `bash baselines/open_runs/start_gptlive_bridge.sh` (port 8782) | `curl -sf http://127.0.0.1:8782/healthz` | AGENT=gptlive |
| GPT Live bridge, Astra on Azure | `bash baselines/open_runs/start_gptlive_azure_bridge.sh` (port 8784) | `curl -sf http://127.0.0.1:8784/healthz` | AGENT=gptlive-az |
| GPT Live bridge, Astra on Azure, own log folder | `BRIDGE_ENV_FILES="var/keys/openai_live.env harness/.env.calcworld" bash baselines/live_bridge/start_gptlive_azastra.sh var/runs/bridge_logs/azastra` (port 8789) | `curl -sf http://127.0.0.1:8789/healthz` | manual calls (section 8) |
| GPT-Realtime bridge | `bash baselines/open_runs/start_gptrt_bridge.sh` (port 8781) | `curl -sf http://127.0.0.1:8781/healthz` | AGENT=gptrt |
| A2 bridge (closed cascade) | `bash baselines/open_runs/start_a2_bridge.sh` (port 8775) | `curl -sf http://127.0.0.1:8775/healthz` | AGENT=a2 |
| A1 servers (open cascade, GPU) | `nohup bash baselines/cascade/serve.sh asr > var/tmp/a1_asr.log 2>&1 &` (8102), `nohup bash baselines/cascade/serve.sh brain > var/tmp/a1_brain.log 2>&1 &` (8100), `nohup bash baselines/fish_drama3/serve.sh > var/tmp/a1_fish.log 2>&1 &` (8870) | `curl -sf http://127.0.0.1:8102/v1/models` and the same on 8100; for Fish, `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8870/` prints a code other than 000 once it listens | AGENT=a1 |
| A1 bridge | `bash baselines/open_runs/start_a1_bridge.sh` (port 8774) | `curl -sf http://127.0.0.1:8774/healthz` | AGENT=a1 |
| Gander ASR (GPU or CPU) | `nohup bash baselines/live_bridge/gander_asr.sh --device cuda > var/tmp/gander_asr.log 2>&1 &` (port 8995) | `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8995/` prints a code other than 000 | Gander |
| Gander bridge (GPU) | `bash baselines/open_runs/start_bridge.sh gander` (port 8765) | `curl -s http://127.0.0.1:8765/healthz \| grep '"brain": true'` | AGENT=gander-astra |
| Venus bridge (GPU) | `bash baselines/open_runs/start_bridge.sh venus` (port 8766) | `curl -s http://127.0.0.1:8766/healthz \| grep '"brain": true'` | AGENT=venus-astra |
| DuplexOmni stack (GPU) | `DUPLEXOMNI_GPU=0 bash baselines/live_bridge/duplexomni_stack.sh start` (thinker 19999, talker 20000, orchestrator 21000; waits until all answer, up to 30 min) | `bash baselines/live_bridge/duplexomni_stack.sh status` and `curl -s http://127.0.0.1:21000/health` (`active_session_id` must be empty between calls) | DuplexOmni |
| DuplexOmni bridge | `bash baselines/open_runs/start_bridge.sh duplexomni --backend-opt temperature=0.8 --backend-opt prompt=session --backend-opt think=model --backend-opt ctx_budget_tokens=9000 --backend-opt ctx_trim_tokens=6000 --backend-opt keep_frames=3` (port 8768) | `curl -s http://127.0.0.1:8768/healthz \| grep '"brain": true'` | AGENT=duplexomni-astra |

Stop a bridge with `kill -TERM $(cat baselines/open_runs/pid_bridge_<model>.txt)` (or the `pid_*.txt` beside the
start script). Stop the DuplexOmni stack only with `duplexomni_stack.sh stop`: it signals each wrapper, and killing a
vLLM engine process directly leaves GPU memory held.

## 8. Run one task, then a batch, per agent

Computer use runs go through one runner, `harness/duplex_user/tools/run_full.sh`. It picks the agent from `AGENT`, the tasks
from a batch of `tasks/computer_use.txt` (batch 1 is the first 30 tasks, batch 2 the next 30 and so on; narrow a batch with
`ONLY`), and runs each call on a fresh VM with the standard settings: video plus the zoom tool, every cue on, the user's voice
from ElevenLabs v4 Turbo. Without `--go` it is a dry run that prints what it would do. Every live call is billed. To run
any world's slice of the 360 tasks with one command, see `docs/EVALUATE_YOUR_MODEL.md` and `tools/evaluate/run_slice.py`.

```bash
# dry run: what batch 1 would do for Gemini
bash harness/duplex_user/tools/run_full.sh 1
# one task
ONLY=calc_e1 AGENT=gemini RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go
# a batch, three calls at once on VM slots 21, 22 and 23
PAR=3 AGENT=gemini RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go
```

| baseline | start first (section 7) | AGENT | one task | batch |
|---|---|---|---|---|
| Gemini Live | sidecar | `gemini` | `ONLY=calc_e1 AGENT=gemini RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=3 AGENT=gemini RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` |
| GPT Live (Astra on OpenAI) | GPT Live bridge 8782 | `gptlive` | `ONLY=calc_e1 AGENT=gptlive RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=2 AGENT=gptlive RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` |
| GPT Live (Astra on Azure) | GPT Live Azure bridge 8784 | `gptlive-az` | `ONLY=calc_e1 AGENT=gptlive-az RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=2 AGENT=gptlive-az ...` as above |
| GPT-Realtime | GPT-Realtime bridge 8781 | `gptrt` | `ONLY=calc_e1 AGENT=gptrt RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=2 AGENT=gptrt ...` |
| A1 (open cascade) | A1 servers, A1 bridge 8774 | `a1` | `ONLY=calc_e1 AGENT=a1 RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=1` (one GPU stack serves one call well) |
| A2 (closed cascade) | A2 bridge 8775 | `a2` | `ONLY=calc_e1 AGENT=a2 RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=2 AGENT=a2 ...` |
| Gander + Astra brain | Gander ASR, Gander bridge 8765 | `gander-astra` | `ONLY=calc_e1 AGENT=gander-astra RUN=try1 SLOT0=21 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=1 AGENT=gander-astra RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` |
| Venus + Astra brain | Venus bridge 8766 | `venus-astra` | `ONLY=calc_e1 AGENT=venus-astra RUN=try1 SLOT0=22 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=1 AGENT=venus-astra RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` |
| DuplexOmni + Astra brain | DuplexOmni stack, DuplexOmni bridge 8768 | `duplexomni-astra` | `ONLY=calc_e1 AGENT=duplexomni-astra RUN=try1 SLOT0=23 bash harness/duplex_user/tools/run_full.sh 1 --go` | `PAR=1 AGENT=duplexomni-astra RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go` |

Notes:

- `RUN` names the run; a task already recorded under the same `RUN` and agent is skipped, so a stopped batch restarts
 where it stopped. `SLOT0` is the first VM slot; parallel workers use `SLOT0`, `SLOT0+1` and so on.
- The open models run one call at a time (`PAR=1`): each call holds the model's single session.
- DuplexOmni takes one caller at a time and hanging up waits for its speech engine to drain. Start each call only after
  `curl -s http://127.0.0.1:21000/health` shows an empty `active_session_id`; the bridge also waits for a free line and
  fails the call setup loudly instead of running silent (`baselines/live_bridge/README.md`, "DuplexOmni: session hand-over").
  Check the first call before a series: agent audio over 0 s and the talker keeping up with real time.
- The GPT Live bridge in its own log folder (8789) has no `AGENT` value; point one call at it with
 `--calc-set live.endpoint=ws://127.0.0.1:8789/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent`
 through `harness/duplex_user/tools/run_lab_episode.sh`.

### The silence rule

When the line goes quiet, the user simulator follows one shared rule, `harness/src/tau2/user/silence.py`
(`silence_policy`), modelled on Tau Voice's design:

| setting | value | what it does |
|---|---|---|
| `note_after_s` | 4.0 s | after 4 s with nobody speaking, her next decision carries a note such as "(both quiet for 4 s; nothing has changed on the screen)" |
| `repeat_note_every_s` | 4.0 s | every further 4 s of the same quiet adds another note |
| `nudge_after_s` | 12.0 s | after 12 s with no speech, no agent tool activity and no screen change, she checks in regardless |

A note is not an order: if the agent said it is working, a tool is running or the screen is changing, she waits; if
nothing is happening, she checks in ("Hello? Are you still there?"). The values live only in the module; no world
config sets a silence or check-in timer (`harness/tests/test_silence_policy_all_worlds.py` fails if one does). Each
call writes `silence.json` into its record (settings, counts, every note and nudge), a `silence` entry in
`run_meta.json`, and `silence_note` / `silence_nudge` events rows; the call page shows a "Silence notes / nudges"
tile.

## 9. Results, rescoring, pages, spend

| what | where |
|---|---|
| call records | `var/runs/computeruseworld/scenarios/<task>/video_zoom_cues_all/<RUN>_<AGENT>_s2_<task>_<stamp>/` |
| the score of a call | `post/evaluation.json` inside the record |
| runner logs | `var/runs/logs/<RUN>_<AGENT>_b<batch>_<stamp>.log` (one more per slot) |
| call pages | `worlds/computeruseworld/experiments/scenarios/<task>/video_zoom_cues_all/<call>/page/` |
| run results page | `var/runs/review/<RUN>.html` for Gemini, `var/runs/review/<RUN>_<AGENT>_s2.html` for the others |
| bridge logs | `var/runs/bridge_logs/` |

Rescore one call, then rebuild its page and the run page:

```bash
cd harness
PY="env PYTHONNOUSERSITE=1 PYTHONPATH=src ../var/envs/tau2av/bin/python -s"
$PY ../worlds/computeruseworld/scripts/evaluate.py score <record folder>
$PY scripts/make_call_page.py <call folder>                                  # the call's viewer page (below)
$PY duplex_user/tools/build_full_run_page.py --run try1                       # Gemini
$PY duplex_user/tools/build_full_run_page.py --run try1 --tag gptlive_s2      # any other agent: <AGENT>_s2
cd ..
python3 -m http.server 8899 --bind 127.0.0.1 --directory var/runs      # then open http://127.0.0.1:8899/review/try1.html
```

**Per-call viewer page, every world** (the call's video, transcript and scores side by side): the harness's universal
viewer, from `harness/`: `env PYTHONNOUSERSITE=1 ../var/envs/tau2av/bin/python -s scripts/make_call_page.py <call folder> [--world computeruseworld|homeworld] [--media copy|link] [--out DIR]`.
It writes `<call folder>/page/index.html` from the media already in `<call folder>/page/` (with no video yet it shows a
"No video for this call yet" card). Offline, nothing billed.

**Spend.** Every billed call reserves money in a shared ledger before it starts and settles the real cost after it
ends: `~/.cache/calcworld/budget_ledger.jsonl`. `run_full.sh` refuses to start when the settled total plus 7 USD per
call would pass `ledger_cap_usd` (1000 USD) or the call count would pass `ledger_cap_runs` (500); both caps are in
`worlds/computeruseworld/config/world.yaml` under `calc.budget`. Open-model calls (local agent, only the user simulator
and the Astra brain billed) use `~/.cache/calcworld/budget_ledger_open.jsonl`, which has no cap. Each call stops at 10 minutes.

## 10. Troubleshooting

| symptom | cause | fix |
|---|---|---|
| "a check failed: nothing started" | one of the start checks failed: load, ledger, sidecar or a busy slot; the log says which | read the first lines of the runner log in `var/runs/logs/` |
| "load ... too high" | `run_full.sh` refuses to start when the 1-minute load is 30 or more (the drivers wait for under 28) | wait, or stop other heavy jobs; on a bigger machine with more cores this check is conservative |
| DuplexOmni calls with no agent audio | the previous call's session was still active; the talker's audio channel was refused | start each call only after `127.0.0.1:21000/health` shows no active session; if it stays busy, restart the stack (`duplexomni_stack.sh stop`, then `start`) |
| DuplexOmni voice lags, calls drift | the talker is slower than real time when it shares a GPU | give DuplexOmni a GPU to itself |
| CUDA out of memory on start | another model is on the same GPU | `nvidia-smi`; one open model per GPU; set `CUDA_VISIBLE_DEVICES` or `DUPLEXOMNI_GPU`; lower `THINKER_GPU_MEM_UTIL`, `BRAIN_UTIL` or `ASR_UTIL` only if the model still fits |
| GPU memory stays held after a stop | a vLLM engine process was killed directly and its child kept the memory | stop with `duplexomni_stack.sh stop` or SIGTERM to the wrapper PID; find leftovers with `nvidia-smi` and stop them by PID |
| a bridge agent fails fast with "bridge ... is down" | the bridge for that `AGENT` is not running or not in brain mode | start it (section 7) and check `/healthz` |
| `vm_up: no base image` | the OSWorld base image is missing | section 5 |
| VM slot will not start | KVM missing or a container of the same slot still exists | `ls -l /dev/kvm`; `bash worlds/computeruseworld/scripts/vm_down.sh <slot> --owner me` |
| tests skip with `_live` in the name | they need a running VM slot | `CUW_LIVE_SLOT=21` after `vm_up.sh 21 ...` |

## 11. Smart home world

**In plain words.** Smart home world needs much less than Computer use world: no virtual machines and no GPU. It needs a second,
small Python environment that drives AI2-THOR (the 3D house), a virtual screen for AI2-THOR to draw on (Xvfb, on the
CPU), and AI2-THOR's own house program, which downloads itself the first time it starts. Everything else (the tasks,
the 3D objects, the robot-hand pointer, the sounds and music, the scorer) is in the package.

One line to say out loud: Smart home world is the harness env, one small AI2-THOR env and a virtual screen; the house
downloads itself on first start.

Every command runs from the package root. `PY` below is the harness Python:

```bash
PY="env PYTHONNOUSERSITE=1 TMPDIR=var/tmp var/envs/tau2av/bin/python -s"
```

### 11.1 Machine

| item | what is needed | how to check |
|---|---|---|
| CPU | AI2-THOR renders on the CPU (Mesa llvmpipe). One live call uses about 4 to 8 cores; the smooth replay renders use 4 threads each. 16 cores or more is comfortable | `nproc` |
| RAM | about 4 GB per AI2-THOR process; 16 GB for one call plus one replay render | `free -g` |
| disk | about 1 GB for AI2-THOR's house program, about 20 MB per call record (more with the replay video) | `df -h` |
| system packages | Xvfb and Mesa OpenGL for AI2-THOR, ffmpeg for pages and videos | `which Xvfb ffmpeg` |
| GPU, KVM, docker | not needed | |

```bash
sudo apt-get install -y xvfb libgl1-mesa-dri libglu1-mesa mesa-utils ffmpeg
```

`worlds/homeworld/src/sim/thor_common.py` starts a private Xvfb per AI2-THOR process (display `:77` upwards,
`-nolisten tcp`, so no network port) and waits up to 30 s for it to come up. ffmpeg is taken from `$DWO_FFMPEG`, then
the `PATH`; a static build in `var/tmp/ffmpeg-static/ffmpeg-7.0.2-amd64-static/` (`worlds/homeworld/config/world.yaml`
`paths.ffmpeg_dir`) is used first when present.

### 11.2 Folders

`bash scripts/setup_paths.sh` (section 2) also makes Smart home world's places:

| place | what | setting |
|---|---|---|
| `var/homeworld_home/` | AI2-THOR's home: its downloaded house program (`.ai2thor/releases/`), the Unity log. About 1 GB | `HW_THOR_HOME_DIR` in `config/paths.env`, or `$THOR_HOME` |
| `worlds/homeworld/experiments/` | a link to `var/runs/homeworld_experiments/`: every call record, score and page, and Smart home world's spend ledger `world/spend.tsv` | `$HOMEWORLD_SPEND_LEDGER` for the ledger |
| `worlds/homeworld/var/` | a link to `var/`, because `worlds/homeworld/config/world.yaml` `paths` are relative to the world folder | |

### 11.3 Python environments

Smart home world uses two:

| env | Python | requirements | what it is for |
|---|---|---|---|
| tau2av | 3.12 | `harness/requirements-cuw.txt` (section 3) | the call, the user simulator, scoring, pages, tests. The same env as Computer use world; Smart home world needs nothing more in it |
| homeworld | 3.10.13 | `requirements/homeworld.txt` (ai2thor 5.0.0, prior 1.0.3, numpy, pillow) | the AI2-THOR sidecar only: the harness process never imports ai2thor, it starts `worlds/homeworld/src/sim/thor_sidecar_main.py` under this env and talks to it over stdin and stdout |

```bash
uv venv --python 3.10.13 var/envs/homeworld
uv pip install --python var/envs/homeworld/bin/python -r requirements/homeworld.txt
```

The harness finds it through `worlds/homeworld/config/world.yaml` `paths.thor_python` (`var/envs/homeworld/bin/python`,
or `$HOMEWORLD_PY`).

### 11.4 AI2-THOR's house program (downloaded on first start)

AI2-THOR 5.0.0 downloads its Linux build, `thor-Linux64-f0825767cd50d69f666c7f282e54abfe58f1e917` (about 1 GB), into
`var/homeworld_home/.ai2thor/releases/` the first time a sidecar starts, then reuses it. The simplest way to fetch it
and check the whole render path at once is the offline call on the real house in 11.6 step 3: it downloads the build,
starts Xvfb, loads the house and the 3D objects and renders every frame, with nothing billed. To skip the download,
copy `homeworld_home/.ai2thor/` from a machine that has it into `var/homeworld_home/.ai2thor/`.

The 3D objects of the tasks (the kitchen hood in three states, three smart speakers in three states, the socket,
the lamp cord plugged and unplugged, the roller blind) are built and shipped in `worlds/homeworld/data/assets/build/`
(`PIPELINE.md` beside them explains how they were made and loaded). The robot-hand pointer and the plug props
are in `worlds/homeworld/data/pointer/`. The lamps are AI2-THOR's own, from inside its build. Nothing to download.

### 11.5 Keys and services

The keys are those of section 6, in `harness/.env.calcworld`:

| key | needed by Smart home world for |
|---|---|
| `AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION`, `CALC_LUNA_AZURE_DEPLOYMENT`, and `AZURE_LUNA_API_BASE` when Luna is on a second resource | GPT-6 Luna, the user simulator's line model and its auxiliary LLM, through Azure (`azure/responses/gpt-6-luna`); fields explained in section 6 |
| `ELEVENLABS_API_KEY` | the user's voice (Jessica by default) and, for re-rendering, the housemate lines |
| `GEMINI_API_KEY` | only when Gemini Live is the agent (the world's default `call.model`) |
| `S2S_OPENAI_LIVE_API_KEY` in `var/keys/openai_live.env` | GPT Live through the bridge (section 7) |
| `OPENROUTER_API_KEY` in `var/keys/openrouter.env` | only for a model routed through OpenRouter (`worlds/homeworld/config/world.yaml` `paths.openrouter_key_file`) |

Services (section 7): the VAP listener sidecar on 127.0.0.1:8890 (the user's ears; offline calls use a stub), and for
GPT Live the GPT Live bridge with Astra on Azure, `bash baselines/open_runs/start_gptlive_azure_bridge.sh`, on
127.0.0.1:8784. The reference runs use exactly this bridge and the model name `gpt-live-1-azastra-medium`.
`--model` also accepts `gpt-live-1-astra-medium` (8782), `gpt-realtime-2.1-medium` (8781), `cascade-a1-open` (8774),
`cascade-a2-closed` (8775); `--bridge-port` points at another instance.

### 11.6 Check, run, score

Offline checks first: `bash scripts/run_offline_checks.sh homeworld` (fake world, no keys, no AI2-THOR, nothing billed).
Then `worlds/homeworld/README.md` takes over: validate the 68 tasks (`tasks/smart_home.txt`), one offline call on the fake
world and on the real AI2-THOR house (the real house downloads its build on first use and takes a few minutes on the CPU),
one live call, the whole world's slice, where records go and how a call is scored. A live call is refused unless the bridge
is up and the spend ledger has room.

### 11.7 Spend

Smart home world keeps its own ledger, `worlds/homeworld/experiments/world/spend.tsv`; a live call is refused when the ledger
plus the call's reservation (`call.ledger_reserve_usd`) would pass `run.ledger_cap_usd` in `worlds/homeworld/config/world.yaml`.
**The cap is the operator's choice:** set it to what you mean to spend. Calls also reserve on the shared ledger of section 9
(`~/.cache/calcworld/budget_ledger.jsonl`). Each call stops at 10 minutes.

### 11.8 Troubleshooting

| symptom | cause | fix |
|---|---|---|
| `no AI2-THOR interpreter at ...` | the homeworld env is missing | 11.3 |
| `Xvfb :NN did not come up` | Xvfb not installed, or the machine is so loaded it took over 30 s | `which Xvfb`; lower the load |
| the first THOR call is slow or times out at start | AI2-THOR is downloading its 1 GB build | 11.4; `--thor-timeout-s 120` gives more room |
| `live call refused: ledger` | Smart home world's ledger would pass `run.ledger_cap_usd` | 11.7 |
| a GPT Live call fails at once | the bridge on 8784 is down or has two sessions already | `curl -sf http://127.0.0.1:8784/healthz` (section 7) |
| frames black or grey | Mesa OpenGL missing in the Xvfb | `sudo apt-get install -y libgl1-mesa-dri libglu1-mesa` |

## 12. Metrics that run beside the worlds (TOR@2, S_BC, response latency, dead air, stage time, cue reaction, UTMOSv2, voice flip)

**In plain words.** Each world scores its own tasks and cues (pass_task, pass_cue, pass_overall, sections 9 and 11.8).
The metrics in `metrics/` are the same for every world: they read the call records only (the two voice tracks and the
event log), never import the harness or a world, and write their outputs under `var/runs/review/`. One line each is
in `metrics/METRICS_ONE_LINERS.md`; the conversational rules and their sources are in `metrics/README.md`.

| metric | env | command (from `metrics/`) | output |
|---|---|---|---|
| TOR@2, S_BC and the other conversational metrics | tau2av | `$PY -m dwmetrics.report --world computeruseworld --tag <run name> --agents gemini,gptlive-az` | `var/runs/review/metrics_run/` |
| response latency, dead air during tool work, time to finish each stage, cue reaction time | tau2av | `$PY -m dwmetrics.work_report --world computeruseworld --agent gemini --call-regex '^<run name>_'` (add `--verdicts <results.json>` to use another protocol's pass verdicts) | `var/runs/review/work_metrics/<world>__<agent>/` |
| UTMOSv2 (plus UTMOS22, DNSMOS, NISQA), per agent turn | metrics-audio | `PYTHONPATH=. $PA run_audio.py --kind mos` | `var/runs/review/audio_metrics/mos/<world>/<call>.json` |
| voice flip, per 3 s window | metrics-audio | `PYTHONPATH=. $PA run_audio.py --kind voice` | `var/runs/review/audio_metrics/voice/<world>/<call>.json` |

Set up the audio env and its models once (open weights only; about 3 GB, nothing billed, no keys):

```bash
bash baselines/env_setup/setup_envs.sh metrics-audio
bash metrics/fetch_models.sh
```

Then, from `metrics/` (`run_audio.py` skips calls already scored, so it can be stopped and restarted; `--agent`,
`--world` and `--shard i/n` narrow or split a run; `--limit 1` scores one call first):

```bash
cd metrics
PY="env PYTHONNOUSERSITE=1 ../var/envs/tau2av/bin/python -s"
PA="env PYTHONNOUSERSITE=1 ../var/envs/metrics-audio/bin/python -s"
$PY -m pytest -q                                               # the conversational metrics' offline tests
PYTHONPATH=. $PA run_audio.py --kind mos --agent gemini --limit 1
PYTHONPATH=. $PA run_audio.py --kind voice --agent gemini --limit 1
cd ..
```

Notes:

- UTMOSv2 builds its spectrograms on the CPU; one call takes about 1 to 2 minutes on one core. Shard over a few
 workers (`--shard 0/4` ... `--shard 3/4`) for a full run, and keep `OMP_NUM_THREADS` small per worker.
- The model caches are pointed into `var/` by `metrics/dwmetrics/paths.py` (`HF_HOME`, `TORCH_HOME`, and
 `UTMOSV2_CHACHE`, UTMOSv2's own variable, spelled as the library spells it); a value already set in the
 environment wins.
- A GPU is used when present (`DWM_DEVICE`, default `cuda:0`); NISQA runs as its own process inside
 `var/models/mos/NISQA/`.


## 13. Pedestrian world

**In plain words.** A simulated user wears smart glasses in a 3D model of Midtown Manhattan and phones an assistant to
be guided, on foot, to three places in a row. The assistant sees what the glasses see (1 frame a second) and hears the
user; it has map tools but no compass. The walker moves corner to corner on the real street grid, so every stop is
judged from where the walker actually stood, not from what anyone said.

One line to say out loud: Pedestrian world checks whether a voice assistant can walk someone through a real city from
what it sees and hears.

The 45 tasks (17 Easy, 14 Medium, 14 Hard) are listed in `tasks/pedestrian.txt`, one YAML each in
`worlds/pedestrianworld/config/scenarios/`. Validating, running and scoring them is in [worlds/pedestrianworld/README.md](worlds/pedestrianworld/README.md); this section is the machine setup.

What ships: the code, the tasks, the frozen map release (`releases/`, 4.8 MB), the built 3D city the page loads
(`web/public/real`, 25 MB) and the open-data index (`web/data/open`, `web/data/real`). What you build: the browser page.

1. **Node and the page** (Node 20 or newer, on PATH or `PEDESTRIANWORLD_NODE`):
   ```bash
   cd worlds/pedestrianworld/web && npm ci && npx playwright install chromium && npm run build && cd ../../..
 ```
 The call's city runs headless in Chromium (`web/tools/sidecar.mjs`); nothing listens on a network port.
2. **Python:** the harness env `var/envs/tau2av` (section 3) runs everything; the map tools alone need
 `worlds/pedestrianworld/requirements-map.txt`.
3. **Tests** (offline, no keys):
   ```bash
   cd worlds/pedestrianworld && env PYTHONNOUSERSITE=1 ../../var/envs/tau2av/bin/python -s -m pytest tests -q -p no:cacheprovider
 ```
4. **One free call** (an offline stand-in assistant, nothing billed):
   ```bash
   cd worlds/pedestrianworld && ../../var/envs/tau2av/bin/python -s scripts/run_call.py <task id> --assistant perfect --no-render --no-page --out ../../var/tmp/ped_dry
 ```
5. **Live calls** (billed). Keys in `harness/.env.calcworld` (section 6): the user simulator
 (GPT-6 Luna on Azure, GPT-5.6 Luna as fallback) and its voice (ElevenLabs), and the agent's. Agents: `--model
 gpt-live-1-azastra-medium` (the GPT Live bridge, section 7), `--model gemini-3.8-live`, `--model gemini-4-live`, `--model gander` (the open
 model's bridge in brain mode with GPT-6 Astra medium, port 8771). One batch:
   ```bash
   cd worlds/pedestrianworld && MODEL=gemini-3.8-live PREFIX=gem PAR=3 OUT=experiments/results.tsv bash scripts/run_batch.sh <task id> <task id>
 ```
 `run_batch.sh` runs the tests and writes one audited line per call. Every call stops at 10 minutes; there is no money cap per call.
6. **Scores:** each call writes `record/stages.json` (strict grading by default: the walker stood 2 s within 5 m of the
 door, on its side of the street; `src/call/scoring.py` `GRADING`). Records go to `worlds/pedestrianworld/experiments/`
 (`PEDESTRIANWORLD_EXPERIMENTS`).

## 14. Minecraft world

**In plain words.** A simulated player shares their Minecraft screen on a live call and asks the assistant for three linked
building steps; along the way a chat message, a danger on screen or a change of mind tests whether the assistant notices.
A checker reads the live game and the call record, so every step is judged from the game's own state.

One line to say out loud: Minecraft world checks whether a voice assistant can guide a build in a real game from what it
sees and hears, while the call keeps interrupting.

The 68 tasks are listed in `tasks/minecraft.txt`, one YAML each in `worlds/minecraftworld/config/scenarios/`; the world's guide is
[worlds/minecraftworld/README.md](worlds/minecraftworld/README.md) and the task format is its `CONTRACT.md`. The engine code
(the build world, the stage and cue loop, the live call rig) ships in `worlds/minecraftworld/engine/`.

What ships: the code, the tasks, the prompts and tools. What stays on the machine (never in the package): the game, its venv,
run records, logs and caches.

1. **The game.** Minecraft Java 1.16.5 through MineStudio (MCP-Reborn), which needs **Python 3.10** and **JDK 8** (the game
 dies on later Java: JAXB was removed after 8). Install JDK 8 beside the system Java (no system-wide change is needed), and
 `xvfb-run`. The game draws in software (Mesa, `LIBGL_ALWAYS_SOFTWARE=1`) under Xvfb; the GPU is not used.
2. **The game's venv** (Python 3.10, `minestudio` 1.1.6) at `var/envs/minestudio`, or anywhere with `MCW_ENGINE_PY` pointing at
 its `bin/python` (`config/world.yaml` `paths.engine_python`). Two small packages the harness modules need inside it
 (deepdiff, python-dotenv) go in `var/pylib_mc` (`MCW_SIDE_PACKAGES`); the tests use `var/pylib_mc_test`.
3. **The game's working folder** at `var/minestudio`, or `MC_ENGINE_WORK`: it holds the MineStudio adapter
 (`adapters_minestudio.py`, which sets JDK 8 first on `PATH`, software GL and the engine folders) and MineStudio's game
 build (`MINESTUDIO_DIR`, about 445 MB). Point `TMPDIR` and the JVM's `-Djava.io.tmpdir` at a disk with room.
4. **Keys** in `harness/.env.calcworld` (section 6): the agent's, the player's model (GPT-6 Luna on Azure, GPT-5.6 Luna as
 fallback) and ElevenLabs for her voice. `config/world.yaml` `run.elevenlabs_key` names which ElevenLabs key a call uses
 (a plan that allows many requests at once; the default plan's 3 voided calls when many ran together) and its key file
 (`MCW_ELEVENLABS_ENV_FILE` overrides it). Values are never printed.
5. **The listening server** (VAP, `127.0.0.1:8890` or `$LAB_VAP_URL`): the player backchannels and cuts in through it, as in
 the other worlds (section 12).
6. **Check, then one free call, then one live call:**
   ```bash
   cd worlds/minecraftworld
   PY=${MCW_ENGINE_PY:-../../var/envs/minestudio/bin/python}
   $PY scripts/mc_tasks.py validate $(sed 's|^|config/scenarios/|; s|$|.yaml|' ../../tasks/minecraft.txt)   # the format checks, free
   PYTHONPATH=../../var/pylib_mc_test $PY -m pytest tests -q -p no:cacheprovider  # offline tests, free
   scripts/run_call.sh <task id> --name gate_try                              # oracle replay in the real game, free
   scripts/run_call.sh <task id> --live --name live_try                       # one live call, billed
 ```
 The world's README gives the command for the whole set and for the rates.
7. **Game speed.** Read `game_ticks_per_s` in each call's `outcome.json`: about 16 is normal, 14.5 the floor. Under a
 heavy machine load (load average above 100) the game falls behind the call clock, which is a harness confound; run 4 to 5
 calls at once and move slow or void calls aside with `scripts/requeue_slow.py`, then rerun them.
8. **Records** go to `worlds/minecraftworld/experiments/` (`MCW_RUNS`). Each call keeps the frames the agent was sent
 (`sent_frames/`, 1 a second) and a dense capture of the game (`frames.tar`, for a smooth video; large, about 0.2 to 0.5 GB
 a call).

## 15. In-car assistance world

**In plain words.** A simulated driver talks to an in-car voice assistant while the car drives through San Francisco and
Oakland on a map; the assistant sees the car's camera view and a dashboard and hears the driver. Each task has three linked
requests and three things that happen on the road that the assistant should act on or leave alone.

The 45 tasks are listed in `tasks/in_car.txt`, one YAML each in `worlds/drivingworld/config/scenarios/`. The machine setup
(open map data, the city page, 3D models and audio, keys, the browser) is in `worlds/drivingworld/SETUP.md`; the world's
README (`worlds/drivingworld/README.md`) validates the tasks offline, runs one offline, runs one live and runs the 45 tasks.
Its offline tests run with the rest in `bash scripts/run_offline_checks.sh drivingworld`.
