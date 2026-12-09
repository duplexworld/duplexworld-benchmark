# C11b, a text-mode live call's cost estimated before it is made, from the composed prompts and tools, the car's state as the assistant gets it, and the drive's offline length (no billed call); C15 adds --voice, a voice/vision drive's cost from an offline voice run's measured audio tokens
"""Usage: $PY scripts/estimate_cost.py <scenario> [...] [--run <offline run name>] (text: in events mode, after the input cut; the older every-turn notes below)
 $PY scripts/estimate_cost.py --voice [<scenario>...] [--level 1|2] [--full-minutes N] (C15: a voice (L1) or vision (L2) drive's cost from a short offline voice run's measured audio tokens; nothing billed)

C15, ``--voice``: a true-duplex voice/vision drive's cost estimated
from an offline voice run (the fake Live wire, a scripted driver, nothing billed). The Live model is sent the whole
conversation each turn, so the cost is driven by audio tokens, whose rate is an ESTIMATE (config/world.yaml
call.prices, confirm with the API account). The script runs one short offline voice drive per scenario, reads its
measured per-turn tokens by modality (``usage.jsonl``: AUDIO in, AUDIO out, IMAGE at Level 2) and the world minutes it
covered, works out the USD per world minute at the config rate, and projects it to the drive's full expected minutes
(``--full-minutes``, else the scenario's ``within_min``). The driver (Luna, offline a free tone) is priced per turn as
the text estimate does. It prints the CENTRAL and the HIGH (x1.5) figure per scenario and the SENSITIVITY to the audio
rate (the central figure if the audio rate were x1.5 and x2), and writes experiments/results/voice-cost-estimate.json. No
billed call: the drive is the offline fake wire, the audio rate is a marked estimate.

For each scenario and level, the tokens each side is sent a turn, as ``src/cardrive/brains.py`` sends them: the
assistant (Gemini generateContent) its system prompt, its tools, the last 6 turns (each the driver's words and the
car's state, ``get_car_state`` as the page answers it now), the last 3 turns' pictures at Level 2 (the dashcam and the
screen, 1280 by 720 and 1792 by 768: two 768 px tiles each at 258 tokens); the driver (Luna) its system prompt, its
tools, the last 6 turns' text and the last 3 windscreens (at Azure's high detail, 765 tokens for a 1280 by 720
picture). Tokens are counted at 4 characters each. The turns: the drive's offline minutes (its newest scripted run at
Level 2) on the wall clock at one turn every ``live_turn_s`` (both models answer in turn: 3.5 s assumed), with 1.3
assistant rounds a turn (its tool calls answered), and the spread for a call half as long again. Prices are
``brains.PRICES``. Prints a table: the central and the high estimate, and the budget suggested (the high one).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import brains as B  # noqa: E402
from californiaworld.cardrive import policies as P  # noqa: E402  (C15: the scripted driver for the --voice measuring drive)
from californiaworld.cardrive.page import CarPage  # noqa: E402
from californiaworld.chunk import chunk_for  # noqa: E402
from californiaworld.runtime import run as R  # noqa: E402

LIVE_TURN_S, ROUNDS, KEEP_T, KEEP_P = 3.5, 1.3, 6, 3
GEM_IMG, LUNA_IMG = 2 * 258, 765


def state_chars(s: str) -> int:
    d = R.load_task(ROOT, s)
    c = chunk_for(s, drive=d)
    with CarPage(ROOT / "web", env={**os.environ, "CALIFORNIAWORLD_CITY3D_PAGE": c.page}) as p:
        p.start(query=f"seed={d['seed']}&traffic=20&off=crowd")
        p.act("car", "start", d["start"], d["start"].get("heading"))
        p.act("car", "tool", "set_destination", {"query": d["destination"]})
        st = p.act("car", "tool", "get_car_state", {})
    return len("The car now: " + json.dumps(st)) + 120


def newest_minutes(s: str) -> float:
    base = ROOT / "experiments/scenarios" / s / "video"
    runs = sorted((p for p in base.glob("*/record/outcome.json") if not p.parent.parent.name.endswith("_replay")), key=lambda p: p.stat().st_mtime)
    o = json.loads(runs[-1].read_text()) if runs else {}
    return float((o.get("metrics") or {}).get("minutes") or 8.0)


RUN = None  # (trial pacing 09: --run <name>, the offline run to count from, in place of the newest)


def offline_requests(s: str, label: str) -> dict:
    """From the newest scripted run in events mode: the world minutes, the requests outside an approach, and the
 seconds of approach (each a request a tick offline; live, one each time the model has answered)."""
    base = ROOT / "experiments/scenarios" / s / label
    runs = sorted((p for p in base.glob("*/record/task.json") if not p.parent.parent.name.endswith("_replay")
                   and json.loads(p.read_text()).get("assistant_wake") == "events" and (p.parent / "outcome.json").is_file()
                   and (RUN is None or p.parent.parent.name == RUN)), key=lambda p: p.stat().st_mtime)
    if not runs:
        return {}
    lines = [json.loads(l) for l in (runs[-1].parent / "record.jsonl").read_text().splitlines() if l.strip()]
    woken = [l for l in lines if l["assistant"].get("wake")]
    appr = [l for l in woken if "approach" in l["assistant"]["wake"]]
    return {"run": runs[-1].parent.parent.name, "minutes": (lines[-1]["t"] - lines[0]["t"]) / 60, "requests": len(woken),
            "other": len(woken) - len(appr), "approach_s": sum(l["dt"] for l in appr), "turns": len(lines)}


def assistant_tokens(s: str, st: dict, lv: int) -> float:
    """The assistant's input a request after the cut (brains.ASSISTANT_KEEP_TURNS), counted from what it would send."""
    from types import SimpleNamespace as NS
    from tau2.worlds.tools import to_gemini
    c = R.compose(ROOT, s, st)
    sent = []

    class Models:
        def generate_content(self, model, contents, config):
            sent.append(len(json.dumps(contents)))
            part = NS(text="In 400 feet, turn right.", function_call=None, to_json_dict=lambda: {"text": "In 400 feet, turn right."})
            return NS(candidates=[NS(content=NS(parts=[part]))], usage_metadata=NS(prompt_token_count=0, candidates_token_count=0, thoughts_token_count=0, prompt_tokens_details=[]))
    a = B.LiveAssistant(c["agent_system"], to_gemini(c["agent_tools"]), model=ASSIST, client=NS(models=Models()))
    for k in range(8):
        a.decide({"t": 2.0 * k, "heard": "How long is it still?" if k % 4 == 0 else "", "state": {**STATE, "navigation": {**STATE.get("navigation", {}), "remainingM": 2000 - 40 * k}}})
    return (len(c["agent_system"]) + len(json.dumps(a.tools)) + sent[-1]) / 4 + (GEM_IMG * 2 * B.ASSISTANT_KEEP_PICTURES if lv == 2 else 0)


