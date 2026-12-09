# Computer use world architecture

**In plain words.** A call is a screen-share between a simulated user and an assistant, on a real Ubuntu desktop in
a virtual machine. The scenario file says which apps are on the desktop and what the user will ask. Each app brings
a small toolbox (its tools); the assistant gets the world's tools that fit the scenario plus the toolboxes of the
scenario's apps, and nothing else. Every tool call travels from the harness into the VM through one door, a dispatcher that holds a
lock so two actions never overlap, finds the app module that knows the action, and hands back a receipt. Reading
the screen is the assistant's own job: it sees video, and receipts never carry what is on the screen.

Think of a switchboard: the scenario plugs in the apps it needs, every call goes through the same exchange, and the
exchange only ever answers "connected" or "busy", never the conversation itself.

**One line to say out loud:** one scenario file picks the apps, each app plugs in its own tools, and every action
goes through one locked door into the VM that answers with a receipt.

## The flow of one call

```
config/scenarios/<id>.yaml          the scenario: apps, start, three stages, user prompt, pop-ups, rubrics
        |
        |  src/scenario/validate.py checks it; src/apps/registry.py composes its tool set
        v
harness (tau2, Gemini Live agent, Tau Voice user with screen sharing, tick loop, records)
        |  bridge: tool <app>_<verb>  ->  op <app>.<verb>, lane, lock waits, receipts back to the agent
        v
OSWorld /run_python in the VM  ->  cuw_app_ops/core.py (lock, in-flight marker, op table)
        |                                     |
        |                                     +-> office_calc / office_writer / ...: UNO, CDP, mail
        |                                         server, files and the terminal, MLT and melt, mod-script-pipe,
        |                                         Script-Fu, VLC HTTP, HandBrakeCLI
        v
the live apps on the shared screen  ->  video to the agent, snapshots to the user
        |
        v
scripts/evaluate.py: result files and app snapshots, each stage's check, each rubric, reach and due
```

Around it: the owner builds the VM image and the setup executor that lays out a scenario's start (files, sites, mail,
windows); user points (through `<app>.locate`), switches windows and receives pop-ups run the four
local sites inside the VM; graph certifies that a stage really depends on the one before it composes the
agent's policy and the user's guidelines from the world and the apps' prompts.

## The parts the owner owns

