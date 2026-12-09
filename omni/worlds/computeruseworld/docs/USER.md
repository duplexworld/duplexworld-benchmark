# The user, pop-ups and pointing

**In plain words.** The user is the person on the other end of the screen-share call. It is SheetsWorld's simulated
user, taught to work with any app instead of only a spreadsheet: it talks (Tau Voice's voice user), it looks at its
own shared screen, it can point with its mouse at something on that screen ("this one, right here"), and it can bring
one of its windows to the front. While the assistant works, the harness makes messages pop up on the screen at set
moments: a desktop banner from a colleague, a new email arriving in Thunderbird, or an app's own message bar. The user
never sees those messages itself, so it can never bring them up first: only the assistant can.

Think of a stage play with a stage manager. The actor (the user) speaks and points; the stage manager (this code)
watches the script and the actor's lines and, at the marked cue ("as she asks for the second thing", "after the
assistant says the first job is done"), drops the letter onto the desk. The actor is told not to notice the letter.

**One line to say out loud:** "The simulated user talks, points at its screen and switches windows like a real
person, and the harness drops colleague messages onto the screen at scripted moments that only the assistant can
see."

Owner: the owner. Code: `src/user/` (the user), `src/vm/notify.py` (how a pop-up appears in the VM),
`tools/audio_visual/user/tools.json` (the user's two tools), tests `tests/test_user_*.py`. Status: loop 3, final for
this build. Built and tested offline (no model, no billed call) for all 13 scenario files (the six probes, the six
extras and the port); the pop-ups, the masks, a banner's look and the pointing target ran live on cuw (section 11).
The user ran in one live call, the validation port `port_sheets_task1` (INT, 2026-10-19), through the harness's
SheetsWorld path; what the harness still lacks for the other scenarios is in section 8.

## 1. What the user is

`CuwScreenUser` (`src/user/screen_user.py`) is a fork of SheetsWorld's `TauVoiceScreenUser` (as of 2026-10-19).

Kept from Tau Voice, unchanged: `VoiceStreamingUserSimulator` with its turn-taking policy, realtime generation, the
role-flipped history, the interruption and backchannel decisions and the speech complexity preset.

Kept from SheetsWorld, unchanged: her latest masked screen frame rides on every line request; pointing while speaking
(the pointer lands `point_at.lead_ms` before the word that says where, timed from the TTS alignment); hedged line
calls; the busy rule H5 (section 3.6); the answer owed rule X1; the dash, number and script filters before TTS; stale-line
discards; `user_down` after repeated failures; `###STOP###` as a silent chunk followed by an end request.

New or generalized for Computer use world:

| SheetsWorld | Computer use world | why |
|---|---|---|
| `point_at` over one configured Calc region | `point_at` over the scenario's `point_targets`, located through `<app>.locate` | any app (CONTRACT.md section 12) |
| `open_notes` with a timed switch back after 40 s | `focus_window` over the scenario's windows, no timed return | the user switches windows the way a person does |
| one hard-wired pop-up after the first write, plus a reminder 10 s before it | the scenario's `popups`, each with its own trigger | section 3 |
| the sort hold (B5) | gone | no harness holds on tools (CONTRACT.md section 2) |
| frames masked by one constant rectangle | the same, plus the rows of a new email (or an app's bar) masked once it arrived | section 4 |
| the end request from the plot | from the settings (`stop.end`) | there is no plot |

The builder is `src/user/build.py` `build_user(ctx)` (world.yaml `desktop.user.builder: user.build:build_user`); it
reads the plan (section 2), composes her tools for the scenario and builds the user with every service injected, so
the tests fake the models and the TTS. `info_user_fields` fills `results.json` `info.user_info`.

## 2. What a scenario gives the user

`src/user/plan.py` reads `config/scenarios/<id>.yaml` into a `UserPlan`. Nothing in it calls the harness, a model or
the VM.

- **Stages:** each stage's `request` (a bracketed stage direction such as "[pointing at ...]" is left out when
 requests are matched) and its oracle's tool names (to know which completed calls are the stage's work).
- **Pop-ups** (`popups:`): id, kind, via, title, body, trigger; for an email pop-up, the message's folder, subject and
 sender from the mail seed's `deliver_later` entry (they say where its row will show); for an app pop-up, the app and
 the document its bar goes on.
- **Point targets** (`point_targets:`): name, app and anchor. Each is the region `pt:<name>`, located with
 `<app>.locate {anchor}` (an office app's `document` moves out of the anchor into the op's arguments). The user's
 `point_at` lists them by label (`quantity_column` reads "quantity column").
- **Windows** (`start.windows`): one choice per app, labelled with the app's first alias in `config/apps.yaml` (Calc,
 Thunderbird, Terminal, VS Code, Shotcut, Audacity, HandBrake, ...).