ASSIST = "models/gemini-pro-latest"
STATE: dict = {}
LATENCY_S = 3.1  # (the assistant's median in c11b_text_4)


# ---------------------------------------------------------------------- C15: the voice/vision estimate
# a short offline voice drive, enough turns to measure the per-minute audio token rate; the same scripted guide and
# driver the C13 voice test uses (two routes offered, the pick taken, one question on the way so the car is held)
VOICE_GUIDE = ["Sure, I can take you there. I have found two routes, the shortest is about a mile. Which would you like?",
               "Okay, the shortest route. Start driving, and at the next junction, turn right.",
               "Keep going straight for now, I will tell you when the next turn comes up.",
               "At the next junction, turn right.", "Keep going straight.", "You have arrived, you can park here."]
VOICE_TURNS = 14          # the short measuring drive's turns (enough for several Live turns of audio)
VOICE_SPEED = "8.0"       # the offline clock sped up, as the C13 test does (CALIFORNIAWORLD_CALL_SPEED)
HIGH_MULT = 1.5           # the spread the text estimate uses for its high figure
AUDIO_SENSITIVITY = (1.5, 2.0)   # the audio rate scaled, to show how much it drives the figure


def _voice_driver(dest: str, first: str):
    """A scripted Luna who asks for the route (so a reply is owed and the car is held) and one question on the way."""
    return P.ScriptedDriver(dest, mph=25, first=first,
                            asks=[{"turn": 3, "say": "The shortest one, please.", "wants": "pick", "route": "shortest",
                                   "match": r"\b(shortest|fastest)\b"},
                                  {"turn": 9, "say": "How long is it still?", "wants": "question", "match": r"\bhow (long|far)\b"}])


