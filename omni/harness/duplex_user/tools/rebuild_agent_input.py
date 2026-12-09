# rebuild what Gemini received in the lab live calls made before the runtime recorded it
"""Rebuild ``room_16k`` and ``agent_input_16k`` for a lab live call recorded before UTC.

Plain version: during those calls the lab room (hum, typing, TV, colleague, sound events) was mixed into what Gemini
heard but never saved; the record kept only the user's clean voice. The room is deterministic: the same SoundScene
(seed, toggles, levels, voice model, all in the record's deployment.json) replayed over the record's own tick clock
gives the same sound. Two parts are not decided by the seed and are placed from the record instead: the live
colleague's lines (bank renders, placed at their recorded start) and the user's play_sound events.

The rebuild is accepted only if every room event it produces (id, start or end) matches the record's noise_cue event
within one tick (0.2 s), and no event is missing or extra. Otherwise nothing is written and the mismatch is printed.

 python harness/duplex_user/tools/rebuild_agent_input.py CALC_DIR [CALC_DIR...]

Writes beside the record (the record's own files are never edited): audio/room_16k_rebuilt.wav,
audio/agent_input_16k_rebuilt.wav and audio/agent_input_rebuilt.json (how, the proof).
"""
from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB / "sound"))
sys.path.insert(0, str(LAB / "sound" / "bystanders"))
import lab_sound as LS  # noqa: E402

TICK_S, SR = 0.2, 16000
N = int(TICK_S * SR)


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in open(p) if l.strip()]


def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p)) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.int32)


def write_wav(p: Path, x: np.ndarray) -> None:
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())


