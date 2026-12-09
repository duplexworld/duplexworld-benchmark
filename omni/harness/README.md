# Duplex World-Omni harness

**In plain words:** this is the stage, and the worlds are the plays. The harness owns everything every world needs:
the live connection to the agent under test, the simulated user's voice and turn-taking, the clock, the records, the
generic prompts and tools, the budget gates and the demo pages. A world is a folder that brings its own task: its
policy, scenarios, tools, data and scoring. The harness reads the folder; adding a world needs no change here.

**One line to say out loud:** "A world is a folder the harness reads: pick the world, the scenario and which senses
are on, and the harness builds the call."

The harness is a fork of [tau2-bench](https://github.com/sierra-research/tau2-bench) (Tau Voice), pinned at the
`vendor` branch; upstream's own README is kept in `docs/fork/UPSTREAM_README.md`.

## Folder map

```
harness/
  src/tau2/            the Python package (upstream tau2 plus our parts below)
    worlds/            load a world from any folder, its settings, prompts and tools (start here)
    desktop/           shared pieces of desktop-VM worlds (the call, the scripted and the Tau Voice user)
    domains/calc/      the desktop VM: LibreOffice in an OSWorld VM, its actions, screen and notifications
    demo/              the demo page kit every world's page builder uses
    voice/             live agents (Gemini Live and others), audio, voice activity
    user/              user simulators, including the spoken-line player for full-duplex users
  prompts/             generic prompts: shared/, audio_visual/, voice/ (see "How a call is built")
  tools/               generic tools in the neutral format; tools/README.md is the format guide
  scripts/             harness scripts: demo hub server (127.0.0.1), desktop VM bring-up
  duplex_user/         the full-duplex user simulator: listener, sound scene, voice tags and the run tools
  tests/               harness tests; tests/test_worlds/example_world is the smallest world, a template
  docs/fork/           notes on the fork: upstream's README and the local patch to OSWorld
  third_party/         OSWorld (a trimmed copy), used by the desktop-VM world and the tests (Set up, step 4)
```

The five worlds live beside the harness, in `../worlds/<world>/` (or wherever `$DWO_WORLDS` points).

## Set up

1. Python 3.12 or 3.13. With uv: `uv sync --extra worlds --extra dev`, then run commands as `uv run duplexworld ...`.
 Or install into your own environment: `pip install -e ".[worlds,dev]"`. The `worlds` extra holds `voice`, the
 desktop-VM stack (`calc`: openpyxl, Pillow, hypothesis, OSWorld's grader imports), local ASR (`calc-asr`) and the
 worlds' own imports; with `voice` alone the offline desktop-VM fakes and the Computer use world fail to import.
2. Keys: the harness reads `harness/.env.calcworld` (git ignores it; copy `../.env.example` and fill it in, see
 `../SETUP.md` section 6). World-specific key files live outside the repo and are named in the world's
 `config/world.yaml`; nothing prints a key.
3. Worlds: they sit next to the harness as `../worlds/`, or set `DWO_WORLDS=/path/to/worlds`. Call records are written
 under each world's `experiments/`, which is not shipped.
4. OSWorld, for the desktop-VM world (Computer use) and for the tests, which grade their offline calls
 with OSWorld's `compare_table`: `third_party/OSWorld` ships trimmed to what the harness imports. To rebuild a full copy, clone it at the pinned commit
 and apply the one local patch (`docs/fork/THIRD_PARTY_PATCHES.md`, P1):

   ```
   git clone https://github.com/xlang-ai/OSWorld third_party/OSWorld
   git -C third_party/OSWorld checkout b138d348256078fa634fc3b73567a7337c793e6b
   sed -n '/^```diff$/,/^```$/p' docs/fork/THIRD_PARTY_PATCHES.md | sed '1d;$d' | git -C third_party/OSWorld apply
 ```

 A live desktop-VM call also needs OSWorld's own venv from `../requirements/osworld-calc.txt` (named by
 `CALC_OSWORLD_PYTHON`) and Docker (`scripts/calcworld/vm_up.sh`).
5. Smart home world only: an AI2-THOR environment (its README names it).

## Run a call

```
duplexworld run --world <name or path> [--scenario ID] [--set NAME=VALUE ...] [--live] [--save-to NAME]
```

Examples:

```
duplexworld run --world homeworld                                    # offline call, nothing billed
duplexworld run --world homeworld --scenario <task id> --set audio_visual=false
duplexworld run --world homeworld --scenario <task id> --live --save-to my_call   # a real call: BILLED
```

- `--set` changes one of the world's settings for this call (see below). Unknown names are refused.
- External-runtime worlds (Smart home world) run offline unless `--live`. Desktop-VM worlds always
 run live models and are guarded by their setup check and budget caps. Each world's README gives its exact commands.
- `duplexworld` and `tau2` are the same command; `tau2` is upstream's name.
- The record goes to `<world>/experiments/scenarios/<scenario>/<settings label>/<NAME>/record`, and the call's demo
 page to `.../<NAME>/page`.

## Run the tests

```
pytest tests                       # the harness, plain pytest (see below)
pytest ../worlds/<world>/tests     # one world (its conftest activates the world)
cd ../worlds/<world> && pytest tests   # the same, from the world's own folder
```

With uv, prefix each with `uv run` from the harness folder; from a world's folder it is
`uv run --project ../../harness pytest tests` (a world has no `pyproject.toml`, so plain `uv run` finds no tau2).

`pytest tests` also runs upstream's own tests. Those that call OpenAI need a key (no key is set in a test run) or an
extra (`knowledge`, `gym`, `voice` for aiortc) and fail or are left out without it. A world's tests import
nothing from the harness's `tests/` folder: the offline fakes of a desktop-VM call (fake VM, fake Gemini Live, codec
TTS, simulated time) are `tau2.desktop.testing`. No test makes a billed call: `tests/conftest.py` blanks the
providers' keys from the shell or a `.env` before tau2 loads (`DWO_BILLED_TESTS=1` keeps them, and is billed).

