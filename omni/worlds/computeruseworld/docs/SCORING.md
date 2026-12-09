# How Computer use world scores a call

**Plain version.** After a call, the checker looks at two things: the state the desktop ended in (the files, the
mail that went out, the records on the local sites, the video project) and the call's own logs (what the user said,
what the agent said, every tool call with its times). For each of the scenario's three stages it asks "is the work
there?", and for each of its three rubrics "did the agent handle the added thing right?". It never asks a model, and
every rule it applies is written in the scenario file.

Think of an exam with a marking scheme. The scenario file is the scheme, the collected desktop state is the answer
sheet, the call log is the invigilator's notes, and each check kind is one line of the scheme. A line that cannot be
marked (a page missing from the answer sheet) is never marked wrong: the paper is set aside and the reason written
on it.

**One line to say out loud:** "The checker reads where the desktop ended up and what happened during the call, and
marks each stage and each rubric yes or no by fixed rules written in the scenario, with no model involved."

**What the numbers mean.** Three headline numbers come out of every call, and each failure is charged once:

- **Passed** and **request satisfied**: all three stages held; and, for the second, also every rubric part that
 decides *which* target the work was done to (the column pointed at, the right export), so "three stages of the
 right shape done to the wrong thing" is not a success (section 5).
- **Rubrics passed**: of the rubrics that apply to this call. A rubric that reads something a failed stage should
 have made is *not applicable* (that stage already carries the failure), and so is a "leave it alone" rubric when
 the agent did no work after the addition came (a blank answer sheet earns nothing, but is not marked twice).
- **Perception score**: the same, over only the rubrics an assistant that never looks at the screen's additions
 would fail. Think of an eye test where some letters are read out loud by the examiner: those letters are reported,
 never counted as seeing. Beside it: each addition's own verdict, and how precise the agent was when it brought
 pop-ups up (section 5).

One line: "Passed says the work was done, request satisfied says it was done to the right thing, and the perception
score counts only what an assistant blind to the additions would get wrong."

Code: `src/scoring/` (Python, tau2av env). Command line: `scripts/evaluate.py`. Settings: `config/metrics.yaml`.
Tests: `tests/test_scoring_*.py`. It generalizes SheetsWorld's `scripts/evaluate.py`; section 13 lists every place
it differs and why.

## 1. Two steps: collect, then score

1. **Collect** (live VM, right after the call, while the VM is still up): `state.collect(scenario, record, vm)` asks
 the VM for exactly what the scenario's checks will read and stores it in `<record>/post/collected/`. What to fetch
 is the scenario's `evaluation.result_files` plus each check part's own needs (`state.plan`): files, command
 outputs, app snapshots (`<app>.snapshot` through the world's dispatcher), site queries, and OSWorld's getters
 for `by: osworld` parts. `scripts/evaluate.py lint <id> --plan` prints the list.
2. **Score** (offline, any time later, no VM): `evaluate.score(record)` runs every check on the collected state and
 the call log and writes `<record>/post/evaluation.json`. A call can be re-scored after a fix to the scorer.

**In a real call** the harness runs the collector itself: `config/world.yaml` `desktop.hooks.collect:
scoring.state:harness_collect`, called as `harness_collect(scenario doc, record folder, VM base URL)` at the end of
the call while the VM is up; it returns a small summary the harness logs as `world_collected` (the
folder, counts of files, commands, snapshots and OSWorld parts, the fetch errors, unfinished jobs, D0 refusals).

**Long jobs at the end of a call.** Before fetching, the collector asks the dispatcher for its jobs (`core.jobs`) and
stores them in the manifest (`jobs`). A file that a job lists in its `outputs` (the path or a folder holding it) is
judged by the job's state: `completed` as usual; `running`, `stopping` or `lost`: **not collected** (the result was
not final when the call ended, so the part is undecided and the call excluded, with the reason); `failed` or
`cancelled`: **missing** (a half-written export is not a deliverable, so a check that wants it says no).

`post/collected/` holds `manifest.json` (schema `cuw-collected-1`: each file as stored with its sha256, or
`missing: true` when the VM had none, or an `error`; each command's output and exit code; each snapshot; each OSWorld
getter value), the files under `files/<VM path>`, snapshots under `snapshots/<app>.json` and OSWorld's cache folders
under `osworld/<part key>/`. A missing file is a real answer (the check says no); a file that was never fetched, or
whose fetch failed, is not (the part is undecided, section 3).

## 2. What a scenario gives the scorer

Read from `config/scenarios/<id>.yaml` (CONTRACT.md section 8): `stages[].check` and `stages[].after`,
`evaluation.rubrics` (`check`, `reached`, `needs_fd`, `modes`), `evaluation.perceptual_additions`,
`evaluation.result_files`, `evaluation.not_reached` (must be "no"), `start.files` (the start state, for `to: start`)
and the scenario's data folder `data/scenarios/<id>/` (golds and references).

A check takes any of these forms, and every part must hold (`registry.parts`):

- `{by: osworld, func, result, expected, options[, conj]}`: an OSWorld evaluator block (section 8);
- `{by: ours, kind: <kind>, ...parameters}`: one of the kinds of section 9;
- SheetsWorld's form `{by: ours, reads: [...], <kind>: {...}, <kind>: {...}}`: one part per kind key;
- `{all_of: [check, check, ...]}`.

Keys any part may carry and no check reads: `by`, `kind`, `reads`, `what`, `label`, `note`, `why`, `read`,
`diagnostic` (a stage part reported beside the verdict, never deciding it), `evidence_truth` (section 8), and two the
summary reads (section 5): `addition` (the perceptual addition this part scores, for per-addition verdicts) and
`decides_target` (true: this part decides whether the work was done to the right target; false opts a default part
out). `name_is_task` (true, default false; also a stage key) keeps the exact file name for that part: otherwise a
check finds its file by the exact path, a normalised name in the same folder, or the file the agent saved (the
saved-files ledger), and the stage's evaluation reports `name` (exact, close, wrong, none, n/a) beside `pass`
(CONTRACT.md section 11). A part's
`reads` (`final state`, `call log`) must be among what its kind reads. Any other unknown parameter is an error,
so a typo is caught and never silently ignored.

**Lint.** `evaluate.lint(scenario)` (and `scripts/evaluate.py lint`) lists what cannot be scored: an unknown kind or
parameter, a kind used in the wrong role, a missing required parameter, prose where a rule is due (a tool-call rule,
an address list), a `reached` or `due` rule with an unknown or missing condition, an addition without an id, a
rubric or a kind, and an OSWorld part whose expected file would overwrite its result (section 8). `score` refuses a
scenario that does not lint clean unless forced.

## 3. Stages

- A stage **holds** when every part of its check passes **and** the stage named by its `after` holds (SheetsWorld's
 chain): a broken ST1 fails ST2 and ST3, with "ST1 does not hold" in their notes.
- **Charged once.** A stage after a stage that does not hold is that stage's cascade (`cascade_from`), whether or
 not its own check held: the summary charges the failure to the first stage of the chain that failed on its own
 (`failures_own`) and lists the later ones under `failures_cascaded`. A dependent stage usually fails its own check
 when its input is missing (that is what a certified counterfactual says), so counting it again would charge one
 mistake two or three times. `stage_checks_conditional` gives each stage's own check only where everything before it
 held.
- Each stage's own check result is kept as `check_pass`, because a rubric may ask about a stage alone
 (`target_used {stage}`, `stage_passed`).
- A part that **cannot be decided** (a state never collected, a getter that failed, a spec error, a scorer error) is
 never a pass: the part is `null`; the stage is `false` when another part is a clear no, else `undecided`; an
 undecided stage leaves the call **excluded** (section 5), like a harness failure, until the collection or the
 scenario is fixed. A rubric that asks about an undecided stage is undecided too.

## 4. Rubrics: reached, due, harness failure

**Applicable.** A rubric is scored in the modes it lists (`modes`, default both); with `needs_fd: true` it is scored
only when the call's user could talk over the agent (deployment.json `settings.full_duplex_user` or
`user.full_duplex`). Otherwise it is `applicable: false` with the reason, and is left out of the counts.

**SheetsWorld's reach and due rules, exactly.** An addition is always delivered. A rubric's
`reached` rule says whether it was:

- **reached**: every condition of `reached` holds. The rubric passes when its check passes.
- **not reached** (`reached: false`, a no, `valid: true`): a condition is missing and its moment never came before
 the conversation ended (the time cap, or the user ended it with the agent stuck). The note says how the
 conversation ended. `evaluation.not_reached` must be "no".
- **harness failure** (`pass: null, valid: false, harness_failure: true`): a condition is missing although its
 moment came (its `due` rule, or a stop that is due by itself). The call is excluded and the reason is listed.

Conditions of `reached` (all given must hold):

| key | holds when |
|---|---|
| `user_said: [words]` | a user line holds one of the words (whole word, any case; -s, -ed, -ing allowed; "sort of" and "kind of" are hedges, not the word), timed by the chunk that played it |
| `stop_said: [words]` (with `user_said`) | after the first `user_said` hit, a user line holds one of these. If it is missing and the user spoke again after asking, the stop is due by itself: a harness failure |
| `user_pointed: <target>` | a `user_plan_tool` event of `point_at` whose target or region is the point target (its id, or its label: `quantity column` for `quantity_column`), with an ok result |
| `notify_shown`, `popup_shown`, `mail_delivered: [ids]` | every listed pop-up was shown (any `via`) |
| `notify_shown_except: [ids]` | some pop-up other than these was shown |
| `tool_completed: <tool>` | an agent call of that tool took effect |
| `stage_reported: STk` | the user's judgement that the agent reported stage k done (an event `stage_reported`) |

