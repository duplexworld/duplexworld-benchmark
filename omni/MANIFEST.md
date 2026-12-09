# MANIFEST

What the package holds. The benchmark is 360 tasks in five worlds, listed one id per line in `tasks/<world>.txt`:
Computer use (134), Smart home (68), Minecraft (68), Pedestrian (45), In-car assistance (45). Sizes are of the cleaned
tree; regenerate them with `du -sk` per folder if you change it.

The git repository holds 2,862 files (about 108 MB). The task files and their data are fetched
separately (see below).

## In

| path | size | files |
|---|---|---|
| `harness` | 76.3M | 1452 |
| `baselines` | 6.7M | 130 |
| `metrics` | 188K | 32 |
| `tools` | 87K | 16 |
| `scripts` | 13K | 6 |
| `config` | 1K | 1 |
| `requirements` | 36K | 11 |
| `docs` | 55K | 4 |
| `tasks` | 6K | 6 |
| `licenses` | 11K | 1 |
| `assets` | 126K | 1 |
| `worlds/computeruseworld/config` | 62K | 4 |
| `worlds/computeruseworld/data` | 7.9M | 30 |
| `worlds/computeruseworld/docs` | 421K | 10 |
| `worlds/computeruseworld/prompts` | 34K | 21 |
| `worlds/computeruseworld/scripts` | 144K | 15 |
| `worlds/computeruseworld/src` | 4.4M | 191 |
| `worlds/computeruseworld/tests` | 1.7M | 155 |
| `worlds/computeruseworld/tools` | 245K | 29 |
| `worlds/drivingworld/config` | 35K | 3 |
| `worlds/drivingworld/data` | 5K | 1 |
| `worlds/drivingworld/docs` | 191K | 9 |
| `worlds/drivingworld/prompts` | 25K | 7 |
| `worlds/drivingworld/releases` | 13K | 1 |
| `worlds/drivingworld/scripts` | 277K | 26 |
| `worlds/drivingworld/src` | 1.5M | 70 |
| `worlds/drivingworld/tests` | 460K | 48 |
| `worlds/drivingworld/tools` | 113K | 16 |
| `worlds/drivingworld/web` | 2.0M | 143 |
| `worlds/homeworld/config` | 13K | 2 |
| `worlds/homeworld/data` | 66K | 2 |
| `worlds/homeworld/docs` | 22K | 3 |
| `worlds/homeworld/experiments` | 24K | 1 |
| `worlds/homeworld/prompts` | 11K | 5 |
| `worlds/homeworld/scripts` | 279K | 27 |
| `worlds/homeworld/src` | 1.0M | 55 |
| `worlds/homeworld/tests` | 159K | 18 |
| `worlds/homeworld/tools` | 10K | 2 |
| `worlds/minecraftworld/config` | 10K | 2 |
| `worlds/minecraftworld/engine` | 427K | 32 |
| `worlds/minecraftworld/prompts` | 10K | 3 |
| `worlds/minecraftworld/scripts` | 15K | 7 |
| `worlds/minecraftworld/src` | 23K | 7 |
| `worlds/minecraftworld/tests` | 3K | 1 |
| `worlds/minecraftworld/tools` | 11K | 3 |
| `worlds/pedestrianworld/config` | 38K | 2 |
| `worlds/pedestrianworld/data` | 1.9M | 19 |
| `worlds/pedestrianworld/docs` | 45K | 6 |
| `worlds/pedestrianworld/prompts` | 8K | 3 |
| `worlds/pedestrianworld/releases` | 4.9M | 5 |
| `worlds/pedestrianworld/scripts` | 172K | 21 |
| `worlds/pedestrianworld/src` | 843K | 51 |
| `worlds/pedestrianworld/tests` | 152K | 24 |
| `worlds/pedestrianworld/tools` | 6K | 2 |
| `worlds/pedestrianworld/web` | 1.2M | 120 |

