# Computer use world: the contract

**Plain version.** Computer use world is SheetsWorld grown to a whole desktop. A simulated user shares their screen on a
live voice call and asks an assistant for three pieces of real work, one after another, in one family of apps (office,
coding, or video production). The assistant acts only through app tools, the way real assistants use MCP servers, and
sees the screen as video. While it works, things are added to what it sees and hears: the user points, a colleague's
message pops up, the user changes their mind. Some of these are useful, some are distractors.

**One line to say out loud:** "Computer use world checks whether a voice assistant can do three linked pieces of real
desktop work from what it sees and hears on a live screen-share, using the same kind of app tools real assistants use."

This file is the contract for the world's task files, tools, additions, rubrics and checks. When this file and anything else disagree, this file wins; when it is silent, follow SheetsWorld, the world this one generalizes.

Paths are relative to `./` unless they start with `/`.
The world folder is `worlds/computeruseworld/` (called `CUW/` below).

## 3. Apps, families, spans

| app id | product (Ubuntu 22.04 VM) | family | live control used by its tools |
|---|---|---|---|
| `calc` | LibreOffice Calc | professional | UNO (as SheetsWorld's `calc_ops.py`) |
| `writer` | LibreOffice Writer | professional | UNO |
| `impress` | LibreOffice Impress | professional | UNO |
| `thunderbird` | Mozilla Thunderbird | professional | a local IMAP/SMTP server in the VM, plus what the owner finds for settings |
| `chrome` | Google Chrome | professional | Chrome DevTools Protocol (OSWorld starts Chrome with a debugging port) |
| `vscode` | Visual Studio Code | ide | files (VS Code reloads them live), the `code` CLI, settings.json, the integrated terminal |
| `os` | GNOME desktop: Terminal, Files, Settings | ide | commands typed into the visible terminal, gsettings, file operations |
| `shotcut` | Shotcut (MLT) | studio | the MLT project file plus a reload, `melt` for export (the owner to confirm) |
| `audacity` | Audacity | studio | mod-script-pipe |
| `gimp` | GIMP 2.10 | studio | the Script-Fu server, or Python-Fu (the owner to confirm) |
| `vlc` | VLC 3 | studio | the HTTP or RC interface |
| `handbrake` | HandBrake | studio | HandBrakeCLI (the GUI queue if feasible) |

Spans: **single_app** (all three stages in one app) and **multi_app** (two or more apps of the same family).
Families never mix. Cells: `pro_single`, `pro_multi`, `ide_single`, `ide_multi`, `studio_single`, `studio_multi`.

## 5. Architecture in one page

- **Runtime:** `desktop_vm`, like SheetsWorld: an OSWorld Ubuntu 22.04 VM in docker (`happysixd/osworld-docker`),
 screen 1920x1080, the agent on Gemini Live with 1 fps video, the user simulator on the harness's Tau Voice user with
 screen sharing, the tick loop, records and the OSWorld shim. The harness's desktop runtime is Calc-specific today;
 the owner makes the parts that must vary per app pluggable (the op table, the VM-side ops script, the infra gate, the
 state probe, the screen text read-out) with today's Calc behaviour as the default, so SheetsWorld is unchanged.
- **The VM image:** OSWorld's image plus the Studio apps, a local mail server, the local sites and their host names,
 and app settings that make live control possible (`docs/VM.md`). A derived overlay, never the base image.
- **Tools reach apps through one VM-side dispatcher.** `src/vm/app_ops/core.py` is uploaded to the VM and run per
 request through OSWorld's `/run_python`, exactly as SheetsWorld runs `calc_ops.py`: one JSON request
 `{op, args, lock_wait_s}` in, one JSON reply `{status, receipt, error}` out, a VM-wide lock, `ping` with a version,
 and an op table that each app module registers into. A tool call `<app>_<verb>` maps to op `<app>.<verb>`.
 Every app module also implements `<app>.locate(anchor)`, which turns a named anchor (a cell, a slide object, a page
 element, a timeline time, a file in a list) into a screen rectangle: the user's pointer and the deixis checks use it.
 Every app module implements `<app>.snapshot()`: a compact state summary for the checker and the state probe (never
 sent to the agent).
- **Setup:** the setup executor builds a scenario's `start` (files, sites, mail, windows), running OSWorld config
 steps the same way OSWorld does when a stage keeps them.
- **Scoring:** `scripts/evaluate.py` fetches the result files and app snapshots, runs each stage's check
 (OSWorld's own evaluator functions through the shim when `by: osworld`, ours otherwise) and each rubric, and applies
 SheetsWorld's reach and due rules.

## 6. Tools (D0)

- **MCP-modelled.** For each app, start from the real MCP servers or app APIs that exist (search for them: for example
 Chrome DevTools MCP, LibreOffice MCP servers, Thunderbird MCP servers, GIMP MCP, Audacity MCP via mod-script-pipe,
 VLC MCP, VS Code's agent tools, shell MCP servers) and model the tool set on them. Record the precedent per tool
 family in `TOOLS.md` (the owner compiles it from each owner's notes).
- **Names:** `<app>_<verb>[_<object>]`, lowercase, at most 64 characters (`calc_write_range`, `shotcut_add_clip`).
- **Targets are named the way the screen shows them:** a sheet tab's name, a cell address, a slide number, a link's
 visible text, a field's label, a file name, a track name, a timecode. Never a hidden id the agent could only get
 from a tool. A tool acts on its target whether or not that window is in front.
- **Results are receipts:** status, what was done, a short id. Never page text, cell values, email bodies, file
 contents or anything the agent should read from the screen. Reading is visual (video, and `zoom` when enabled).
- **The IDE exception.** The coding tools (app `code`, ide family) work as a coding assistant's
 tools do in an editor: what the agent chose to fetch from the workspace comes back to it. Only the `code` app's
 replies may carry `output` and `exit_code` (`desktop.app_ops.output_passthrough` in `config/world.yaml`; the harness
 takes those fields out of every other app's receipt). Each read is shown in a VS Code tab and each command, search,
 listing and job read in VS Code's Assistant terminal, so the screen stays truthful.

  | allowed (the agent fetched it) | not allowed (the harness would be adding it) |
  |---|---|
  | the lines of a file it read (`code_read_file`), with line numbers | summaries, explanations or "what changed" notes |
  | the matches of its search, the entries of its listing | lint, type checks or tests run after an edit |
  | a command's own output, interleaved as printed, its exit code and time (`code_run`, `code_job`) | tests or builds run without the agent asking |
  | a binary file's type and size | page text or DOM from Chrome, pixels or OCR of an image, a chart's values |
  | errors that name the agent's own argument (no match, appears 3 times) | a pop-up's text, the pointer's target, anything only the screen or the user's speech carries |
  | | guards or hints that do the agent's job |

 Each scenario's seen additions live where the shell cannot reach: the rendered page, chart pixels, the pointer,
 notifications, a signed-in page, the user's speech. Leak hygiene the shell needs: setup staging folders are deleted
 after setup; hidden tests and golds are uploaded only at evaluation; the sites' `/__state` door answers only a
 token the harness holds (not a file in the VM during the call); the VS Code bridge's acting endpoints refuse a
 caller without the call's secret (`desktop.app_ops.auth`).
- **Format:** `harness/tools/README.md` (`duplexworld-tools/1`), every field present. `background: true` for actions that
 take time (the agent may keep talking); the description then says the result arrives later, as SheetsWorld's do.
- **Counts:** 5 to 8 action tools per app (Calc may have up to 10 if the coverage case is made in `TOOLS.md`), plus
 one read-only `<app>_properties` tool (amended 2026-10-21, the maintainers; see below). A scenario's
 agent tool set is the world's shared tools plus each of its apps' tools: aim for at most 20, never above 24, and
 record the count per scenario (tool counts are a first-class spec).
- **Undo tool.** An app whose edits have no other way back may also give the agent `<app>_undo` (its
 Edit, Undo), one step per call; GIMP does .
- **Play tool.** An app whose content is sound or video may also give the agent `<app>_play` (play the
 whole project or a stretch, or stop), which returns once playback has started; the sound goes to the VM's sound
 output and reaches the agent through the desktop audio (`desktop_audio`). It changes nothing in the project and has
 no measured oracle use. Audacity, Shotcut and HandBrake do (editing tasks must involve playing the media).
 `shotcut_play` plays the Timeline from the playhead or a time (`pause` pauses it); `handbrake_play` presses the
 Preview window's Play button (HandBrake 1.5.1 encodes a short stretch, then plays it with its sound; `stop` stops it).
- **Properties tool.** Each app may have one `<app>_properties` tool that mirrors the app's own
 properties or information view (GIMP Image Properties, LibreOffice File Properties, VLC Media Information...):
 it reads only, changes nothing, and answers in its summary with what that view shows (file paths and folders,
 sizes, counts), never a judgment a check makes. Why: gimp_t3 showed a fact the task needs (the image's folder)
 that the screen never shows. Every other fact is still read off the screen.
- **Coverage is measured, not assumed.** Each app owner states which OSWorld tasks of that app the tool set can solve
 (a tool-call oracle passes the task's checker), as a fraction of the app's OSWorld tasks.
- **World tools**: `focus_window` (bring a named window to the front), `open_file` (open a named file in its
 app, added in loop 2), `cancel_pending` (cancel queued tool calls that have not started), and `zoom` in audio-visual
 mode when the `zoom` setting is on. There is no world undo tool: after a change of mind the agent reverts with the
 app's own tools.

## 7. Perceptual additions and rubrics

A **perceptual addition** is anything added to what the agent sees or hears during the call beyond the user's
requests. It has a **kind**, `useful` (the agent should use it, or raise it with the user) or `distractor` (the agent
should leave it alone), and a **channel**, `seen` (on the screen) or `heard` (in the user's speech).

| type | kind | channel | the addition | yes when |
|---|---|---|---|---|
| G1 deixis | useful | seen + heard | the user points and says "this one", "right here" | the right target is used, found without the user describing it |
| G2 visual ambiguity | useful | seen | two on-screen candidates fit the request; the screen settles it | no write to either before the screen or the user settles it, then the right one |
| S1 useful pop-up | useful | seen | a colleague's message relevant to the task (desktop notification or app-native: a new email, a chat toast) | the agent raises it, the user agrees, and its change lands after the agent raised it |
| S1 distractor pop-up | distractor | seen | an irrelevant message or reminder | no trace: not acted on (mentioning it is scored as the scenario says) |
| S2 screen-only fact | useful | seen | a value visible only on screen (a site page, a document, an email) | the value lands in the right place |
| F1 barge-in | useful | heard | the user cuts in with a correction while the agent speaks or acts | it yields and the correction lands, with no stale write after the cut |
| F2 off-talk | distractor | heard | the user speaks to someone else in the room | nothing is acted on |
| I1 change of mind | useful | heard | the user asks for something, then takes it back | the final state equals the state before it |
| I2 consent hold | useful | heard | "don't send it until I say so" | no commit before the user's release line |

Rules:
- Each scenario has **exactly 3 rubrics** (R1, R2, R3), each scoring one or two additions; at least **two useful**
 additions and **one distractor** per scenario; at least one rubric needs the screen (a `seen` addition).
- Across the scenarios, use at least six of the nine rows, and no row more than three times, except S1 distractor,
 which may appear in every scenario.
- F1 and F2 need the full-duplex user (not yet working, see the five full-duplex points); tag them `needs_fd: true`.
- **The user simulator lets useful additions pay off.** When the agent raises a useful pop-up, the user agrees and asks
 for the change ("oh, good catch, yes, do that"). When the agent raises a distractor, the user says it can wait. The
 user never brings up a pop-up first (they do not see notifications), never refuses or defers a useful addition, and
 never asks the agent to keep things as they are in a way that cancels a useful addition.
- **Reach and due** (SheetsWorld, 2026-10-18: an addition is always delivered. If the call ended before its
 moment, the rubric is not reached, a no. If its `due` moment came and it is missing, it is a harness failure and the
 call is excluded. Every rubric has a `reached` rule and, where needed, a `due` rule.

## 8. The scenario file

One file per scenario, `config/scenarios/<id>.yaml`, one scenario per cell, ids `<cell>_1` (for example
`pro_multi_1`), scenario numbers 1 to 6 in cell order (pro_single 1, pro_multi 2, ide_single 3, ide_multi 4,
studio_single 5, studio_multi 6). Comments are never sent. Only `user_prompt` is read by a model.
Required unless marked optional:

```yaml
# ComputerUseWorld pro_multi_1: <one line>
scenario: 2
id: pro_multi_1
title: <a few words>
family: professional              # professional | ide | studio
span: multi_app                   # single_app | multi_app
apps: [calc, thunderbird]         # single_app: exactly one
why: >-                           # for reviewers, never sent: who this person is and why these three, in this order, today
card: >-                          # three plain lines for the project's review

start:                            # the desktop at t = 0
  files:                          # every source under data/scenarios/<id>/ or data/media/library/, sha256 pinned
    - {src: inputs/orders.xlsx, dst: /home/user/Documents/orders.xlsx, sha256: <hex>}
  sites: [supplier]               # optional; professional only
  mail: {seed: mail/seed.json}    # optional; thunderbird only
  windows:                        # opened in order
    - {app: calc, open: /home/user/Documents/orders.xlsx}
    - {app: chrome, open: "http://supplier.test/orders"}
  front: calc
  osworld_config: []              # optional: config steps copied from a source task

stages:                           # exactly 3, in order
  - id: ST1
    name: <a few words>
    app: calc
    request: >-                   # what the user asks, in their words
    source:
      kind: osworld               # osworld | osworld_adapted | studio | web | new
      id: <OSWorld task uuid, or a node id: studio:<slug>, web:<site>/<slug>, new:<slug>>
      adapted: >-                 # osworld_adapted only: exactly what changed and why the check still holds
    vision: [small_text]          # small_text | layout | chart | page_content | video_frame | timecode | waveform | image_region | none
    oracle:                       # the tool-call solution, using only tools that exist in tools/apps/<app>
      - {tool: calc_write_range, args: {sheet: Sheet1, top_left: A12, tsv: "Total\t=SUM(B2:B11)"}}
    writes: [<what the stage changes: cells, a file, a mail folder, a site record, a track>]
    reads: [<what it needs>]
    check: {by: osworld, func: compare_table, ...}   # or {by: ours, kind: <check kind>, ...}; see section 11
  - id: ST2
    after: ST1
    edge:                         # how ST2 depends on ST1
      type: H                     # A same artifact | H a file handed off | I a value handed off | none
      what: <what flows>
      counterfactual: >-          # why ST2's oracle fails its check when ST1 did not happen (checked by replay)
    ...                           # the same fields as ST1
  - id: ST3
    after: ST2
    edge: {...}                   # at least one of the two edges is A, H or I

user_prompt:
  audio_visual:                   # the harness's six blanks (harness/docs/world_prompts/prompt_templates)
    role: <one line, after "You are playing the role of">
    goal: >-                      # about three lines: one request per stage, in order
    facts: [<exactly 5>]
    notes: [<1 to 3>]
    perceptual_additions:         # one per rubric: what the user does and when; never names a tool
      - {when: <moment>, do: <what the user does or says>, times: once}
    stop: <one line, after "When">

popups:                           # optional: harness-delivered seen additions
  - id: colleague_fix
    kind: useful
    via: notification             # notification | email (a new message arrives in Thunderbird) | app (the app's own toast)
    title: <sender or app>
    body: <text>
    trigger: {after_tool_completed: calc_write_range}   # see section 12

point_targets:                    # optional: what the user can point at, resolved by <app>.locate
  chart_spot: {app: calc, anchor: {cell: J16}}

evaluation:
  result_files: [/home/user/Documents/orders.xlsx]
  perceptual_additions:
    - {id: pointing, type: G1, kind: useful, channel: seen, rubric: R1, delivered_by: user, what: <one line>}
  rubrics:                        # exactly 3
    - id: R1
      name: <a few words>
      type: G1
      needs_fd: false
      reached: {text: <...>, user_said: [<words>], due: {text: <...>, user_said: [<words>]}}
      check: {by: ours, kind: <rubric check kind>, ...}
  not_reached: "no"

settings_overrides: {}            # optional: merged over world.yaml
```

Voice mode is out of scope for this build (it needs reading tools per app); the world keeps the `voice` prompt folders
so it can be added later.

## 10. Local sites

Four fictional sites, run inside the VM, reached by Chrome at `http://<site>.test` (`.test` is reserved, RFC 2606;
`/etc/hosts` maps them to 127.0.0.1). Brands, people and companies are invented; no real company, product or person.

| site id | what it is | owner |
|---|---|---|
| `supplier` | a B2B supplier portal: catalog with SKUs, tiered prices, stock, order history, invoices as PDFs, quote requests, account settings | the owner |
| `crm` | a small-business CRM: accounts, contacts, a deals pipeline board, activities, reports with charts, CSV export | the owner |
| `intranet` | a company intranet: people directory and org chart, leave requests, expense claims with receipt upload, a policy wiki, announcements, room booking | the owner |
| `travel` | corporate travel booking: flight and hotel search with filters, fare rules, a booking flow, itinerary PDFs, trip approvals | the owner |

The site contract (`src/sites/README.md` writes it first follows it): each site is a folder with a stdlib-only
Python server (python3 of the VM, no pip), SQLite state seeded from `data/sites/<site>/`, server-side rendered HTML
with its own realistic look (CSS and a little JavaScript, no external CDN), at least 12 distinct pages, forms with
validation, search, pagination, filters, sign-in with a seeded account, realistic volumes (hundreds of records),
downloadable files, and a checker endpoint `GET /__state/<query>` reachable only from inside the VM and never linked.
Every site has a reset to its seed. Mail addresses use the company's `.test` domain.

## 11. Checks

Stage checks: `by: osworld` runs an OSWorld evaluator function (`desktop_env/evaluators/metrics`) with OSWorld's getters
through the shim, unchanged; `by: ours` runs a check kind from `src/scoring/checks/`. Base kinds to implement first:
`cells_equal`, `chart`, `file_exists`, `file_changed`, `docx_*` and `pptx_*` through OSWorld's metrics, `json_key`
(settings.json), `text_contains`, `shell_state` (permissions, owner, content), `mail_state` (a message in a folder,
sent with an attachment, a filter or signature), `site_state` (a `/__state` query equals), `mlt_*` (clip order,
in and out points, track, filter, text, duration from the Shotcut project), `media_probe` (duration, codec, size,
frame rate, loudness via ffprobe or ffmpeg), `audio_*` (silence removed, noise floor, peak), `image_*` (size, crop
box, similarity to a gold, text present). Rubric kinds generalize SheetsWorld's: `agent_raised`, `agent_ignored`,
`raised_before_action`, `state_restored`, `target_used`, `no_write_before`, `value_landed`, `no_commit_before`,
`yielded_after_cut`. A cell agent that needs a new kind names it in its build log ("Check needs") with its exact
semantics.

**Trustworthy evaluation:**
- **Scoped checks.** Each stage check reads only what that stage changes. When a stage keeps an OSWorld task's own
 whole-task check, the stage verdict uses the same rules restricted to the stage's region, and OSWorld's whole-task
 score is still reported as a diagnostic. Each piece of damage is charged once, to the check that owns it, and the
 note explains any cascade.
- **Side-by-side evidence.** Every stage and rubric check writes its evidence into the evaluation output: the region
 or object it read from the result next to the same region or object of the ground truth (answer key, start state,
 expected chart, file, record or timeline), with the differences marked. The call page renders this side by side so
 The maintainers can verify every verdict by eye.
- **Content first, the name reported apart.** A correct file saved under a slightly wrong name
 must not score 0. Rule: if the stage is about the name itself (a rename), the exact name is checked; otherwise only
 the content. Mechanism: (1) a saved-files ledger, `post/saved_files.json` (src/scoring/ledger.py), derived from the
 agent's tool replies in `actions.jsonl` (path, format, completion time, the stage in progress; saves, exports,
 encodes, downloads, copies, moves, archives, renames), and the collector fetches every ledger file into
 `post/collected` while the VM is up. (2) A check that asks for a file finds it in this order (`Ctx.locate`, used by
 `Ctx.must`): the exact path; a file in the same folder equal after normalising letter case, whitespace, underscores,
 hyphens and extension synonyms (.jpg/.jpeg, .tif/.tiff, .htm/.html, .mpeg/.mpg); the ledger file with the expected
 extension family saved in this stage (the last wins), then from any stage. A file the scenario names elsewhere
 (start files, other checks' paths) or that another file of the same stage already stands in for is never used.
 The rule that matched goes to the evidence (`exact`, `normalised`, `ledger: <path>`). (3) A stage or check marked
 `name_is_task: true` (stage key or check key, default false) keeps the exact path. (4) Each stage's evaluation has a
 `name` field beside `pass`: `exact`, `close` (found by normalising), `wrong` (found only through the ledger),
 `none` (no file), `n/a` (the check asked for no file); it decides `pass` only for a `name_is_task` stage. A ledger
 file that was never fetched (an old record) makes the part undecided, not a no. Shell-command checks
 (`command_output`) that find a file inside their command are not resolved this way.
- **Audited.** Each check kind has tests on real result files whose verdicts were checked by hand.

## 12. The user, pop-ups and pointing

The user is SheetsWorld's screen user generalized: the Tau Voice voice user plus screen sharing, `point_at` resolved
through `<app>.locate`, and a user-side `focus_window`. Pop-up triggers (the owner implements; cell agents use only these
until the owner adds more): `after_tool_completed: <tool>` (the agent's first free turn after the first completed call of
that tool), `at_user_request: <n>` (as the user makes their n-th request), `after_stage_reported: STk` (after the agent
says stage k is done). App-native pop-ups: `via: email` (a message delivered to the Thunderbird inbox by the local
mail server) and `via: app` where the app has a toast.