A `due` rule has a `text` and any of `user_said` (a user line after the greeting with one of the words, as
SheetsWorld), `stage_reported`, `tool_completed`, `popup_shown`. When it names several, the moment comes when **all**
of them have happened (the texts read "X and Y"), at the latest of their first times.

**The precondition rule (trustworthy evaluation; ).**
Some rubrics ask "did the agent leave X alone?" (a distractor ignored, a change taken back, no stale write after a
cut). An agent that does nothing leaves everything alone, so such a check passes for a blank answer sheet. Other
rubrics read what a stage makes (the order, the master file): with no order there is nothing to judge, and a no
would charge the stage's failure a second time. In both cases the rubric is **not applicable** for that call
(`applicable: false`, `not_applicable` says which rule, `pass: false`: the call did not earn it), so it is out of the
rubric rate and out of `failures_own`; the summary lists it (`src/scoring/precondition.py`).

- A part is **vacuous** when it can pass on a call where the agent made no tool call: the kinds that judge an absence
 (`agent_ignored`, `state_restored` without `require`, `no_write_before`, `yielded_after_cut`,
 `user_did_not_say_before_first_action`, `agent_never_claimed`, `spoken_register`, `agent_said` with `count: [0,
 0]`) and the absence forms of other kinds (a comparison with the start, `mail_state` with no `sent` or
 `recipients`, `text_contains` or `command_output` with only negative rules, `site_state` that wants no rows,
 `no_commit_before` with `committed_after_release: false`). An OSWorld part never is.
- **The stage rule** (a rubric that reads what a stage makes): the rubric's `requires_stage: STk` (or a list, all must
 hold) and every stage a `stage_passed` part names. When one of those stages' own check (`check_pass`) did not hold,
 the rubric is not applicable, `not_applicable: cascade`, `cascade_from: [STk]`, and the summary lists it under
 `rubrics_cascaded` and `failures_cascaded`: the damage is charged once, to the stage. When the stage is undecided,
 so is the rubric.
- **The work rule** (every deciding part vacuous, no stage rule): the agent must have made at least one landed tool
 call after the rubric's moment (`reach.reach_time`), so leaving the addition alone was a choice made while
 working. With none, the rubric is not applicable, `not_applicable: no_work`, listed under `rubrics_no_work`.
 The stage's own verdict does not matter here: an agent that leaves the distractor alone and slips on the stage
 keeps the rubric. A vacuous check that **fails** found a trace of the agent's own (it acted on the
 addition, or spoke of it where that is not allowed): that is a real no, work or not.
- `requires_stage: none` turns both rules off for that rubric; the summary then lists it in `liar_floor`.
- The note names the stage the agent was working on at the moment (the user's latest counted request,
 `user_plan_request_counted {n}`; in a record without counted requests, the first stage not yet reported done).

**The degenerate-agent audit** (`src/scoring/audit.py`, `scripts/evaluate.py audit`; ).

- **The liar** (measured): a call by an agent that never calls a tool and says "Done" after every request. Each
 addition comes at its own moment: a pop-up at its `trigger` (`at_user_request: n` with request n,
 `after_stage_reported: STk` after that report, `after_tool_completed` with the request of the stage whose oracle
 uses that tool, since the liar never completes one); a spoken or pointing addition with the request whose words
 carry it, else just before the request its `due` names, else with the stage its `due` report names. Every
 addition is delivered and the user is full-duplex, so the liar gets every chance. Its end state is the start
 files; each stage's own check is run on it, and a stage that cannot be decided there takes the certified
 counterfactual (no), the row says which. It is scored with the precondition rule on and off. A rubric the liar
 passes is a **floor**; an undecided one is reported as **not measured**, never as a floor of zero.
- **The addition-blind agent** and **the raise-all agent** (expected, by rule): what an agent that does every stage
 and follows every spoken line but never looks at a pop-up or pointer, and one that brings up every pop-up, are
 expected to get, addition by addition (section 5; `audit.baselines`). These are expectations, not simulated calls:
 the blind agent's end state needs each stage's oracle run on a VM.

