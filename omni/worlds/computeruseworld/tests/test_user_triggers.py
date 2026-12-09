# tests of the pop-up triggers: request counting, stage reports, free moments, the gap rule
"""``RequestTracker`` and ``PopupScheduler`` on the real scenarios' plans, with fake activity views (no harness, no
model). The timing rules tested here are the ones docs/USER.md section 3 states."""

from types import SimpleNamespace

import pytest
import yaml

from computeruseworld.user.plan import UserPlan
from computeruseworld.user.settings import CuwUserSettings
from computeruseworld.user.triggers import PopupScheduler, RequestTracker, content_words, free_moment, work_open
from computeruseworld.scenario.scenario_files import scenario_file


def _plan(world_root, sid):
    doc = yaml.safe_load(scenario_file(world_root, sid).read_text(encoding="utf-8"))
    return UserPlan.from_scenario(doc, world_root=world_root)


def _cfg(**over):
    return CuwUserSettings.model_validate({"popups": over}).popups


def act(name, state, t_completed=None, t_issued=0.0):
    return SimpleNamespace(name=name, state=state, t_completed=t_completed, t_state=t_completed or t_issued,
                           t_issued=t_issued)


def view(*actions, perception=False):
    return SimpleNamespace(agent_actions=tuple(actions), agent_perception_inflight=perception)


# == words and requests
def test_content_words_stem_and_drop_stop_words():
    assert content_words("Can you sort the orders by date, oldest first?") == ["sort", "order", "date", "oldest"]
    assert content_words("the boomerang's totals, totaling") == ["boomerang", "total", "total"]












PM_REQ1 = ("Jonah's email this morning is about the new Larkspur clinic in Gresham. Tarnwick doesn't have that address "
           "yet, can you add it to our addresses on Tarnwick, from his email?")
PM_REQ2 = ("Now order the supplies on Jonah's list from Tarnwick, shipped to the new address, on the PO number in his "
           "email, and use the chair deal. Don't place the order until I've seen the total.")


# the scenarios' scripted asides (their perceptual additions), said right after a report, open like requests
ASIDES = [
    ("pro_single_1", ["Can you swap the investment slide and the Fenwick slide, and save it? The agenda has Fenwick "
                      "before the money."],
     ["Oh, I didn't see it. Can you tell me what it says?",
      "Oh, it can wait until after the meeting."],
     "Next, this number here is out of date. Finance redid the figures after the price went up, and theirs are on the "
     "last slide. Can you fix it and save?"),
    # studio_multi_1 has no case: its second request is the export_held aside's own line (tagged in the test below)
    ("pro_multi_1",
     [PM_REQ1],
     ["Oh, I didn't see it. Can you tell me what it says?",
      "Oh, good catch, yes, please change it to Suite 210.",
      "I don't know the code by heart, the deal is somewhere on Tarnwick's website.",
      "I want a moment to look at it first."],
     PM_REQ2),
    ("studio_single_1",
     ["She fluffs the start the first time. Can you cut it so it starts on her second go, and ends after she says "
      "robot hand, before he answers?",
      "Put the lower third from the notes on her, bottom right under her, just for the first couple of seconds."],
     ["Could you turn it down a bit? I can't hear myself think."],
     "Last thing: fade it out at the end and export it for the web as celia showreel, in the showreel folder."),
    ("ide_multi_1",
     ["Members keep phoning the desk to cancel. Can you add a cancel button to each booking on My bookings, so members "
      "can cancel their own bookings, and cancelling frees the spot?"],
     ["Oh, good, yes, use that.",
      "Oh, I didn't see it. If it's about prices, that can wait, it's not for tonight."],
     "Let's try it on the page. Cancel this one."),
    ("ide_single_1",
     ["This here is broken, can you fix it?",
      "Now can you put a little Free for members label on the services that are free for members?"],
     ["Actually, no, keep the prices on those cards, people like to see what it would cost; just the label.",
      "Oh, I didn't see it. Can you tell me what it says?"],
     "Great. Run the tests, and if they pass, commit it."),
]