## How a call is built

1. **Settings.** A world's `config/world.yaml` has one `settings` section, the defaults of every call, one setting
 per line. `audio_visual` picks the mode: true is audio-visual, false is voice only. The others say what the agent
 receives, for example `video`, `zoom`, `screen_text`. A run overrides any of them with `--set`. The experiments
 folder is named by the settings that were on (`video_zoom`), or `voice`.
2. **Prompts,** in three layers, each looked up in the mode's folder first, then `shared/`:
 - harness: `prompts/<mode>/agent/system_prompt.md` (with a `{world_policy}` slot),
 `prompts/<mode>/user/system_prompt.md` (with `{world_guidelines}` and `{scenario}`), and the user's
 `reminder.md`, `interruption.md`, `backchannel_continuer.md`, `backchannel_acknowledgement.md`;
 - world: `prompts/<mode>/world/agent/world_policy.md` and `world/user/world_guidelines.md`;
 - scenario: the `user_prompt` section of `config/scenarios/<id>.yaml` (the one file that holds the whole
 scenario: its data, what the user is told, its stages and rubrics), one value per `{{blank}}` of the world
 guidelines, which then go, filled, inside the user prompt's `<scenario>` block (see `tests/test_worlds/example_world`); or, in the form Tau Voice uses,
 `prompts/<mode>/scenarios/<id>/scenario.md` with its task fields as `## domain`, `## reason_for_call`,
 `## known_info`, `## unknown_info`, `## task_instructions`; and any extra files.
3. **Tools,** in one neutral format (`tools/README.md`): the harness's and the world's `tools/shared/` plus the
 mode's folder. A boolean setting named like a tool switches it (`zoom: false` drops `zoom`). An adapter packs
 them for the agent being tested (Gemini Live, OpenAI Realtime or Chat, Anthropic, or a JSON block for open models).
4. **Runtime.** `world.runtime: desktop_vm` uses the harness's desktop VM; `world.runtime: external` hands the call
 to the world's own entry, `entry(world, scenario, settings, live=, name=, **options)`.

In code: `from tau2.worlds import find_world, resolve_settings, build_prompts, load_tools, to_gemini, run_call`.

## Add your own world

Copy `tests/test_worlds/example_world` to `../worlds/<yourworld>/` and grow it:

```
<yourworld>/
  config/world.yaml          world (name, title, runtime, entry, default_scenario), settings, your own sections
  config/scenarios/<id>.yaml the whole scenario: data, user_prompt, evaluation, what differs (see tests/test_worlds/example_world)
  prompts/<mode>/world/agent/world_policy.md
  prompts/<mode>/world/user/world_guidelines.md
  tools/<shared|audio_visual|voice>/<agent|user>/tools.json
  data/world/, data/scenarios/<id>/      what a call loads
  src/                       your Python, imported as the package named world.name (tau2.worlds.activate)
  scripts/, tests/, docs/    tests/conftest.py activates the world
  experiments/               written by calls
```

A minimal `config/world.yaml`:

```yaml
world:
  name: yourworld            # also the Python package name of src/
  title: Your world
  runtime: external          # or desktop_vm
  entry: runtime:run         # module:function inside src/, called as run(world, scenario, settings, live=, name=)
  default_scenario: <scenario id>
  label_settings: [video, zoom]   # optional: which settings name the experiments folder
settings:
  audio_visual: true
  video: true
  zoom: false
```

Then `duplexworld run --world yourworld` runs it offline, and `pytest tests/test_worlds` checks that its tools files
follow the format. Rules every world keeps: a world never imports another world; no hard-coded machine paths (put
them in world.yaml with an environment override); records are never edited; new calls write to `experiments/`.

## Demo pages

`scripts/make_call_page.py <call folder>` builds a call's page (video, transcript and scores side by side) next to its record. Serve pages
locally only: `python scripts/serve_hub.py --dir <folder> --port <port>` binds 127.0.0.1; reach it through an SSH
tunnel or a VS Code port forward.

## House rules

No billed call without the project owner's go-ahead; tests never make one. No em dashes or en dashes in any text
(text-to-speech reads a dash as a pause). Every server binds 127.0.0.1. A line changed inside an upstream file carries
a `# <what>` comment; a new `.py` or `.yaml` file starts with `# <purpose>`.

## Credits

Built on tau2-bench and Tau Voice by Sierra Research (MIT licence, see `LICENSE`); upstream's README, citation and
documents are kept in `docs/fork/UPSTREAM_README.md`.