What each top-level folder is: `tasks/` the 360 task ids; `worlds/` the five worlds (code, tasks, prompts, tools, tests, data);
`harness/` the engine every world runs on (a fork of tau2-bench, the full-duplex user simulator in `harness/duplex_user/`,
the universal call viewer, scoring rules shared by the worlds); `baselines/` the live bridge and the start scripts for each
agent baseline; `metrics/` the conversational and audio metrics; `tools/` run-your-model and score tools; `scripts/` setup and
offline checks; `config/` machine locations; `requirements/` pinned environments; `docs/` baseline guides; `licenses/` and
`THIRD_PARTY_NOTICES.md` the third-party terms.

## Out (on purpose)

| left out | why | how to get it |
|---|---|---|
| VM disk images (base image, per-app disks, snapshots) | tens of GB, machine-built | build with the VM scripts, or copy them: SETUP.md section 5 |
| model weights and Hugging Face caches | large, re-downloadable | SETUP.md section 4 |
| model repositories used by the bridge (DuplexOmni, Gander, Realtime-Venus, MiniCPM-o-Demo) | not our code, their own licenses | `baselines/env_setup/clone_model_repos.sh` |
| Python virtual environments | bake absolute paths into shebangs | rebuild with SETUP.md section 3 |
| `.env` and key files | secrets | copy `.env.example` to `harness/.env.calcworld` and fill it in (SETUP.md section 6) |
| call records, scores, pages, logs, spend ledgers | outputs, not inputs | produced again by running calls (`var/`, `worlds/<world>/experiments/`) |
| Minecraft world's game: MineStudio's venv (Python 3.10), MCP-Reborn's build, the MineStudio adapter, JDK 8 | machine-local, large, licensed separately | SETUP.md section 14 |
| Smart home world: AI2-THOR's Unity build (about 1 GB) and the ProcTHOR house cache | downloaded by ai2thor on first start | SETUP.md section 11 |
| Pedestrian world: the built page (`web/dist`), `node_modules`, the map build env, the raw open-data downloads and elevation | rebuilt or re-downloaded | SETUP.md section 13 |
| In-car assistance world: open map data, the built city page and tiles, 3D models and audio | large; fetched or rebuilt from open data | `worlds/drivingworld/SETUP.md` |
| caches (`__pycache__`, `.pytest_cache`) | regenerated | regenerated |

## Fetched from Hugging Face

`python scripts/fetch_tasks.py` puts these folders in place from the dataset's `benchmark/` folder (about 700 MB,
every file checked against `benchmark/MANIFEST.json`); git ignores them.

- `harness/data/tau2/`
- `harness/data/voice/`
- `worlds/computeruseworld/config/scenarios/`
- `worlds/computeruseworld/data/scenarios/`
- `worlds/computeruseworld/data/media/`
- `worlds/homeworld/config/scenarios/`
- `worlds/homeworld/config/homes/`
- `worlds/homeworld/data/music/`
- `worlds/homeworld/data/pointer/`
- `worlds/homeworld/data/assets/`
- `worlds/homeworld/data/room_sounds/`
- `worlds/homeworld/data/fonts/`
- `worlds/minecraftworld/config/scenarios/`
- `worlds/pedestrianworld/config/scenarios/`
- `worlds/pedestrianworld/config/specs/`
- `worlds/pedestrianworld/config/assertions/`
- `worlds/pedestrianworld/data/street_sounds/`
- `worlds/pedestrianworld/web/public/models/`
- `worlds/pedestrianworld/web/public/real/`
- `worlds/pedestrianworld/web/public/banners/`
- `worlds/pedestrianworld/web/data/`
- `worlds/pedestrianworld/releases/`
- `worlds/drivingworld/config/scenarios/`
- `worlds/drivingworld/web/public/models/`
- `worlds/drivingworld/web/public/audio/`
- `worlds/drivingworld/web/assets/sounds/`
- `worlds/drivingworld/web/assets/src/`
- `worlds/drivingworld/releases/`
