# tests of CuwScreenUser through the world's builder, every service faked
"""The user as the harness drives it: built by ``computeruseworld.user.build.build_user`` for a real scenario, then
ticked with fake views and a scripted model. Pointing at a located target, her own window switch, the pop-up
requests by trigger, the frames after an email, the stop and the records."""

import pytest
from cuw_user_kit import Driver, ScriptedDecision, ScriptedLine, action, ack, build_user, frame, reply

from tau2.orchestrator.calc_types import HarnessRequest
from tau2.user.user_simulator_base import STOP

from computeruseworld.user.regions import region_from_locate
from computeruseworld.user.screen_user import CHUNK_SIZE, CuwScreenUser

REQ1 = ("The agenda has Fenwick before the money, but in the deck the investment slide comes first. Can you swap the "
        "investment slide and the Fenwick slide, and save it?")
REQ2 = ("Next, this number here is out of date. Finance redid the figures after the price went up, and theirs are on "
        "the last slide. Can you fix it and save?")
OPENING = "Hi! Could you help me with my pitch deck?"
PM_REQ1 = ("Jonah's email this morning is about the new Larkspur clinic in Gresham. Tarnwick doesn't have that address "
           "yet, can you add it to our addresses on Tarnwick, from his email?")
PM_DONE = "The Gresham clinic address is added and saved on Tarnwick. "


def _calc_e1():   # the payback figure on slide 6 (the name is kept from the Calc days)
    reply_ = {"summary": "Sheet1!E1 at [600, 220, 80, 20].", "rect": [600, 220, 80, 20], "visible": True,
              "visible_rect": [600, 220, 80, 20], "aim": [640, 225]}
    return region_from_locate("pt:payback_figure", "impress", reply_)


def _first_speech(d, limit=200):
    return d.until(lambda t: t.chunk.contains_speech, limit=limit)


# == build




# == pointing










# == her own window switch




# == pop-ups










# == the stop






# == what the scorer reads
def _as_record(events):
    """The harness's events.jsonl rows (``CalcRuntime._emit_user_event``: kind, tick, t_mono, the rest as payload)."""
    out = []
    for e in events:
        e = dict(e)
        out.append({"kind": e.pop("kind"), "tick": e.pop("tick"), "t_mono": e.pop("t_mono"), "payload": e})
    return out






# == speech inserts: the quiet window after a pop-up (INT's port call: "Not now." just after the useful pop-up)




