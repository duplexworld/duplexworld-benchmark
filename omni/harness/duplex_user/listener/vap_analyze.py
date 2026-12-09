"""Analyse replay outputs: python -I vap_analyze.py -> summary.json + VAP_REPLAY_tables.txt"""
import glob, json, os, sys
import numpy as np
OUT = "var/runs/vap_replay"
THR = [round(x, 2) for x in np.arange(0.4, 0.801, 0.05)]
BCTHR = [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
CUES = ["p_now", "p_future"]


def active(segs, t):
    for s, e in segs:
        if s <= t < e: return True
    return False


def load(call):
    d = f"{OUT}/{call}"
    tr = json.load(open(d + "/events_truth.json"))
    cu = [json.loads(l) for l in open(d + "/cues.jsonl")]
    return tr, cu


def turn_ends(av, uv):
    out = []
    for i, (s, e) in enumerate(av):
        nxt = av[i + 1][0] if i + 1 < len(av) else 1e9
        user_after = any(us < e + 1.0 and ue > e for us, ue in uv)
        if nxt - e >= 1.0 or user_after:
            out.append(e)
    return out


def crossings(t, x, thr, refr=1.0):
    f = []; last = -1e9
    for i in range(1, len(x)):
        if x[i] >= thr and x[i - 1] < thr and t[i] - last >= refr:
            f.append(t[i]); last = t[i]
    return f


def main():
    calls = sorted(c for c in os.listdir(OUT) if os.path.isdir(OUT + "/" + c)); S = {"calls": calls}
    data = {c: load(c) for c in calls}
    # ---- turn end
    agg = {cue: {str(th): dict(hits=0, fires_mid=0, leads=[], rec_lag=0, lvl=0, rel=[]) for th in THR} for cue in CUES}
    n_te = 0; agent_speech_s = 0.0; mid_s = 0.0
    for c, (tr, cu) in data.items():
        av, uv = tr["agent_vad"], tr["user_vad"]
        te = turn_ends(av, uv); n_te += len(te)
        agent_speech_s += sum(e - s for s, e in av)
        t = np.array([r["t"] for r in cu])
        # mid-turn agent speech: agent active, not within 0.5s before a turn end
        mid = np.array([active(av, x) and not any(0 <= o - x <= 0.5 for o in te) for x in t])
        mid_s += mid.sum() / 12.5
        for cue in CUES:
            x = np.array([r[cue] for r in cu])
            for th in THR:
                a = agg[cue][str(th)]
                fires = crossings(t, x, th)
                for o in te:
                    w = [f for f in fires if o - 0.5 <= f <= o]
                    if w: a["hits"] += 1; a["leads"].append(o - w[0])
                    if any(o - 0.5 <= f <= o + 0.5 for f in fires): a["rec_lag"] += 1
                    if ((t >= o - 0.5) & (t <= o) & (x >= th)).any(): a["lvl"] += 1
                    near = [f - o for f in fires if o - 1.0 <= f <= o + 1.5]
                    if near: a["rel"].append(near[0])
                a["fires_mid"] += sum(1 for f in fires if active(av, f) and not any(0 <= o - f <= 0.5 for o in te))
    S["n_turn_ends"] = n_te; S["agent_speech_min"] = agent_speech_s / 60; S["mid_turn_speech_min"] = mid_s / 60
    S["turn_end"] = {}
    for cue in CUES:
        S["turn_end"][cue] = {}
        for th in THR:
            a = agg[cue][str(th)]
            prec = a["hits"] / (a["hits"] + a["fires_mid"]) if a["hits"] + a["fires_mid"] else None
            S["turn_end"][cue][str(th)] = dict(
                recall=a["hits"] / n_te if n_te else None, recall_pm0p5s=a["rec_lag"] / n_te if n_te else None,
                recall_level_0p5s_before=a["lvl"] / n_te if n_te else None,
                median_first_cross_rel_offset_s=float(np.median(a["rel"])) if a["rel"] else None, n_cross_within_m1_p1p5=len(a["rel"]),
                precision=prec, false_per_min=a["fires_mid"] / (mid_s / 60) if mid_s else None,
                median_lead_s=float(np.median(a["leads"])) if a["leads"] else None, hits=a["hits"], false_fires=a["fires_mid"])
    # ---- backchannel
    real = []  # (call, onset)
    real_vad = real_dec = 0
    for c, (tr, cu) in data.items():
        av, uv = tr["agent_vad"], tr["user_vad"]
        vb = [s for s, e in uv if e - s < 1.0 and active(av, s)]
        real_vad += len(vb)
        dec = [e["t"] for e in tr["events"] if e["kind"] == "user_line" and e.get("source") == "backchannel"]
        real_dec += len(dec)
    S["real_bc"] = dict(vad_short_user_in_agent_speech=real_vad, voiced_backchannel_lines=real_dec,
                        decisions_yes=sum(1 for c, (tr, cu) in data.items() for d in tr["user_decisions"] if d["kind"] == "backchannel_decision" and d["decision"]),
                        decisions_total=sum(1 for c, (tr, cu) in data.items() for d in tr["user_decisions"] if d["kind"] == "backchannel_decision"))
    S["bc"] = {}
    for th in BCTHR:
        fires_all = 0; cov_v = 0; cov_d = 0; nv = 0; nd = 0
        for c, (tr, cu) in data.items():
            av, uv = tr["agent_vad"], tr["user_vad"]
            t = np.array([r["t"] for r in cu]); x = np.array([r["p_bc_user"] for r in cu])
            fires = [f for f in crossings(t, x, th, refr=2.0) if active(av, f)]
            fires_all += len(fires)
            vb = [s for s, e in uv if e - s < 1.0 and active(av, s)]
            dec = [e["t"] for e in tr["events"] if e["kind"] == "user_line" and e.get("source") == "backchannel"]
            nv += len(vb); nd += len(dec)
            cov_v += sum(1 for o in vb if any(abs(f - o) <= 1.0 for f in fires))
            cov_d += sum(1 for o in dec if any(abs(f - o) <= 1.0 for f in fires))
        S["bc"][str(th)] = dict(fires_per_agent_speech_min=fires_all / S["agent_speech_min"], fires=fires_all,
                                covered_vad_bc=f"{cov_v}/{nv}", covered_voiced_bc=f"{cov_d}/{nd}")
    # ---- gaps and overlap
    gaps = []; both = 0.0; speech_u = 0.0; onsets_in_agent = 0; onsets = 0
    for c, (tr, cu) in data.items():
        av, uv = tr["agent_vad"], tr["user_vad"]
        for o in turn_ends(av, uv):
            nxt = [us for us, ue in uv if ue > o]
            # next user onset after offset - 1 s tolerance for overlap (negative gap)
            cand = [us for us, ue in uv if ue > o and us < o + 10]
            if cand:
                us = min(cand); gaps.append(us - o)
        for s, e in uv:
            onsets += 1
            if active(av, s): onsets_in_agent += 1
            speech_u += e - s
            for as_, ae in av:
                both += max(0.0, min(e, ae) - max(s, as_))
    g = np.array(gaps)
    S["gap_after_agent_stop"] = dict(n=len(g), median_s=float(np.median(g)) if len(g) else None,
        share_under_0p5s=float((g < 0.5).mean()) if len(g) else None, share_negative_overlap=float((g < 0).mean()) if len(g) else None,
        p10=float(np.percentile(g, 10)) if len(g) else None, p90=float(np.percentile(g, 90)) if len(g) else None)
    S["overlap"] = dict(user_speech_s=speech_u, overlap_s=both, share_of_user_speech=both / speech_u if speech_u else None,
                        share_of_agent_speech=both / (agent_speech_s) if agent_speech_s else None,
                        user_onsets=onsets, onsets_during_agent_speech=onsets_in_agent)
    # ---- cue distribution during mid-turn agent speech, and VAD agreement
    dist = {c: [] for c in CUES + ["p_bc_user"]}; agree = []; lagvals = []
    for c, (tr, cu) in data.items():
        av, uv = tr["agent_vad"], tr["user_vad"]; te = turn_ends(av, uv)
        for r in cu:
            if active(av, r["t"]) and not any(0 <= o - r["t"] <= 0.5 for o in te):
                for k in dist: dist[k].append(r[k])
        t = np.array([r["t"] for r in cu])
        ga = np.array([active(av, x) for x in t]); gu = np.array([active(uv, x) for x in t])
        va = np.array([r["vad_agent"] > 0.5 for r in cu]); vu = np.array([r["vad_user"] > 0.5 for r in cu])
        agree.append((float((ga == va).mean()), float((gu == vu).mean())))
    S["mid_turn_agent_speech_quantiles"] = {k: {q: float(np.percentile(v, q)) for q in (50, 90, 95, 99)} for k, v in dist.items() if v}
    S["vap_vad_vs_energy_vad_agreement"] = dict(agent=float(np.mean([a for a, _ in agree])), user=float(np.mean([b for _, b in agree])))
    # ---- cut-in: cue value just before real user interruptions (user onset during agent speech, speech >=1s)
    ci = []
    for c, (tr, cu) in data.items():
        av, uv = tr["agent_vad"], tr["user_vad"]
        t = np.array([r["t"] for r in cu]); pn = np.array([r["p_now"] for r in cu]); pf = np.array([r["p_future"] for r in cu])
        for s, e in uv:
            if active(av, s) and e - s >= 1.0:
                m = (t >= s - 0.5) & (t <= s)
                if m.any(): ci.append((float(pn[m].max()), float(pf[m].max())))
    S["user_interruptions_n"] = len(ci)
    if ci: S["user_interruptions_max_cue_0p5s_before_onset_median"] = dict(p_now=float(np.median([a for a, _ in ci])), p_future=float(np.median([b for _, b in ci])))
    S["per_call"] = {c: dict(audio_s=data[c][0]["audio_s"], frames=len(data[c][1]),
        step_ms_median=float(np.median([r["step_ms"] for r in data[c][1]])), agent_segments=len(data[c][0]["agent_vad"]),
        user_segments=len(data[c][0]["user_vad"]), turn_ends=len(turn_ends(data[c][0]["agent_vad"], data[c][0]["user_vad"]))) for c in calls}
    json.dump(S, open(OUT + "/summary.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in S.items() if k not in ("per_call",)}, indent=1)[:6000])

main()
