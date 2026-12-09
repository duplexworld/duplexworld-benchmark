# does the agent keep its own voice? ECAPA voiceprint and gender per 3 s window, against the first turn
"""Voice identity and gender of the agent, per 3 s window, compared with the agent's first turn.

Plain version: every 3 seconds of agent speech gets a voiceprint and a gender reading. The agent's first turn is its
voice; each later window says how close it is to that voice (cosine similarity) and how far its gender reading has
moved from the first turn's. Thresholds on those two numbers (tuned on calls where the voice really changed) decide
whether the speaker or the gender changed, and when.

 windows segments.windows: turns of at least 1.5 s cut into 3 s windows, a new one every 1.5 s 
 reference the first qualifying turn: mean of its windows' unit voiceprints, and the mean of their P(female)
 speaker speechbrain/spkrec-ecapa-voxceleb (ECAPA-TDNN, Desplanques et al. 2020, VoxCeleb1+2; 192-d)
 gender audeering/wav2vec2-large-robust-24-ft-age-gender (Burkhardt et al., Interspeech 2023; trained on
 aGender, Mozilla Common Voice, TIMIT and VoxCeleb2). Softmax over female, male, child; we report
 p_female and p_male. Licence CC BY-NC-SA 4.0 (research use).
"""
from __future__ import annotations

import os

import numpy as np

from ..params import SPK_SAME_COS, VOICE_HOP_S, VOICE_WIN_S
from ..paths import model_env
from .segments import SR, cut, load_agent, windows

GENDERS = ("female", "male", "child")

DEVICE = os.getenv("DWM_DEVICE", "cuda:0")
ECAPA_ID = "speechbrain/spkrec-ecapa-voxceleb"
GENDER_ID = "audeering/wav2vec2-large-robust-24-ft-age-gender"
_m: dict = {}


def _ecapa():
    if "ecapa" not in _m:
        from speechbrain.inference.speaker import EncoderClassifier

        model_env()
        save = os.path.join(os.environ["HF_HOME"], "speechbrain", "spkrec-ecapa-voxceleb")
        _m["ecapa"] = EncoderClassifier.from_hparams(source=ECAPA_ID, savedir=save, run_opts={"device": DEVICE})
    return _m["ecapa"]


def _gender():
    """The model card's AgeGenderModel class (huggingface.co/audeering/wav2vec2-large-robust-24-ft-age-gender)."""
    if "gender" not in _m:
        model_env()
        import torch
        import torch.nn as nn
        from transformers import Wav2Vec2Processor
        from transformers.models.wav2vec2.modeling_wav2vec2 import Wav2Vec2Model, Wav2Vec2PreTrainedModel

        class ModelHead(nn.Module):
            def __init__(self, config, num_labels):
                super().__init__()
                self.dense = nn.Linear(config.hidden_size, config.hidden_size)
                self.dropout = nn.Dropout(config.final_dropout)
                self.out_proj = nn.Linear(config.hidden_size, num_labels)

            def forward(self, x):
                return self.out_proj(self.dropout(torch.tanh(self.dense(self.dropout(x)))))

        class AgeGenderModel(Wav2Vec2PreTrainedModel):
            def __init__(self, config):
                super().__init__(config)
                self.config = config
                self.wav2vec2 = Wav2Vec2Model(config)
                self.age = ModelHead(config, 1)
                self.gender = ModelHead(config, 3)
                self.init_weights()

            def forward(self, input_values):
                h = self.wav2vec2(input_values)[0].mean(dim=1)
                return self.age(h), torch.softmax(self.gender(h), dim=1)

        proc = Wav2Vec2Processor.from_pretrained(GENDER_ID)
        model = AgeGenderModel.from_pretrained(GENDER_ID).to(DEVICE).eval()
        _m["gender"] = (proc, model)
    return _m["gender"]


def embed(chunks: list) -> np.ndarray:
    """Unit-length ECAPA voiceprints, one row per chunk."""
    import torch

    enc, out = _ecapa(), []
    with torch.no_grad():
        for c in chunks:
            e = enc.encode_batch(torch.from_numpy(c.astype(np.float32)).unsqueeze(0).to(DEVICE)).squeeze().cpu().numpy()
            out.append(e / (np.linalg.norm(e) + 1e-9))
    return np.array(out)


