# The harness bridge: one desktop runtime, many apps

**In plain words.** The harness that runs a call on a virtual desktop was built for one app, LibreOffice Calc. It
knew Calc's actions by heart (write a range, sort, save), knew how to ask the VM "is Calc alive", where a cell sits
on the screen, which file to grade at the end, and it could show two desktop banners per call. Computer use world has
twelve apps and its own way of setting a desktop up. Rewriting the harness for each would be slow and would risk
breaking SheetsWorld, which runs today. So the bridge does the opposite: wherever the harness holds something
Calc-specific, it asks the world first ("do you bring your own?") and keeps the Calc answer when the world says
nothing.

Think of a power socket with travel adapters. The socket (the harness) stays as it is; each country's plug (each
app family) comes with its own adapter (the world's op table, its setup, its pop-ups, its way of saying where things
are). A plug that already fits (SheetsWorld) needs no adapter and gets exactly the current it always got.

**One line to say out loud:** "The harness stays the same; each world plugs in its own app actions, desktop setup,
pop-ups and screen positions, and a world that plugs in nothing behaves exactly as before."

Owner: the owner. Status at the end of loop 3:

- **Every slice is built and tested offline.** New this loop: a scenario runs as a task built from its own file
 (slice 9), any number of pop-ups by banner, email or app toast (slice 7), point targets in any app (slice 6), the
 world's own window and start-file checks in the infra gate (slice 4), a long job followed outside the lane so the
 lane stays free, the world's job settings, the scenario's own tools only, and the disk and clock of each call in
 `deployment.json`.
