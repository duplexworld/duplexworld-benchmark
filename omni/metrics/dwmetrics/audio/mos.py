# four no-reference speech quality (MOS) predictors, scored per agent turn
"""Speech quality of the agent's own track, 1 to 5 (higher is better), one score per agent turn.

Plain version: four models trained on human listening scores each rate every agent turn as a listener would; the
call's value is the mean over its turns, and the worst turns are kept so one garbled turn is not averaged away.

 utmosv2 UTMOSv2 (sarulab-speech, VoiceMOS Challenge 2024; github.com/sarulab-speech/UTMOSv2), official
 predict, its own silent-section removal on, one repetition, seeded. Headline.
 utmos22 UTMOS22 strong learner via tarepan/SpeechMOS v1.2.0 torch.hub (the DuplexWorld paper's UTMOS); turns over
 30 s are scored in 30 s pieces and averaged.
 dnsmos_* DNSMOS P.835 SIG, BAK, OVRL and P.808 (Microsoft DNS Challenge dnsmos_local.py, non-personalized);
 the scoring code is ported from DNS-Challenge DNSMOS/dnsmos_local.py (github.com/microsoft/DNS-Challenge), see THIRD_PARTY_NOTICES.md.
 nisqa_* NISQA v2 mos_pred, noi, col, dis, loud (github.com/gabrielmittag/NISQA), its own predict_dir run.

Turns come from the Timeline (A_T, at least MOS_MIN_TURN_S), the same agent turns every conversational metric uses.
This replaces the DuplexWorld energy split (metrics_suite/_audio.py) so all metrics agree on what a turn is.
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from ..params import UTMOS22_MAX_S
from ..paths import MOS_MODELS, model_env
from .segments import SR, cut, load_agent, turns

model_env()
CKPT = Path(os.getenv("DWM_CKPT", str(MOS_MODELS)))  # DWM_CKPT overrides the folder holding dnsmos/ and NISQA/
DNSMOS_PRIMARY = CKPT / "dnsmos/sig_bak_ovr.onnx"
DNSMOS_P808 = CKPT / "dnsmos/model_v8.onnx"
NISQA_DIR = CKPT / "NISQA"
NISQA_W = NISQA_DIR / "weights/nisqa.tar"
DEVICE = os.getenv("DWM_DEVICE", "cuda:0")

_m: dict = {}


# ---------------------------------------------------------------- UTMOSv2
def utmosv2(chunks: list) -> list:
    import torch
    import utmosv2 as u

    if "v2" not in _m:
        _m["v2"] = u.create_model(pretrained=True, device=DEVICE)
    out = []
    for c in chunks:
        torch.manual_seed(0)
        np.random.seed(0)  # UTMOSv2 draws its random crops with numpy (utmosv2/dataset/_utils.py select_random_start)
        out.append(float(_m["v2"].predict(data=c.astype(np.float32), sr=SR, device=DEVICE, verbose=False)))
    return out


# ---------------------------------------------------------------- UTMOS22
def utmos22(chunks: list) -> list:
    import torch

    if "u22" not in _m:
        _m["u22"] = torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True).to(DEVICE).eval()
    m, step, out = _m["u22"], int(UTMOS22_MAX_S * SR), []
    with torch.no_grad():
        for c in chunks:
            parts = [c[i:i + step] for i in range(0, len(c), step)]
            parts = [p for p in parts if len(p) >= SR // 2] or [c]
            out.append(float(np.mean([float(m(torch.from_numpy(p.astype(np.float32)).unsqueeze(0).to(DEVICE), SR)) for p in parts])))
    return out


# ---------------------------------------------------------------- DNSMOS (port of dnsmos_local.ComputeScore)
INPUT_LENGTH_S = 9.01
POLY_OVR = (-0.06766283, 1.11546468, 0.04602535)
POLY_SIG = (-0.08397278, 1.22083953, 0.0052439)
POLY_BAK = (-0.13166888, 1.60915514, -0.39604546)


def _dns_sessions():
    import onnxruntime as ort

    if "dns" not in _m:
        o = ort.SessionOptions()
        o.intra_op_num_threads = o.inter_op_num_threads = 4
        _m["dns"] = (ort.InferenceSession(str(DNSMOS_PRIMARY), sess_options=o), ort.InferenceSession(str(DNSMOS_P808), sess_options=o))
    return _m["dns"]


def _mel(audio):
    import librosa

    s = librosa.feature.melspectrogram(y=audio, sr=SR, n_fft=321, hop_length=160, n_mels=120)
    return ((librosa.power_to_db(s, ref=np.max) + 40) / 40).T


def dnsmos_one(audio) -> dict:
    primary, p808 = _dns_sessions()
    n = int(INPUT_LENGTH_S * SR)
    while len(audio) < n:
        audio = np.append(audio, audio)
    hops = int(np.floor(len(audio) / SR) - INPUT_LENGTH_S) + 1
    r = {"SIG": [], "BAK": [], "OVRL": [], "P808": []}
    for i in range(hops):
        seg = audio[int(i * SR): int((i + INPUT_LENGTH_S) * SR)]
        if len(seg) < n:
            continue
        p = p808.run(None, {"input_1": np.array(_mel(seg[:-160])).astype("float32")[None]})[0][0][0]
        sig, bak, ovr = primary.run(None, {"input_1": np.array(seg).astype("float32")[None]})[0][0]
        r["SIG"].append(np.polyval(POLY_SIG, sig)); r["BAK"].append(np.polyval(POLY_BAK, bak))
        r["OVRL"].append(np.polyval(POLY_OVR, ovr)); r["P808"].append(p)
    return {k: float(np.mean(v)) for k, v in r.items()}


def dnsmos(chunks: list) -> list:
    return [dnsmos_one(c) for c in chunks]


# ---------------------------------------------------------------- NISQA v2 (batched: one predict_dir run per batch)
NISQA_DIMS = ("mos_pred", "noi_pred", "col_pred", "dis_pred", "loud_pred")


def nisqa(chunks: list) -> list:
    import soundfile as sf

    with tempfile.TemporaryDirectory() as work:
        d, o = Path(work, "in"), Path(work, "out")
        d.mkdir(); o.mkdir()
        for i, c in enumerate(chunks):
            sf.write(d / f"c{i:05d}.wav", c, SR)
        subprocess.run([sys.executable, "-s", "run_predict.py", "--mode", "predict_dir", "--pretrained_model", str(NISQA_W),
                        "--data_dir", str(d), "--output_dir", str(o), "--num_workers", "0", "--bs", "16"],
                       cwd=NISQA_DIR, check=True, capture_output=True, text=True)
        rows = list(csv.DictReader(open(next(o.glob("*.csv")))))
    by = {r["deg"]: r for r in rows}
    return [{k: float(by[f"c{i:05d}.wav"][k]) for k in NISQA_DIMS} for i in range(len(chunks))]


# ---------------------------------------------------------------- one call
def score_call(tl) -> dict:
    """Per-turn scores plus the call summary for every predictor."""
    y = load_agent(tl)
    tt = turns(tl)
    chunks = [cut(y, tl, a, b) for a, b in tt]
    keep = [i for i, c in enumerate(chunks) if len(c) >= SR // 2]
    tt, chunks = [tt[i] for i in keep], [chunks[i] for i in keep]
    if not chunks:
        return {"n_turns": 0, "error": "no agent turn of at least the minimum length"}
    v2, u22, dn, nq = utmosv2(chunks), utmos22(chunks), dnsmos(chunks), nisqa(chunks)
    per = [{"t0": round(a, 2), "t1": round(b, 2), "utmosv2": round(v2[i], 3), "utmos22": round(u22[i], 3),
            **{f"dnsmos_{k.lower()}": round(dn[i][k], 3) for k in ("SIG", "BAK", "OVRL", "P808")},
            **{f"nisqa_{k.split('_')[0]}": round(nq[i][k], 3) for k in NISQA_DIMS}} for i, (a, b) in enumerate(tt)]
    keys = [k for k in per[0] if k not in ("t0", "t1")]
    summ = {}
    for k in keys:
        v = np.array([p[k] for p in per])
        summ[k] = {"mean": round(float(v.mean()), 3), "p10": round(float(np.percentile(v, 10)), 3),
                   "share_below_3": round(float((v < 3.0).mean()), 3)}
    return {"n_turns": len(per), "speech_s": round(sum(b - a for a, b in tt), 1), "summary": summ, "turns": per}
