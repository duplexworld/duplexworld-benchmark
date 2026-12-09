"""Replay recorded CUW calls through VapEngine frame by frame and write cues + truth.
Usage (maai venv): python -I vap_replay.py <threads> <call> [<call> ...]
Writes var/runs/vap_replay/<call>/{cues.jsonl,events_truth.json}.
Energy VAD: 20 ms frames, RMS; floor = mean RMS of the quietest 20% frames; threshold =
max(4*floor, 0.05*p99 RMS, 1e-3); segments shorter than 120 ms dropped; gaps shorter
than 200 ms merged."""
import glob, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, soundfile as sf
from vap_engine import VapEngine, resample_to_16k

SCEN = "worlds/computeruseworld/experiments/scenarios"
OUT = "var/runs/vap_replay"


def find(call):
    g = glob.glob(f"{SCEN}/*/video_zoom_cues_all/{call}/record/artifacts/*/sim_*/calc")
    return g[0]


def energy_vad(x, sr, frame=0.02, min_seg=0.12, merge_gap=0.2):
    n = int(sr * frame); k = len(x) // n
    r = np.sqrt(np.mean(x[:k * n].reshape(k, n) ** 2, axis=1) + 1e-12)
    srt = np.sort(r); floor = srt[:max(1, len(srt) // 5)].mean()
    thr = max(4 * floor, 0.05 * np.percentile(r, 99), 1e-3)
    act = r > thr
    segs = []; i = 0
    while i < k:
        if act[i]:
            j = i
            while j < k and act[j]: j += 1
            segs.append([i * frame, j * frame]); i = j
        else: i += 1
    m = []
    for s in segs:
        if m and s[0] - m[-1][1] < merge_gap: m[-1][1] = s[1]
        else: m.append(s)
    m = [s for s in m if s[1] - s[0] >= min_seg]
    return m, dict(floor=float(floor), thr=float(thr))


def main():
    threads = int(sys.argv[1]); calls = sys.argv[2:]
    e = VapEngine(threads=threads)
    for call in calls:
        c = find(call); od = f"{OUT}/{call}"; os.makedirs(od, exist_ok=True)
        a, sra = sf.read(c + "/audio/agent_played_24k.wav", dtype="float32")
        u, sru = sf.read(c + "/audio/user_16k.wav", dtype="float32")
        a = resample_to_16k(a, sra); u = resample_to_16k(u, sru)
        n = max(len(a), len(u)); a = np.pad(a, (0, n - len(a))); u = np.pad(u, (0, n - len(u)))
        va, ia = energy_vad(a, 16000); vu, iu = energy_vad(u, 16000)
        ev = [json.loads(l) for l in open(c + "/events.jsonl")]
        keep = {"user_line", "user_tts", "turn_complete", "server_interrupted", "playout_flush"}
        evs = []
        for x in ev:
            if x["kind"] in keep:
                p = x["payload"]
                evs.append(dict(kind=x["kind"], t=x["t_mono"], **{k: p[k] for k in ("source", "text", "line_id", "t_tts_end", "reason") if k in p}))
        rel = [dict(t=x["t_mono"], text=x["payload"].get("text", "")) for x in ev if x["kind"] == "output_transcript_released"]
        ud = [json.loads(l) for l in open(c + "/user_decisions.jsonl")]
        uds = [dict(kind=d["kind"], answer=d.get("answer"), decision=d.get("decision"), t_request=d["t_request"],
                    t_decision=d["t_request"] + d.get("latency_s", 0.0), template=d.get("template")) for d in ud]
        json.dump(dict(call=call, audio_s=n / 16000, agent_vad=va, user_vad=vu, agent_vad_info=ia, user_vad_info=iu,
                       events=evs, agent_released=rel, user_decisions=uds,
                       vad_params=dict(frame_s=0.02, min_seg_s=0.12, merge_gap_s=0.2)), open(od + "/events_truth.json", "w"))
        e.reset(); t0 = time.time(); cues = []
        for i in range(0, n - 1279, 1280):
            cues += e.feed(a[i:i + 1280], u[i:i + 1280])
        with open(od + "/cues.jsonl", "w") as f:
            for r in cues: f.write(json.dumps(r) + "\n")
        st = np.array([r["step_ms"] for r in cues])
        print(call, f"audio {n/16000:.0f}s frames {len(cues)} wall {time.time()-t0:.0f}s step median {np.median(st):.1f} ms", flush=True)

main()