- **Run live on cuw, no model, nothing billed:** for all twelve scenarios, through the harness's own infra stack
 (lease, client, lane, reader, apparatus, infra gate): the world's setup built the start, the infra gate passed,
 one pop-up per scenario was shown and closed by the apparatus (both of pro_multi_1's are emails), the point targets
 of pro_single_1 (Calc) and studio_single_1 (Shotcut) were located, and the world's collector ran (section 5).
- **Not run:** a whole call with the agent and the user (it needs Gemini, a billed call); a long job followed by the
 watcher on a real export (offline tests only).
- **One step left for the world** (the world's maintainer): the `desktop.scenario_tasks` block and `image_manifest` in
 `config/world.yaml` (section 3). Until those five lines are there, only the port runs, exactly as before.
- SheetsWorld and CalcWorld: unchanged (section 5).
- Harness code lives in `harness/` (a separate git repo); nothing is committed by agents.

## 1. The design in five lines

1. A world names what it brings in its `config/world.yaml` `desktop` section. Absent keys mean Calc behaviour.
2. The op vocabulary lives in one place, the compiler (`harness/src/tau2/domains/calc/vm/compiler.py`). Every other
 place that held its own frozen list of Calc ops (lane, reader, client, apparatus) asks the compiler's
 `world_ops`, and only when the world brought its own ops.
3. Data the world already exports is read as data (the op table JSON). Behaviour the world must decide (which tools
 a scenario gets, how its desktop is built, how a pop-up is delivered, what to fetch at the end) is a hook,
 `module:function` in the world package, the way `desktop.user.builder` already works.
4. Each hook has a Calc default that is today's code path, untouched.
5. It is built in slices, one coupling area each, each gated, each tested on its own.

## 2. Where the runtime is Calc-specific (the coupling map)

The calc runtime is `harness/src/tau2/domains/calc/` (about 18,600 lines) plus the parts of the orchestrator, runner
and Gemini adapter it drives. Paths are under `harness/src/tau2/`; line numbers as of 2026-10-20 01:00 UTC. "Status"
is for a world with `desktop.app_ops` (and, for slices 6, 7, 9, `desktop.scenario_tasks`); without them every row is
today's Calc code.

| # | area | where | what is Calc-specific | how a world supplies it | slice | status |
|---|---|---|---|---|---|---|
| 1 | op table | `domains/calc/vm/compiler.py` 53 (`MUTATING_OPS`) to 156, `with_world_ops` 278, `op_class` 284 | the calc_ops op and argument tables | `desktop.app_ops.op_table` | 1 | built |
| 2 | VM ops script | `compiler.py` 355 (`calc_op_code`) | `import calc_ops` from `/home/user/.calcworld` | `desktop.app_ops.package_dir`; VM root and package from the table | 1 | built |
| 3 | op classes in the client | `vm/client.py` 928 (`calc_op`) | read calls refuse the calc mutating and view ops | `compiler.op_class` | 1 | built |
| 4 | reply shape | `client.py` 434 (`world_reply`) | `error` is a string with a stable prefix | `error {code, message}`, `effect: unknown` | 1 | built |
| 5 | ping and version | `runtime.py` 975 (`_ping_world_ops`), `gates.py` 659 (`check_ping_world_ops`) | `ping` answers the calc_ops version; a separate `heal` op | `core.ping` answers the table's version, protocol and hash; the dispatcher heals in line | 1 | built |
| 6 | package pins | `domains/calc/sidecar.py` 147 | the sidecar pins `calc_ops.py` | `WorldOps.sidecar_block` (`desktop/app_ops.py` 433) | 1 | built |
| 7 | lane vocabulary | `orchestrator/action_executor.py` 180 (`ACTOR_OPS`), 1412 (`_validate_submit`), 1925 (`_execute`) | the agent may submit only the calc and chart op names | the agent may submit the scenario's own VM tools and the ops they stand for (`WorldOps.agent_tools`); internal ops are refused | 2 | built |
| 8 | the agent's tool replies | `voice/audio_native/gemini/calc_adapter.py`; `runner/build_calc.py` | completed body `{status, action, sheet, range}`; "the sheet" in the ack texts | the op's `receipt`; the table's sentence for an error code; "the app" | 2 | built (INT, loop 2) |
| 9 | long-running ops | `action_executor.py` 1991 (`_poll_world_job`), 2066 (`_watch_world_job`), 2107 (`_cancel_world_job`), 193 (defaults) | none (calc ops finish in one request) | `receipt.state: running` plus `detail.poll`; followed by a watcher outside the lane (`desktop.app_ops.jobs`) | 2 | built (watcher loop 3) |
| 10 | the agent's tool set | `desktop/call.py` (`DesktopCall.tools`, `_hooked_toolset`) | world tool files only | `desktop.hooks.toolset` | 3 | built |
| 11 | arguments the harness adds | `desktop/app_ops.py` (`with_added_args`) | none | `desktop.hooks.tool_args` | 3 | built |
| 12 | infra gate | `gates.py` 747 (`check_window_scenario_task`), 785 (`check_input_sha`), 975 (`check_geometry`), 1030 (`check_ui_rect`), 264 (`_component_bbox`) | one window title, one input file, a sheet's cell geometry, the sheet tab bar | a scenario task: the world setup's windows and front, its first start file's pin (none when it starts from no file), no fixed cells; a world's banner check reads only the change that touches the mask | 4 | built |
| 13 | state probe | `state_probe.py` 197 (`_world_apps`), 221 (`_take`); `vm/reader.py` 128 | `state_snapshot` of one workbook | each scenario app's `<app>.snapshot`, keyed by app | 5 | built |
| 14 | state after each change | `action_executor.py` 2124 (`_world_snapshot_after`) | `state_after` of a calc mutating op | the reply's `detail` keyed by app; `<app>.snapshot` after each change for the apps in `snapshot_after` | 5 | built |
| 15 | pointing and geometry | `apparatus.py` 1481 (region ops), 1494 (`_world_locate`), 1499 (`_world_box`), 1660 (`activate`); `runtime.py` 877 (`_scenario_region_specs`) | regions are cells, resolved once and failing closed when hidden | any `<app>.locate` of the table; the user's own regions (point targets from the start, a pop-up's masks once it arrived), read by `desktop.scenario_tasks.region`, re-located after each agent change, each window switch and every 3 s, never failing the call when hidden | 6 | built |
| 16 | window matching | `config.py` (`vm.window_match`), `gates.py` 747, `action_executor.py` 2096 (`_world_switch_op`) | one title substring | the user's window switch runs `desktop.focus_window`; a scenario task's gate reads the world setup's windows | 4 | built |
| 17 | screen text read-out | `domains/calc/a11y.py` | tuned on Calc | Computer use world runs with `screen_text: false` | 7 | not needed |
| 18 | result files and grading | `runtime.py` 499 (`_world_collect`), 2175 (end of call); `evaluator.py` 251 | one result workbook, a Ctrl+S postconfig, one OSWorld rule set | `desktop.hooks.collect` fetches the end state while the VM is up; a scenario task has no harness save, no result workbook and no in-call grade | 8 | built |
| 19 | record fields for the scorer | `runtime.py` 478 (`_app_ops_pins`), 489 (`_stamp_t0_epoch`), 841 (`_read_vm_image`), 1132 (`_write_deployment`) | none | `deployment.json`: `app_ops` pins, `scenario_id`, `scenario_number`, `t0_epoch`, `vm_image` (disk and clock), `world_setup` | 8 | built |
| 20 | tasks and seeds | `domains/calc/environment.py` 87 (`load_seed_table`), 176 (`get_sidecar`), 242 (`expand_task`); `desktop/scenario_task.py` | one seed table, one sidecar file per seed | a scenario not in the seed table runs as a scenario task built from its file; its start is built by `desktop.scenario_tasks.setup` at P2 (`runtime.py` 815, `infra.py` 135) | 9 | built |
| 21 | pop-ups | `apparatus.py` 616 (`notify`), 691 (`_check_world_plans`), 736 (`_world_notify`), 776 (`_world_close`); `vm/client.py` 633 (`_world_long_budget`) | at most two desktop banners per call, from the seed table | `desktop.scenario_tasks.popups`: any number of pop-ups, each by its own plan (`notify_show`, `mail_deliver`, `app_toast`), source `apparatus:<id>`, one up at a time, each shown once, closed on its plan's time | 7 | built |

Already generic, nothing needed: the tick loop and pacing, the screen capturer and frame ring, the user frame mask,
the pointer and scroll argv, the budget and validity gates, the record writer, the client's `/file` fetch.

## 3. The keys a world sets

```yaml
desktop:
  app_ops:                                  # slice 1
    op_table: data/apps/op_table.json       # cuw-op-table/1, from scripts/export_op_table.py
    package_dir: src/vm/app_ops             # uploaded as <vm.root>/<vm.package>/ (the table names both)
    python: /usr/bin/python3                # optional: the VM's python for the command-line form
    snapshot_after: [shotcut]               # optional (slice 5): apps whose snapshot follows each change
    jobs: {max_s: 1800, watch: true}        # optional (slice 2): poll_s 1, max_s 1800, lock_wait_s 3, max_failures 5,
                                            #   watch true are the defaults; max_s must stay above run.horizon_s
    image_manifest: /etc/cuw/manifest.json  # optional (slice 8): the disk a seed table call runs, for deployment.json
  hooks:                                    # 'module:function' in the world package
    toolset: apps.registry:scenario_toolset # slice 3: (scenario doc, settings) -> the agent's tools
    tool_args: apps.registry:bridge_args    # slice 3: (scenario doc) -> {tool: {argument: value}} added by the harness
    collect: scoring.state:harness_collect  # slice 8: (scenario doc, record folder, VM base URL) -> a JSON summary
  scenario_tasks:                           # slices 6, 7, 9: every scenario without a seed table row runs as a task
    setup: bridge.harness:harness_setup     # (scenario doc, VM base URL) -> the setup report
    popups: bridge.harness:harness_popups   # (scenario doc) -> {pop-up id: delivery plan}
    region: bridge.harness:harness_region   # (app, locate reply) -> {visible, box_px, aim_px, reason}
```

ComputerUseWorld's `world.yaml` has `app_ops` (with `snapshot_after`), `toolset`, `tool_args` and `collect` today.
**Still to add (the world's maintainer):** the `scenario_tasks` block and `image_manifest`, five lines, exactly as above.
The three functions exist in `src/bridge/harness.py` and are tested (`tests/test_bridge_harness.py`, and the
harness's `tests/test_calcworld/vm/test_world_scenario_tasks.py` with the block added in the test).

What a world with these keys gets, slice by slice:

- **Requests (slice 1).** One request `{op, args, lock_wait_s}` through `/run_python`, the world's `core.run`. A tool
 name or op name may be sent; the VM always gets the op name. Unknown names and arguments, missing arguments and a
 lock wait outside 0 to 120 s are refused before any VM round trip.
- **P2 and the infra gate's ping (slice 1).** `core.ping` must answer the table's version, protocol and
 `table_sha256`, with no app module failing to load. `harness/scripts/calcworld/check_app_ops.py` finds a stale
 table on the host in a second.
- **The lane (slice 2).** The agent may submit its scenario's own VM tools and the ops those tools stand for,
 nothing else: a tool of another app is refused at submit even when the Gemini adapter's
 allowlist would also stop it. Internal ops (`<app>.snapshot`, `<app>.locate`, `core.job`, `core.cancel_job`,
 `core.ping`, `<app>.command_status`) are the harness's own reads and are always refused for the agent.
- **Long jobs (slice 2).** An export, an encode or a terminal command answers `state: running` with a poll op. With
 `jobs.watch` (the default) a watcher thread follows the job and the lane is free at once: the user's pointer, a
 pop-up and the agent's next tool run meanwhile, and the probe keeps reading. The
 agent's reply still waits for the job's end and carries the op's own receipt with the final state, exit status
 and command state, never the job's outputs or log. A job reading `stopping` is not an end state and is followed on. When the call ends, or the job runs past `jobs.max_s`, the harness
 stops it with `core.cancel_job` so nothing writes a result file after the call; a command typed into a terminal is
 the agent's and is not stopped. `jobs.max_s` is a safety net above the call, never a cap inside it: a world whose
 `max_s` is not above `run.horizon_s` fails the call at P1. The lane's quiesce at the end waits for
 watched jobs as it waits for a started op.
- **The user's window switch.** It runs the world's `desktop.focus_window` with the scenario's window aliases.
- **State (slice 5).** The periodic probe takes each scenario app's `<app>.snapshot`, one row keyed by app; with
 `snapshot_after`, the listed apps' snapshots follow each completed change (a watched job's too, when it ends).
- **Scenario tasks (slice 9).** With `scenario_tasks.setup`, every scenario whose number is not a key of the seed
 table file becomes a task `<base_task_id>__<number>` (`tau2.desktop.scenario_task`): its seed row, its sidecar and
 its task are built in memory from the scenario file every time, so nothing is written by hand and nothing goes
 stale. The sidecar pins the app ops package this very call loaded; its OSWorld part only resets the VM (no config
 steps; OSWorld's own no-check metric `infeasible` as its evaluator, which the harness never runs). At P2 the world
 builds the start (`harness_setup`: executor, then `notify.py` uploaded and its sha256 read back); a failed
 step fails the call closed, naming the step, and the report goes into the record as `world_setup.json` and
 `deployment.json` `world_setup`. The first start file's pin is checked after the setup; a scenario that starts from
 no file (pro_multi_1: sites and mail only) skips that check. A scenario task has no harness save, no result
 workbook and no in-call OSWorld grade: the world's collector and its own scorer grade the record. The port, whose
 row is in the seed table file, runs exactly as before.
- **Pop-ups (slice 7).** The user asks for a pop-up by its scenario id; the apparatus runs that pop-up's plan: a
 banner (`notify_show`), an email delivered into Thunderbird (`mail_deliver`, with its own wait `timeout_s` and a
 matching server-side kill time, which the client accepts only for a world's argv) or an app toast (`app_toast`),
 each an APPARATUS record with source `apparatus:<id>`, the event `notify_show`, `mail_delivered` or `popup_shown`
 with the printed line as its detail, and the ack `applied` when the show printed ok. Whatever world pop-up is still
 up is closed first (reason `superseded`), each pop-up shows once, and each closes `close.after_s` after its show
 (a banner by the id it printed; an email retires Thunderbird's alert, only when one was caught); everything still
 up is closed at quiesce. An id that is not one of the scenario's pop-ups is refused; the seed's own banner text is
 never shown in a scenario task (the infra gate's check banner uses a neutral text). A plan that needs a prime at
 setup (an app pop-up on a LibreOffice infobar) is refused at build: no scenario uses one, and it is not built.
- **Pointing (slice 6).** The user's regions (`regions_to_resolve`: point targets from the start, a pop-up's mask
 regions once that pop-up arrived) are located through their app's `<app>.locate` and read by the world's
 `region` function (each app's own rectangle form). A target that is not visible does not fail the call (it may be
 behind another window); it is left out of the push until it shows. Regions are located again after each completed
 agent change or view op, each window switch, each pop-up that arrived, and every 3 s. The user receives the visible
 regions (`set_regions`, as before).
- **Records (slice 8).** `deployment.json` gains `app_ops` (versions, table hash and file pin, package files, the
 added arguments, `snapshot_after`, `scenario_apps`, `agent_tools`, `jobs` when they differ from the defaults),
 `scenario_id`, `scenario_number`, `t0_epoch`, `vm_image` (`image` with version, disk and build time, and
 `clock_offset`, the VM's clock against the host's: from the world setup, or for a seed table call from
 `image_manifest` and one clock reading; ) and, for a scenario task, `world_setup`.
- **End of call (slice 8).** With `hooks.collect`, the runtime calls it after the lane closed and before the VM is
 released and emits `world_collected` with its summary; a failing hook is a failed shutdown step, never a different
 end of the call.

What stays required: the `calc` section is strict, so a world with `app_ops` still fills `calc.vm.calc_ops`; only
its `python` is read.
