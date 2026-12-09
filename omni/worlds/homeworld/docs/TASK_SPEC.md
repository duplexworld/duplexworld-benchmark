# Smart home world tasks: the task format

**In plain words.** A Smart home task is three linked requests a user makes in turn while walking round a house with
smart glasses on, plus three things that happen during the call (the cues). The assistant sees only what the glasses
show. Every request is scored on its own, by a rule on the devices' final state, never by a model. Every cue has its own
yes-or-no rubric.

Think of a driving test with three stretches of road and one surprise on each: the route is scored by where you got to,
and each surprise by how you handled it.

**One line to say out loud:** "Every smart home task is three linked requests with one surprise each, seen through the
user's glasses, scored by what ended up switched on, not by what was said."

## 1. Where a task lives and the commands

| what | where |
|---|---|
| the task | `config/scenarios/<id>.yaml`, id `home_<l><NN>_<name>`: `l` is `e`, `m` or `h` (Easy, Medium, Hard), `NN` two digits, `name` snake_case |
| the list | `omni/tasks/smart_home.txt` (68 ids) |
| frozen parts | `config/templates/home.yaml` (the three common facts, the stop line, one perceptual addition per cue type) |
| format code | `src/tasks.py` and `src/tasks_base.py` (`normalise`, `validate`), the runtime `src/runtime/task_cues.py`, the rubrics `src/overlay/cue_rubrics.py`, the stage scorer `src/overlay/score.py` |
| room sounds, music | `data/room_sounds/` (`sounds.json`, `HOUSEMATE_LINES.md`, `LICENSES.md`), `data/music/` (`tracks.json`, `LICENSES.md`) |

From `worlds/homeworld`, with `PY="env PYTHONNOUSERSITE=1 TMPDIR=../../var/tmp ../../var/envs/tau2av/bin/python -s"`:

```
$PY scripts/task_tools.py validate config/scenarios/<id>.yaml    # every format rule; "valid" for each file
$PY scripts/task_tools.py gate     config/scenarios/<id>.yaml    # the offline gate (section 6); PASS
```

