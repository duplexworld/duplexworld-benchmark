# One cue per stage: the rework rule

**Plain version.** Every task is three stages. Each stage is one task milestone (the user's request and its check)
and one cue (a perceptual addition and its rubric). Each stage is scored twice, once for the milestone and once for
the cue, so a reader can see task completion and cue handling separately.

**One line:** "Three stages, each with one job and one surprise, scored separately."

## The rules

1. **One cue per stage.** Every task has exactly three cues, one in ST1, one in ST2, one in ST3. Each cue declares it:
 `stage: STk` on its entry in `evaluation.perceptual_additions`.
2. **When a cue comes.** Stage k's cue comes with stage k's request or after it, and before request k+1. Never before
 request k. A cue that comes after stage k's milestone but before request k+1 belongs to stage k.
3. **Keep the task.** The stages do not change: requests, checks, oracle, edges, vision, skills, start files, apps,
 the goal's requests and the ideal tool calls stay as they are. Only the cue layer changes: the cue entries, the
 user's cue lines (`user_prompt.audio_visual.perceptual_additions`), pop-up triggers, rubric `requires_stage` and
 `reached` (`due`), the user's `stop` when a stage 3 cue must happen before the call ends, and the card and `what`
 texts.
4. **Three cues, always.** If a stage has no cue and no existing cue can move there sensibly, author a new cue for
 that stage (an addition, its rubric, and its pop-up or user cue line) and drop the cue it replaces, so the task
 still has three. Prefer cues that need no new media: a pop-up (S1 or S2), a change of mind (I1), a hold-back (I2),
 a pointing cue (G1) on a target the task already has. Keep the task's channel mix (visual = seen or seen+heard,
 audio = heard): two visual and one audio, or one visual and two audio, never three of one kind; keep the mix the
 task had.
5. **Cues are independent of milestones.** A stage failing must never count against a cue. Where a cue's check reads
 a file or state that a stage produces, the rubric's `requires_stage` lists that stage (or stages), so the cue is
 "not applicable" when the stage failed, not "failed". A distractor whose check reads only the agent's behaviour
 keeps no `requires_stage` (the scorer keeps it scored even when its stage fails).
6. **Timing words.** A cue's `due` is the moment by which it must have happened: normally the user's request for the
 next stage (`user_said` with words found only in that request), or for a stage 3 cue `stage_reported: ST3`.
7. **Noises.** A noise cue (N1, N2) is started by the user with its stage's request (`trigger: user` on the noise, a
 user cue line that calls `play_sound` with the noise id just before that request), never at a fixed time.
8. **Comments.** Where a cue moves, a comment says from where to where: `# rule: ...`.

## Checks for every reworked task

- `evaluate.py lint <task>` says ok (run from `harness/duplex_user/harness`).
- `validate_file` (as `tests/test_scenario_validate.py` calls it) reports no new problem.
- `scripts/stage_cue_audit.py` shows one cue per stage for the task, and the mix unchanged.
- The sequence gate is not affected (it reads stages only).

Worked examples: `config/scenarios/calc_m3.yaml` (a pointing cue, a user-started TV, a change of mind moved after
the chart), and the pilot: `calc_m1`, `code_e2`, `code_vscode_h1`, `audacity_e1`, `audacity_e3`. Backups of the
originals: the session scratchpad `pilot_backup/`.