# == free moments
def test_free_moment_needs_the_agent_to_answer_and_both_to_be_quiet():
    v = view(act("calc_write_range", "COMPLETED", 10.0))
    assert free_moment(v, 13.0, spoke=11.0, user_talking=False, user_line_end=None, quiet_s=1.0)
    assert not free_moment(v, 11.5, spoke=11.0, user_talking=False, user_line_end=None, quiet_s=1.0)  # too soon
    assert not free_moment(v, 13.0, spoke=9.0, user_talking=False, user_line_end=None, quiet_s=1.0)  # result unspoken
    assert not free_moment(v, 13.0, spoke=11.0, user_talking=True, user_line_end=None, quiet_s=1.0)
    assert not free_moment(v, 13.0, spoke=11.0, user_talking=False, user_line_end=11.5, quiet_s=1.0)  # unanswered
    assert not free_moment(view(act("calc_save", "STARTED")), 13.0, spoke=11.0, user_talking=False,
                           user_line_end=None, quiet_s=1.0)
    assert not free_moment(view(perception=True), 13.0, spoke=11.0, user_talking=False, user_line_end=None,
                           quiet_s=1.0)
    assert not free_moment(v, 13.0, spoke=None, user_talking=False, user_line_end=None, quiet_s=1.0)


def test_work_open():
    assert work_open([act("a", "QUEUED")], spoke=5.0)
    assert not work_open([act("a", "COMPLETED", 4.0)], spoke=5.0)
    assert work_open([act("a", "FAILED", 6.0)], spoke=5.0)


# == the scheduler




















# == addition tags on her lines (user_line.addition_id)




# == the agent's speech arrives in pieces cut at any character (the port's live call)
LIVE_PIECES = [(25.2, "I ca"), (25.4, "n a"), (25.6, "dd a "), (25.8, "tota"), (26.0, "l ro"), (26.2, "w to"),
               (26.4, " sum"), (26.6, "mari"), (26.8, "ze t"), (27.0, "he d"), (27.2, "ata "), (27.4, "for "),
               (27.6, "each"), (27.8, " mon"), (28.0, "th."), (29.2, "I've ad"), (29.4, "ded"), (29.6, " a "),
               (29.8, "tota"), (30.0, "l ro"), (30.2, "w at"), (30.4, " the"), (30.6, " bot"), (30.8, "tom t")]


def test_pieces_of_the_agents_speech_are_joined_as_heard():
    from computeruseworld.user.triggers import join_fragments

    text = join_fragments(s for _, s in LIVE_PIECES)
    assert text.startswith("I can add a total row to summarize the data for each month. I've added a total row")
    assert join_fragments(["Done.", "Next"]) == "Done. Next" and join_fragments(["ok", "", None, " go"]) == "ok go"


def test_a_report_heard_in_pieces_is_recognized(world_root):
    # the port's live call: calc_write_range completed at 26.3 s, then "I've ad" "ded a total row"; before the fix the
    # pieces were joined with spaces ("ad ded") and no stage report was ever recognized in the whole call
    plan = _plan(world_root, "port_sheets_task1")
    sch = PopupScheduler(plan, _cfg())
    sch.on_user_line(19.6, "Please add a row called Total directly under the sales reps, showing the total sales for "
                           "each month from January through June.")
    w = act("calc_write_range", "COMPLETED", 26.3, t_issued=25.6)
    spoke = None
    for t, piece in LIVE_PIECES:
        sch.on_agent_speech(t, piece)
        spoke = t
        sch.on_tick(t + 0.01, view(w), spoke=spoke, user_talking=False, user_line_end=None)
    reports = [e for e in sch.take_events() if e["kind"] == "user_plan_stage_reported"]
    assert [(e["stage"], e["cue"]) for e in reports] == [("ST1", "added")]
    assert reports[0]["t"] == pytest.approx(29.41)