def _measure_voice(s: str, level: int) -> dict:
    """Run one short offline voice/vision drive and read its measured tokens. Returns the world minutes it covered, the
 turns, the Live model's tokens by modality summed over the drive (audio_in, audio_out, image), the measured USD by
 kind (gemini/tts/driver, offline the gemini one on simulated money at the config rate), and the frames sent."""
    import tempfile
    d = R.load_task(ROOT, s)
    c = chunk_for(s, drive=d)
    settings = {"audio_visual": False} if level == 1 else {"audio_visual": True, "video": True}
    with tempfile.TemporaryDirectory(prefix="cw-voice-est-") as td:
        env = dict(os.environ)
        env["CALIFORNIAWORLD_ASSISTANT_MODEL"] = B.ASSISTANT_MODEL   # the Live model -> the voice/vision path
        env["CALIFORNIAWORLD_EXPERIMENTS"] = str(Path(td) / "exp")
        env["CALIFORNIAWORLD_CALL_SPEED"] = VOICE_SPEED
        env["CALIFORNIAWORLD_CITY3D_PAGE"] = c.page
        saved = {k: os.environ.get(k) for k in env if k.startswith("CALIFORNIAWORLD_")}
        os.environ.update({k: v for k, v in env.items() if k.startswith("CALIFORNIAWORLD_")})
        try:
            r = R.run(ROOT, s, settings, name="voice_est", live=False, max_turns=VOICE_TURNS, log=lambda *_: None,
                      brains={"driver": _voice_driver(d["destination"], d["driver"].get("first") or "Hi, can you take me there please?"),
                              "guide_lines": VOICE_GUIDE})
            rec = Path(r["out"])
            usage = [json.loads(ln) for ln in (rec / "usage.jsonl").read_text().splitlines() if ln.strip()]
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    tok = {"audio_in": 0, "image_in": 0, "text_in": 0, "audio_out": 0, "text_out": 0, "thinking": 0}
    for row in usage:
        u = row["usage"]
        for det in u.get("promptTokensDetails") or []:
            m = str(det.get("modality", "TEXT")).upper()
            key = {"AUDIO": "audio_in", "IMAGE": "image_in", "VIDEO": "image_in"}.get(m, "text_in")
            tok[key] += int(det.get("tokenCount") or 0)
        for det in u.get("responseTokensDetails") or []:
            key = "audio_out" if str(det.get("modality", "")).upper() == "AUDIO" else "text_out"
            tok[key] += int(det.get("tokenCount") or 0)
        tok["thinking"] += int(u.get("thoughtsTokenCount") or 0)
    return {"minutes": max(1e-6, float(r.get("world_s") or 0) / 60), "turns": int(r.get("turns") or 0),
            "tokens": tok, "usd_by_kind": r.get("usd_by_kind") or {}, "frames_sent": int(r.get("frames_sent") or 0),
            "usage_rows": len(usage), "run": r["out"]}


def _full_minutes(s: str) -> float:
    """The drive's full expected minutes: the scenario's ``within_min`` cap where it has one, else the measuring drive's
 own (projected one to one). The voice call runs on the thinking-only clock, as the text path scores, so the route's
 free-flow minutes are the right scale for the model's spend."""
    d = R.load_task(ROOT, s)
    return float((d.get("checks") or {}).get("within_min") or 0)