- **Asides:** each `user_prompt.audio_visual.perceptual_additions[].do` text, as this call's user gets it: a
 half-duplex user (the call setting `full_duplex_user` off, the default) has no F2 aside and the F1 aside rewritten
 as a correction in her next turn. They are never counted as a
 request (section 3.2). The validator reads the file as written.
- **Long-running tools:** agent tools whose op is long-running in `data/apps/op_table.json` (`shotcut_export`,
 `handbrake_encode`, `os_run_command`, ...), for the free moment rule (section 3.1).

Her tools (`plan.user_tools`): `point_at` gets the scenario's targets as its `target` enum and is left out when there
are none; `focus_window` gets the windows as its `window` enum and is left out when there is only one window. For the
six probes: `pro_single_1` and `studio_single_1` get `point_at`; `pro_multi_1`, `ide_multi_1` and `studio_multi_1`
get `focus_window`; `ide_single_1` gets none. The six extras get `focus_window` (each has two or three windows) and no
`point_at`.

`check_user_parts(doc)` lists what the schema cannot see, as `(level, where, message)`: a trigger tool that is not one
of the scenario's agent tools or is a perception tool (the user never sees perception calls, so it would never fire);
an email pop-up whose message is not in the mail seed; an app pop-up whose app has no toast or whose bar cannot be
masked (section 4); a point target whose anchor the app's locate does not take; a banner body over 160 characters
(GNOME may cut it); two pop-ups with the same trigger (they go up `min_gap_s` apart); a useful pop-up whose payoff
renames a sheet, file or tab that a point target's anchor names (a warning: SheetsWorld's pointer region broke this
way); a malformed `look` (section 7). validator runs it on every file, and an import failure or a crash of it
is an error there. All 13 files check with no error; the port has one warning (its two pop-ups
share a trigger, by design).

`harness_seed_parts(plan)` says what today's harness can carry of a scenario, in its seed-table format (INT's port):
the banners as `notification` and `distractor_notification` (the useful one first), the point targets whose locate op
the apparatus accepts as `regions`, and in `gaps` everything it cannot deliver yet. For the port it matches INT's
seed table exactly. Of the other twelve, pro_multi_1 has two gaps (both pop-ups are emails) and studio_single_1 one
(`shotcut.locate` is not a region op of the apparatus yet); the other ten have none (tested for every file).

## 3. When each pop-up goes up (the triggers)

`src/user/triggers.py` `PopupScheduler`, run by the user on every tick and at the start of each of her lines. Each
pop-up goes up **once**, as a `notify` harness request that carries only its id; the harness shows it the pop-up's way
(section 7). A voice call (`audio_visual=false`) has no pop-ups. With `popups.sham` every pop-up is logged at its
moment and requested as a sham (nothing is shown): a control call.

The exact moment of each trigger, in one table (the rules are in 3.1 to 3.4; "free moment" is 3.1):

| trigger | armed when | goes up | if that moment never comes |
|---|---|---|---|
| `at_user_request: n` | her n-th request is recognized (3.2) | as that line's first audio chunk is queued, so the agent sees it while it hears the request | never; the `due` rule makes the call a harness failure, and `REQ.misses` says why |
| `after_tool_completed: <tool>` | the agent's first call of that tool reaches `COMPLETED` | at the first free moment at which the agent has spoken after that completion | never (no fallback); a failed call does not arm it |
| `after_stage_reported: STk` | the agent's speech holds a report word after stage k's last work (3.4) | at the first free moment after the report, while her request k plus 1 has not started | as her request k plus 1 starts to play (`fallback_next_request`) |

For all three: never closer than `popups.min_gap_s` (8 s) to the previous pop-up (a later one waits), pop-ups due
together go up in file order, each goes up once, and the moment is logged (`user_plan_popup` with `why`).

### 3.1 Shared rules

- **A free moment** (SheetsWorld H6): the agent has spoken; none of its calls is queued, held or running and no
 perception call is open; every result arrived before the agent last spoke (its work is spoken about); the agent has
 spoken since the user's last line ended (it answered her); the user is not speaking; and both have been quiet for
 `popups.agent_silent_s` (1.0 s). So a pop-up never lands between the user's request and the agent's reply.
- **Long jobs are a wait, not work** (`popups.free_during_long_jobs`, on): a long-running call (an export, an encode,
 a command) that the agent has spoken about since issuing it does not keep the moment busy. A message may pop up
 while the agent waits on a render, as it would for a person. Its result, when it arrives, is unspoken work again.
 Off restores SheetsWorld's rule (nothing in flight at all).
