# Voice mode

**In plain words:** in a voice call the agent hears the user but cannot see the screen. It gets no frames, no zoom
and no screen text, and it has the same app tools as an audio-visual call (no reading tools in this round; 2026-10-21: "we can run in different settings later"). Built on 2026-10-21 for the voice batch the maintainers asked for.

Launch a voice call with `--set audio_visual=false --set video=false --set screen_text=false` (the episode script
already passes `--set zoom=false`). Its settings label is `voice`, and its records go to
`experiments/scenarios/<scenario>/voice/<call name>`.

What a voice call uses:

- `world/agent/world_policy.md`: the audio-visual policy, word for word, apart from SheetsWorld's approved voice lines
 (the opening line "live voice conversation", the three Do lines, the first Precautions line). Its Visual line is
 filled by `src/prompts/compose.py` (`VOICE_VISUAL_INPUT`): "None. You cannot see the user's screen." SheetsWorld's
 sentence about reading tools is left out, because this build has none. An app whose Basics paragraph names the
 shared screen has a `basics_voice.md` next to its `basics.md` (today only `code`).
- `world/user/world_guidelines.md`: the audio-visual guidelines, word for word, apart from SheetsWorld's two voice
 lines ("a live voice conversation", "It cannot see your screen, but it works in your apps with its own tools").
- Each scenario's `user_prompt.voice`: the audio-visual text with minimal edits. The user names what they would
 have pointed at, nothing refers to a shared screen, and there is no pop-up item or "unless it is because of a
 message" clause. Its items answer, in order, the rubrics scored in voice; any after them answer no rubric.
- Pop-ups are off: `src/user/settings.py` turns `screen_user.popups` off when `audio_visual` is false (as
 SheetsWorld). A rubric with a pop-up or pointing (G1) addition has `modes: [audio_visual]`, so a voice call
 scores it not applicable (n/a), never no; the validator refuses such a rubric scored in voice. Stages and every
 other rubric are the same as in audio-visual calls.

All voice prompt text is for the project's review (harness/docs/prompts/PROMPT_REVIEW_AGENDA.md).