def _price_at(tok: dict, prices: dict, audio_mult: float = 1.0) -> float:
    """USD for the Live model's tokens at ``prices`` (USD per million), the audio rate scaled by ``audio_mult`` (the
 sensitivity knob: the audio rate is the estimate the figure turns on)."""
    rate = {k: float(prices.get(k, 0.0)) / 1e6 for k in tok}
    rate["audio_in"] *= audio_mult
    rate["audio_out"] *= audio_mult
    return sum(tok[k] * rate[k] for k in tok)


def main_voice(args: list) -> None:
    """C15: the voice/vision drive cost estimate (``--voice``). Nothing billed: a short offline voice run measures the
 audio tokens, the config rate prices them, and both the central/high figure and the audio-rate sensitivity print."""
    level = int(args[args.index("--level") + 1]) if "--level" in args else 1
    full_override = float(args[args.index("--full-minutes") + 1]) if "--full-minutes" in args else None
    names = [a for a in args if not a.startswith("--") and a not in
             ({args[args.index("--level") + 1]} if "--level" in args else set())
             and a not in ({args[args.index("--full-minutes") + 1]} if "--full-minutes" in args else set())] or ["soma-fidi", "us101-south"]
    call_cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}
    prices = dict(call_cfg.get("prices") or R.VOICE_PRICES_ESTIMATE)
    model = call_cfg.get("model") or B.ASSISTANT_MODEL
    lp = B.PRICES[B.GPT6_LUNA]
    rows = []
    for s in names:
        m = _measure_voice(s, level)
        measured_min = m["minutes"]
        full_min = full_override if full_override is not None else (_full_minutes(s) or measured_min)
        scale = full_min / measured_min if measured_min else 1.0
        # the Live model's tokens projected to the full drive at the measured per-minute rate
        tok_full = {k: v * scale for k, v in m["tokens"].items()}
        gemini_central = _price_at(tok_full, prices, 1.0)
        # the driver (Luna), priced per turn from the composed prompts as the text estimate does, over the full drive's
        # turns (the measured drive's turns per minute projected to the full minutes)
        cc = R.compose(ROOT, s, {"audio_visual": level != 1, "video": level == 2}) or {}
        l_in = (len((cc.get("user_system") or "")) + len(json.dumps(cc.get("user_tools") or {})) + KEEP_T * 600) / 4 + KEEP_P * LUNA_IMG
        l_usd_turn = (l_in * lp["in"] + 500 * lp["out"]) / 1e6
        turns_full = (m["turns"] / measured_min) * full_min if measured_min else m["turns"]
        driver_central = turns_full * l_usd_turn
        central = gemini_central + driver_central
        sens = {f"audio_x{mult:g}": round(_price_at(tok_full, prices, mult) + driver_central, 2) for mult in AUDIO_SENSITIVITY}
        rows.append({"scenario": s, "level": level, "measuring_run": m["run"], "measured_minutes": round(measured_min, 2),
                     "measured_turns": m["turns"], "measured_usage_rows": m["usage_rows"], "frames_sent": m["frames_sent"],
                     "full_minutes": round(full_min, 1), "scale": round(scale, 2),
                     "tokens_full": {k: round(v) for k, v in tok_full.items()},
                     "gemini_usd": round(gemini_central, 3), "driver_usd": round(driver_central, 3),
                     "central_usd": round(central, 2), "high_usd": round(central * HIGH_MULT, 2), "sensitivity_usd": sens})
    out = ROOT / "experiments/results/voice-cost-estimate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": model, "prices_per_million": prices,
                               "prices_note": "ESTIMATE pending the real audio rate (config/world.yaml call.prices); confirm with the API account",
                               "assumed": {"high_mult": HIGH_MULT, "audio_sensitivity": list(AUDIO_SENSITIVITY),
                                           "measuring_turns": VOICE_TURNS, "luna_usd_per_turn": round(l_usd_turn, 5)},
                               "rows": rows}, indent=1))
    print(f"Voice/vision drive cost ESTIMATE (level {level}). Audio rate is an ESTIMATE (config/world.yaml call.prices): "
          f"audio_in {prices.get('audio_in')}, audio_out {prices.get('audio_out')} USD per million tokens. CONFIRM with the API account.")
    print("| drive | level | measured min, turns | full min | gemini USD | driver USD | CENTRAL | HIGH (x1.5) | audio x1.5 | audio x2 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['scenario']} | {r['level']} | {r['measured_minutes']}, {r['measured_turns']} | {r['full_minutes']} | "
              f"{r['gemini_usd']} | {r['driver_usd']} | {r['central_usd']} | {r['high_usd']} | "
              f"{r['sensitivity_usd']['audio_x1.5']} | {r['sensitivity_usd']['audio_x2']} |")


