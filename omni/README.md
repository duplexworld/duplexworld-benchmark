<div align="center">
 <img src="assets/duplexworld_omni.webp" alt="DuplexWorld-Omni: computer use, smart home, pedestrian, Minecraft and in-car worlds" width="420">
</div>

## DuplexWorld-Omni: Live Benchmarking of Full-Duplex Audio-Visual Agents on Everyday Tasks

[![Project Page](https://img.shields.io/badge/Project_Page-6A4CB8?style=for-the-badge&logo=data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZD0iTTQgMTZ2LTRhOCA4IDAgMCAxIDE2IDB2NCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjZmZmIiBzdHJva2Utd2lkdGg9IjIuNCIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIi8%2BPHJlY3QgeD0iMS42IiB5PSIxMy42IiB3aWR0aD0iNS4yIiBoZWlnaHQ9IjguNCIgcng9IjIuNiIgZmlsbD0iI2ZmZiIvPjxyZWN0IHg9IjE3LjIiIHk9IjEzLjYiIHdpZHRoPSI1LjIiIGhlaWdodD0iOC40IiByeD0iMi42IiBmaWxsPSIjZmZmIi8%2BPC9zdmc%2B)](https://duplexworld.github.io/omni/) [![Dataset](https://img.shields.io/badge/HF_Dataset-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni) [![arXiv](https://img.shields.io/badge/arXiv-2612.14354-B31B1B?style=for-the-badge&logo=arxiv&logoColor=white)](https://arxiv.org/abs/2612.14354) [![Setup](https://img.shields.io/badge/Setup-guide-24292F?style=for-the-badge&logo=github&logoColor=white)](SETUP.md) [![License](https://img.shields.io/badge/MIT-4C9A2A?style=for-the-badge&logo=opensourceinitiative&logoColor=white)](../LICENSE)

<div align="center">

**Live, full-duplex calls where the assistant must watch, listen, talk and use tools at once.**

🎬 [Watch example interactions](https://duplexworld.github.io/omni/) · 🤗 [Every recorded interaction on Hugging Face](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni) · ⬆️ [Back to DuplexWorld](../README.md)

</div>

## Overview

DuplexWorld-Omni tests voice assistants the way people use them. A simulated user calls the assistant on a live,
full-duplex call (both can talk at once, interrupt and backchannel) and asks for three linked things in a row. The
assistant hears the user, sees a live view of the world, talks back and acts through the world's tools. While it
works, **cues** happen: something appears on screen, a message arrives, someone else speaks, the user changes their
mind. Some need a response (**positive cues**), some should be left alone (**distractors**). At the end, each world's
checker reads what actually happened in the world and marks every **stage** and **cue** passed or failed.

**In one line:** 360 three-stage tasks in five simulated worlds, each played as a live call, each scored from the world's own record.

Think of it as a video call with a friend who keeps their camera on while asking for help: they point instead of
naming things, someone rings the doorbell halfway through, and they expect the second request to build on the first.

## The five worlds

| World | What the assistant does | What it sees | Final tasks | Folder | Guide |
|---|---|---|---|---|---|
| 💻 **Computer use** | three linked jobs on a real Ubuntu desktop (office, coding, media apps), through app tools | the shared screen | 134 | [`worlds/computeruseworld`](worlds/computeruseworld) | [README](worlds/computeruseworld/README.md) |
| 🏠 **Smart home** | runs lamps, speakers, the thermostat and more in a 3D house (AI2-THOR) | the user's smart glasses | 68 | [`worlds/homeworld`](worlds/homeworld) | [README](worlds/homeworld/README.md) |
| ⛏️ **Minecraft** | helps a player build in a live game, while chat, danger and changes of mind interrupt | the player's view | 68 | [`worlds/minecraftworld`](worlds/minecraftworld) | [README](worlds/minecraftworld/README.md) |
| 🚶 **Pedestrian** | guides the user on foot to three places in a 3D Midtown Manhattan | the user's smart glasses | 45 | [`worlds/pedestrianworld`](worlds/pedestrianworld) | [README](worlds/pedestrianworld/README.md) |
| 🚗 **In-car assistance** | helps a driver through San Francisco and Oakland streets | the dashcam and the car screen | 45 | [`worlds/drivingworld`](worlds/drivingworld) | [README](worlds/drivingworld/README.md) |

The folder names are the ones the code uses; the worlds are called by the names in the first column everywhere else.
All five share one harness (`harness/`, a fork of tau2-bench): the same call runner, the same simulated user (voice,
listening, backchannels, silence rule) and the same rules for what counts as a pass, a fail or a void call.

## The task set

[`tasks/`](tasks/) lists the **360 final tasks** of the benchmark, one file per world (`computer_use.txt`,
`smart_home.txt`, `minecraft.txt`, `pedestrian.txt`, `in_car.txt`). Each line is a task id, and each task is one
YAML file in its world's `config/scenarios/` folder. These 360 are the benchmark.

**The task files and everything they use live on Hugging Face**, in the `benchmark/` folder of the
[dataset](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni): the task YAMLs, their input files and
media, the worlds' music, 3D models, maps and audio. This keeps the code repository small. Fetch them once after
cloning; the script puts every file where the code expects it and checks it against the dataset's manifest:

```bash
pip install huggingface_hub
python scripts/fetch_tasks.py                  # all five worlds, about 700 MB; --world homeworld for one world
```

The fetched folders are listed in [`scripts/benchmark_paths.txt`](scripts/benchmark_paths.txt) and ignored by git.


## Systems evaluated

Gemini Live is the default agent. Every other system runs through the **live bridge** (`baselines/live_bridge/`), a
local server that speaks the Gemini Live protocol and forwards to the model under test: GPT Live 1 (with GPT-6 Astra
for reasoning and tools), the open full-duplex models Gander, Realtime Venus and DuplexOmni, and two cascades (open:
Qwen3-ASR, Qwen3.8, Fish Drama 3; closed: ElevenLabs Scribe, Claude Sonnet 5.5, ElevenLabs voice). Two reference
baselines take one channel away from the same tasks: **Text + Vision** (no audio: a text chat with pictures, GPT-6
Astra) and **Audio-only** (no vision: GPT Live with no frames). How to run each one in each world is in
[docs/BASELINES.md](docs/BASELINES.md); the audio-only guide is [docs/NO_VISION_BASELINE.md](docs/NO_VISION_BASELINE.md).

## Data

Every interaction behind the paper is on Hugging Face:
[CentificResearchLab/duplex-world-omni](https://huggingface.co/datasets/CentificResearchLab/duplex-world-omni). It holds
9,666 interactions (360 tasks, 9 systems, up to 3 trials) with ready-to-load tables of interactions, tasks,
transcripts, tool calls and per-stage and per-cue verdicts, plus each interaction's raw audio, video frames and logs,
and a script that renders any interaction as a captioned video.

## Where to go next

| I want to | Go to |
|---|---|
| get the tasks (first, after cloning) | `python scripts/fetch_tasks.py` ([the task set](#the-task-set)) |
| set up a fresh machine | [SETUP.md](SETUP.md) |
| check the install without keys, a VM or a GPU | `bash scripts/run_offline_checks.sh` (all test suites; add a part name such as `harness` or `homeworld` for one) |
| run one world | its README, linked in [the five worlds](#the-five-worlds) table |
| **test my own agent or model** | [docs/EVALUATE_YOUR_MODEL.md](docs/EVALUATE_YOUR_MODEL.md) |
| run the baselines from the paper | [docs/BASELINES.md](docs/BASELINES.md), [docs/NO_VISION_BASELINE.md](docs/NO_VISION_BASELINE.md) |
| score my runs | `python tools/evaluate/score_runs.py --system <name> --runs 1=<records folder>` ([how](docs/EVALUATE_YOUR_MODEL.md)) |
| rebuild the paper's tables from the released data | `python tools/results/reproduce_tables.py` |
| see what is and is not in this folder | [MANIFEST.md](MANIFEST.md) |
| check third-party licenses | [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |

## Folder layout

| Path | What it holds |
|---|---|
| `tasks/` | the 360 tasks of the benchmark, one list per world (the task files themselves are fetched from Hugging Face by `scripts/fetch_tasks.py`) |
| `worlds/<world>/` | one world each: `config/` (settings and the task files in `config/scenarios/`), `src/` (simulator, tools, scoring), `prompts/`, `scripts/` (run, validate, score), `tests/`, `docs/`, and a README that is the world's guide |
| `harness/` | the call runner, a fork of tau2-bench: the live call loop, agents, the full-duplex simulated user (`harness/duplex_user/`), the shared scoring rules, and OSWorld's VM layer (`harness/third_party/OSWorld/`) |
| `baselines/` | the live bridge (`baselines/live_bridge/`): a local server that speaks the Gemini Live protocol and forwards to the model under test, with one backend per system and a template for new ones; start scripts (`baselines/open_runs/`), the open cascade servers and environment builders |
| `metrics/` | the conversation metrics that are the same in every world (turn-taking, backchannels, latency, speech quality); they read call records only |
| `tools/` | `evaluate/` (smoke-test a backend, register a model, run a slice, score runs), `results/` (rebuild the paper's tables from the Hugging Face data) |
| `docs/` | the baseline guides and the guide to evaluating your own model |
| `config/paths.env` | the one file of machine locations (environments, VM disks, run records, caches); everything defaults to `var/` |
| `requirements/` | pinned requirements, one file per Python environment |
| `scripts/` | the task fetcher, path setup, the offline check run, the VM disk fetcher |
| `var/` | machine-local state, empty in the repository |

All paths in code and configs are relative to this folder. Run commands from here unless a guide says otherwise.

## How an interaction is scored

Each task has three **stages** and three **cues**.

- A **stage** is one request the user makes. It passes when the world's checker finds it done in the world itself
  (the saved file, the device state, the place the walker stands, the block placed, the car's route), not from what
  the agent said.
- A **cue** is something that happens during the call: something on screen, a message, someone else speaking, the
  user changing their mind or pointing. A **positive** cue needs a response; a **distractor** should be left alone.
  Each cue has its own rubric.
- **Reach** (`harness/src/tau2/scoring/reach.py`): a stage or cue the call never reached (time cap, hang-up, stall)
  counts as failed. A call broken on our side (an infrastructure, bridge or simulator failure, a capture gap) is
  **void** and left out of every rate.
- **Aggregation:** a task's score is the mean over its trials, a system's score the mean over tasks, with a
  task-level bootstrap interval. `p_task@1` is the share of tasks with all three stages passed.

Each world's scorer writes its verdicts next to the call record; its README says where. `tools/evaluate/score_runs.py`
turns a folder of records into the benchmark's tables.

## The simulated user

One simulated user serves every world (`harness/duplex_user/`). It is the same in all five, with the same values, and the
defaults of the code are these values: nobody needs a special environment variable or flag to get it. Keep the simulated user,
its model and its voice unchanged when you compare systems.

| setting | value, in every world |
|---|---|
| voice | ElevenLabs `eleven_v4_turbo`; the persona follows the trial: trial 1 Jessica, 2 Sarah, 3 Roger (`DWO_USER_PERSONA`; the voice table is `harness/src/tau2/user/voices.py`). Background voices are the opposite gender and never a persona voice |
| line model | `azure/responses/gpt-6-luna`, reasoning effort none sent explicitly, 10 s timeout, 1 retry, fallback `azure/gpt-5.6-luna` at effort none |
| auxiliary model (picks the backchannel words, flags a wrong agent sentence) | the same model, effort none, 5 s timeout, no retry, the same fallback |
| turn taking | replies 0.4 s after the agent goes quiet, never sooner than 2.0 s after its own last line ended, checks for an interruption every 0.6 s |
| listening | on (`harness/src/tau2/user/listening.py`; the VAP sidecar on `127.0.0.1:8890`, CPU): a backchannel at p of at least 0.5, a cut-in when min(p_now, p_future) is above 0.6 |
| backchannels | on |
| thinking sounds ("um") | on: 0.5 s after the agent's turn, a 2.0 s window, at most once per turn, none after the agent announces work, a bare filler line counts as silence |
| cut-ins | on, decided by the VAP ears only: no forced deadline (`cutin_deadline_s` infinite) |
| yield | stops after 1.0 s of being talked over, 5.0 s after its own cut-in |
| silence | after 4 s of silence it notes it, at 12 s it checks in, then every 4 s (`harness/src/tau2/user/silence.py`) |
| opening | the agent greets first by itself (a prompted kickoff, no recorded greeting); after 12 s without a word from the agent the user starts |
| call cap | 600 s |

The auxiliary and line models keep their reasoning effort on the wire (`harness/src/tau2/utils/effort_guard.py` allows the
parameter through litellm and stops a call whose GPT-6 Luna request does not carry effort none).

## Related

DuplexWorld-Omni is the audio-visual sibling of **DuplexWorld**, live benchmarking of full-duplex voice agents across a day of everyday calls: [project page](https://duplexworld.github.io/) · [arXiv 2608.10716](https://arxiv.org/abs/2608.10716).

## Citation

```bibtex
@misc{bhosale2026duplexworldomni,
  title         = {DuplexWorld-Omni: Live Benchmarking of Full-Duplex Audio-Visual Agents on Everyday Tasks},
  author        = {Bhosale, Aryan Vijay and Jayakumar, Kaousheik and Rajgarhia, Harshit and Pothanapalli, Akhil and
                   Duraiswami, Ramani and Mukherji, Abhishek and Manocha, Dinesh},
  year          = {2026},
  eprint        = {2612.14354},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CV},
  url           = {https://arxiv.org/abs/2612.14354},
  note          = {Project page: https://duplexworld.github.io/omni/}
}
```

## Licenses

The code written for DuplexWorld-Omni is MIT ([`../LICENSE`](../LICENSE)). Parts of this folder come from other
projects and keep their own licenses: `harness/` is a fork of tau2-bench (MIT, Sierra Research), `harness/third_party/OSWorld/`
is OSWorld (Apache-2.0), some live-bridge backends copy code from the open models they run (Apache-2.0), and the
worlds ship media, map data and 3D assets under CC0, CC BY, CC BY-SA and ODbL. The Pedestrian world's map data is ODbL
([`worlds/pedestrianworld/DATA_LICENSE.md`](worlds/pedestrianworld/DATA_LICENSE.md)).

Every one of them, with its license and credit, is in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Models,
datasets and tools you download or install keep their own terms, and some are licensed for non-commercial research
only; check the license of each artifact you use.