def rebuild_noises(calc: Path, world_root: Path | None = None) -> dict:
    """a call whose scenario carried planned ``noises`` (N1/N2 cues: the TV) but no lab room, made
 before the runtime recorded ``added_16k`` and ``agent_input_16k`` on every call. The NoisePlan is deterministic: the
 same files (sha256 checked), levels and times from the record's deployment.json, replayed over the record's own
 tick clock with the runtime's origin (the t0 of the first tick, ``_mix_noise``). Accepted only if every rebuilt
 start and end matches the recorded ``noise_cue`` event within one tick. Writes added_16k_rebuilt.wav and
 agent_input_16k_rebuilt.wav beside the record (never edits the record's files)."""
    sys.path.insert(0, str(LAB.parent / "src"))
    from tau2.desktop.noise_cues import NoisePlan  # noqa: E402

    dep = json.loads((calc / "deployment.json").read_text())
    cues = dep.get("noise_cues") or []
    if not cues:
        return {"call": str(calc), "ok": False, "why": "no noise_cues in deployment.json"}
    roots = [world_root] if world_root else [LAB.parent.parent / "worlds" / "computeruseworld", LAB.parent.parent / "worlds" / "computeruseworld_old"]
    root = next((r for r in roots if r and all((r / c["asset"]).is_file() for c in cues)), None)
    if root is None:
        return {"call": str(calc), "ok": False, "why": f"noise assets not found under {roots}"}
    ref = {float(c["ref_speech_dbfs"]) for c in cues}
    assert len(ref) == 1, ref
    plan = NoisePlan.from_doc({"noises": cues}, root, ref_speech_dbfs=ref.pop())
    for c, rec_c in zip(plan.cues, cues):  # the same level as the call (the sha256 already matched in from_doc)
        assert abs(c.rms_dbfs - float(rec_c["rms_dbfs"])) < 0.02, (c.id, c.rms_dbfs, rec_c["rms_dbfs"])
    rows = [r for r in jl(calc / "audio" / "audio_index.jsonl") if r["channel"] == "user_16k"]
    t0 = {r["tick"]: float(r["t_mono_start"]) for r in rows}
    last = max(t0)
    origin = t0[min(t0)]  # _mix_noise: _noise_origin = the t0 of the first tick it ran (every tick runs it)
    added = np.zeros(last * N, dtype=np.int32)
    got = []
    for k in range(min(t0), last + 1):
        local = t0[k] - origin - TICK_S
        if local < 0:
            continue
        pcm, evs = plan.window(local, N * 2)
        x = np.frombuffer(pcm, "<i2").astype(np.int32)
        added[(k - 1) * N:(k - 1) * N + len(x)] = x[:N]
        for ev in evs:
            got.append({"id": ev.get("id"), "phase": ev.get("phase"), "t_mono": origin + float(ev["t"]), "tick": k})
    rec = [e for e in jl(calc / "events.jsonl") if e["kind"] == "noise_cue"]
    want = [{"id": e["payload"].get("id"), "phase": e["payload"].get("phase"), "t_mono": float(e["t_mono"]), "tick": e["tick"]}
            for e in rec]
    key = lambda e: (e["id"], e["phase"])  # noqa: E731
    wm, gm = {key(e): e for e in want}, {key(e): e for e in got}
    missing, extra = sorted(set(wm) - set(gm)), sorted(set(gm) - set(wm))
    both = set(wm) & set(gm)
    off = [(k, round(gm[k]["t_mono"] - wm[k]["t_mono"], 4)) for k in both if abs(gm[k]["t_mono"] - wm[k]["t_mono"]) > TICK_S]
    worst = max((abs(gm[k]["t_mono"] - wm[k]["t_mono"]) for k in both), default=0.0)
    proof = {"recorded_events": len(want), "rebuilt_events": len(got), "matched": len(both) - len(off),
             "missing": missing, "extra": extra, "off_by_more_than_a_tick": off, "worst_time_diff_s": round(worst, 6),
             "pairs": {f"{k[0]}:{k[1]}": {"recorded": round(wm[k]["t_mono"], 4), "rebuilt": round(gm[k]["t_mono"], 4)}
                       for k in sorted(both)}}
    ok = bool(want) and not missing and not extra and not off
    out = {"call": str(calc), "ok": ok, "proof": proof}
    if not ok:
        return out
    user = read_wav(calc / "audio" / "user_16k.wav")
    n = max(len(user), len(added))
    u = np.zeros(n, np.int32); u[:len(user)] = user
    a = np.zeros(n, np.int32); a[:len(added)] = added
    write_wav(calc / "audio" / "added_16k_rebuilt.wav", a)
    write_wav(calc / "audio" / "agent_input_16k_rebuilt.wav", np.clip(u + a, -32768, 32767))
    note = {"what": "everything added to the agent's input (the scenario's planned noises: the TV) and the agent's input "
                    "(user voice plus added) as the agent received them, rebuilt offline",
            "how": ("NoisePlan from deployment.json noise_cues (files sha256 checked, levels checked against the recorded "
                    "rms_dbfs) replayed over audio_index.jsonl user_16k t_mono_start with origin = the first tick's t0, as "
                    "the runtime's _mix_noise; agent input = user_16k + added, clipped to 16 bits, as mix_pcm16"),
            "noise_cues": cues, "world_root": str(root), "origin_t_mono": origin, "proof": proof,
            "built_by": "harness/duplex_user/tools/rebuild_agent_input.py (noise path)"}
    (calc / "audio" / "agent_input_rebuilt.json").write_text(json.dumps(note, indent=1))
    return out


