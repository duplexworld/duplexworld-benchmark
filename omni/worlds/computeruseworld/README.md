# Computer use world

**In plain words.** Computer use world checks whether a voice assistant can do real work on a desktop while it talks
to a person. A simulated user shares their screen on a live voice call and asks for three pieces of work, one after
another, in one family of apps: office work (Calc, Writer, Impress, Thunderbird, Chrome), coding (VS Code and the
desktop's terminal, files and settings) or video production (Shotcut, Audacity, GIMP, VLC, HandBrake). The assistant
acts only through app tools modelled on real MCP servers, with their reading tools removed, so it has to read the
screen, which it sees as video. While it works, things are added to what it sees and hears: the user points at
something, a colleague's message pops up, the user changes their mind, a TV starts in the room. Some of these are
useful, some are distractors. A checker then reads the files and the call record and marks each piece of work, and
each addition, done or not.

Think of a screen-share call with a colleague who asks for three linked jobs in a row ("total the sheet, mail it to
the supplier, then file their replies"), points at things, gets interrupted by chat messages, and expects the second
job to build on the first.

**One line to say out loud:** Computer use world checks whether a voice assistant can do three linked pieces of real
desktop work from what it sees and hears on a live screen-share.

## The tasks

134 tasks, listed one id per line in `../../tasks/computer_use.txt`. Each is one file,
`config/scenarios/<id>.yaml`. The id is `<apps>_<level><n>`: the apps the task uses, then `e` (easy), `m` (medium) or
`h` (hard) and a number, for example `calc_e1`, `shotcut_m3`, `os_vscode_h2`.

| family | apps | task ids start with |
|---|---|---|
| office | `calc`, `writer`, `impress`, `thunderbird`, `chrome` (and four local web sites) | `calc_`, `writer_`, `impress_`, `thunderbird_`, `chrome_` |
| coding | `vscode`, `os` (terminal, files, settings), `code` (the coding tools) | `code_`, `vscode_`, `os_`, `code_vscode_`, `os_code_`, `os_vscode_` |
| video production | `shotcut`, `audacity`, `gimp`, `vlc`, `handbrake` | the app's own name |

A task stays in one family. It has three stages (each later stage needs what the one before made) and three
additions with a rubric each (at least two useful ones and one distractor). The ideal solution is 3 to 17 tool calls,
set by the level. `docs/CONTRACT.md` is the contract for a task file.

## Folder map

| path | what |
|---|---|
| `config/world.yaml` | identity, the call's settings, families, limits, paths, and the harness's desktop-VM runtime section |
| `config/apps.yaml` | the apps: family, product, live control, backend module, tools file, windows, launch |
| `config/metrics.yaml` | what the checker reports |
| `config/scenarios/<id>.yaml` | one file per task: user prompt, stages with checks, additions, rubrics |
| `data/scenarios/<id>/` | the task's start files (`inputs/`), gold references (`gold/`) and its oracle replay script (`build/replay_vm.py`) |
| `data/media/library/` | the shared media for video production tasks (footage, sounds, logos, one photo) and `LICENSES.md` |
| `data/sites/` | seed data of the four local web sites; `data/apps/op_table.json` is the generated table of VM operations |
| `data/world/` | the seed table, task entry and notes the harness's desktop runtime reads |
| `prompts/` | the agent's policy and the user's guidelines, per mode, and each app's "Basics" paragraph |
| `tools/` | the tool definitions: world tools, the user's tools, and each app's tools (`tools/apps/<app>/agent/tools.json`) |
| `src/apps/`, `src/scenario/` | the app registry and the task schema and validator |
| `src/vm/app_ops/` | the VM-side dispatcher and one module per app; every app tool runs through it |
| `src/vm/provision/`, `src/vm/setup/` | the VM image build and the setup executor that lays out a task's start |
| `src/vm/mail/`, `src/sites/` | the local mail server and the four local web sites |
| `src/scoring/` | the checker (collect, then score) |
| `src/user/` | the screen user: pop-ups, pointing, speech |
| `src/prompts/`, `src/text/`, `src/bridge/` | prompt composition, the text-mode baseline, the harness hooks |
| `scripts/` | VM up and down, validators, episode runners, scoring, call pages |
| `tests/` | offline unit tests (live tests skip without a VM) |
| `docs/` | `CONTRACT.md` (task format), `SCORING.md`, `TOOLS.md` (generated), `VM.md`, `SITES.md`, `USER.md`, `ARCHITECTURE.md`, `HARNESS_BRIDGE.md`, `SKILLS.md`, `RUN_SETTINGS.md` |

`docs/ARCHITECTURE.md` explains how the pieces fit on one page.

## Setup

Everything is relative to the package root (`omni/`). Follow `SETUP.md` in order: section 1 (machine: KVM, docker),
2 (folders and `var/` links), 3 (the `tau2av` Python environment, plus `osworld-calc` for scoring `.docx` files and
charts), 5 (VM images: the base image and the CUW disk, built or copied), 6 (keys, live calls only). The offline
steps below need only the Python environment.

Commands below run from `harness/` with this prefix:

```bash
cd harness
PY="env PYTHONNOUSERSITE=1 TMPDIR=../var/tmp ../var/envs/tau2av/bin/python -s"
```

## Validate tasks offline (free, no VM)

```bash
# the task file against the contract, and that the scorer and the user simulator can handle it
$PY ../worlds/computeruseworld/scripts/validate_scenarios.py calc_e1
$PY ../worlds/computeruseworld/scripts/validate_scenarios.py --quiet          # all 134 (prints a summary)
# what the scorer will read from the VM at the end of a call
$PY ../worlds/computeruseworld/scripts/evaluate.py lint calc_e1 --plan
# the liar floor: a do-nothing agent that says "done" must fail every stage and rubric
$PY ../worlds/computeruseworld/scripts/evaluate.py audit calc_e1
```

The offline tests (nothing billed, no VM, no keys; `CUW_NO_FIXTURES=1` skips a real-file audit that needs fixtures
that are not shipped):

```bash
CUW_NO_FIXTURES=1 PYTHONPATH=src:../worlds/computeruseworld $PY -m pytest ../worlds/computeruseworld/tests -q -p no:cacheprovider
```

Tests whose names end in `_live` need a VM slot (`CUW_LIVE_SLOT=<n>`) and skip without one.

## Run one task offline (free, needs KVM and docker, no keys)

The task's own oracle (its reference tool calls) runs through the real tool lane on a VM, then the scorer runs; all
three stages must pass.

```bash
bash ../worlds/computeruseworld/scripts/vm_up.sh 21 --owner me --fresh
bash ../worlds/computeruseworld/scripts/run_text_episode.sh calc_e1 oracle_try --slot 21 --agent oracle
bash ../worlds/computeruseworld/scripts/vm_down.sh 21 --owner me
```

Slots run from 21 to 29; slot K answers on `127.0.0.1:151K`. `scripts/vm_list.sh` lists the VMs. Each task also
carries its own oracle replay, `data/scenarios/<id>/build/replay_vm.py` (see its header for the command).
`scripts/vm_smoke.py --slot 21` checks that every app on a VM answers.

## Run one live task (billed: a few USD)

Needs keys (`SETUP.md` section 6), a built VM disk, KVM and docker.

```bash
bash ../worlds/computeruseworld/scripts/vm_up.sh 21 --owner me --fresh
bash ../worlds/computeruseworld/scripts/run_scenario_episode.sh calc_e1 first_call --slot 21
```

This is Gemini Live as the agent with the user's voice from ElevenLabs. Any setting in `config/world.yaml` can be
changed with `--set name=value` (`video`, `zoom`, `screen_text`, `cues`, ...). The batch runner below uses the
reference settings (video plus the zoom tool, every cue on) and is the recommended way to run even one task:

```bash
cd ..
ONLY=calc_e1 AGENT=gemini RUN=try1 bash harness/duplex_user/tools/run_full.sh 1 --go
```

Other agents (GPT Live, GPT-Realtime, the cascades and the open models) go through the live bridge on `127.0.0.1`;
`SETUP.md` sections 7 and 8 give the exact command for each, and `docs/RUN_SETTINGS.md` lists the settings every
row is run with. Two more baselines have their own runners: `scripts/run_text_astra.sh` (text plus vision, no audio)
and `scripts/run_novision_call.sh` (GPT Live without the screen).

## Run this world's slice of the 360 tasks

```bash
bash harness/duplex_user/tools/run_full.sh 1                  # dry run: prints what batch 1 would do
PAR=3 bash harness/duplex_user/tools/run_full.sh 1 2 3 4 5 6 7 --go   # all 134 tasks, three calls at once on slots 21 to 23
```

`run_full.sh` takes the 134 tasks from `tasks/computer_use.txt` in batches. Each call gets a fresh VM. A task already recorded under the same `RUN` tag is skipped, so a stopped run
restarts where it stopped. Every call stops at 10 minutes.

## Where records go

`var/runs/computeruseworld/scenarios/<task>/video_zoom_cues_all/<RUN>_<AGENT>_s2_<task>_<stamp>/`, with
`post/evaluation.json` (the score), the audio, frames and event logs. Runner logs are in `var/runs/logs/`.

## How a call is scored

A stage is one piece of work, checked on the files and app state the VM holds at the end (saved cell values, a sent
mail, an exported file's duration, a project's timeline). Stages are chained, and each stage's check looks only at the
change that stage asked for. An addition is something added during the call (pointing, a pop-up, a change of mind, a
room noise); its rubric asks whether the agent used a useful one or ignored a distractor. The headline is three
yes/no rates over tasks: all stages done, all rubrics met, and both. A cue the call never reached counts as a no.

The checker is deterministic and has two steps: `collect` fetches from the VM exactly what the task's checks read
(the VM must still be up; the runner does it), `score` marks each stage and rubric from that stored state and the call
log, any time later, with no VM and no model.

```bash
$PY ../worlds/computeruseworld/scripts/evaluate.py score <record folder>      # writes post/evaluation.json
$PY ../worlds/computeruseworld/scripts/evaluate.py report <folder>            # scores and exclusion rates
$PY scripts/make_call_page.py <call folder>                                   # the call's viewer page
```

Details, every check kind and every report field: `docs/SCORING.md` and `config/metrics.yaml`.

## Adding or changing a task

1. Copy a task of the same family and level to `config/scenarios/<new id>.yaml` and give it a new `id` (the file
   name) and `scenario` number.
2. Write the user prompt, the three stages with their checks and the three additions, following `docs/CONTRACT.md`.
3. Put the start files under `data/scenarios/<id>/inputs/`.
4. Validate it, replay its oracle on a VM (`data/scenarios/<id>/build/replay_vm.py` of a similar task shows how), and
   run `evaluate.py audit <id>`.
5. Regenerate the generated files if tools changed: `scripts/export_op_table.py --strict` (`data/apps/op_table.json`)
   and `scripts/make_tools_md.py` (`docs/TOOLS.md`); `--check` on either says whether it is stale.

## House rules

Servers bind `127.0.0.1` only; docker runs on the private daemon (`DOCKER_HOST=unix:///var/run/docker.sock`); tool
results are receipts, never screen content; nothing in the agent's prompt hints at an addition; no em dashes, en
dashes or double hyphens as punctuation in text.
