"""Streaming Voice Activity Projection (VAP) engine on CPU, built on MaAI.

Run from the maai venv only: var/envs/maai
Set CUDA_VISIBLE_DEVICES="" and OMP_NUM_THREADS=4 before import. Does not import tau2.

MaAI call used (MaAI 0.2.25, code MIT):
 MaaiMultiple([dict(mode="vap", lang="en_kyoto", mc=True, label="vap"),
 dict(mode="bc", lang="en", label="bc")],
 audio_ch1=Chunk, audio_ch2=Chunk, frame_rate=12.5,
 model_type="normal-ver2", device="cpu")
 then maai.process(x1, x2) is called directly, one 1280-sample chunk (80 ms
 at 16 kHz) per frame, with no mic thread. The Mimi encoder (CC BY 4.0, via
 the continuous-mimi-onnx export) is shared by both heads.

Weights (HF, see VAP_REPLAY.md for sha256):
 maai-kyoto/vap_en_kyoto vap_mc_mimi_state_dict_en_kyoto_12.5hz_20000msec.pt (MIT)
 maai-kyoto/vap_bc_en vap-bc_mimi_state_dict_en_12.5hz_20000msec.pt (MIT)
 maai-kyoto/continuous-mimi-onnx continuous_mimi_fp32.onnx (CC BY 4.0)

CHANNELS (explicit): MaAI channel 1 = the AGENT (the model under test), channel 2
= the USER (simulator). MaAI's own docs call ch1 "user" and ch2 "system" for the
bc head, which predicts the backchannel of ch2. We therefore put the user in ch2
so that "p_bc" is the user's backchannel chance, and p_now[1] is the user.

Output of feed: one dict per completed 80 ms frame:
 t seconds of audio fed up to the end of this frame (frame end time)
 p_now P(user holds/takes the floor) in the next 0-600 ms (VAP p_now[1];
 the two speakers' values sum to 1, so p_now[0] = agent = 1 - p_now)
 p_future the same for 600-2000 ms ahead (VAP p_future[1])
 p_bc_user backchannel head p_bc: probability the user backchannels now
 (trained on human backchannel timing; high when the agent is
 speaking and a short listener response fits)
 p_bc_detect bc head detection output (is a backchannel being uttered now)
 vad_agent, vad_user VAP's internal voice-activity probability per channel
 raw dict with the untouched MaAI outputs (p_now/p_future as
 [agent, user] lists, vad list, bc dict)
 step_ms compute time of this frame (milliseconds)
Notes: the first ~1 frame after construction yields no result (encoder warm-up),
so len(returned) can be one less than frames fed overall. Input may be int16 or
float32, any length, 16 kHz mono, both arrays the same length. Use
resample_to_16k for 24 kHz agent audio.
"""
import contextlib
import io
import os
import time

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
os.environ.setdefault("OMP_NUM_THREADS", "4")

import numpy as np
import torch

SR = 16000


def to_float32(x):
    x = np.asarray(x)
    if x.dtype == np.int16:
        return x.astype(np.float32) / 32768.0
    return x.astype(np.float32, copy=False)


def resample_to_16k(x, sr):
    """Polyphase resample float/int16 audio from sr to 16 kHz."""
    from math import gcd
    from scipy.signal import resample_poly
    x = to_float32(x)
    if sr == SR:
        return x
    g = gcd(SR, sr)
    return resample_poly(x, SR // g, sr // g).astype(np.float32)


class VapEngine:
    def __init__(self, model="en_kyoto", frame_hz=12.5, threads=4, bc=True, cache_dir=None):
        torch.set_num_threads(int(threads))
        from maai import MaaiMultiple, MaaiInput
        self.frame_hz = float(frame_hz)
        self.chunk = int(round(SR / self.frame_hz))  # 1280 at 12.5 Hz
        self.model = model
        t0 = time.time()
        cfgs = [dict(mode="vap", lang=model, mc=True, label="vap")]
        if bc:
            cfgs.append(dict(mode="bc", lang="en", label="bc"))
        self._a, self._u = MaaiInput.Chunk(), MaaiInput.Chunk()
        cache_dir = cache_dir or os.environ.get("HF_HOME")
        with contextlib.redirect_stdout(io.StringIO()):
            self.m = MaaiMultiple(cfgs, audio_ch1=self._a, audio_ch2=self._u,
                                  frame_rate=self.frame_hz, model_type="normal-ver2",
                                  device="cpu", cache_dir=cache_dir,
                                  mimi_onnx_cpu_intra_threads=int(threads),
                                  mimi_onnx_cpu_inter_threads=1)
        self.load_s = time.time() - t0
        self.has_bc = bc
        self.reset()

    def reset(self):
        self.m.reset_runtime_state()
        while not self.m.result_dict_queue.empty():
            self.m.result_dict_queue.get()
        self._ba = np.zeros(0, np.float32)
        self._bu = np.zeros(0, np.float32)
        self.n_fed = 0  # samples consumed into completed chunks

    def feed(self, agent_pcm16k, user_pcm16k):
        a, u = to_float32(agent_pcm16k), to_float32(user_pcm16k)
        if len(a) != len(u):
            raise ValueError("agent and user chunks must have equal length")
        self._ba = np.concatenate([self._ba, a])
        self._bu = np.concatenate([self._bu, u])
        out = []
        n = self.chunk
        while len(self._ba) >= n:
            xa, xu = self._ba[:n], self._bu[:n]
            self._ba, self._bu = self._ba[n:], self._bu[n:]
            self.n_fed += n
            t0 = time.perf_counter()
            with contextlib.redirect_stdout(io.StringIO()):
                self.m.process(xa, xu)
            dt = (time.perf_counter() - t0) * 1000
            while not self.m.result_dict_queue.empty():
                r = self.m.result_dict_queue.get()
                v = r["vap"]
                bc = r.get("bc", {})
                out.append(dict(
                    t=self.n_fed / SR,
                    p_now=float(v["p_now"][1]),
                    p_future=float(v["p_future"][1]),
                    p_bc_user=float(bc.get("p_bc", float("nan"))),
                    p_bc_detect=float(bc.get("p_bc_detect", float("nan"))),
                    vad_agent=float(v["vad"][0]),
                    vad_user=float(v["vad"][1]),
                    step_ms=dt,
                    raw=dict(p_now=[float(z) for z in v["p_now"]],
                             p_future=[float(z) for z in v["p_future"]],
                             vad=[float(z) for z in v["vad"]],
                             bc={k: float(z) for k, z in bc.items()}),
                ))
        return out