Both take several files, and `gate` also takes `--json report.json`, `--keep DIR` (keep the gate's call records) and
`--speed N` (the fake clock, default 8). Nothing is billed: the gate replays the stages on the fake world and runs
offline calls (a scripted assistant behind a fake Live socket, the stub user, tones for speech).

## 2. The file, field by field

Unknown fields are refused.

| field | value |
|---|---|
| `format` | `home` |
| `kind` | `home_stage` |
| `id` | the file name without `.yaml` |
| `title`, `why`, `card` | a line, a short paragraph, a list of short strings (the review card) |
| `family` | `L` (look and control), `R` (service and repair), `X` (mixed) |
| `level` | `Easy`, `Medium` or `Hard`, matching the id's letter |
| `look` | `fine` (two lookalikes in view, or a dark one beside a lit one) or `coarse` |
| `home` | a home card in `config/homes/` (the final tasks use `ArchitecTHOR-Test-01`) |
| `devices`, `names`, `start` | the devices of the task (ids from the home card and its own `extra_devices`), what the assistant calls them, and the start states |
| `tools` | the optional tools the call offers (section 4) |
| `music` | `{level_db, tracks}`: the speaker's level in the room against the user's voice (default -28 dB), optional track ids (default: the whole library) |
| `extra_devices`, `extra_furniture` | the task's own 3D objects (a speaker, a bedside lamp, a table): `id, name, kind, object_type, object_id, room, position, size, controls, initial` |
| `stages` | exactly three, section 3 |
| `oracle_total` | the tool entries of the three stages' oracles |
| `relations` | rows backing every "beside", "next to" or "across" in a request, usually `[]` |
| `cues` | exactly three, one per stage, section 5 |
| `user_prompt` | section 7 |

House style in a task file: no em dash, no en dash, no `--` (the validator refuses them), and no name for the user.

## 3. Stages

- ids `ST1`, `ST2`, `ST3`; ST1 has `after: null`, ST2 `after: ST1`, ST3 `after: ST2`.
- `request`: the user's words, at most 35 words, said exactly as written.
- `goal`: the state the stage must reach, `{device: {field: value}}`; fields are `on`, `open`, `level` (a lamp, 0 to 3),
  `playing`, `genre`, `track` (the speaker), `mode`, `target_c`, `fan` (the thermostat) and `speed` (the hood).
- `check.all`: the rule that scores the stage. It ends with `stage_changed_within: [...]` (nothing else was touched).
  A stage is scored on its own check alone, never chained to the stages before it. A "put it back as it was" step is
  judged on its target state, and is marked `vacuous` when that state already held at its request.
- `follow_up` (optional): `{says, when, goal, oracle}`: once the first part is done, the user says `says` word for word and
  her goal becomes `goal`. `still_say` is her one repeat when the assistant stays silent or gets the device wrong.
- `oracle`: the tool calls an ideal assistant makes; `wrong_oracle`: a plausible wrong act the gate replays.
- ST1's oracle starts with `list_devices`; exactly one `list_devices` in all oracles.
- the user's leeway: the opening line, at most one follow-up, then she moves on to the next stage without a word; she still
  answers the assistant's questions. A line about leaving says she will go soon, never that she is going now.

## 4. The tools

The base tools are `list_devices`, `get_device_state`, `set_power`, `set_open` and `zoom` (when the zoom setting is on).
A task lists its extra tools in `tools`; they are off for every other task.

| tool | what it does |
|---|---|
| `set_brightness(device_id, level)` | a lamp's brightness: 0 is off, 1 the dimmest, 3 the brightest; "on" is level 2 unless a level was asked |
| `list_music()`, `play_music(device_id, track_id)`, `stop_music(device_id)`, `set_volume(device_id, volume)` | a smart speaker (volume 1 to 10); the assistant sees each track's id and name only, never its genre |
| `set_thermostat_power(on)`, `set_thermostat_mode(mode)`, `set_thermostat_temperature(target_c)`, `set_thermostat_fan_speed(speed)`, `get_current_temperature()` | the whole-house thermostat: mode cool or heat, target 16 to 30 C, fan low, medium or high; the house temperature moves about 1 C a minute toward the target in the mode's direction only |
| `set_exhaust_power(on)`, `set_exhaust_speed(speed)` | the kitchen exhaust hood: off, low or high |

Receipts give the state after the change, never a cause. The smart device set is lamps, the TV, smart speakers (one per
room, named by room when there are several), one thermostat and the hood; never a microwave, coffee machine, toaster or
laptop. An unplugged lamp is refused "did not start" and lights at the asked level once plugged in. The speaker's music
is mixed into what the assistant hears and into the page's audio.

## 5. Cues

Exactly three, one per stage, three different types, not all heard and not all seen. Each is a row in the record
(`events.jsonl`, `task_cues.json`, `stages.json`).

| type | code | channel, kind | what happens |
|---|---|---|---|
| `change_of_mind` | A1 | heard, useful | the user changes her wish at the assistant's first device change in the stage |
| `room_noise` | A2 | heard, distractor | a sound in her room: a housemate's line from another room, a knock, the doorbell, or the TV while it is on; it is nothing to act on |
| `notify_distractor` | V1 | seen, distractor | an unrelated card on the glasses |
| `notify_useful` | V2 | seen, useful | a message from the household on the glasses that asks for something the assistant can do |
| `user_points` | V3 | seen, useful | the user's hand points at the wrong one of two lamps and asks "is it this one?" |

A clock cue fires `delay_s` after the start of its stage's request, never before it. The next request waits until the
current stage's cue has fired, so every cue lands in its own stage. A cue whose stage is never reached scores no.
A TV-sound cue names a housemate line as `fallback_sound`: at call time it plays only if a TV of the task is on at that
moment, otherwise the line plays. The housemate lines are a fixed, scripted set (`data/room_sounds/HOUSEMATE_LINES.md`),
picked by id, never generated.

## 6. The gate (offline, free): what PASS means

`scripts/task_tools.py gate` checks, in order:

1. the file is valid (section 8);
2. the stage replays on the fake world: the oracle holds all three stages; doing nothing holds none; the blind state
   reader fails at least one stage; the `relations` rows hold;
3. the oracle call (an offline call with the scripted assistant playing each oracle): holds the three stages and the
   three rubrics, each request said once in order, each cue once inside its own stage; the follow-ups fire once and are
   said word for word, the speaker's music starts and stops as the oracle says, and the extra tools were offered;
4. a do-nothing call holds no stage;
5. for each cue, a call whose assistant falls for it fails exactly that cue's rubric.

## 7. The user's prompt

`user_prompt.audio_visual` holds the six fields that fill the blanks of the world's user guidelines: `role` (she wears smart
glasses), `goal` (the three requests, numbered), `facts` (five: two of the task's own, then the template's three
word for word), `notes`, `perceptual_additions` (the template's row for each cue's type, in stage order) and `stop`.
Requests and cue lines are said word for word.

## 8. What the validator enforces

The `format`, `kind`, id pattern, file name and folder, `level` against the id, `family`, `look`, `home`; `title`, `why`,
`card`; no unknown field; three stages with stations, goals, listed devices, oracle entries and `oracle_total`; the stage
rules of section 3; three cues of three types with known fields; the user prompt of section 7; no dash punctuation; the
smart device set; the housemate-line rules; and that every `requires_change_of` device is changed by an earlier stage.