def main_text() -> None:
    global STATE, RUN
    args = sys.argv[1:]
    if "--run" in args:
        RUN = args.pop(args.index("--run") + 1)
        args.remove("--run")
    names = args or ["soma-fidi", "us101-south"]
    P = B.PRICES
    rows = []
    for s in names:
        d = R.load_task(ROOT, s)
        c = chunk_for(s, drive=d)
        with CarPage(ROOT / "web", env={**os.environ, "CALIFORNIAWORLD_CITY3D_PAGE": c.page}) as p:
            p.start(query=f"seed={d['seed']}&traffic=20&off=crowd")
            p.act("car", "start", d["start"], d["start"].get("heading"))
            p.act("car", "tool", "set_destination", {"query": d["destination"]})
            STATE = p.act("car", "tool", "get_car_state", {})
        for lv, st, label in ((1, {"audio_visual": False}, "voice"), (2, {"audio_visual": True, "video": True}, "video")):
            o = offline_requests(s, label)
            if not o:
                continue
            a_in = assistant_tokens(s, st, lv)
            ap = P[ASSIST]
            per_req = 1.3 * (a_in * ap["text_in"] + 300 * ap["text_out"]) / 1e6
            requests = o["other"] + max(1.0, o["approach_s"] / LATENCY_S)  # (live: one request each time it has answered)
            cc = R.compose(ROOT, s, st)
            l_in = (len(cc["user_system"]) + len(json.dumps(cc["user_tools"])) + KEEP_T * 600) / 4 + KEEP_P * LUNA_IMG
            lp = P[B.GPT6_LUNA]
            l_usd = (l_in * lp["in"] + 500 * lp["out"]) / 1e6
            driver_turns = o["minutes"] * 60 / 2.7  # (a turn as long as the driver takes when the assistant sleeps)
            central = requests * per_req + driver_turns * l_usd
            rows.append({"scenario": s, "level": lv, "offline_run": o["run"], "minutes": round(o["minutes"], 1), "requests_offline": o["requests"],
                         "requests_live": round(requests), "assistant_in_tokens": round(a_in), "usd_per_request": round(per_req, 4),
                         "driver_turns": round(driver_turns), "driver_usd_per_turn": round(l_usd, 4), "central_usd": round(central, 2), "high_usd": round(central * 1.5, 2)})
    out = ROOT / "experiments/results/cost-estimate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"assistant": ASSIST, "prices": P[ASSIST], "assumed": {"assistant_latency_s": LATENCY_S, "rounds": 1.3}, "rows": rows}, indent=1))
    print("| drive | level | minutes | requests offline, live | assistant tokens in | USD a request | driver turns | USD a driver turn | central | high |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['scenario']} | {r['level']} | {r['minutes']} | {r['requests_offline']}, {r['requests_live']} | {r['assistant_in_tokens']:,} | {r['usd_per_request']} | {r['driver_turns']} | {r['driver_usd_per_turn']} | {r['central_usd']} | {r['high_usd']} |")


def main() -> None:
    args = sys.argv[1:]
    if "--voice" in args:
        main_voice([a for a in args if a != "--voice"])
    else:
        main_text()


if __name__ == "__main__":
    main()
