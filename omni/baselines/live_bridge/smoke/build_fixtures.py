"""Copy the smoke-test inputs out of one recorded ComputerUseWorld call.

One-time builder. The smoke tests read only smoke/fixtures/, so avfd keeps no
runtime path into duplex-world-omni. Sources are recorded in provenance.json.

Run with the minicpmo env:
 PYTHONNOUSERSITE=1 <envs>/minicpmo/bin/python -s smoke/build_fixtures.py
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

CALL = Path(
    "worlds/computeruseworld/experiments/"
    "scenarios/studio_multi_1/video/av12_studio_multi_1/record/artifacts/"
    "task_cuw_port__6/sim_b2cb3def-03b3-4038-ab43-9894be053cb8/calc"
)
OUT = Path(__file__).resolve().parent / "fixtures"
SPEECH_START_S = 5
SPEECH_SECONDS = 30


def gemini_to_openai(decl: dict) -> dict:
    params = decl.get("parametersJsonSchema")
    if params is None:
        params = _lower_types(decl.get("parameters") or {"type": "object", "properties": {}})
    return {
        "type": "function",
        "function": {
            "name": decl["name"],
            "description": decl.get("description", ""),
            "parameters": params,
        },
    }


def _lower_types(schema):
    if isinstance(schema, dict):
        out = {k: _lower_types(v) for k, v in schema.items()}
        if isinstance(out.get("type"), str):
            out["type"] = out["type"].lower()
        return out
    if isinstance(schema, list):
        return [_lower_types(v) for v in schema]
    return schema


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    setup = json.loads((CALL / "setup_sent.json").read_text())["setup"]
    decls = setup["tools"][0]["functionDeclarations"]
    tools = [gemini_to_openai(d) for d in decls]
    (OUT / "cuw_studio_tools.json").write_text(json.dumps(tools, indent=1, ensure_ascii=False))
    prompt = "".join(p["text"] for p in setup["systemInstruction"]["parts"])
    (OUT / "cuw_studio_system_prompt.txt").write_text(prompt)

    audio, sr = sf.read(CALL / "audio" / "user_16k.wav", dtype="int16")
    assert sr == 16000
    seg = audio[SPEECH_START_S * sr:(SPEECH_START_S + SPEECH_SECONDS) * sr]
    assert len(seg) == SPEECH_SECONDS * sr
    sf.write(OUT / "speech_30s_16k.wav", seg, sr, subtype="PCM_16")

    # Agent frames are what the live agent was sent (1280x720 JPEG).
    t_req = {}
    for line in (CALL / "frames" / "index.jsonl").read_text().splitlines():
        rec = json.loads(line)
        t_req[rec["seq"]] = rec["t_req"]
    agent = sorted((t_req[int(p.stem)], p) for p in (CALL / "frames" / "agent").glob("*.jpg"))
    frame_dir = OUT / "frames_30"
    frame_dir.mkdir(exist_ok=True)
    chosen = []
    for i in range(SPEECH_SECONDS):
        end_t = SPEECH_START_S + i + 1
        eligible = [p for t, p in agent if t <= end_t]
        src = eligible[-1] if eligible else agent[0][1]
        shutil.copyfile(src, frame_dir / f"{i:02d}.jpg")
        chosen.append(src.name)

    (OUT / "provenance.json").write_text(json.dumps({
        "source_call": str(CALL),
        "tools": {"from": "setup_sent.json setup.tools[0].functionDeclarations",
                  "count": len(tools), "converted": "parametersJsonSchema -> parameters, behavior dropped"},
        "system_prompt": "setup_sent.json setup.systemInstruction",
        "speech_30s_16k.wav": {"from": "audio/user_16k.wav", "start_s": SPEECH_START_S,
                               "seconds": SPEECH_SECONDS, "sha256": sha(OUT / "speech_30s_16k.wav")},
        "frames_30": {"from": "frames/agent (newest frame requested before each second ends)",
                      "files": chosen},
    }, indent=1))
    print(f"tools={len(tools)} prompt_chars={len(prompt)} frames={len(chosen)} -> {OUT}")


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