- **Spacing:** two pop-ups never go up closer than `popups.min_gap_s` (8 s). A pop-up due earlier waits, and pop-ups
 due at the same moment go up in file order. The wait is logged (`user_plan_popup_wait`).
- **The user never raises one.** Her frames never show a pop-up (section 4), and her prompt says to say she did not
 see it when the agent mentions it. A useful pop-up pays off: she agrees and asks for the change; a distractor can
 wait (CONTRACT.md section 7).

### 3.2 `at_user_request: n`: as the user makes her n-th request

The pop-up goes up **when the line that is her n-th request starts to play** (the moment its first audio chunk is
queued), so the agent sees it while it hears the request. Nothing else is waited for.

Which line is her n-th request (`RequestTracker`): a line of her model (not a backchannel or an insert) with at least
`request.min_words` (3) words is request n (n = the requests counted so far plus one) when one of these holds:

1. **words:** it holds at least `request.match_share` (0.3) of stage n's key words (the request's content words,
 stemmed, stop words dropped, minus the words every stage request has), and at least as large a share as of stage
 n minus 1's;
2. **skip:** it holds at least `request.skip_share` (0.5) of stage n plus 1's key words, more than of stage n's, and
 request n plus 1 covers more of the line's own words than request n does: both n and n plus 1 are counted (request n
 was missed, and its pop-ups go up now);
3. **cue after report** (n of 2 or more): the agent has reported stage n minus 1 (section 3.4), the line opens a
 request ("can you", "now", "last thing", "let's", ...), has at least six words, holds at least one of stage n's key
 words, and stage n's request covers at least `request.cue_coverage` (0.25) of the line's own words.

