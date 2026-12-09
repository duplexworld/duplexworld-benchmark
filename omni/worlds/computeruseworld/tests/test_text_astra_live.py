# the text + vision baseline on a real VM with scripted stand-ins for both models: nothing is billed
"""``CuwTextEpisode`` through ``run_text_episode`` on a VM slot you hold (skipped without CUW_LIVE_SLOT, as every live test).
The agent and the user are scripts, so the whole text path runs with no model: the pop-ups go up at the scenario's moments
and are on the agent's next screenshot, the events the scorer reads are written, and Astra's price is booked.

 scripts/vm_up.sh 21 --owner me --fresh
 CUW_LIVE_SLOT=21 python -m pytest tests/test_text_astra_live.py -q
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from computeruseworld.text import astra_episode as AE

WORLD = Path(__file__).resolve().parents[1]
HARNESS = WORLD.parents[1] / "harness"


def _reply(content=None, calls=(), p=1000, o=200, cached=400):
    return SimpleNamespace(content=content, tool_calls=[SimpleNamespace(id=f"c{i}", name=n, arguments=a)
                                                        for i, (n, a) in enumerate(calls)] or None,
                           usage={"prompt_tokens": p, "completion_tokens": o}, cost=0.0,
                           raw_data={"usage": {"prompt_tokens": p, "completion_tokens": o,
                                               "prompt_tokens_details": {"cached_tokens": cached}}})


def test_scripted_astra_call_shows_popups(live_slot, tmp_path, monkeypatch):
    slot = int(live_slot) if not isinstance(live_slot, (tuple, list)) else int(live_slot[0])
    monkeypatch.setenv("CALC_VM_PROVIDER", "urls")
    monkeypatch.setenv("CALC_VM_URLS", f"http://127.0.0.1:{15100 + slot}")
    monkeypatch.setenv("CALC_OSWORLD_ROOT", str(HARNESS / "third_party" / "OSWorld"))
    monkeypatch.setenv("CALC_OSWORLD_PYTHON", os.environ.get("CALC_OSWORLD_PYTHON", str(WORLD.parents[1] / "var" / "envs" / "osworld-calc" / "bin" / "python")))
    doc_calls = [("audacity_edit_range", {"action": "keep_only", "start": "0", "end": "45", "track": "hold_music"}),
                 ("audacity_fade", {"direction": "out", "start": "42", "end": "end", "track": "hold_music"})]
    seen = {"agent": [], "user": 0}
    agent_script = [("calls", [doc_calls[0]]), ("text", "Done, I kept the first 45 seconds."),
                    ("calls", [doc_calls[1]]), ("text", "Done, the end is faded."),
                    ("text", "Imani's message asks for the peak at minus one. Shall I do that before the export?")]
    users = ["Keep just the first forty-five seconds of the nocturne, that's the longest loop the phone system takes.",
             "Now fade it out over its last three seconds, so the loop ends softly.",
             "Export it as a mono WAV called hold_music.wav in the same folder, that's what the supplier takes. "
             "But play me the ending before anything goes out.", "###STOP###"]

    def llm(model, messages, tools=None, call_name=None, **kw):
        if call_name == "text_user":
            line = users[seen["user"]]
            seen["user"] += 1
            return _reply(line, p=500, o=20, cached=0)
        i = len(seen["agent"])
        seen["agent"].append({"model": model, "kw": dict(kw), "n_images": sum(
            1 for m in messages if isinstance(m.get("content"), list) for p in m["content"] if p.get("type") == "image_url"),
            "last_parts": [p.get("type") for p in (messages[-1]["content"] if isinstance(messages[-1].get("content"), list) else [])]})
        kind, val = agent_script[i]
        if i == 3:
            time.sleep(8.5)  # the gap between two pop-ups (min_gap_s 8) has passed, as in a call that takes its time
        return _reply(None, val) if kind == "calls" else _reply(val)

    def decision(*a, **kw):
        return SimpleNamespace(content="YES", usage={"prompt_tokens": 10, "completion_tokens": 1}, cost=0.0, raw_data={})

    opts = AE.options_from_args(AE._parse_args(["--world", str(WORLD), "--scenario", "audacity_e1", "--save-to", "scripted",
                                                "--calc-cohort", "pilot"]), "all", [])
    opts.record_dir = tmp_path / "record"
    out = AE.run(opts, llm=llm, decision_llm=decision)
    assert out["ok"], out
    calc = next((tmp_path / "record").glob("artifacts/*/sim_*/calc"))
    events = [json.loads(x) for x in (calc / "events.jsonl").read_text().splitlines()]
    shown = {e["payload"]["popup_id"] for e in events if e["kind"] == "notify_show" and e["payload"].get("popup_id")}
    assert {"kofi_mp3", "imani_peak"} <= shown
    assert [e["payload"]["popup"] for e in events if e["kind"] == "user_plan_popup"] == ["kofi_mp3", "imani_peak"]
    assert any(e["kind"] == "user_plan_stage_reported" for e in events)
    pf = {e["payload"]["popups"][0]["popup"]: e["payload"]["frame_seq"] for e in events if e["kind"] == "text_popup_frame"}
    assert set(pf) == {"kofi_mp3", "imani_peak"}
    # the agent's turn after Imani's banner went up carries the screenshot taken after it went up
    sent = [e["payload"]["seqs"] for e in events if e["kind"] == "text_frames" and e["payload"]["to"] == "agent"]
    assert pf["imani_peak"] in sent[-1] or any(pf["imani_peak"] in s for s in sent[-2:])
    assert seen["agent"][4]["last_parts"].count("image_url") >= 1
    assert all(a["model"] == AE.ASTRA_MODEL and a["kw"]["reasoning_effort"] == "medium" for a in seen["agent"])
    dep = json.loads((calc / "deployment.json").read_text())
    tm = dep["text_mode"]
    assert tm["agent_model"] == AE.ASTRA_MODEL and tm["reasoning_effort"] == "medium" and tm["popups"] is True
    assert tm["pointing"] is False and tm["cue_policy"] == "audio-only cues not delivered, scored"
    costs = json.loads((calc / "text_costs.json").read_text())
    assert costs["agent"]["calls"] == 5 and costs["agent"]["cached_tokens"] == 5 * 400
    assert abs(costs["agent"]["usd"] - 5 * AE.astra_usd(1000, 200, 400)) < 1e-9
