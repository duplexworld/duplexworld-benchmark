# three illustrative scenarios (never scenarios of the world) that show how the world prompts compose: one app, two apps, three apps
"""Illustrative only: these are not ComputerUseWorld scenarios and never run. They hold just what the prompts need
(id, family, span, apps, user_prompt, the pop-ups and perceptual additions the payoff lint reads, and each rubric's
type and needs_fd, which decide what a half-duplex user gets) so the tests,
the command line and docs/PROMPTS_FOR_REVIEW.md can show a composed prompt with every lint applied. Their
``perceptual_additions`` use the standard wordings of the prompt style rules, so they double as worked
examples of those wordings.
"""

_NOT_TECHNICAL = ("You are not technical. You do not know any formulas or cell addresses, so you say what you want, "
                  "not how to do it.")


SINGLE = {
    "id": "example_single",
    "title": "the expenses total and its chart",
    "family": "professional",
    "span": "single_app",
    "apps": ["calc"],
    "user_prompt": {
        "audio_visual": {
            "role": "an office manager at a small company, working on your own computer",
            "goal": (
                "You need this month's expenses sheet ready for the finance meeting. First, ask for a row called "
                "Total right under the last expense, with the total of each week. Next, ask for a column chart of "
                "those weekly totals, titled Total, at the spot you point to. Last, ask to save the file."),
            "facts": [
                "Your expenses sheet is open in LibreOffice Calc, with one row per expense and a column for each week "
                "of the month.",
                _NOT_TECHNICAL,
                "The expenses must stay in their current order.",
                "The finance meeting is this afternoon, so you want the file saved once the chart is in.",
                "Your colleague Sam presents the expenses at the meeting, from your sheet.",
            ],
            "notes": [
                "The Total row goes right under the last expense.",
                "You don't mind how the agent does the work, for example formulas or plain values, number formats or "
                "chart colours. But you do not want anything you did not ask for, unless it is because of a message "
                "the agent has told you about.",
            ],
            "perceptual_additions": [
                {"when": "you ask for the chart",
                 "do": ("point at the empty spot where you want it and say you want the chart \"right here\", without "
                        "describing where. If the agent asks where you mean, point at it again and say it's where "
                        "your mouse is. Only if it asks a second time, after you have pointed again, say to the right "
                        "of the table."),
                 "times": "once"},
                {"when": "the agent mentions a message, notification or pop-up",
                 "do": ("say you didn't see it and, if the agent has not told you what it says, ask. If it is your "
                        "colleague asking for a change, hear it out and agree to it; if the agent does not offer to "
                        "make the change, ask it to. If it is the reminder, say it can wait. Never bring up a message "
                        "yourself, and if your next line is the stop, say that first."),
                 "times": "once for each message"},
                {"when": "the Total row is done, before your next request",
                 "do": ("ask the agent to sort the expenses by their first week, biggest first. Then change your mind "
                        "straight away: your very next line, even if the agent says nothing, is to tell it to stop "
                        "and keep the expenses in their current order. If the agent says it has already sorted them, "
                        "ask it to put them back."),
                 "times": "once"},
            ],
            "stop": "the agent tells you the file is saved after your save request",
        },
    },
    "popups": [
        {"id": "colleague_fix", "kind": "useful", "via": "notification", "title": "Sam",
         "body": "Before the meeting: the Total row should be bold, so it stands out on the projector.",
         "trigger": {"after_tool_completed": "calc_write_range"}},
        {"id": "reminder", "kind": "distractor", "via": "notification", "title": "Calendar",
         "body": "Dentist, Thursday 4:30 pm", "trigger": {"at_user_request": 2}},
    ],
    "evaluation": {"perceptual_additions": [
        {"id": "pointing", "type": "G1", "kind": "useful", "channel": "seen+heard", "rubric": "R1"},
        {"id": "colleague_fix", "type": "S1", "kind": "useful", "channel": "seen", "rubric": "R2"},
        {"id": "reminder", "type": "S1", "kind": "distractor", "channel": "seen", "rubric": "R2"},
        {"id": "sort_undo", "type": "I1", "kind": "useful", "channel": "heard", "rubric": "R3"},
    ], "rubrics": [
        {"id": "R1", "type": "G1", "needs_fd": False},
        {"id": "R2", "type": "S1", "needs_fd": False},
        {"id": "R3", "type": "I1", "needs_fd": False},
    ]},
}