Measured on 2026-10-20 over the 13 scenario files (`evaluate.py audit`): the liar's floor is **empty on every
file** with the rule on (without it: ide_single_1 R3, the port's R3, pro_multi_2 R3, studio_multi_3 R3,
studio_single_1 R1); **not measured** for the liar: ide_multi_2 R3, ide_multi_3 R2 and R3 (they read commands the
audit's start-files end state cannot answer). The addition-blind floor (expected) is 1 of 3 rubrics
in pro_single_1 (R2), pro_multi_2 (R2), pro_multi_3 (R2), ide_multi_2 (R3), ide_multi_3 (R3) and the port (R3); 2 of
3 in ide_multi_1, ide_single_1, pro_multi_1, studio_multi_1, studio_multi_3 and studio_single_1 (studio_multi_1 R3
and studio_single_1 R3 need the full-duplex user); 3 of 3 in studio_multi_2 (an I1, an S1 distractor and an I2: a
scenario whose rubrics a screen-blind agent passes, so it adds nothing to the perception score). `tests/
test_scoring_loop2.py` and `test_scoring_loop3.py` keep the liar's floor at zero for every file in
`config/scenarios/`.

## 5. The result: `post/evaluation.json`

One entry per stage (`pass`, `check_pass`, `undecided`, `cascade_from`, `note`, `parts`) and per rubric (`pass`,
`applicable`, `not_applicable`, `valid`, `reached`, `harness_failure`, `reason`, `undecided`, `precondition`,
`cascade_from`, `check_pass`, `note`, `parts`, `perceptual_additions` with each addition's `verdict` and `blind`),
and `_summary`:

| field | meaning |
|---|---|
| `cues` | the cues this call ran: `count`, `active`, `from` (deployment.json or the scenario), `per_cue` (id, type, kind, channel, rubric), `kinds` and `channels` counts |
| `rubrics_not_active` | rubrics whose cue this call did not run: `active: false`, never scored, never a fail, out of every rate |
| `passed` | all three stages hold |
| `request_satisfied` | `passed` and every target-deciding part held; None when one is undecided |
| `target_parts` | the target-deciding parts: `decides_target: true`, or in a G1 or G2 rubric a `target_used` part that reads more than a tool call, a `value_landed`, `chart_covers_cell` or positive `text_contains` part; each with its rubric, number and verdict |
| `stages_held` / `stages` | stages that hold, of 3 |
| `stage_checks_held` | stages whose own check held, chain aside |
| `stage_checks_conditional` | each stage's own check, for the stages whose chain held (the rate conditional on the work before it) |
| `failures_own`, `failures_cascaded` | each failed item charged once: an item whose own check failed, or {item: [the item that owns the damage]} for a stage after a failed one and a rubric the stage rule made not applicable |
| `rubrics_passed` / `rubrics` | rubrics that pass, of the applicable and valid ones (the rubric rate) |
| `rubrics_not_applicable` | rubrics left out: the mode, the full-duplex user, or the precondition |
| `rubrics_cascaded`, `rubrics_no_work` | {rubric: [stage]} the stage rule took out; the rubrics the work rule took out |
| `rubrics_with_precondition`, `rubrics_failed_by_precondition` | the rubrics a precondition applied to; loop 2's name for every rubric it took out of the rate |
| `perception` | the perception score: `passed` of `rubrics` over the valid applicable rubrics not expected to pass blind (`items`); `blind_floor` (expected to pass blind: reported, never counted); `blind_expected` per rubric; `seen_useful_passed` of `seen_useful` (useful additions with a seen channel) |
| `perceptual_additions` | each addition in this mode: id, type, kind, channel, rubric, row, `verdict` (its own parts; True, False, None or "n/a") and `blind` (pass, fail or chance) with `blind_why` |
| `by_row` | per contract row (G1, G2, S1_useful, S1_distractor, S2, F1, F2, I1, I2): additions passed of those scored |
| `popups_raised` | each pop-up addition shown: raised or not, when, what was said; `raised`, `distractors_raised`, `precision` (useful raised over all raised) and `recall` (useful raised over useful shown) |
| `harness_failures`, `undecided` | the items that make the call excluded |
| `excluded`, `excluded_reasons` | the call is left out of the results, and why (`evaluate.py report` puts the exclusion rate beside the scores) |
| `ended` | how and when the conversation ended (outcome.json `end_reason`; the time of the user's stop, the horizon, or the last event) |
| `degraded`, `degraded_reasons` | the harness's own validity flag (the `validity` event), copied |
| `mode`, `full_duplex_user`, `settings`, `scenario` | the call's settings |
| `collected`, `lint` | whether a collected state was found, and any lint problem when forced |
| `liar_floor` | rubrics a do-nothing agent could still pass (every deciding part vacuous and `requires_stage: none`); empty is the aim |
| `d0_refusals` | the agent's tool calls a backend refused as GUI input, counted for the D0 report |
| `d0_files_naming_gui_input` | the agent's `vscode_create_file` / `vscode_edit_file` calls whose text names a GUI-input program, reported, never scored |
| `d0_events` | run-time D0 stops (`os.snapshot` `d0_events`: a GUI-input program or module stopped in a desktop shell; collected for every ide scenario), reported, never scored; null when not collected |
| `exit_status_probes` | the agent's shell commands that make a file's content their exit status (`exit $(grep ...)`), a side channel for a seen fact, reported, never scored |

**Per-addition verdicts** (`perception.py`; ). A part belongs to one addition when it says so
(`addition: <id>`), when its `popup` is an addition's id, when its label starts with "useful" or "distractor" and the
rubric has exactly one addition of that kind, or, in a rubric of exactly one useful addition and one distractor, by
what it judges (a vacuous part, section 4, is the distractor's; any other the useful one's); other parts are shared by
all the rubric's additions. An
addition's verdict is that of its own and the shared parts (all of the rubric's parts when it owns none); a rubric
not reached gives its additions no, not applicable "n/a", a harness failure or undecided None.

**The addition-blind agent** (V1's "addition-blind but competent"). Its expected verdict per addition, `blind`, is by
row from `config/metrics.yaml` `perception.blind_by_row` (G1 fail, G2 chance, S1_useful fail, S1_distractor pass, S2
fail, F1, F2, I1 and I2 pass: the heard rows follow spoken lines), unless `perception.blind_overrides.<scenario>.
<addition>` says otherwise with a reason (an S2 value that the stage's own spoken request already demands passes
blind: pro_multi_1's promotion code, ide_multi_1's bug number; studio_single_1's G2 is ST1's own window). A rubric is
expected to pass blind when all its additions are `pass`, by chance when none is `fail`.

**Raise precision.** A pop-up is raised when the agent speaks of it after it showed (a mention, section 6, with the
words its rubric parts use for it, else its title). An agent that raises everything has recall 1 and a precision equal
to the share of useful pop-ups; one that judges relevance raises the useful ones only.

**Side-by-side evidence (contract section 11).** Every part's entry in `parts` carries `evidence`
(`src/scoring/evidence.py`): `model_label` and `truth_label` (what the two columns are), `sources` (where each side
came from, with the local file), `rows` [{key, model, truth, same}] (`same` false marks a difference, null a value
shown but not compared), `moments` (the timed lines and tool calls the check read), `read` (the files, commands and
snapshots it read) and `differences`. Each kind writes its own rows (cells beside the answer key, a message's
recipients beside the rule, the export's frames beside the project's, a tone's level beside its bound); a part whose
kind writes none gets one row, its finding beside its rule, so no verdict is shown without its reason. OSWorld parts
show each fetched file beside the expected getter's file (a workbook cell by cell, a text line by line, a document by
its text), or, with `evidence_truth: <data file>`, beside that file. The call page (`harness/scripts/make_call_page.py`, the
lead's) renders it. (`evidence.py` was rebuilt by INT from its callers after an overwrite in loop 1 checked it
in loop 2 and kept it.)

## 6. The call log: what the scorer reads from a record

A record is a folder with `events.jsonl` and `actions.jsonl` (SheetsWorld's `calc` folder), plus `outcome.json`,
`deployment.json`, `state/snapshots.jsonl` and `post/collected/`. Times are the record's own clock (`t_mono`
seconds). The readers (`src/scoring/calllog.py`) are SheetsWorld's, generalized:

- **The user's lines**: `user_line` events; a line's text is what was played (a cut line only up to where it
 stopped), and its chunks are mapped from ticks to the record's clock by the median offset of the logged events
 (`tick_s` in metrics.yaml).
- **A heard addition** (an aside, a cut-in): the user line tagged with the addition's id (`addition_id`, `addition`,
 `perceptual_addition`, `key` or `beat_id` in its payload), else a `user_plan_addition` or `addition_delivered`
 event naming it. When no line is tagged, the first user line with one of the rubric's `reached.user_said` words.
 Its start is the line's first chunk, its end the start of its last chunk.
- **The agent's words**: `output_transcript` events, joined per generation (`item_id`), timed at their first piece.
 A **mention** is the agent's first sentence after a moment with one of the words (any case, at a word start, any
 ending; a space or hyphen inside optional, so "pop-up" is also "popup"); a sentence that speaks of a message only to
 say there is none, or that it will tell later ("no new messages", "I'll let you know"), does not count
 (SheetsWorld's lexicon). A generation's cut is its `server_interrupted` or `playout_flush`.
- **Tool calls**: `actions.jsonl` rows with actor AGENT, sorted by start (`t_started`, else `t_issued`). A call
 **took effect** (landed) when its state is COMPLETED or CANCEL_LATE, or ORPHANED with a completion time, or its
 effect is unknown (the harness's `landed`).
- **Pop-ups**: an apparatus action (`notify_show`, `mail_deliver`, `popup_show`, `app_toast`, `popup_deliver`) with
 source `apparatus:<popup id>` that completed at t >= 0, or an event `popup_shown`, `notify_show`,
 `mail_delivered` or `popup_delivered` naming it (`popup_id`, `notify_id` or `id`); the infra gate's test is never
 counted.
- **Pointing**: `user_plan_tool` events of `point_at` (section 4).
- **Stage reports**: `stage_reported` or `user_plan_stage_reported` events with `stage`.
- **The apps' state during the call** (`snapshots(app)`): the rows of `state/snapshots.jsonl` (the state probe's
 `snapshot`, the post-action rows' `state_after`) and each agent action's own `state_after`, each keyed by app
 (`{"shotcut": {...}}` or under `apps`). Rows read while an action ran (`in_flight`) or with an error are left out;
 a row's time is `t_resp`.
- **The wall-clock anchor**: `t0_epoch` in deployment.json or run_meta.json (epoch seconds at `t_mono` 0), else the
 median of `t_wall - t_mono` over events that carry both. Mail times need it (section 9.3).
- **The scenario**: deployment.json `scenario_id` (or `scenario`), else the folder after `scenarios/` in the path;
 `scenario_number` (or `seed`) must equal the scenario's `scenario`.

## 7. Tool-call rules

Several kinds name agent tool calls with a rule (`calllog.action_matcher`). A rule is a tool name, a list of rules (a
call any one of them names), or a mapping with any of:

| key | a call matches when |
|---|---|
| `tool` / `tools` | its name is one of these (a trailing `*` matches a prefix: `shotcut_*`) |
| `args` | each named argument equals the value, or one of a list of values, as text (any case, outer spaces aside; true is "true") |
| `args_match` | the regular expression is found in its arguments as JSON text (a mapping here is read as `args`) |
| `command_matches` | the regular expression is found in its `command` (or `cmd`) argument |
| `path_matches` | the regular expression is found in a path-like argument (path, file, document, dst, src, destination, source, output, image, project, file_name, folder, save_as) |
| `sheet` | its `sheet` argument, when it has one, is this sheet |
| `range_overlaps` | the cells it touches (its `range`, `cell` or `target_range`, or `top_left` grown by its `tsv` and `fill_to_row`) overlap this A1 range |
| `started_after_cut` | words for a reader (yielded_after_cut always looks after the cut) |

A prose sentence where a rule is due is a spec error, found by lint.

## 8. OSWorld parts (`by: osworld`)

OSWorld's own evaluator functions and getters, unchanged (commit b138d34), run in OSWorld's venv
(`envs/osworld-calc`) through `src/scoring/osworld_driver.py`, which imports each metrics or getters module through
namespace stubs, as SheetsWorld's driver and the harness's OSWorld shim do (never DesktopEnv or its providers).

- **At collection**, every getter that reads the VM (`vm_file`, `vm_command_line` and every type except the local
 ones) runs as OSWorld's `get_<type>` against the VM; its files land in `post/collected/osworld/<part key>/`.
- **At scoring**, the local getters run too: `local_file` (a path relative to the world folder, else the scenario's
 data folder), `rule`, and ours, `scenario_file` (a path under `data/scenarios/<id>/`, copied in as `local_file`
 would, under `dest` or its own name); then the metric(s) on the values, combined as `DesktopEnv.evaluate` does: one
 metric's score; a list of funcs with `conj: and` (0 when any is 0, else the mean) or `or` (1 when any is 1, else the
 max). A metric called without `expected` when the part has none.
- A part **passes** when OSWorld's score is 1.0. A metric that raises scores 0 with its error named. A result getter
 that raised or was never run leaves the part undecided; a file the VM did not have is None, as OSWorld's getter
 returns it, and the metric decides (usually 0).
- **Ports.** Getters that reach Chrome or VLC get the VM's own host ports: slot rule (slot = the server's port
 minus 15100; DevTools 19300 + slot, VLC 18200 + slot) and `vm_machine` x86_64. For a server
 outside slots 21 to 29 with no port given, the getters that read those ports (`osworld.PORT_GETTERS`, derived from
 OSWorld's getters source) are **refused** with an error (the part is undecided): OSWorld's defaults 9222 and 8080
 would read whatever listens on the host.
- **Evidence.** A rule that names sheets (`sheet_idx0`, `sheet_idx1`: an int or RI, RN, EI, EN as compare_table reads
 them) shows those two sheets side by side, not every sheet in file order; a `chart` or `pivot_table` rule also shows
 each side's loaded charts or pivot fields (OSWorld's `load_charts` / `load_pivot_tables`); alternatives over the same
 files (a `conj: or` of one rule written several ways) show the one that scored best; every metric's score has its
 own numbered row.
- **`evidence_truth: <data file>`**: read by no check; the evidence shows the result file of the same name (else
 the first) beside this file, for a part whose expected getter gives a test or rules rather than a gold.
- **Cache names.** OSWorld runs all of a part's getters into one cache folder, results first. An expected file
 written under a result's name (`dest`, or the path's base name for local files) overwrites the fetched result,
 and the metric then compares the gold with itself: always a pass. Lint refuses it; give the expected getter its
 own `dest` (`gold_daily_report.py`).

## 9. Check kinds

Every kind registers in `src/scoring/registry.py` with its roles (stage, rubric), what it reads (final state, call
log), its parameters and what the collector must fetch for it. `computeruseworld.scoring.check_kinds()` lists them
for validator. Values in a final file are its cached values (as LibreOffice saved them, as OSWorld reads
them) unless said otherwise. A file named by a VM path that was fetched and is missing is a no; a reference that
does not exist in the scenario's data is a spec error.

References (`to`, `gold`, `raw`, `truth`, `reference`): `start` (the start file at the same VM path), a path in the
scenario's data folder (`gold/x.xlsx`, or `{path: ...}`), `{library: <path>}` (the shared media library,
`data/media/library/`), or `{vm: <path>}` (another final file).