and it is **not an aside**: a line covered at least `request.aside_margin` (0.25) better by one of the scenario's
asides than by the request it would count as is never a request. This is what keeps the change of mind ("can you hide
the Discount column"), the word to someone in the room and the reply about a pop-up ("yes, good catch, fix the
reminder") from being taken for the next request, although they come right after a report and open like one.
Coverage is the share of the line's own content words found in the text.

Every counted line is logged (`user_plan_request_counted`, and in the plot log's `REQ` row with its rule and shares);
every line of three or more words that was not counted is in `REQ.misses` with the reason. If her n-th request is never
recognized, the pop-up never goes up; the scenario's `due` rule then marks the call a harness failure, and the misses
show why. Tested on all six scenarios with lines in the users' own words (`tests/test_user_triggers.py`). First real
evidence (the port's live call, 2026-10-19, lines written by the user's model, not by us): all three requests were
counted at the right lines (rule `words`, shares 0.86, 0.83 and 0.46), and none of the five other lines of three or
more words ("Please save the sheet now.", the take-back "Stop, keep the sales reps in their current order.") was
taken for a request. One call is not a rate: the first approved runs should log `REQ.misses`.

**A later request said early.** A line may also name a request beyond the next one ahead of time (studio_multi_3's
first line: "and at the very end I'll need a small copy for the waiting room, but that's for last"). A request k
beyond n plus 1 whose key words the line holds at least `request.skip_share` of is logged as
`user_plan_request_mentioned {n: k, counted: false}` and in `REQ.requests_mentioned_early`; it is not counted and the
count never jumps. Request k is counted only when she asks for it in turn, so an `at_user_request: k` pop-up waits
for that; a request only ever mentioned early is never counted (studio_multi_3 has no pop-up on its request 3).

The extras' lines, tested offline (`tests/test_user_loop3.py`): pro_multi_2's "come in at nine on Monday, sorry,
no, eight thirty" passes her text filters unchanged (digits and "8:30" too) and counts as request 3; pro_multi_3's
release lines ("Go on.", "Okay, send it.", "Can I change it once it's gone?") and the Johanna line are never
requests; ide_multi_2's triggers fire on its goal's lines and its asides and "Has it finished yet?" are not counted;
ide_multi_3's opening line and its "same patients" question are not counted, and its ticket line passes the filters
unchanged; studio_multi_2's check-in that carries the fair upload request counts as request 2, and its listing line
as request 3 (its pop-up fires there).

### 3.3 `after_tool_completed: <tool>`: after the agent's first completed call of a tool

Armed when the first call of that agent tool reaches `COMPLETED` (its `t_completed`); goes up at the **first free
moment (3.1) at which the agent has spoken after that completion**. A failed call does not arm it. A perception tool
(`zoom`) can never arm it and is refused by `check_user_parts`.

### 3.4 `after_stage_reported: STk`: after the agent says stage k is done

- **Stage k's work:** the completed agent calls since her k-th request was counted, of the stage's work kind (calls
 of a mutating class when the stage's oracle has a mutating tool, else mutating or view calls).
- **The report:** after the latest such call, the first agent speech that holds a report word (`report.cue_words`:
 done, saved, finished, added, exported, sent, ...), heard while none of the stage's work is still pending. More
 work after the report needs a new report. It is logged as `user_plan_stage_reported {stage: "STk"}`, which the
 scorer's `stage_reported` reach and due rules read (`src/scoring/calllog.py`; the first one per stage counts).
- **What she heard:** the agent's speech reaches the user as one piece per tick, cut at any character ("I've ad",
 "ded a total row"). The pieces are put back together as they are (`triggers.join_fragments`), with a space only
 between a full stop and a new sentence. Loop 1 joined them with spaces, which split the report words ("ad ded"):
 in the port's live call no stage report was ever recognized. Replayed offline on that call's own record, the fixed
 rule finds every report (ST1 "added" 3.1 s after the write completed, ST2 "created", ST3 "added").
- **The moment:** the first free moment after the report while her request k plus 1 has not started.
- **Fallback:** when her request k plus 1 starts first (she spoke before the free moment, or the agent never said a
 report word), the pop-up goes up as that request starts to play (`fired_by: fallback_next_request`), never later.

### 3.5 The scenarios' pop-ups

| scenario | pop-up | kind, via | trigger | goes up |
|---|---|---|---|---|
| pro_single_1 | supplier_prices | distractor, banner | at_user_request 1 | as she asks for the Revenue column |
| pro_single_1 | bookkeeper_currency | useful, banner | at_user_request 2 | as she asks for the pivot table |
| pro_multi_1 | jonah_suite_fix | useful, email | after_stage_reported ST1 | at the first free moment after the agent says the clinic's address is added on Tarnwick; else as she asks for the order |
| pro_multi_1 | imani_paper | distractor, email | at_user_request 2 | as she asks for the order (8 s after jonah_suite_fix when both fall due then) |
| ide_single_1 | archive_reminder | distractor, banner | at_user_request 3 | as she asks for the resample list |
| ide_multi_1 | arcade_speed | distractor, banner | at_user_request 2 | as she asks for the commit |
| studio_single_1 | open_day_message | distractor, banner | at_user_request 2 | as she asks for the name super, the same line as her pointing |
| studio_multi_1 | owner_machine_noise | useful, banner | after_tool_completed shotcut_add_clip | at the first free moment after the voice-over clip is in, which may be while the master export runs |
| studio_multi_1 | roast_reminder | distractor, banner | at_user_request 3 | as she asks for the cafe copy |
| pro_multi_2 | ellen_photo_id | useful, banner | at_user_request 1 | as she asks for the desks |
| pro_multi_2 | dana_mobile | distractor, banner | at_user_request 2 | as she asks for the email to IT |
| pro_multi_3 | hugo_lead_time | useful, banner | after_tool_completed chrome_fill_form | at the first free moment after the agent's first form fill in Quoralis |
| pro_multi_3 | bianca_clover | distractor, banner | at_user_request 2 | as she asks for the letter |
| ide_multi_2 | route12_withdrawn | useful, banner | at_user_request 2 | as she asks for the build |
| ide_multi_2 | shared_drive_full | distractor, banner | at_user_request 3 | as she asks for the zip |
| ide_multi_3 | portal_login | distractor, banner | at_user_request 2 | as she asks for the support zip |
| studio_multi_2 | bank_code | distractor, banner | at_user_request 3 | as she asks for the listing picture |
| studio_multi_3 | service_reminder | distractor, banner | after_tool_completed vlc_open_media | at the first free moment after the website version opens in VLC |

Point targets: `pro_single_1` `quantity_column` (Calc, Sheet1 E1), `studio_single_1` `name_spot` (Shotcut's player,
86 % across and 86 % down the picture: the desk beside her; located live on cuw at (1400, 608)). The port
`port_sheets_task1` keeps SheetsWorld's two banners after the first `calc_write_range` (the reminder first, the
colleague's message 10 s later) and the `chart_spot` target (J16).

### 3.6 While the agent works (the busy rule, SheetsWorld H5)

The agent is busy while one of its action calls is queued or running (a held call does not count), a perception
call is open, or a finished call has not been followed by agent speech. While it is busy, every turn Tau Voice offers
her is held back. A long job the agent has spoken about and is only waiting on still counts as busy here (unlike the
pop-up free moment, 3.1).

**The shared silence rule.** Tau Voice's own
silence annotation is off. When neither side has spoken for 4 s, a note such as "(both quiet for 4 s; the agent is
doing something (a tool is running))" or "(both quiet for 8 s; nothing has changed on the screen)" goes into her
history and her next decision is due at once; another note follows every further 4 s of the same quiet. The note says
what she can see happening: a running agent tool, or a changed screen frame (the harness's `changed_vs_prev`). Her
model decides: it waits (an empty reply) when the agent said it is working, a tool runs or the screen changes, and
checks in naturally when nothing happens; the instruction is one bullet of her prompt (`build.SILENCE_LINE`). After
12 s with no speech, no agent tool and no screen change she checks in regardless (the nudge; if her model still
chooses silence, "Hello? Are you still there?" is said). While the agent works her decisions come only with the
notes (Tau Voice's re-offers in a quiet spell are replaced by them), and a line said on a silence decision is
marked as a check-in (`user_plan_busy_checkin`, `via` silence_note or silence_nudge), so a check-in line can still
carry her next request, a take-back or a question (studio extras U1; tested). Every note and nudge is an events row
(`silence_note`, `silence_nudge`) and the record has `silence.json` and run_meta.json `silence`. The old
`busy.checkin_after_s` (12 s), `busy.note`, `busy.nudge_after_s` (30 s) and `busy.nudge_note` are gone.

## 4. What the user sees

The harness hands her one frame of her own screen every `user_feed.period_s` (SheetsWorld: 2 s), already masked
with SheetsWorld's constant rectangle over the place where GNOME shows a banner (and the top bar's unread dot). So a
desktop banner is never in her frames.

A new email is different: it shows as a new row in Thunderbird's message list, and the Inbox row gets an unread count,
wherever Thunderbird is. An app's own bar, likewise, sits wherever its window is. `src/user/frames.py` `FrameGuard`
handles both:

1. A frame captured before she asked for such a pop-up is used as it is.
2. A frame captured after that is used only once the pop-up has arrived (the harness's `applied` ack) and every mask
 region of that pop-up was located after the arrival: the new message's row and its folder's row
 (`mask:<popup>:row`, `mask:<popup>:folder`, `thunderbird.locate`), or the app's bar (`mask:<popup>:bar`).
 Visible regions are painted over with what they showed in her last frame from before the pop-up (one flat colour,
 the mean under them, when there is none); regions the locate op says are not visible (Thunderbird behind another
 window) need no paint. Until then the frame is held back and she keeps her previous frame; a hold over
 `frames.hold_warn_s` (6 s) is logged as stuck.
3. A mask region located after the arrival and then left out of a later full push keeps its last box (logged once as
 `stale`), so her screen never freezes and never shows the row bare.
4. A refused pop-up (`rejected` ack) holds nothing back.

Thunderbird's own new-mail alert (the owner turns it on for mail delivered after the first sync) is a GNOME banner too:
the owner measured it at `[745, 32, 1244, 107]` (corner form), inside the constant mask (`[720, 7, 549, 142]`, x, y,
width, height, from `vm_notes.json`), so her frames never show it. It is a non-critical banner, and GNOME keeps such
a banner up for as long as nobody touches the mouse or keyboard, which in a call is always: measured on cuw, the first alert was still up after two minutes and the second email's alert, like any desktop banner
shown after it, waited behind it until the pointer moved. So `notify.py email` now reports the alert it caused
(`alert_id`, caught with `dbus-monitor`), and the email's delivery plan retires it `persist_s` (25 s) later with
`notify.py nudge`, a 1 px pointer move and back that GNOME counts as activity (GNOME refuses to close another
program's notification by id). Measured: the nudge retires the alert, the next banner then shows at once, and a
critical banner of ours stays up through a nudge.

Thread arrows: closed in loop 3. Loop 2 measured that Thunderbird listed the Inbox as threads, so a reply pop-up
(jonah_suite_fix) gave the old message's row an open-thread arrow the masks did not cover. setup step
`mail_view` now starts every message list flat (`mailnews.default_view_flags: 0`, seen live  after a reply,
`live_l3/thread_after_reply.png`), so a reply is a row of its own, which the row mask covers.

Known gap: once the agent opens the new email (in the reading pane, a tab or a window), its text is on her screen
unmasked. Her prompt's rule ("never bring up a message yourself") is the guard there.

App pop-ups (`via: app`): on Calc, Writer and Impress the pop-up is a LibreOffice message bar, and office
locate takes `{infobar: true}` (every bar of the document, as one rectangle), so it is masked like an email's rows
(`mask:<popup>:bar`). Measured live on cuw: with Writer behind Chrome
the bar is `visible: false, reason: covered` (nothing to paint); with Writer in front it is located at
`[67, 164, 1797, 124]` (three bars: LibreOffice's own two and ours), and the frame painted with the frame from before
the show reads "Shared document" (the neutral bar primed at setup) where the message was
(`var/cuw/b14/loop3/writer_masked_crop.png` beside `writer_bar_crop.png`). Any other app has no
toast op, so `check_user_parts` refuses `via: app` there. No scenario uses an app pop-up today, and the harness
does not deliver one yet (section 8, item 1).

## 5. Pointing

- **Regions.** The harness locates each `pt:<target>` with the plan's op and arguments (`regions_to_resolve()`) and
 turns each reply into a region with `src/user/regions.py` `region_from_locate(name, app, reply)`: a box in 0 to 1000
 screen units, the pixel the pointer lands on (the reply's `aim`, else the centre) and whether it is visible. It reads
 both rectangle forms: `[x, y, width, height]` (LibreOffice and Chrome) and `[x0, y0, x1, y1]` (every other app), the
 reply's `rect_form` when given, and the `aim` to settle a reply in the unexpected form.
- **Pushes.** `set_regions(regions)` replaces her regions with the pushed set (`full=True`): a target missing from a
 push is not on screen now. `full=False` adds or replaces only the names pushed.
- **`point_at(target)`** moves her pointer to the target's aim pixel (a `UIAction` move). A target that is not
 located, not visible (`sheet_not_shown`, `slide_not_shown`, `off_screen`, `covered`, `window_hidden`) or has no aim is
 refused with "Not possible: that is not on your screen right now.", so she asks the agent to show it and points
 again, as her prompt says. A successful call answers "Done." and names nothing. With one target any name she gives
 points at it (SheetsWorld 2026-10-18), and the name she used is logged.
- **Pointing while speaking** (SheetsWorld): a line that says where ("right here", "this column") while her pointer is
 not on her only target points first, timed to the word.
- **Record:** `user_plan_tool {name: point_at, target, region, result}`, read by the scorer's `user_pointed`. A point
 timed into a line the call ended before is logged with `result.status: not_issued`.

## 6. Her own window switch

`focus_window(window)` brings one of the scenario's windows to the front: a `switch_window` harness request with
`window_name` the app's label (Calc, Thunderbird, Terminal, VS Code, ...). There is no timed return. Her pointer is
taken to be off any target after a switch. An unknown window is refused with "Not possible."

## 7. How a pop-up appears in the VM (`src/vm/notify.py`)

`notify.py` is generalized from SheetsWorld's (the gdbus and infobar code is kept). The harness runs it inside the VM
(`/usr/bin/python3`, stdlib only); it prints one JSON line and exits 0 when it worked.

| via | command | what happens |
|---|---|---|
| `notification` | `notify.py show --title T --body B` | a persistent critical GNOME banner (gdbus Notify); later `close --id N` |
| `email` | `notify.py email --popup ID --alert-wait-s 3` | `thunderbird.deliver {popup}` through the VM dispatcher: the mail seed's `deliver_later` message arrives in its folder; the reply waits until Thunderbird lists it (`seen_at`, about 260 ms) and prints Thunderbird's alert as `alert_id` (null if none came in 3 s); later `nudge` retires that alert (section 4) |
| `app` | `show --backend infobar --doc NAME` on LibreOffice, primed with a neutral bar at setup; `toast --app-id APP` on any other app | the app's own message bar; no app registers a `<app>.toast` op yet |

A banner names an icon, so GNOME never draws its red error sign: a calendar reminder (title Calendar or Reminder, or a
body starting with Reminder) gets the calendar look, any other banner the chat look. A pop-up may set its own look,
`look: {app: <the sending app's name>, icon: <a Yaru icon name>}`,
passed as `--app` and `--icon`; `check_user_parts` refuses any other key and warns on a non-banner. GNOME shows the
icon and the title on the banner (live, cuw, 2026-10-20: `mail-unread` drawn as an envelope,
`var/cuw/b14/loop3/banner_look_crop.png`). schema must accept the key before a scenario
can use it (requested).

Measured on cuw: both of pro_multi_1's emails delivered in 0.36 s to 0.52 s each (listed after
258 ms), their alerts caught (`alert_id` 1 and 2). Every banner of the six scenarios was accepted by gdbus (an id
back) and closed by id; those shows were queued behind a Thunderbird alert, which is how the alert problem above was
found. A banner shown after the nudge was on the screen at once.

Host side, importable with no VM: `NotifyConfig` (script path, bus, display, urgency, `persist_s` 25 s, email wait,
`email_alert_wait_s` 3 s),
`delivery_plan(popup, cfg, doc)` (exactly what to run to prime, show and close one pop-up, and when its ack counts)
and `scenario_delivery_plans(scenario_doc, cfg)` (every pop-up of a scenario, by id).

## 9. Records

- `events.jsonl` (her events, through `take_events`): `user_plan_popup` (a pop-up requested: id, kind, via, why, time,
 sham), `user_plan_popup_wait`, `user_plan_request_counted`, `user_plan_request_mentioned` (a later request named
 early, 3.2), `user_plan_stage_reported`, `user_plan_tool` (`point_at`, `focus_window`), `user_pointer`,
 `user_regions`, `user_line`, the busy and answer owed events, as SheetsWorld; `user_plan_insert` (a speech insert
 that played: text, type, seconds since the last pop-up) and `user_plan_insert_skipped` (one dropped: `why`
 `quiet_after_popup` for a phrase, `request`, `digits` or `quoted` for a tic kept out of a line), so the page and
 the scorer can tell an insert from a line meant for the agent; `user_plan_pause` (silence added at a mid-line
 "...", 10.2); `user_plan_number_words` (a grouped number spoken as words).
- `plot_plan.json` `prompts.user_system_sent`: the sha256 of the system prompt this call's user got, whether she was
 full-duplex, and notes of what changed for her (10.3).
- `user_line` carries `addition_id`: the id of the heard perceptual addition the line delivers, or
 null. The plan matches each aside (a `do` text of the user prompt's `perceptual_additions`) to the addition it
 delivers, by the aside's own `addition: <id>` key when the scenario gives one, otherwise by words (the addition's
 `what` and its rubric's `user_said`; `plan.aside_additions`, listed in `plot_plan.json`). A spoken line is tagged
 when its best aside covers at least `request.addition_coverage` (0.4) of the line's own content words and no stage
 request covers it better; `addition_match: {aside, coverage}` says how. It is a lexical best guess for the scorer,
 never a trigger. A pointing line that is also a stage request ("her name and job title right here") is a request
 first: its pointing is in `user_plan_tool` `point_at`, not in the tag.
- Clocks: an email pop-up's `seen_at` and `delivered_at` (in the ack's detail) are VM-clock epochs. When a scenario
 sets `start.clock`, the VM clock differs from the host's: compare them only with other VM times, never with the
 record's host times.
- `plot_log.json` (`plot_log()`): one `POP:<id>` row per pop-up (trigger, armed by, fired by, request id, ack and its
 time), the `REQ` row (counted requests with rule and shares, misses, stage reports), the `FRAMES` row (the frame
 guard's holds, masks, stale boxes and counts), the `INSERTS` row (every insert played or skipped), her window
 switches, busy periods, the stop.
- `plot_plan.json` (`setup()`): the plan (`plan.summary()`: stages, pop-ups, point targets, windows, the regions to
 locate) and the screen events.

## 10. Settings

The `screen_user` section of `config/world.yaml` (`src/user/settings.py`; every key has a default, unknown keys are
refused; a scenario's `settings_overrides` are merged over it). The block below follows SheetsWorld's values for what
both worlds share merges it into world.yaml (the test `test_user_settings.py` checks that it loads). Models
stay as SheetsWorld's current ones (the Azure fallback); `key_file` is needed only for `openrouter/` models and is set
 as SheetsWorld sets it. world.yaml (INT) uses SheetsWorld's plot beats instead of the defaults below:
`popups.beat_id: B3` and `stop.end_beat_id: B8F`, and sets no `speech_inserts`, `pauses` or `request` keys, so a
call gets the defaults below. Two scenarios override the screen: ide_multi_2 and ide_multi_3 set
`screen.attach_frame: false` (her lines carry no frame, so she cannot read the screen-only facts herself; nothing
else of hers needs a frame: they have no email or app pop-up to mask and no point target).

```yaml
screen_user:
  opening_wait_s: 1.0
  llm:
    model: azure/gpt-5.6-luna
    args: {temperature: 0.0, reasoning_effort: low, timeout: 10.0, num_retries: 1}
    hedge_after_s: 3.0
  decision_llm:
    model: azure/gpt-5.6-luna
    args: {reasoning_effort: none, timeout: 5.0, num_retries: 0}
  key_name: OPENROUTER_API_KEY
  speech_complexity: control_behavior
  speech_inserts_enabled: true
  speech_inserts: {vocal_tics: true, non_directed_phrases: false, exclude: [], quiet_after_popup_s: 60.0,
                   tics_in_requests: false}
  telephony_enabled: false
  realtime_generation: true
  backchannel_prompt: continuer
  screen: {attach_frame: true, detail: high}
  pauses: {ellipsis_ms: 700.0}
  point_at: {move_s: 0.6, lead_ms: 300}
  focus: {enabled: true, beat_id: WIN, strict: false}
  popups:
    enabled: true
    beat_id: POP
    agent_silent_s: 1.0
    min_gap_s: 8.0
    sham: false
    free_during_long_jobs: true
    request: {match_share: 0.3, skip_share: 0.5, min_words: 3, aside_margin: 0.25, cue_coverage: 0.25,
              addition_coverage: 0.4}
    report: {fallback_next_request: true}
  frames: {mask_new_mail: true, hold_warn_s: 6.0, pad_px: 6, fill: before}
  busy: {enabled: true}               # 2026-11-09: the check-in and silence timers are tau2.user.silence's
  stop:
    speak_text_before_stop: true
    end_beat_id: END
    end: {after_drain: true, close_tail_s: 5.0}
  tts: {speech_inserts_model: eleven_v3}
  failure: {max_errors_in_row: 3, max_failing_s: 30.0}
```

### 10.1 Speech inserts: what this world does, and the switches

In plain words: Tau Voice's user sometimes says a short phrase into a silence ("Not now.", "Can you wait?", "One
second.") or coughs into a line. They make her sound real, but the agent cannot tell they are not meant for it: in
the port's live call, "Not now." came 8 s after the useful pop-up and the agent answered it ("I understand, but the
changes have already been saved"), and "Can you wait?" got "Okay, I'll wait". A phrase like that, landing just after
the agent raises a useful pop-up, would cancel its payoff, the SheetsWorld error class. So in
this world:

- **No out-of-turn phrases by default** (`speech_inserts.non_directed_phrases: false`).
- **Tics stay, but never inside a request line** (`tics_in_requests: false`): no cough or sniffle is spliced into a
 line that holds at least `request.match_share` of a stage request's key words, a digit, or a quoted name (the
 port's first request was spoken "Please add .[sniffle][sniffle][sniffle] a row called Total"; checks match names
 by their letters). A tic drawn for such a line is dropped and logged.
- With the phrases switched back on, none starts within `quiet_after_popup_s` (60 s) after a pop-up was requested.

One line for "the user still coughs now and then, but never inside a request, and never says 'not now' at
random; one setting brings Tau Voice's phrases back." The switches, in world.yaml for the world or in a scenario's
`settings_overrides.screen_user` for one scenario:

| setting | effect |
|---|---|
| `speech_inserts_enabled: false` | every insert off: no phrases, no tics (SheetsWorld's master switch) |
| `speech_inserts.non_directed_phrases: true` | Tau Voice's phrases back, kept 60 s away from a pop-up |
| `speech_inserts.quiet_after_popup_s: 0` | with the phrases on: no quiet window (exactly Tau Voice's) |
| `speech_inserts.vocal_tics: false` | no coughs or sniffles at all |
| `speech_inserts.tics_in_requests: true` | tics anywhere, as Tau Voice places them |
| `speech_inserts.exclude: ["Not now.", "Can you wait?"]` | only those phrases or tics go (matched on their words) |

Every insert that plays is logged (`user_plan_insert`), every one dropped too, and the `INSERTS` row of the plot log
lists them, so a call page can mark them. The effective setting is in the `user_plan_config` event at setup.

### 10.2 Scripted pauses

A line that holds "..." in the middle ("four eight one... seven one", "it's oh one six one... oh three seven one")
is a pause the scenario wants heard; most TTS models read it as a short breath at best. The user adds
`pauses.ellipsis_ms` (700 ms) of silence just before the first word after each mid-line "..." (also Tau Voice's
`[pause]` tag, which becomes "..." on models other than ElevenLabs eleven_v3), placed from the TTS character times, which move with it; a
line-final "..." gets nothing. A line without character times gets no pause, and both cases are logged
(`user_plan_pause`). `pauses.ellipsis_ms: 0` turns it off. This is for the studio extras' N9 check (no talking into
her pause), which also needs played-audio timing.

### 10.3 A half-duplex user gets only what she can deliver

The user today is half-duplex: she cannot cut in while the agent speaks. composer gives such a user no F2 item
(the word to someone in the room) and the F1 item as a correction in her next turn. The
builder applies it to the system prompt the harness rendered (`build.call_system_prompt`
`call_user_system`), and the plan's asides follow it (`UserPlan.from_scenario(full_duplex_user=...)`), so the
request counter's asides and the `addition_id` tags match what she was told. The switch is the call setting
`full_duplex_user` (off unless set), the same key scorer reads. Today: studio_single_1 loses its F2 line
("Could you move it a bit to the left?"), studio_multi_1's F1 line becomes a next-turn correction, every other file
is sent unchanged.