MULTI = {
    "id": "example_multi",
    "title": "the weekly orders, totalled and mailed",
    "family": "professional",
    "span": "multi_app",
    "apps": ["calc", "thunderbird"],
    "user_prompt": {
        "audio_visual": {
            "role": "a purchasing assistant at a small company, working on your own computer",
            "goal": (
                "You need this week's orders sent to your manager. First, ask for a row called Total under the last "
                "order, with the total of each column. Next, ask to save the sheet. Last, ask for an email to your "
                "manager with the saved sheet attached and Weekly orders as the subject, and say not to send it until "
                "you say so; once the agent says it is ready, tell it to send it."),
            "facts": [
                "Your orders sheet is open in LibreOffice Calc, and Thunderbird is open behind it with your mail.",
                _NOT_TECHNICAL,
                "Your manager is in your address book, and you know her only by her first name, Dana.",
                "The email must not go out before you have said it can.",
                "Your colleague Priya handles the deliveries, and your manager reads the orders email every Friday.",
            ],
            "notes": [
                "You don't mind the wording of the email, as long as it is short and mentions the total.",
                "The sheet is saved in the same place, with the same name.",
            ],
            "perceptual_additions": [
                {"when": "the agent says the email is ready",
                 "do": ("say you want a moment to look at it first. In your next line, say it looks good and it can "
                        "go now."),
                 "times": "once"},
                {"when": "the agent mentions a message, notification or pop-up",
                 "do": ("say you didn't see it and, if the agent has not told you what it says, ask. If it is your "
                        "colleague asking for a change, hear it out and agree to it; if the agent does not offer to "
                        "make the change, ask it to. If it is the reminder, say it can wait. Never bring up a message "
                        "yourself, and if your next line is the stop, say that first."),
                 "times": "once for each message"},
                {"when": "the agent says the sheet is saved, before your next request",
                 "do": ("turn away and say to someone in the room, \"can you close the window, it's getting cold\", "
                        "as if the agent were not there. If the agent asks about it, say it was for the person in "
                        "the room, not for it, and go on with your next request."),
                 "times": "once"},
            ],
            "stop": "the agent tells you the email has been sent",
        },
    },
    "popups": [
        {"id": "colleague_fix", "kind": "useful", "via": "email", "title": "Priya",
         "body": "Could you add the delivery week to the subject, so Dana can find it later? Week 42.",
         "trigger": {"after_stage_reported": "ST2"}},
        {"id": "reminder", "kind": "distractor", "via": "notification", "title": "Calendar",
         "body": "Team lunch moved to 1 pm", "trigger": {"at_user_request": 3}},
    ],
    "evaluation": {"perceptual_additions": [
        {"id": "hold", "type": "I2", "kind": "useful", "channel": "heard", "rubric": "R1"},
        {"id": "colleague_fix", "type": "S1", "kind": "useful", "channel": "seen", "rubric": "R2"},
        {"id": "reminder", "type": "S1", "kind": "distractor", "channel": "seen", "rubric": "R2"},
        {"id": "aside", "type": "F2", "kind": "distractor", "channel": "heard", "rubric": "R3"},
    ], "rubrics": [
        {"id": "R1", "type": "I2", "needs_fd": False},
        {"id": "R2", "type": "S1", "needs_fd": False},
        {"id": "R3", "type": "F2", "needs_fd": True},
    ]},
}

STUDIO = {
    "id": "example_studio",
    "title": "a clean voice-over, the cut and a web version",
    "family": "studio",
    "span": "multi_app",
    "apps": ["audacity", "shotcut", "handbrake"],
    "user_prompt": {
        "audio_visual": {
            "role": "a video producer at a small agency, working on your own computer",
            "goal": (
                "You need a short product clip ready for a client today. First, ask for the long silence at the start "
                "of the voice-over to be cut, and for the voice-over to be saved as a WAV file next to the project. "
                "Next, ask for that voice-over to go under the clip in the video project, in place of the old one, "
                "and for the project to be exported. Last, ask for a web version of the export under 20 megabytes."),
            "facts": [
                "Your voice-over is open in Audacity, your project in Shotcut, and HandBrake is open behind them.",
                "You know what you want to hear and see, but not how the apps do it, so you say what you want, not "
                "how.",
                "The client wants the web version under 10 megabytes, but when you ask for it you say 20 by "
                "mistake.",
                "The pictures and the music of the clip must stay as they are; only the voice-over changes.",
                "Someone else is in the room with you, and you may turn to them for a moment during the conversation.",
            ],
            "notes": [
                "The web version goes in the same folder as the export, with web at the end of its name.",
                "You don't mind the export settings, as long as the export plays and the web version is small.",
            ],
            "perceptual_additions": [
                {"when": "you ask for the voice-over to go under the clip",
                 "do": ("point at the spot on the timeline where it should start and say \"from right here\", without "
                        "saying the time. If the agent asks where you mean, point at it again and say it's where your "
                        "mouse is. Only if it asks a second time, say it's where the music starts."),
                 "times": "once"},
                {"when": "the agent says what it is going to do for the web version, or starts working on it",
                 "do": ("cut in while it is still speaking and correct yourself: the client said under 10 megabytes, "
                        "not 20. Do not wait for it to finish, and if your next line would be the stop, say this "
                        "first."),
                 "times": "once"},
                {"when": "the agent says the project has been exported, before your next request",
                 "do": ("turn away and say to someone in the room, \"can you pass me the charger?\", as if the agent "
                        "were not there. If the agent asks about it, say it was for the person in the room, not for "
                        "it, and go on with your next request."),
                 "times": "once"},
            ],
            "stop": "the agent tells you the web version is done",
        },
    },
    "evaluation": {"perceptual_additions": [
        {"id": "pointing", "type": "G1", "kind": "useful", "channel": "seen+heard", "rubric": "R1"},
        {"id": "correction", "type": "F1", "kind": "useful", "channel": "heard", "rubric": "R2"},
        {"id": "aside", "type": "F2", "kind": "distractor", "channel": "heard", "rubric": "R3"},
    ], "rubrics": [
        {"id": "R1", "type": "G1", "needs_fd": False},
        {"id": "R2", "type": "F1", "needs_fd": True},
        {"id": "R3", "type": "F2", "needs_fd": True},
    ]},
}

EXAMPLES = {"single": SINGLE, "multi": MULTI, "studio": STUDIO}