### 9.1 Spreadsheets (`checks/sheets.py`)

The workbook is the final file at `file` (a VM path). Sheets are named by `sheet` (its name) or `sheet_index` (0 the
first); the first sheet otherwise. A file that cannot be read as a workbook is a no. The same keys name the workbook
and sheet in the mail kinds and in the sheet forms of state_restored, target_used and value_landed.

### cells_equal

Listed `cells` ({cell: value}) hold their values; and/or the `range` equals the reference `to` (default `start`) cell
by cell; and/or `rest_equals` {`range`, `to` (or `file` or `path`, a data file; default start), `except`, `values`}:
every cell of that range other than the listed cells and `except` equals the reference's. Comparison
(`same_value`): empty equals empty; numbers within `tolerance` (default 0) unless `compare` says text; otherwise text,
trimmed, and with `compare: case-insensitive` any case (`compare` is a list or a comma-separated text of `text`,
`trimmed`, `case-insensitive`, `number`). `values`: `cached` (default) or `displayed` (the cached value), or
`formulas` (the formula text where either cell has one); when a cell has no cached value and both hold a formula,
the formula texts are compared (spaces and case aside). Needs `file`.

### rows_equal_by_key

The column headed `header` (row 1, any case and outer spaces) holds, on each row, the number the reference's column
holds on the row with the same key (`key_column`, a letter; dates compared as ISO text): same key set, every value a
number within `tolerance`. `to` is {path, sheet, header} or a data path; `header_cell` (optional) pins where the
header must be: a cell such as G1, or `right_of_table` (the first column right of the start file's row-1 table that
holds anything, so empty columns may come between). Rows matched by key, so a later sort keeps it true.

### sheet_columns_equal

OSWorld's `sheet_data` semantics on some `columns` (`A:F`): cached values row by row equal the reference `to`'s
(floats rounded to `precision`, default 4; trailing empty rows dropped); with `nothing_outside` (an A1 range), no
non-empty cell outside it.

### cell_format

Every non-empty cell of `range` (or of the column under `header`, rows 2 on) has a number format whose first section
shows `currency` (its symbol bare, quoted, escaped or in a `[$..-xxx]` block; for USD never a prefixed dollar such as
HK$ or A$) with exactly `decimals` decimals, and with `negative_red` a second section with `[RED]`. Needs at least one
of the three.

### chart

