# Third-party notices

The code written for DuplexWorld-Omni is released under the MIT License (see [`../LICENSE`](../LICENSE)). This folder
also contains, and at run time downloads, work by others. Each of those keeps its own license, listed below.

**Before you use any model, dataset or asset, check its license yourself.** This file lists what we used and the license
we found for it, but the terms are set by their owners and may change. Some of the models the baselines download are
licensed for non-commercial research only (section C).

Many of the data folders below are not in the git repository: `scripts/fetch_tasks.py` downloads them from the
Hugging Face dataset's `benchmark/` folder (the list is `scripts/benchmark_paths.txt`). Their licenses are the same.

The file has four parts: **A** code in this repository, **B** data and assets in this repository, **C** what you download
or install when you run it, **D** trademarks and people.

## A. Code in this repository

| # | Component | Where | Upstream | License |
|---|---|---|---|---|
| A1 | tau2-bench (the harness is a fork of it) | `harness/` | [sierra-research/tau2-bench](https://github.com/sierra-research/tau2-bench) | MIT, Copyright (c) 2025 Sierra Research ([`harness/LICENSE`](harness/LICENSE)); upstream README in [`harness/docs/fork/`](harness/docs/fork/) |
| A2 | OSWorld VM layer and task examples (trimmed to the parts the harness uses) | `harness/third_party/OSWorld/` | [xlang-ai/OSWorld](https://github.com/xlang-ai/OSWorld) | Apache-2.0 ([its `LICENSE`](harness/third_party/OSWorld/LICENSE)); changes listed in [`harness/docs/fork/THIRD_PARTY_PATCHES.md`](harness/docs/fork/THIRD_PARTY_PATCHES.md) |
| A3 | OSWorld accessibility-tree filter, adapted | `harness/src/tau2/domains/calc/a11y.py` | OSWorld `mm_agents/agent.py`, `heuristic_retrieve.py` | Apache-2.0; the file's docstring lists the source lines and changes |
| A4 | OSWorld task descriptions | `worlds/computeruseworld/data/apps/coverage_*.json` | OSWorld `evaluation_examples` | Apache-2.0 |
| A5 | Gander (Omni-Interaction-Agent), portions copied or ported | `baselines/live_bridge/backends/gander_brain.py`, `gander.py` | [Omni-Interaction-Gander/Omni-Interaction-Agent](https://github.com/Omni-Interaction-Gander/Omni-Interaction-Agent) | Apache-2.0 ([`licenses/Apache-2.0.txt`](licenses/Apache-2.0.txt)); each file's header says what changed |
| A6 | Realtime Venus, portions copied | `baselines/live_bridge/backends/venus_brain.py` | [inclusionAI/Realtime-Venus](https://github.com/inclusionAI/Realtime-Venus) | Apache-2.0 |
| A7 | DuplexOmni System 2, class and prompt copied | `baselines/live_bridge/backends/duplexomni_brain.py` | [MuyeHuang/DuplexOmni](https://github.com/MuyeHuang/DuplexOmni) | Apache-2.0; differences in [`baselines/live_bridge/FAITHFULNESS.md`](baselines/live_bridge/FAITHFULNESS.md) |
| A8 | MiniCPM-o 4.5 StreamDecoder cache helpers, adapted | `baselines/live_bridge/backends/lean_cache.py` | [OpenBMB/MiniCPM-o](https://github.com/OpenBMB/MiniCPM-o) | Apache-2.0 |
| A9 | Pipecat VAD state machine, Silero VAD, Smart Turn (reimplemented from their published behaviour) | `baselines/live_bridge/backends/turn_detect.py` | [pipecat-ai/pipecat](https://github.com/pipecat-ai/pipecat), [snakers4/silero-vad](https://github.com/snakers4/silero-vad), [pipecat-ai/smart-turn](https://github.com/pipecat-ai/smart-turn) | BSD-2-Clause, MIT, BSD-2-Clause |
| A10 | MaAI voice activity projection (wrapper; MaAI is installed, not copied) | `harness/duplex_user/listener/vap_*.py` | [MaAI-Kyoto/MaAI](https://github.com/MaAI-Kyoto/MaAI) | MIT |
| A11 | NISQA long-input patch | `metrics/nisqa_long_input.patch` | [gabrielmittag/NISQA](https://github.com/gabrielmittag/NISQA) | MIT, Copyright (c) Gabriel Mittag |
| A12 | DNSMOS scoring, ported | `metrics/dwmetrics/audio/mos.py` | [microsoft/DNS-Challenge](https://github.com/microsoft/DNS-Challenge) `DNSMOS/dnsmos_local.py` | as published in that repository (CC BY 4.0 at the repository level) |
| A13 | Tabler Icons, Material Symbols | `worlds/drivingworld/web/src/car/screen/` | [tabler/tabler-icons](https://github.com/tabler/tabler-icons), [google/material-design-icons](https://github.com/google/material-design-icons) | MIT, Copyright (c) 2020-2026 Pawel Kuna; Apache-2.0 (license files next to them) |
| A14 | APPL tool class, via tau2-bench | `harness/src/tau2/environment/tool.py` | BerriAI/appl (as credited upstream) | inherited from tau2-bench |

## B. Data and assets in this repository

These are **not** under the MIT License; each keeps the license shown.

| # | What | Where | License and credit |
|---|---|---|---|
| B1 | OpenStreetMap-derived city and map data | `worlds/pedestrianworld/web/public/real/`, `web/data/open/`, `web/data/real/`, `releases/map2d/`, `config/scenarios/maps/` | **ODbL 1.0**: "Contains information from OpenStreetMap, © OpenStreetMap contributors". See [`worlds/pedestrianworld/DATA_LICENSE.md`](worlds/pedestrianworld/DATA_LICENSE.md). Also NYC Open Data (City of New York) and USGS 3DEP (public domain). |
| B2 | Blender Foundation open movies (clips, stills, music) | `worlds/computeruseworld/data/media/library/` (`tos_*`, `sintel_*`, `balcony_*`, `cues/`, `notes/listening_evidence/`) | **CC BY 3.0**: "(CC) Blender Foundation, mango.blender.org" (Tears of Steel); "© copyright Blender Foundation, durian.blender.org" (Sintel). Every clip and change is listed in that folder's [`LICENSES.md`](worlds/computeruseworld/data/media/library/LICENSES.md). |
| B3 | Lighthouse photograph (Point Cabrillo) | `worlds/computeruseworld/data/media/library/stills/photo_cabrillo.jpg` and the task files of `gimp_e5` made from it | **CC BY-SA** (Wikimedia Commons; author and link in that folder's `LICENSES.md`). Share-alike: works made from it stay under the same license. |
| B4 | Sound effects under CC BY 4.0 | `harness/duplex_user/sound/library/`, `worlds/computeruseworld/data/media/library/` | **CC BY 4.0**: Gravity Sound; Work With Sounds (Konrad Gutkowski, Technical Museum of Slovenia). Credit lines in each folder's `LICENSES.md`. |
| B4a | In-car music | `worlds/drivingworld/web/public/audio/music/` | **CC BY 4.0**: Kevin MacLeod (incompetech.com), one credit line per song in `worlds/drivingworld/web/public/audio/provenance.json` and on the car screen; the two car sounds there are CC0 |
| B5 | Public-domain and CC0 media | the `LICENSES.md` files in `worlds/computeruseworld/data/media/library/`, `harness/duplex_user/sound/library/`, `worlds/homeworld/data/music/`, `worlds/homeworld/data/room_sounds/` | NASA, NPS, USAF, Wikimedia Commons CC0, LibriVox, Musopen, Open Goldberg Variations: public domain or CC0, one row per file. |
| B6 | 3D models and animation | `worlds/pedestrianworld/web/public/models/`, `worlds/drivingworld/web/public/models/`, `worlds/drivingworld/web/assets/src/` | **CC0**: Kenney, Quaternius, VRoid Project, MakeHuman, RGSDev (credits in each world's `CREDITS.md` and `web/assets/credits.json`) |
| B7 | Our own 3D objects, pointer and renders | `worlds/homeworld/data/assets/`, `data/pointer/` | made for this project (see their `LICENSES.md`) |
| B8 | Inter font | `worlds/homeworld/data/fonts/inter/` | SIL Open Font License 1.1 |
| B9 | AI2-THOR, ProcTHOR and ArchitecTHOR scenes | `worlds/homeworld/config/homes/` (references to ProcTHOR-10k houses), scenario and docs images (renders) | AI2-THOR and ProcTHOR, Apache-2.0, Allen Institute for AI ([allenai/ai2thor](https://github.com/allenai/ai2thor), [ProcTHOR](https://procthor.allenai.org), Deitke et al., NeurIPS 2022) |
| B10 | Synthetic speech | voice clips, bystander banks, room and street lines, in-car radio and cue clips (`harness/duplex_user/`, `worlds/*/data/`, `worlds/drivingworld/web/assets/sounds/`) | generated with ElevenLabs premade voices and Kokoro-82M (Apache-2.0), used under the ElevenLabs terms in force when generated; the two clips in `baselines/fish_drama3/voices/` were generated with Fish Drama 3 (Fish Audio Research License) |
| B11 | Street banner image | `worlds/pedestrianworld/web/public/banners/the-wave.jpg` | generated with Google Gemini's image model; a fictional brand |
| B12 | tau2-bench data | `harness/data/tau2/`, `harness/data/voice/` | shipped with tau2-bench (MIT, Sierra Research) |

## C. What you download or install when you run it

Not in this repository. Each is fetched by the setup scripts and binds you under its own terms.

| What | License | Note |
|---|---|---|
| Gander, Realtime Venus, DuplexOmni, MiniCPM-o 4.5, JoyFox OmniFlow, Qwen3-ASR, Qwen3.8 weights | Apache-2.0 | |
| **Fish Drama 3** (`fishaudio/drama-3`, the open cascade's voice) | **Fish Audio Research License: non-commercial research** | the hosted voice option avoids it |
| **NISQA weights** | **CC BY-NC-SA 4.0: non-commercial** | one of the speech quality metrics |
| **audeering wav2vec2 age-gender model** | **CC BY-NC-SA 4.0: non-commercial** | the voice read-out metric |
| UTMOSv2, UTMOS22 (SpeechMOS), speechbrain ECAPA, faster-whisper, Silero VAD, Smart Turn, MaAI VAP, Kokoro-82M | MIT, Apache-2.0 or BSD | the MaAI Mimi encoder export is CC BY 4.0 |
| DNSMOS models | Microsoft DNS-Challenge (CC BY 4.0) | |
| livekit turn detector | LiveKit Model License | **not used**: the bridge refuses it |
| MineStudio and MCP-Reborn (Minecraft world) | MineStudio MIT; MCP-Reborn contains Minecraft code under Mojang's terms | never shipped here; you set them up yourself (`SETUP.md`) |
| AI2-THOR build and ProcTHOR houses | Apache-2.0 | downloaded on first start |
| OSWorld Ubuntu base image, LibreOffice, Chromium, GIMP and the other desktop apps | their own licenses | installed into the VM by the image build |
| PyMuPDF, borb | AGPL-3.0 | only in the separate scoring environment `osworld-calc` |
| Blender | GPL-3.0 | used only to build assets; its output is ours |
| OpenAI, Google Gemini, Azure OpenAI, ElevenLabs, Anthropic APIs | commercial services | bring your own keys |

## D. Trademarks and people

Minecraft is a trademark of Mojang AB. AI2-THOR is a project of the Allen Institute for AI. All other names and brands in the worlds are fictional or used descriptively.
This project is not affiliated with or endorsed by any of them.

Three Computer use videos show real, identifiable people (from Wikimedia Commons and NASA). They are shown as published
and are never captioned with anyone else's name.