| part | file | what it guarantees |
|---|---|---|
| world config | `config/world.yaml` | identity and settings as SheetsWorld; the policy hook; families, cells and their numbers (one probe scenario each, plus the six listed extras, numbers 7 to 12); tool limits and the calls no tool takes back (`no_inverse`); the dispatcher's VM paths; the harness's hooks (tool set, added arguments, the end-of-call collector) and Shotcut's state series |
| app registry | `config/apps.yaml`, `src/apps/registry.py` | the twelve apps, each with family, version in the VM, live control, backend module, tools file, windows (WM_CLASS measured on the image), launch; one family per scenario |
| tool set | `registry.compose_toolset`, `scenario_toolset`, `bridge_args` | world tools first (`open_file` only where an office app shares the desk with another app, `world.yaml` `world_tool_rules`), then each app's; every file passes the harness's validator; unique names; above 20 warns, above 24 is refused; `bridge_args` adds the window names and open_file's launch map the agent never sends |
| scenario schema | `src/scenario/schema.py` | CONTRACT.md sections 7 and 8, with a clear message per rule; `normalize_check` gives the scorer one list of check parts |
| validator | `src/scenario/validate.py`, `scripts/validate_scenarios.py` | start files exist and match their sha256; the oracle's tools are the scenario's and take its arguments; the user's text names no tool; the prompts compose and pass lints; the scorer can score it and the user can deliver it, and a lint that cannot run is an error, so "ok" always means both accepted the file; F1 and F2 additions carry `needs_fd`; no change of mind on a call no tool takes back; no name super, lower-third image or burned caption on a real person the media library protects; the rules across the probe's six (a row may carry its own cap, `world_row_caps`), with the extras counted beside them and never capped; drafts one by one; a validation port (`kind: port`) is outside the six |
| dispatcher | `src/vm/app_ops/core.py` | the request protocol below; stdlib only, Python 3.8 and later (the VM has 3.10) |
| op table | `scripts/export_op_table.py`, `data/apps/op_table.json` | every op, which tool runs it, and the mismatches between them |
| tools page | `scripts/make_tools_md.py`, `docs/TOOLS.md` | per app: each tool, its purpose, arguments, background or not, whether it brings a window to the front (the owner's map, else the tool's own text), its uses in the coverage and scenario oracles, and what it is modelled on; coverage labelled by its benchmark (OSWorld, DeskCraft, our own ideas, an app's own documentation), with the as-asked count where the owner judged it; per scenario its tool count and oracle calls; a test fails when the page is stale |

## The dispatcher's protocol

One JSON request in, one JSON line out, per `/run_python` call (`core.run_python_code` builds the code string,
`core.parse_reply` reads the answer):

| | fields |
|---|---|
| request | `op` (`<app>.<verb>`), `args`, `lock_wait_s` (0 to 120, default 20), `id` (echoed) |
| reply | `ok`, `status` (completed, failed, busy), `op`, `id`, `receipt`, `error` ({code, message}), `effect` (applied, none, unknown), `detail`, `healed`, `warnings`, `ms`, `lock_wait_ms`, `version` |

- **Receipts, not content.** `receipt` is all an agent may see: a one-line summary and a short id. An app module puts
 what the harness needs (state after, changed ranges) under `_detail`, which becomes `detail`. An agent-facing
 receipt longer than 800 characters is cut to its summary, with a warning.
- **Op classes.** `mutating` changes state, `view` changes only what is shown (the front window, the slide on
 screen), `read` changes nothing (`locate`, `snapshot`, `ping`, job status). Internal ops (never an agent tool) are
 marked `internal`.
- **One lock.** Every op holds a VM-wide `fcntl` lock (`/tmp/cuw_app_ops.lock`): `mutating` and `view` ops hold it
 alone, `read` ops share it with each other (so the user's pointer, a `locate`, never waits behind another read); a
 request that waits longer than `lock_wait_s` gets `busy` and changes nothing. A mutating op writes an in-flight
 marker first; if `/run_python` kills it midway, the next request runs that app's `healer` and reports `healed`. A
 healer that raises keeps the marker: the harness's own reads still answer, the agent's actions answer
 `unavailable` until a healer runs clean.
- **No op outlives its 25 s.** The budget runs from the request's arrival, lock wait included. While an op runs,
 every `subprocess.run` and `subprocess.call` in the VM's Python gets at most what is left as its timeout, and no
 command starts with less than 3 s left (`timeout`), so nothing an op starts keeps typing or writing after
 OSWorld's 30 s kill.
- **Long work runs on and is polled.** An op that may outlive the 30 s `/run_python` kill (an export, an encode, a
 command in the terminal) declares `long_running` and returns at once with `core.running_receipt(summary, id,
 poll_op, poll_args)`: the agent's receipt says it is running, and `detail.poll` names the read op the bridge calls
 until it answers `state` completed or failed. A detached process started with `ctx.start_job` is polled with
 `core.job` (`core.job_receipt` builds that receipt). `core.cancel_job` stops the job's whole process group (SIGTERM,
 3 s, then SIGKILL) and reads `cancelled` only when none of it is left, else `stopping`.
- **Errors say what is left.** `effect: none` (nothing changed: bad arguments, busy, not found), `unknown` (it died
 midway), `applied`. Codes: `bad_request`, `unknown_op`, `bad_argument`, `busy`, `not_found`, `ambiguous`,
 `too_large`, `unavailable`, `app_error`, `timeout`, `internal`. Each code has a plain sentence in `ERROR_CODES`
 that the harness reads to the agent from the op table, then "The tool said: <message>." (prompt text: The maintainers
 reviews it with the tool descriptions).
- **Built in.** `core.ping` (version, the op table's hash, the apps, modules that failed to load, apps missing
 `locate` or `snapshot`), `core.ops`, `core.job`, `core.jobs`, `core.cancel_job`, and the world's window ops
 `desktop.focus_window` (the `focus_window` tool, through wmctrl; an app's name picks its main window, not a
 dialog, by `main_role` when apps.yaml gives one, then the one in front most recently; the receipt names no
 title), `desktop.open_file` (the `open_file` tool: the scenario's own app opens the file, never a program; a window
 title is matched as the whole document name, and a file of the same name in another folder is opened, not taken
 for the open one, unless an app module says this very path is open through `core.open_paths_provider`),
 `desktop.windows`, `desktop.locate` (the rectangle as seen on screen: xwininfo less GTK's shadow, since wmctrl's
 geometry is wrong under GNOME Shell), `desktop.snapshot`. GNOME's desktop-icons window (`gjs.Gjs`, a title
 starting `@!`) is never listed or matched.

## Writing an app module

```python
# <app> backend
from . import core                       # always this import: the package is cuw_app_ops in the VM

@core.op("calc.write_range", "mutating", args=["document", "sheet", "top_left", "tsv"])
def write_range(a, ctx):
    import uno                           # optional dependencies inside the op, so the op table exports anywhere
    ...
    return {"summary": "Wrote 12 cells in Orders from A12.", "_detail": {"changed": "A12:L12"}}

@core.op("calc.locate", "read", args=["anchor"], internal=True)      # every app: a named anchor to a rectangle
def locate(a, ctx): ...

@core.op("calc.snapshot", "read", internal=True)                     # every app: state for the checker
def snapshot(a, ctx): ...

@core.healer("calc")                                                  # optional: repair after a killed op
def heal(marker): ...
```

Raise `core.OpError(code, message, effect=...)` for a failure the agent should hear about (an app's own error
class also works when it carries a `code` from the list above and a `message`). An op may take the arguments only,
`fn(a)`. The tool's parameters must match the op's arguments (`export_op_table.py` lists every mismatch), and the
tool is named `<app>_<verb>` for op `<app>.<verb>`.