def rebuild(calc: Path) -> dict:
    dep = json.loads((calc / "deployment.json").read_text())
    ls = dep.get("lab_sound") or {}
    if not ls:
        if dep.get("noise_cues"):  # planned noises without the lab room (calc_m3 u5)
            return rebuild_noises(calc)
        return {"call": str(calc), "ok": False, "why": "no lab_sound and no noise_cues in deployment.json"}
    rows = [r for r in jl(calc / "audio" / "audio_index.jsonl") if r["channel"] == "user_16k"]
    t0 = {r["tick"]: float(r["t_mono_start"]) for r in rows}
    last = max(t0)
    rec = [e for e in jl(calc / "events.jsonl") if e["kind"] == "noise_cue"]
    bed = next((e for e in rec if e["payload"].get("sound_kind") == "room"), None)
    if bed is None:
        return {"call": str(calc), "ok": False, "why": "no room start in the record"}
    # the runtime's origin is the t0 of the first tick it mixed; its first window (local < 0) is skipped, and the room
    # starts at the first tick whose local time (t0 - origin - tick) is not negative. Pick the candidate tick that
    # reproduces the room's recorded start time exactly (that first window can fall one tick later by clock jitter).
    def bed_t(o: float) -> float | None:
        for k in range(bed["tick"] - 3, bed["tick"] + 1):
            if k in t0 and t0[k] - o - TICK_S >= 0:
                return None if k != bed["tick"] else o + round((t0[k] - o - TICK_S) * SR) / SR
        return None
    cands = [(abs(bt - float(bed["t_mono"])), t0[j]) for j in range(max(1, bed["tick"] - 3), bed["tick"])
             if (bt := bed_t(t0[j])) is not None]
    if not cands or min(cands)[0] > 1e-6:
        return {"call": str(calc), "ok": False, "why": f"no tick reproduces the room's start: {cands}"}
    origin = min(cands)[1]

    sc = LS.SoundScene(world=ls.get("world") or "computeruseworld", sounds=ls["sounds"], bystanders=ls["bystanders"],
                       live_bystander="off", seed=int(ls["seed"]), levels=ls.get("levels_db_under_speech"),
                       user_tts_model=ls.get("user_tts_model"))
    assert abs(sc.ref - float(ls["ref_speech_dbfs"])) < 1e-9, "voice reference level differs from the record"

    # parts not decided by the seed, from the record: live colleague lines and play_sound events
    placed, todo = [], {}
    # a start event is reported at the first window that mixed it (max(window start, sound start)), so a sound that
    # began inside an already-mixed window reads late; its end is exact (start + length), so place from the end
    ends = {e["payload"].get("id"): float(e["t_mono"]) - origin for e in rec if e["payload"].get("phase") == "end"}
    for e in rec:
        p = e["payload"]
        if p.get("phase") != "start":
            continue
        t_local = float(e["t_mono"]) - origin
        if p.get("sound_kind") == "live":
            if p.get("render") != "bank_render":
                return {"call": str(calc), "ok": False, "why": f"live line {p.get('id')} was synthesised live ({p.get('render')}): not reproducible"}
            n_next = int(str(p["id"]).rsplit(":", 1)[1])
            wav = LAB / "sound" / "bystanders" / "rendered" / sc.bank["world"] / p["voice"] / f"{p['line_id']}.wav"
            x = LS.load_pcm16_mono(wav)
            y = LS._to_level(LS.next_room(x, sc.seed + n_next, far=False), float(p["snr_db"]), ref=sc.ref)
            meta = {k: p.get(k) for k in ("source", "line_id", "text", "fact", "on_topic", "snr_db", "voice", "render", "tts_s")}
            start = int(round((ends[p["id"]] * SR) - len(y))) if p["id"] in ends else int(round(t_local * SR))
            seg = LS.Segment(p["id"], "live", start, y, meta)
            # added when the call added it: just before the window of the tick whose mix first played it
            todo.setdefault(e["tick"], []).append(lambda seg=seg: sc.add_live_segment(seg))
            placed.append({"id": p["id"], "kind": "live", "t_start_true": round(start / SR, 4), "added_at_tick": e["tick"]})
        elif p.get("sound_kind") == "event":
            lid = sc.preset["events"].get(p["sound"])
            dur = len(LS._to_level(LS.load_asset(sc.manifest[lid]), sc.levels["events"], ref=sc.ref)) / SR if lid else 0.0
            ts = (ends[p["id"]] - dur) if p["id"] in ends else t_local

            def _play(name=p["sound"], ts=ts, pid=p["id"]):
                r = sc.play_sound(name, ts)
                if "refused" in r:
                    raise RuntimeError(f"play_sound {name} ({pid}) at {ts:.2f}: {r}")
            todo.setdefault(e["tick"], []).append(_play)
            placed.append({"id": p["id"], "kind": "event", "t_start_true": round(ts, 4), "added_at_tick": e["tick"]})

    room = np.zeros(last * N, dtype=np.int32)
    got = []
    for k in range(bed["tick"], last + 1):
        local = t0[k] - origin - TICK_S
        for fn in todo.pop(k, []):
            fn()
        pcm, evs = sc.window(local, N * 2)
        x = np.frombuffer(pcm, "<i2").astype(np.int32)
        room[(k - 1) * N:(k - 1) * N + len(x)] = x[:N]
        for ev in evs:
            got.append({"id": ev.get("id"), "phase": ev.get("phase"), "t_mono": origin + float(ev["t"]), "tick": k})

    # the proof: the same events, at the same times within one tick, none missing, none extra
    want = [{"id": e["payload"].get("id"), "phase": e["payload"].get("phase"), "t_mono": float(e["t_mono"]), "tick": e["tick"]}
            for e in rec]
    # TV line ids repeat when the programme loops, so pair the n-th occurrence of each (id, phase), in time order
    def occ(evs):
        seen, out = {}, {}
        for e in sorted(evs, key=lambda e: e["t_mono"]):
            k = (e["id"], e["phase"]); i = seen.get(k, 0); seen[k] = i + 1
            out[(k[0], k[1], i)] = e
        return out
    wm, gm = occ(want), occ(got)
    missing = sorted(set(wm) - set(gm)); extra = sorted(set(gm) - set(wm))
    both = set(wm) & set(gm)
    off = [(k, round(gm[k]["t_mono"] - wm[k]["t_mono"], 4)) for k in both if abs(gm[k]["t_mono"] - wm[k]["t_mono"]) > TICK_S]
    worst = max((abs(gm[k]["t_mono"] - wm[k]["t_mono"]) for k in both), default=0.0)
    proof = {"recorded_events": len(want), "rebuilt_events": len(got), "matched": len(both) - len(off),
             "missing": missing, "extra": extra, "off_by_more_than_a_tick": off, "worst_time_diff_s": round(worst, 6)}
    ok = not missing and not extra and not off
    out = {"call": str(calc), "ok": ok, "proof": proof}
    if not ok:
        return out

    user = read_wav(calc / "audio" / "user_16k.wav")
    n = max(len(user), len(room))
    u = np.zeros(n, np.int32); u[:len(user)] = user
    r = np.zeros(n, np.int32); r[:len(room)] = room
    agent_in = np.clip(u + r, -32768, 32767)  # the runtime's mix_pcm16: user + room, rounded, clipped to 16 bits
    write_wav(calc / "audio" / "room_16k_rebuilt.wav", r)
    write_wav(calc / "audio" / "agent_input_16k_rebuilt.wav", agent_in)
    note = {"what": "the room and the agent's input (user voice plus room) as Gemini received them, rebuilt offline",
            "how": ("SoundScene from deployment.json lab_sound (seed, toggles, levels, user_tts_model) replayed over the "
                    "record's own tick clock (audio_index.jsonl user_16k t_mono_start; origin = the t0 of the tick before "
                    "the room's start event); live colleague lines (bank renders) and play_sound events placed so they end at their recorded end, "
                    "each added at the tick the call first mixed it (so a sound the call joined late is cut the same way); agent input = user_16k + room, clipped to 16 bits, as "
                    "the runtime's mix_pcm16"),
            "scene": {k: ls.get(k) for k in ("sounds", "bystanders", "live_bystander", "seed", "levels_db_under_speech",
                                             "ref_speech_dbfs", "user_tts_model")},
            "origin_t_mono": origin, "placed_from_record": placed, "proof": proof,
            "built_by": "harness/duplex_user/tools/rebuild_agent_input.py"}
    (calc / "audio" / "agent_input_rebuilt.json").write_text(json.dumps(note, indent=1))
    return out


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print(json.dumps(rebuild(Path(a)), indent=None)[:1500])