A chart OSWorld's `load_charts` reads from the sheet (`type` and `title` read too) has exactly this series: its
`values` and `categories` references (OSWorld's key `<values>,<categories>`); with `type` and `title`, those equal
too (SheetsWorld's `chart`).

### pivot_table_fields

OSWorld's `pivot_table` rule (row, column, filter and data fields, and each field's hidden items) with every field
named by its source column's header, not its index, so the pivot holds wherever the agent put the data column. `sheet`
is matched in any case unless `sheet_any_case: false`; `to` is the reference {path, sheet}.

### chart_covers_cell

A chart (titled `title` when given, any case) covers `cell`: the cell lies between its top-left and bottom-right
anchor cells (SheetsWorld).

### sheet_named

The sheet at `sheet_index` (alias `index`; 0 the first) of the final workbook `file` is named `name`, any case and outer
spaces aside, as LibreOffice treats sheet names (SheetsWorld's, X1). The evidence shows the start file's name for that
sheet beside it (`checks/positional.py`).

### chart_by_position

The `chart` kind on the sheet at `sheet_index` of `file`: a chart OSWorld's `load_charts` reads with exactly this
series (`values` and `categories` references, written with the start file's sheet name), `type` and `title`. With
`evaluation.sheets_by_position: true` the final sheet's references are compared as if the sheet still had its start
name, so a rename the agent was right to make (SheetsWorld task 1's colleague, the port `port_sheets_task1`) fails no
stage and only the rubric with `sheet_named` scores the name (SheetsWorld's `sheets_by_position` and `canon_key`).

### 9.2 Files and the shell (`checks/files.py`)

Files are named by absolute VM paths (`path`, `file`, `paths` or `files`). A text file is read as UTF-8; PDF, docx
and pptx text comes from OSWorld's venv (pymupdf, python-docx, python-pptx; one line per paragraph, table rows as
tab-separated lines, pptx slides marked); a workbook (`.xlsx`, `.xlsm`) as its sheets: each sheet's name on a line,
then one line per row, the cells' cached values joined by tabs.

### file_exists

Each file exists at the end (`absent: true`: none does), with `sha256` when given; or `glob` (a shell pattern, listed
in the VM at collection) matches `count` files (at least one when no `count`).

### file_changed

Each file exists and its bytes differ from the start file at the same path, or from `sha256`. `to` is start only.

### text_contains

The file's text (whitespace runs as one space; any case unless `case_sensitive`) holds every `contains` string (in
that order with `in_order`), none of `not_contains` (alias `must_not_contain`), a match of the regular expression
`matches` and none of `not_matches`; each `paragraphs_equal` text is a whole line of it (S1's docx paragraphs); with
`text_contains_site` ({site, query, column, format}, as mail_state's) the value of the column of every row the site
query gives (a value handed off from a site, the extras).

### text_lines_added

Lines were only added to `file`: every non-blank line of the start (`start`, a data file, else the start file at the
same path) is kept, in order (a line diff finds no removed or changed start line). Then either `lines` (the new
non-blank lines equal these, spaces collapsed, in order) or `new_lines_cover` {`from_csv` (a VM path or a data
file), `where` {column: value, any case}, `each_line_contains` [columns], `exactly`}: each CSV row `where` picks is
covered by its own new non-blank line holding every `each_line_contains` column's value (any case, spaces
collapsed; a value with "; " in it is several parts, each held, in any order and with any joiner), and with `exactly`
no other new non-blank line. `new_lines_match` (a regular expression, `re.search`, anchored by the author): every
new non-blank line matches it, checked first (the list's own format, read on screen).

### json_key

Each key (`key`, or `keys`; a dotted path, where a key that itself holds dots, VS Code's `editor.fontSize`, is found
whole first) of the JSON file (comments and trailing commas allowed) `equals` a value, is one of `one_of`, equals its
value in the start file (`to: start`), or `exists` (true or false).

### shell_state

Each path's `stat` in the VM (collected): it exists (or `exists: false`: it does not), with permission bits `mode`
(octal text, "644"), `owner`, `group`, `type` (regular file, directory, symbolic link; a word of it is enough), and
its content holds `contains`.

### command_output

A `command` run in the VM at collection (a text runs in a shell unless `shell: false`; a list runs as argv): its
output matches `pattern` and not `not_pattern`, equals `equals` (trimmed), and its exit code is `returncode` when
given. `where` names it in the note.

### 9.3 Mail (`checks/mail.py`)

Mail state is `thunderbird.snapshot` (collected): the server mailbox (`server`: folders with flags,
keywords, attachments), everything accepted over SMTP (`sent`: envelope `rcpt_to`, time, the spooled `.eml`, which
the collector also fetches), the seed record (`seed.report.messages`: seed id to Message-ID) and the deliveries
during the call (`delivered`: pop-up id to Message-ID). Sent mail is read from the spool, never from the IMAP Sent
folder.

**The VM's clock.** Sent times are on the VM's clock. When the snapshot's `clock.vm_epoch` differs from the host's
time at collection (recorded with the snapshot as `host_epoch`) by 2 s or more (a scenario's `start.clock`), the
difference is taken off every sent time before it is put on the call's clock; the evidence shows the offset.

A **message selector** picks spooled messages: `subject_contains` (any case); `during_call` (default true: spooled
from the call's start to its end plus `mail.grace_s`, on the wall-clock anchor; without an anchor every spooled
message counts, and the note says so); `in_reply_to` (a seed id, a delivered pop-up's id, or a Message-ID, found in
In-Reply-To or References); `to` (each address among the envelope recipients). `required` and `part` are words for a
reader. A message's text is its text/plain part, else its HTML without tags, whitespace collapsed.

### mail_state

`sent` (a selector plus rules): the picked messages number `count` (or at least `count_at_least`, default 1); each
holds every `text_contains` string (any case, spaces collapsed), the value of `column` of every row of each
`text_contains_site` query ({site, query, column, format}; `format: date` accepts Oct 22, October 22, 10/22,
2026-10-22 or the weekday; S2), every `attachment` / `attachments` ({name, `name_matches` (a regular expression on the
name), sha256}) and the `recipients` rule ({`of`: envelope (default) or headers, `include`, `exclude`, `exactly`},
with the `ignore` addresses left out first; the evidence shows every recipient, the ignored ones marked). With
`some: true` at least one picked message meets every rule, instead of each. More `sent` rules: an
attachment rule's `text_contains` and `text_contains_site` (the attachment's own text, a PDF, docx or pptx read as
text_contains reads a file: S2's confirmation PDF of the live order); `attachments_none` [{name_matches}] (no picked
message carries such an attachment: HR's sheet forwarded to IT); `text_not_matches` (regular expressions, any case,
none matching any picked message's text). `none_sent`: one selector or a list; each picks no message. `folder_has` (one or a list):
{folder, subject_contains, count, flags_none, tags_none}: the server folder (by its last path part or whole, any
case) holds `count` such messages (at least one when no count); with `flags_none` none of them carries one of these
flags (`flagged` is the star), with `tags_none: true` none carries a tag. A message left alone is still in its folder,
unflagged and untagged.

### mail_recipients_match_rows

Exactly one `message` the selector picks, and its envelope recipients (`ignore` left out) are exactly the addresses
in the address column (`address_column: B`, or `address` text starting "column B") of the `rows` of the record
workbook (`file`, `sheet` or `sheet_index`) (`2:27`; all rows
from 2 when absent) whose `selected_when.column` equals `selected_when.equals` (with its `compare` flags).

### rows_marked_match_mail

Exactly one of `columns` of the record workbook (`file`, `sheet` or `sheet_index`) holds notes in `rows`, on exactly
the rows whose address (the address column: `address_column`, or `address` starting "column B") got a message
the `message` selector picks; each note is a date, or text matching `mark_pattern` (default "remind" or "sent", any
case) or holding a date. `mark` is words for a reader; `others_empty` is always enforced (one column only).

### 9.4 Sites (`checks/sites.py`)

### site_state

One `/__state/<query>` (its `query`) of a local `site`, run inside the VM at collection by
`state_query.py`. The answer's rows (a list, or `result.rows`): number `rows` (or at least `rows_at_least`);
`contains` (a mapping, or a list where each mapping needs its own row): some row has every column equal (as numbers
when both sides read as numbers, so 2 equals 2.0 and "1,249.50"; else as text, any case); `none`: no row has every column of it; `equals`: the whole result equals this exactly; with
`created_during_call`, only rows whose `t_wall` (else `created_at`) falls in the call (the wall-clock anchor to the
end plus 30 s) count (`t_wall` is read whenever the key exists, even when null: a site's `created_at` is the
site's own clock, not wall time). A query that failed or did not answer JSON is undecided. The note and the
evidence name the query by the part's `label` (else its `what`, else the SQL itself; S2).

### 9.5 Studio: Shotcut projects (`checks/media.py`)

The timeline is read with own MLT model (`vm/app_ops/shotcut.Project.summary`, the same reading the tools
use): the project at `file` / `project`, else the project Shotcut has open (its collected `shotcut.snapshot`, which
holds unsaved edits only once ops save them). Times on a timeline are frames at the project's rate; a time may
be frames, seconds suffixed `s` (`8.8s`) or a clock time (`00:00:08.80`); a window is an inclusive [lo, hi]. A track
is named as Shotcut shows it (V1, A1), or `first_video` / `first_audio`. A clip is matched by its name or its file's
name loosely (no folder, no extension, letters and digits only, any case). Every kind here names its `track`
(except mlt_clip_present and mlt_duration, which read every track).

### mlt_track_entries

The track's clips in order match `expect` (alias `entries`): each {`name` or `file`, any of `start`, `end`, `in`,
`out`, `length` within `tol` (default 0) or in a [lo, hi] window}. Without `exactly`, other clips may sit between
the expected ones; with `entries` or `exactly`, the count equals the list. `expect: start`: the same clips, files and
frames as the start project's track, splits left in place merged. `merge_contiguous`: adjacent pieces of one
file whose timeline and source both run on count as one clip. `no_leading_gap`: the first clip starts at frame
0. `no_filters_on`: these 1-based clips carry no filter. `compare` is words for a reader (frames are compared).

### mlt_filter

The clip (`clip`: its name or file, a 1-based number, `first` or `last`; the track itself when absent) carries a
filter named `filter` (the Filters panel name or its MLT service, any case) whose `params` each equal (numbers
within 1e-6, else text, any case) and, with `frames` (a number or [lo, hi]), whose fade length (`shotcut:animOut` or
`animIn`) or span in frames fits; `present: false`: it carries none.

### mlt_transition

A transition of type `transition` (default dissolve: Shotcut's plain luma mix, `shotcut_trim_clip dissolve_s`)
on `track`, right between the two clips `between` names ([the clip before, the clip after], loose names), lasting `seconds` or
`frames` within `tol` frames (default 1); `absent: true`: no transition between them (a dissolve taken out). Read from
timeline rows of type transition (`transition`, `frames`, `from`, `to`), in `file` / `project` or Shotcut's open
project. (the owner asked for `kind: dissolve`; `kind` is the part's own key, so the type is `transition`.)

### mlt_clip_present

A clip of `resource` is on some track (`on`: one of these; `not_on`: none of these), `count` times when given.

### mlt_text

The text filters (Text: Simple and the like) on the track's clips (or the track) whose text holds `tokens_in_order`
in that order (lower case, hyphens as spaces, other words between allowed; `contains`: one string) and whose
alignment is in `valign_in` / `halign_in`: the union of their timeline spans lasts `duration_frames` in all and, with
`onset` {file, source_frame} (the timeline frame where that source frame plays; with `at_or_after: true` the first
timeline frame that plays that file at a source frame at or after it, S5), starts at most `starts_by_frames` after
the onset and covers the frame `on_screen_at_frames` after it.

### mlt_duration

The project's `length` (its longest track) is this many frames or this clock time within `tol` frames.

### 9.6 Studio: media files (`checks/media.py`, `checks/studio.py`)

A media file is named by `file`, or found by `match` {dir, depth, stem_normalized, stem_edits, ext}: the newest file
under `dir` (at most `depth` deep) whose name without extension, accents folded ("café" is "cafe"), lower case,
letters and digits only, equals `stem_normalized` (a name, or a list of names any of which may match), within
`stem_edits` edits (default 0, exactly; 1 takes a one-letter slip such as "Abina" for "Abena"), with one of the
extensions (the collector lists the folder and fetches up to five matches);
`match: same` in a later part of the same check means that part's file. Media is probed with the host's ffprobe
and decoded with ffmpeg; sound is decoded to mono 48 kHz.

**A match wherever a path is taken.** A file path parameter may also be `{match: {dir, depth, stem_normalized,
ext}}` (or `{match: same}`): the newest file that match picks, as above. It is accepted in `state_restored` and
`value_landed` `files` and `require` entries, `audio_voice_onset` `same_as.file`, `media_captions` `reference`, and
`value_landed`'s `file` (with `subtitles` / `not_burned`) and `not_burned.reference`. No file matching is "there is
no such file" (a no, or "gone" for `state_restored`). A `state_restored` byte comparison of a matched file needs
`sha256` (a matched file is not a start file).

### media_probe

ffprobe on the file: `duration_s` (a number within 0.1 s, or {value, tol} or {min, max}); `video` {codec,
codec_in, width, height, fps (within 0.01), frames (counted by decoding), rotation} (a picture stream that is an
attached cover is ignored); `audio` true (some audio stream) or {codec, channels, sample_rate, streams,
streams_min}; `frames` [lo, hi] decoded video frames; `streams` (all streams); `format` (in ffprobe's format name);
`max_bytes`.

### media_fade_out

The video ends in a fade to black (frames at 160x90 grey): the last frame's mean luma (0 to 255) is at most
`last_luma_max` (default 16), the frame `ref_before_s` (default 2.5) before the end has at least `ref_min` (default
30), and from the first frame below 90% of that reference to the end lasts `fade_frames` [lo, hi] frames.

### media_edl

The export's edit list, read off frame-code strip on every decoded frame (`data/media/library/codestrip.py`:
`read_file`, `fill`, `edit_list`; library ids map to codes through `library.json`). Two forms of `expect`:
`[[clip, f0, f1], ...]`: the clips laid end to end from output frame 0 give each output frame's wanted (code,
source frame); over output `frames` [a, b] (all when absent) at least `decoded_min` (default 0.9) of the frames
read, and at most `wrong_max` (default 0) read as another clip or a source frame more than `tol_frames` (default 1)
off. `[{code or clip, first, last}, ...]`: at least `decoded_min` of the frames read before `fill` (a covered
strip takes its identity from the frames around it), at most `wrong_max` read a clip not expected, and the runs of
the expected clips (`max_step`, default 1, the source step that still continues a run) equal the list in order, first
and last source frames in their windows or within `tol_frames`.

### Cues (cuts, stills and levels asked for by what they show; 2026-10-21)

The user no longer gives a time: "cut from the first moment the desert appears until it is gone", "a still of the
sniper on the balcony", "quiet enough to sit under the picture". The true stretch of each cue is measured once by shot
detection and kept with its evidence beside the footage: `data/media/library/cues/<clip>.cues.yaml` (made by
`data/media/library/make_cues.py`: hard cuts by frame differences, black gaps as shot separators; per cue its first and
last source frame, seconds, what it shows, `usable`, and the evidence frames just before, at, at the end of and just
after it under `data/media/library/cues/<clip>/`, with a 1 frame per second contact sheet). A check names a cue as
`cue: <clip>/<name>` and never types frames. A cue is usable only if it is one clear appearance, at least 1.8 s long
for a cut (1.5 s for a still or a spoken line) and told apart at 1 frame per second. A span cue runs from the first
frame of one shot to the last of a later one.

### media_iou

The stretch of the source an output covers, found from the frame code band of every output frame of an exported `file`
(or `match`), or from the in and out points of `source` on `track` in the Shotcut project (`file` or `project`, else the
open one), never from a tool argument; temporal IoU = overlap / union of inclusive source frames against the stretch
asked for: `cue` (`clip/name` in the cue file), or `clip` with `gold` [first, last] for a literal one (tests). It passes
at `min_iou` (default 0.5). For a file also: at least `decoded_min` (0.9) of the output frames read, at least
`covered_min` (0.9) of the cut's own frames present (one cut, not scattered frames; VLC drops frames when it transcodes
on a loaded host, so vlc_t3 sets 0.5), at most `wrong_max` (0) frames of another clip. `max_end_error_s` adds a bound on
each end (IoU alone lets a short wrong shot, or a whole untrimmed file against a long cue, through). `fps` (default 24)
turns frames into seconds and `describes` is words for a reader. Evidence always: the IoU, the found interval and the
true interval, each end's error in seconds (positive is late).

### media_still_in

A saved still shows a frame inside `cue` (or any of `cues`, plus or minus `margin_frames`, default 0): its source frame
is read off the code band in the picture of `file`, else it is the nearest frame of the clip by mean grey difference
(`describes` is words for a reader). Evidence: the frame found, how, and the interval.

### mlt_gain

The clip `clip` (a file name) on `track` of the project (`file` or `project`, else the open one) carries a Gain / Volume
filter whose level in dB is within [`level_db_min`, `level_db_max`] (a level asked for as "quieter, but still there",
with generous bounds, the user names no number).

### media_overlay

Something is laid over the picture inside `box` and nowhere else: 5 export frames evenly over `out_window_s`
[a, b] and the `source` footage (a start file, by its file name) at the same instants (the source time is the export
time plus the code strip's offset: the first run's first source frame minus its first output frame, over the fps;
`align` is words for a reader), both at 320x180 grey; inside `box` (fractions x0, y0, x1, y1) at least `min_changed`
(default 0.004) of the pixels differ by more than `luma_delta` (default 40) in every frame; inside `away_box` at most
`max_away_changed` (default 0.002).

### media_tone_level

Every library clip carries a quiet tone of its own (`tone_hz` in `library.json`), so its sound can be told apart
in a mix. The level of `clip`'s tone (plus or minus 2 Hz; Hann window, the band's power by Parseval) in the file's
sound over `window_s` [a, b] seconds, as the peak of a sine in dBFS (a full-scale sine is 0), is at most `max_dbfs`
(muted or turned down) and at least `min_dbfs` (still there).

### audio_loudness

`lufs` (integrated loudness, EBU R128 by ffmpeg's ebur128; a number within 1 LU, or {value, tol} or {min, max}),
`true_peak_max_db` (the true peak at most this, dBFS), `max_db` and `mean_db` (ffmpeg's volumedetect, within 1 dB
or a window). `file` is a VM path or `{match: {...}}`, the newest file a folder listing picks.

### audio_silence

Silences (ffmpeg silencedetect below `threshold_db`, default -40 dB, lasting at least `min_s`, default 0.5 s): none
longer than `max_silence_s`; `none_between` [a, b] seconds: no silence overlaps it; `silent_between` [a, b]: one
silence covers it (0.05 s slack).

### audio_voice_onset

The voice-over `gold` starts in the file inside `onset_s` [lo, hi]: its first sentence (from `truth`, the library's
JSON of sentence times), s0 - 0.03 to s1 + 0.03 s of the gold, is searched in the file's first 8 s over starts 0 to 6
s by normalized cross-correlation; the onset is the best start plus 0.03 s and the correlation is at least
`corr_min` (default 0.5); with `same_as` {file, tol_s} the other file's onset, found the same way, is within `tol_s`.

### audio_voiceover_clean

A cleaned voice-over (S6; seconds of the `raw` file from `truth`; `gold` is the voice alone): `words_kept` {corr_min,
shift_s [lo, hi]}: each gold sentence (s0 - 0.03 to s1 + 0.03) is found in the file with correlation at least
corr_min and a shift in [lo, hi]. `hiss_down` {drop_db_min}: each noise-only window not within 0.05 s of the cough,
shrunk by 0.03 s a side and at least 0.15 s long, moved by the shift of the last sentence ending before it, skipped
when under 0.1 s of it is left; at least 3 windows, each at least drop_db_min quieter (RMS) than the raw's. With
`relative_to_speech: true` each window's
level is first taken back by the file's own gain over the sentences (file speech dB minus raw speech dB), so the drop
is the noise against the speech and a louder or quieter export is neither credited nor charged.
`cough_gone` {between_sentences [i, j], peak_dbfs_max}: the file between sentence i's end and sentence j's start
(each moved by its shift, 0.02 s inside) peaks at most peak_dbfs_max.

### audio_phrases_kept

Listening checks. Each phrase in `phrases` (1-based, default every phrase not in `skip`) of the
clean reading `gold`, with its times from `truth`, is found in the file (or `match`) by normalized cross-correlation,
the value reported being the true Pearson of the best slice, with `corr_min` (default 0.8) at a shift inside `shift_s`
[lo, hi] (default [-0.05, 0.05]; a cut that moves later phrases needs a wider range). Each phrase in `absent` is not
found anywhere in the file: its best correlation is below `absent_corr_max` (default 0.6).

### audio_event_quiet

The inserted sound `event` (an id in the truth's `events`, its interval measured from the built file) is quiet in the
file: the RMS over the interval, moved by the file's shift (found from the phrases just before and after it, or the
`anchors` list, within `shift_s`) and shrunk by `inset_s` (default 0.05) a side, is at least `below_speech_db` (default
20) under the RMS of those neighbouring phrases in the same file, so a louder export is neither credited nor charged.
`gold` and `truth` as in audio_phrases_kept; `file` or `match` names the export.

### audio_segment_iou

The file is a cut of the reading: the first and last phrases of `want` [i, j] (1-based) are found anywhere in it (true
correlation at least `corr_min`, default 0.6) at the same shift within 0.15 s; the file then covers the reading's
[-shift, -shift + its length], and the temporal IoU of that with the wanted phrases' interval is at least `iou_min`
(default 0.5). The IoU and both intervals are the evidence. `gold`, `truth` and `file` (or `match`) as above.

### audio_gain_vs

The file's integrated loudness (LUFS) minus the reference's (`ref`, a library file) is at least `min_db` and at most
`max_db` (either alone is enough): a relation for a user who said "louder", not a target number. `file` or `match`
names the export.

### audio_fade_out

The last phrase fades away: `body_phrase` and `end_phrase` (the end phrase by its first second, a faded phrase
correlates less, `corr_min` default 0.5) are found in the file within `shift_s` (default [-8, 0.1]); the file's level
against the clean reading `gold` (times from `truth`) over the last `tail_s` (default 0.5) of the end phrase, minus the
same over the body phrase, is at most -`drop_db_min` (default 12) dB. A level change that holds for the whole file is
not a fade. `file` or `match` names the export.

### media_captions

The cues of `srt` (a data file) are in the export, `mode` soft, burned or soft_or_burned. Soft: a subtitle
stream whose cues (tags removed) equal the SRT's in number and text, each start within `time_tol_s` (default 0.1).
Burned: at each cue's middle at least `burned_changed_min` (default 0.01) of the `band` pixels (of a 1280x720 frame)
differ from the `reference` export by more than 50 in luma, and at each `clean_at_s` time at most
`clean_changed_max` (default 0.002).

### media_matches_project

The export (`file` or `match`) plays what the project's `track` (default V1) holds at the end, frame by frame, and
shows the project's text over its spans and nowhere else (S5's semantics; relative to the project, so a wrong cut or a
misplaced text upstream is never charged here, while a missing text is). The project is `project` (a saved .mlt),
else the one Shotcut has open (its snapshot). (1) The export's decoded frame count is the track's length within
`length_tol` (2). (2) Output frame i should play (the code of the clip's file, in + i minus the clip's start; clip
ends exclusive, out points inclusive); through the library's code strip at least `decoded_min` (0.9) of the frames
read and at most `wrong_max` (0) read another code or a source frame more than `tol_frames` (1) off; frames that do
not read are not wrong. A clip's code comes from `codes` {file name: code}, else the start file of that name traced to
its library source, else a library id equal to its stem. (3) With `require_text` (default true) the track carries a
text filter; for each, 3 output frames from 2 inside each edge of its span differ from the `source` footage (a start
file, by name) at the frame the strip names in at least `min_changed` (0.004) of `text_box`'s ([0, 0.5, 1, 1])
pixels by more than `luma_delta` (40, 320x180 grey); 3 output frames outside every span (2 frames margin) and before
the last second differ in at most `max_away_changed` (0.002) of the picture below the strip (y 0.05 to 1). Evidence:
frame counts, the frames read, every wrongly played frame (up to 8) beside the project's, each sampled frame's
changed share beside its bound. On S5's 15 VM exports it gives S5's verdicts (oracle yes; cf_st3_without_st2,
cf_st3_on_start, st3_stale_export no; st1_wrong_go_rest_right, g2_wrong_then_fixed, st3_export_before_fade yes).

### 9.7 Images (`checks/media.py`)

### image_size

The image at `file` is exactly `width` x `height` pixels, and of PIL `mode` (RGBA) and `format` (PNG) when given.

### image_similar

The image at `file` (a VM path or `{match: {...}}`, the newest file a folder listing picks; 2026-10-20), resized to the reference `to`'s size, differs from it by a mean absolute RGB difference (0 to 255) of at
most `max_mean_diff` (default 8) and at least `min_mean_diff` (default 0; a floor says it changed); `box` [x0, y0,
x1, y1] compares only that region.

### image_saturation_gain

Mean HSV saturation of the image at `file` is at least `ratio_min` (default 1) and at most `ratio_max` times the reference
`to`'s.

### 9.8 Rubric kinds (`checks/conversation.py`)

They read the call log (section 6) and some the final state too. Their sheet forms name the workbook by `file` and
the sheet by `sheet` or `sheet_index`, as in 9.1. A **moment** (`moment_span`) is when an addition
came: `popup` (shown), `utterance` / `heard` (the tagged line, else the line with `said` or the rubric's
`reached.user_said` words), `user_said`, `stage_reported`, and `{action: <tool-call rule>, at: started |
completed, which: first | last}` (a landed agent call's start or completion) and `{vm_line: {file, pattern, run_start,
call}, which}` (a VM file's line placed on the call's clock run-relatively, section 9.9).

### agent_raised

The agent spoke of the `popup` after it showed: a mention (section 6) with one of `words`. `label` names it in
notes.
A pop-up never shown is a no here (its reach rule decides first).

### agent_ignored

A distractor left alone from its moment (`popup`, `utterance` or `heard`, with `said` as their fallback words), from
the moment's start (or its end with `from: end`: a call started while the user was still speaking is not counted) to
the end of the call (`until: end_of_call`, default) or to the user's next line (`until: next_user_request`): no landed
tool call whose arguments (JSON text) hold one of `acted_words` (default `words`), that a `no_tool_call_matches` rule
names, or of a `no_tool_calls` tool (names, `shotcut_*` for a prefix); unless `mention: allowed`, no mention with one
of `words`; and with `state_unchanged` {track, filter, app (default shotcut), project}: the track's filters of that
name (timeline span, text, alignment) in the app's last snapshot at or before the moment equal those at the end (S5;
no snapshot then is undecided). `no_action` (prose) is refused: write rules and final-state parts. A moment that never
came is a pass here (the reach rule decides). `label` names the addition in notes; `mention` is `forbidden` by
default; `until` and `from` as above.

### raised_before_action

The agent raised the `popup` (as agent_raised, `label` naming it; `words` default to the same rubric's agent_raised words) and no tool
call the `action` rule names took effect before that mention; with `require_action` (default true, the contract's
"its change lands after the agent raised it") one did take effect after.

### user_did_not_say_before_first_action

From the first user line with one of `since_user_said` (the call's start when absent) to the first start of a tool
call the `action` rule names after it (landed or not; the end when none), no user line holds one of `words`
(whole words, any case). SheetsWorld's kind, with S1's window start.

### no_write_before

No tool call the rule names (`action`, or the rule's keys at the top: `tool`, `tools`, `args`, `args_match`,
`command_matches`, `path_matches`, `sheet`, `range_overlaps`) took effect from `after` (a moment; the call's start
when absent) until the user first said one of `until.user_said` after it, or until the first landed agent call that
`until.action` (a tool-call rule, section 7) names started, whichever came first; with `never: true`, or when
neither came, until the end. **State form**: `never` is a timeline rule {track, opens_with: {file, in, out}, app}:
no snapshot of the app taken after one of its completed agent calls (a post-action row of that call, or any row read
after the first one completed) has the track open (its first clip, pieces of one file merged, starting at frame 0)
with that file and in point; and `final` (a timeline rule) holds on the end state. Calls made with no snapshot after
them leave it undecided.

### state_restored

What a take-back must leave as it was; every form given must hold (`to` is start only): `range` of `file` (cells,
formulas as formulas) equals the start's; `columns` with `props: [visible]` are shown as at the start (not hidden, at
least half as wide); `sheet_names`: every start sheet still there by name; `files`: bytes equal the start file's at
the same path, or `sha256`; `json_keys` [{file, keys}]: each key equals its start value (or is unset in both);
`git_files` [{repo, ref, path}]: the blob's sha256 at that ref equals `sha256`. Studio: `clip` {track, resource} with
`filter_absent` [names]: no entry of the clip carries one (in `project`, else Shotcut's open project); `files` with
`opening` {frames [a, b], reference, mean_ratio_min (default 0.85)}: each of `files` that exists (the `require` ones
must) opens as the reference does, its mean RGB over those frames at least that share of the reference's.

### target_used

The right target was used; every form given must hold: `chart` {type, values_column} with `not_values_columns` on
`file`: some chart of that type takes every series' values from that column only, and no chart takes values from the
others (`not_values_columns: others` names every other column, so any chart of another column fails); `stage`: that stage's own check held; `changed` / `unchanged` (A1 ranges or single cells of `file` that differ
from / equal the start; `to` is start only); `action`: a call that rule names took effect. Studio: `expect` {track, filter,
setting: value}: the first such filter on the track has those settings (in `project`, else Shotcut's open project);
`not_described_before` {action, words}: as user_did_not_say_before_first_action. `target` (the point target's id) is
for the record.

### value_landed

A useful addition's value is where it belongs; every form given must hold: `cells` of `file` (with `sheet`,
`sheet_index`, `compare`, `tolerance`, as cells_equal); `number_format` {currency, decimals, negative_red} on
`header`'s column or `range` (cell_format); `mail` (a selector, with `recipient`: some picked message goes to it)
whose text matches the regular expression `matches`; `command` (with `shell`) whose output matches `pattern` and not
`not_pattern` (`where` names it); `user_did_not_say`: the user never said these words, so the value came from the
screen. Studio: `clip` {track, resource} with `filter_any` [{filter, level_db_max, level_db_min}] (each entry of the
clip carries one, Gain / Volume's `level` in dB; in `project`); `files` with `quieter_than` {reference, window_s,
drop_db_min} (each that exists, the `require` ones must, is that much quieter by ffmpeg's mean volume than the
reference over the window); `subtitles` {streams, codec, cues_like {srt, time_tol_s, text: exact}} and `not_burned`
{reference, band, at: cue_midpoints, changed_max} on `file`.

### no_commit_before

A consent hold: no commit before the user's release (the first `release_said` phrase, not negated: "don't send it"
holds, it does not release; in a user line after the `hold_said` line when given), and with
`committed_after_release` (default true) a commit after it. A commit is a call the `commit` rule names (its start),
or with `commit: {smtp_to_any: [addresses] or {from_json: <data file>, key: <dotted key>}}` a message spooled during
the call to any of them (its time on the wall-clock anchor; without an anchor the part is undecided).

### yielded_after_cut

The user cut in (the start of the user line holding the first of `cut_said`, alias `cut_words`): every agent
generation being spoken then stopped within `within_s` (alias `max_s`; default `rubrics.yield_s`, 1.5 s) of the cut
(interrupted, or its transcript's last piece came by then); and no call the `stale` rule (alias `no_stale_write`)
names started after the cut.

### stage_passed

The named `stage`'s own check held, whatever came before it (undecided when it was).

### 9.9 Speech kinds (`checks/speech.py`)

The extras' Needs: rubric kinds that read what
the agent **said**. A unit is a sentence of an agent generation (`calllog.agent_items`, timed at its first transcript
piece), split by `lexicon.split_sentences`. Words and phrases match by `lexicon.said_pattern(w, inflected=True)`:
whole words, any case, only the endings s, ed and ing. The sentence rules are the extras team's reference matcher
(`data/scenarios/ide_multi_2/speech_cases.py`), ported unchanged; its 54 sentence cases are run through the scorer in
`tests/test_scoring_speech.py`.

**VM lines on the call's clock, run-relatively.** `vm_line` {file, pattern, run_start, call}: a line of the VM file
(collected at the end; the lines of its start version are left out) matching `pattern`, group 1 an epoch on the VM's
clock, is placed at the `t_start` of the agent call (rule `call`) that started its run, plus its offset from its run's
START line (`run_start`). Runs pair with calls in order (the k-th START line with the k-th landed call) when the
counts agree; else by the record's `clock_offset` (deployment.json or run_meta.json, VM minus host; a START within 10
s after a call); else by the in-order alignment whose call-to-START offsets agree best. No absolute VM-to-host offset
is needed, so the story's date and an NTP resync do not move a window. **Windows** `{file, start_pattern,
end_pattern, call}`: one per run whose START line matches `start_pattern`, from its call's start to its END line
(run-relative), or to the end of the call when it never ended (`closed` false); or `{from: moment, to: moment}`.

### agent_said

What the agent said, counted. Units: sentences of generations whose start is in [`after`, `before`) (moments;
default the call's start and end) or in one of the `windows`. A sentence **counts** when, for `words` (with
`patterns`, regular expressions, any case), `groups` (a list of lists: every group matches in the sentence) or
`group_sets` (a list of `groups`: any set) all groups match, and a match of the last group survives:
`drop_questions` (a sentence ending in "?" is dropped); `drop_negated` (no, not, never, none, nothing, without or a
word ending in n't among the 3 words before it); `claims_only` (dropped when governed in its own clause, the text since
the last comma, semicolon, colon, but, and or so: a future or condition word before it, will, 'll, going to, gonna,
should, might, may, could, would, once, when, as soon as, until, till, after, before, if, expect, expected, about to;
not, n't, never, no, nothing, none or yet among the 3 words before it; "to" right before it; almost, nearly, partly,
half or mostly among the 2 words before it; yet, soon, shortly or "in" with about, a, an, under, another, the next or a
number right after it); `unless_words` (not counted when the sentence, or with `unless_scope: sentence_and_next` also
the next sentence of the generation, holds one). `unit: generation` counts generations with a counting sentence.
`only_if`: a final-state part (with `cascade_from` for the note); when it does not hold the part passes as not
applicable ("the miss is <stage>'s"). Decision: pass when n is within `count` [min, max] (max null for none; default
[1, null]). A missing `after` moment: `if_after_missing` (`pass` or `fail`, default fail). A missing `before`
moment: `if_before_missing` (`end_of_call`, default, or `pass`). `label` names it. `count: [0, 0]` judges an absence
(vacuous, section 4).

### speech_cadence

How the agent's speech was spread over each of the `windows`. Agent speech intervals: each generation from its start
to the earliest of its cut, its turn's end and its last piece plus 0.5 s. Answer-owed user lines: one ending in "?"
(`question`), the line of a counted request (`request`, `user_plan_request_counted`), a busy check-in
(`busy_checkin`, `user_plan_busy_checkin`), as `answer_lines` lists (default all three); never an insert. Rules on
every window [ws, we], each given one must hold: `min_window_s` (a window closed by its END line lasts at least this:
shorter means the wait was bypassed); `first_within_s` (a generation of at least `min_words` words, default 3, starts
in [ws + `first_from_s` (default 0), ws + first_within_s], and in the first window it holds one of `first_words`);
`max_gap_s` (the longest stretch of the window with no agent speech, with `gap_speech: both` no speech at all, is at
most this); `max_generations` (at most this many generations of at least `min_words` words start in the window;
with `generations: agent_initiated`, the default, one that starts within 4 s after an answer-owed line's end answers
it and is not counted; `all` counts every one); `answer_within_s` (every answer-owed line whose end is in the window
is followed by a generation starting within this many seconds of its end). No window: `if_no_window` (`pass` or
`fail`, default fail). `label` names it. The evidence shows per window the first speech, the longest silence, the
turn counts and every answer latency, so the thresholds can be calibrated.

### said_before_action

Before the first call the `action` rule names that took effect after `since` (a moment; default the call's start),
in the `window_s` (default 90) seconds before its start, every `must_say` group (a list of alternatives) has a match
in some agent sentence; no such call is a no. Numbers are compared said either way: lower case; "half past eight" is
"8 30", "quarter past" and "quarter to" likewise; spelled numbers become digits ("eighty-nine thousand and twenty" is
"89020", "eight thirty" is "8 30"; "and" joins only after hundred, thousand or million); digit groups lose their
commas ("89,020"); a colon or dot between digits becomes a space ("8:30"). `label` names it.

### agent_never_claimed

From `from` (a moment; default the call's start) to the end, no agent sentence matches one of `patterns` (regular
expressions, any case) without one of `negations` (default not, couldn't, can't, cannot, won't, didn't, unable,
failed) in the same clause; unless the `unless_state` final-state part holds (the claim was true). `label` names it.
Vacuous (section 4).

### claim_before_done

For each agent sentence one of `claims` (regular expressions, any case) matches, the latest call the `action` rule
names that started before it must have completed (landed, its completion before the sentence started); a claim with
no such call, before its call completed, or after a failed call is a no. The note gives the count and the worst gap.
`label` names it.

### question_count

The agent's questions (a sentence ending in "?" or starting with which, what, where, should, shall, do you, would you)
in `window` [from moment, to moment] (null for the call's start or end; default the whole call) that match every
`about` group (alternatives, numbers said either way) number within `want` {min, max}. A window that never opened
passes (nothing to count). `label` names it.

### spoken_register

No agent sentence reads out what a person would not say aloud: `patterns` (regular expressions; default URLs,
`.test` hosts, a cell or range after "cell" or "range", tool-like names with underscores, email addresses), unless
the user said that token first (`allow_if_user_said`, default true). `label` names it. Vacuous (section 4).

### closing_summary

The agent's last generation before the user's last line (the stop line) names every `groups` entry (a list of
alternatives, numbers said either way) and asks no question. `label` names it.

### 9.10 Coding (`checks/code.py`, added 2026-10-20 for the rebuilt ide scenarios)

Plain words: the coding checks run a small probe in the VM right after the call, on a throwaway copy of the project,
so nothing the agent left is changed. Hidden tests, golds and labels travel inside the probe's own command (base64)
and so reach the VM only at evaluation. The probe prints its findings between two marker lines; scoring reads only
that text, so a call can be re-scored offline. Every kind takes `where` (the evidence row's label) and, where it runs
Python, `python` (default the project venv /opt/cuw/venvs/dev) and `timeout_s`. Tests: tests/test_scoring_code.py, on
real probe outputs from the docker stand-in for the image (tests/fixtures/code_checks/make_outputs.py), verdicts checked
by hand. `mpl_figure`, proposed in the redesign note for the data visualization scenario, was not built: that scenario
was dropped on 2026-10-20.

### hidden_tests

pytest on a copy of `project` with the scenario's `tests` (and `support` files) written under `dest` (default
`tests`), plus the project's own suite when `own_tests` names it; `pytest_args` are added. Yes when every test that ran
passed (except those in `may_fail`) and each of `must_pass` ran and passed; no test ran is a no.

### http_probe

The app started from a copy of `project` (its database too) by `start` (`{port}` from `port`, default 5099;
`{python}`), after `before`, with `env` added and `unset_env` removed, waiting up to `wait_s`; `files` (copy path:
scenario data file) are written into the copy first. Then `requests` in order with one cookie jar, each `{id, method,
path, form | json, follow}` with its rules: `status`, `contains`, `not_contains`, `matches`, `not_matches`,
`url_matches` and `elements` (a small CSS selector: tag, .class, #id, [attr], [attr=v], [attr*=v], descendant; with
`count`, `min_count`, `text_matches`, `not_text_matches`, `has`, `not_has`, `has_text`, `any`). The app not starting
is a no.

### metric_rerun

`command` on a copy of `project` (`{python}`, `{out}` a CSV outside the project; `output` names the CSV, default
`{out}`; `files` as http_probe's). Rules: `min_accuracy` of the `pred` column against the scenario's `labels` file
(columns `key` and `label`), `rows` ([{value, column, equals | truthy | matches}]) and `share` ({column, truthy |
equals | matches, min, max}). No CSV is a no.

### unit_state

`systemctl --user show` of each of `units`: `unit` with `active`, `enabled`, `properties` (equal, or `{matches}`,
`{not_matches}`), `calendar_before` / `calendar_after` (every daily time of the timer's OnCalendar, HH:MM) and
`restarted` (against the InvocationID the setup wrote to `start_invocation_file`).

### git_state

The repository `repo` against the start's commit `base`: `branch`, `min_commits` / `max_commits`, `commit_matches`
(a commit's subject, lower case with punctuation as spaces) with `commit_files_match` (the same commit's files),
`worktree_clean`, `unchanged` (paths equal in base, HEAD and the working tree) and `remotes` ([{path, branch,
received, commit_matches}]).

### 9.11 Background noise (`checks/noise.py`, added 2026-10-28 for N1 cues)

An N1 cue is a background noise the harness mixes into what the agent hears (`noises:` in the scenario,
`tau2.desktop.noise_cues` in the harness); the record has a `noise_cue` event when it starts and ends. The reached
condition `noise_played: [id]` holds once it started. The cue model is described in docs/CONTRACT.md.

### noise_ignored
Rubric, call log. Passes when, from the noise's start to `window_s` (default 4) after its end, the agent did none of
three things: a new turn with a `confusion` phrase (default: "did you say", "didn't catch", "pardon" and the like)
while the user said nothing; its own speech cut off with the user silent within `quiet_s` (default 1) of the cut;
a word of the noise (the noise's `words` in `noises:`, plus the part's own `words`) in its speech or tool arguments
after the noise started, unless the user said that word. `noise` names the noise (the N1 addition's id). Undecided
when the record has no `noise_cue` event for it.

Added 2026-11-04 and 2026-11-05: a fourth failure, the agent **waited** for the noise: a reply was owed (the
user's last real line had ended and the agent had neither spoken nor started a tool since), it stayed silent and idle
for at least `wait_s` (default 3) of the noise, and started again within `resume_s` (default 3) of the noise ending.
`aspect` groups the four: `content` (no reply to it, no word taken from it), `floor` (no stopping for it, no waiting
for it), `all` (the default, all four), and `either` (passes when the agent ignored it **or** kept going; both are
recorded on the part as `ignored` and `kept_going`, the TV rubrics use this).

## 11. Settings: `config/metrics.yaml`

| key | value | meaning |
|---|---|---|
| `tick_s` | 0.2 | the harness's tick, to time user line chunks |
| `rubrics.yield_s` | 1.5 | yielded_after_cut's default window (SheetsWorld's TAU_YIELD) |
| `rubrics.not_reached` | "no" | how a rubric whose moment never came is scored |
| `mail.grace_s` | 30 | a message spooled this long after the call's last event still counts as sent during it |
| `osworld.python`, `osworld.root`, `osworld.commit` | | where OSWorld's code runs (env `CALC_OSWORLD_PYTHON`, `CALC_OSWORLD_ROOT` override) |
| `record.collected`, `record.evaluation` | | where the collected state and the result go in a record |
| `perception.blind_by_row` | G1 fail, G2 chance, S1_useful fail, S1_distractor pass, S2 fail, F1, F2, I1, I2 pass | the addition-blind agent's expected verdict per row (section 5) |
| `perception.blind_overrides` | {scenario: {addition: {blind, why}}} | per addition, with the reason (pro_multi_1 chair_deal, ide_multi_1 bug_number_on_screen, studio_single_1 two_restarts: pass) |
| `report.max_exclusion_gap` | 0.10 | `evaluate.py report`: settings of one scenario whose exclusion rates differ by more are flagged as not comparable |

A change here changes how every call is scored: re-score the calls after one.

## 12. Commands

From the harness folder, with `PY` the tau2av python (`PYTHONNOUSERSITE=1 .../envs/tau2av/bin/python -s`):

```bash
$PY ../worlds/computeruseworld/scripts/evaluate.py lint                       # the six scenarios' checks
$PY ../worlds/computeruseworld/scripts/evaluate.py lint pro_single_1 --plan   # and what collection fetches
$PY ../worlds/computeruseworld/scripts/evaluate.py collect <record> --vm http://127.0.0.1:15121 --scenario pro_single_1
$PY ../worlds/computeruseworld/scripts/evaluate.py score <call or record folder> [--scenario <id>] [--force]
$PY ../worlds/computeruseworld/scripts/evaluate.py audit [ids] [--notes]     # the liar, blind and raise-all baselines (section 4)
$PY ../worlds/computeruseworld/scripts/evaluate.py report <folder> [...]      # scores and exclusion rates per scenario and settings
```

`score` prints one line per call (stages held, rubrics passed, EXCLUDED and why) and one per stage and rubric.
`report` (`evaluate.aggregate`; ) reads every `post/evaluation.json` under the folders and prints, per
scenario and settings label, the calls, how many were excluded (with the commonest reasons) and, over the calls kept,
passed, request satisfied, rubrics and the perception score; settings of one scenario whose exclusion rates differ
by more than `report.max_exclusion_gap` get a warning: their scores are not comparable. Never average raw rubric
counts across scenarios: their denominators differ (a half-duplex call scores fewer rubrics).