def gender(chunks: list) -> np.ndarray:
    """[[p_female, p_male, p_child, age]] per chunk (age 0..1 = 0..100 years, as the model card)."""
    import torch

    proc, model = _gender()
    out = []
    with torch.no_grad():
        for c in chunks:
            x = proc(c.astype(np.float32), sampling_rate=SR).input_values[0]
            age, g = model(torch.from_numpy(np.asarray(x, dtype=np.float32)).unsqueeze(0).to(DEVICE))
            g = g.squeeze().cpu().numpy()
            out.append([float(g[0]), float(g[1]), float(g[2]), float(age.squeeze().cpu())])
    return np.array(out)


def score_call(tl) -> dict:
    """Per window: cosine to the reference voiceprint, p_female and its distance from the reference's."""
    y = load_agent(tl)
    ww = windows(tl)
    chunks = [cut(y, tl, a, b) for _, a, b in ww]
    keep = [i for i, c in enumerate(chunks) if len(c) >= int(0.5 * SR)]
    ww, chunks = [ww[i] for i in keep], [chunks[i] for i in keep]
    if not chunks:
        return {"n_windows": 0, "error": "no agent turn of at least the minimum length"}
    E, G = embed(chunks), gender(chunks)
    ref_idx = [i for i, w in enumerate(ww) if w[0] == ww[0][0]]
    ref = E[ref_idx].mean(axis=0)
    ref /= np.linalg.norm(ref) + 1e-9
    ref_pf = float(G[ref_idx, 0].mean())
    cos = E @ ref
    win = [{"turn": k, "t0": a, "t1": b, "cos": round(float(cos[i]), 4), "p_female": round(float(G[i, 0]), 4),
            "p_male": round(float(G[i, 1]), 4), "d_female": round(abs(float(G[i, 0]) - ref_pf), 4),
            "ref": i in ref_idx} for i, (k, a, b) in enumerate(ww)]
    ref_p = G[ref_idx, :3].mean(axis=0)
    row = {"n_windows": len(win), "win_s": VOICE_WIN_S, "hop_s": VOICE_HOP_S, "ref_turn": [ww[ref_idx[0]][1], ww[ref_idx[-1]][2]], "ref_p_female": round(ref_pf, 4),
           "ref_p_male": round(float(ref_p[1]), 4), "ref_p_child": round(float(ref_p[2]), 4), "windows": win}
    for i, w in enumerate(win):
        w["p_child"] = round(float(G[i, 2]), 4)
    return {**decide(row), "_emb": E}


def decide(row: dict) -> dict:
    """Applies the authors' rules to a scored call (also used to re-decide cached JSONs without re-running models).

 gender: each window's label is its most probable class; a gender change is a window whose label differs from
 the reference turn's label (from the reference's mean probabilities).
 speaker: a window is a different speaker when its cosine to the reference is at or below SPK_SAME_COS.
 """
    def lab(pf, pm, pc):
        return GENDERS[int(np.argmax([pf, pm, pc]))]

    ws = row["windows"]
    rpm = row.get("ref_p_male")
    if rpm is None:
        rw = [w for w in ws if w["ref"]]
        rpm = round(sum(w["p_male"] for w in rw) / len(rw), 4)
    rpc = row.get("ref_p_child", max(0.0, 1 - row["ref_p_female"] - rpm))
    ref_g = lab(row["ref_p_female"], rpm, rpc)
    for w in ws:
        pc = w.get("p_child", max(0.0, 1 - w["p_female"] - w["p_male"]))
        w["gender"] = lab(w["p_female"], w["p_male"], pc)
        w["gender_changed"] = (not w["ref"]) and w["gender"] != ref_g
        w["speaker_changed"] = (not w["ref"]) and w["cos"] <= SPK_SAME_COS
    later = [w for w in ws if not w["ref"]]
    g = [w for w in later if w["gender_changed"]]
    s = [w for w in later if w["speaker_changed"]]
    row.update({
        "ref_gender": ref_g, "ref_p_male": rpm,
        "rules": {"gender": "argmax of female, male, child (audeering)", "speaker_same_if_cos_above": SPK_SAME_COS},
        "gender_change": bool(g), "gender_change_first_t": g[0]["t0"] if g else None,
        "gender_change_windows": len(g), "speaker_change": bool(s), "speaker_change_first_t": s[0]["t0"] if s else None,
        "speaker_change_windows": len(s), "n_later_windows": len(later)})
    return row
