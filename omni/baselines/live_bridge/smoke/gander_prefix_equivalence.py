"""Check that the chunked prefix prefill gives the same prepared state as upstream's token-by-token one.

Prepares one prefix (Gander prompt, a short scenario line, two real tools) both ways and compares
token count, registered decoder/duplex state, and the KV caches. Writes smoke/out/gander/prefix_equivalence.json.
"""

from __future__ import annotations

import json

from common import OUT_ROOT, tools_and_prompt

from live_bridge.backends.gander import (
    GanderBackend,
    _chunked_prefix_feed,
    _ensure_import_path,
    compose_system_prompt,
    release_duplex_params,
)

_ensure_import_path()


def prepare(backend: GanderBackend, chunked: bool, prompt: str, tools: list[dict]):
    from mcpmft.infer.online import OnlineRunner

    runner = OnlineRunner(backend.bundle, backend.params)
    if chunked:
        with _chunked_prefix_feed(runner.duplex.decoder):
            runner.prepare(system_prompt=prompt, ref_audio_path=backend.ref_audio_path, tools=tools)
    else:
        runner.prepare(system_prompt=prompt, ref_audio_path=backend.ref_audio_path, tools=tools)
    snap = runner.capture_prefix_snapshot()
    del runner
    backend._release_talker_refs()
    return snap


def main() -> None:
    import torch
    from dataclasses import replace

    from mcpmft.tool_protocol import normalize_tool_schema

    backend = GanderBackend(warm_first_unit=False)
    backend.load()
    all_tools, _ = tools_and_prompt()
    tools = [normalize_tool_schema(t) for t in all_tools[:2]]
    backend.params = replace(release_duplex_params(), max_tool_schemas=6, max_tool_schema_tokens=4096)
    prompt = compose_system_prompt("You are helping the user with their desktop apps.")
    seq = prepare(backend, False, prompt, tools)
    chk = prepare(backend, True, prompt, tools)
    diffs, rel = [], []
    for a, b in zip(seq.decoder_cache.key_cache + seq.decoder_cache.value_cache,
                    chk.decoder_cache.key_cache + chk.decoder_cache.value_cache):
        d = (a.float() - b.float()).abs()
        diffs.append(float(d.max()))
        rel.append(float(d.mean() / a.float().abs().mean().clamp_min(1e-6)))
    result = {
        "token_count": [seq.token_count, chk.token_count],
        "decoder_state_equal": seq.decoder_state == chk.decoder_state,
        "duplex_state_equal": {k: seq.duplex_state[k] == chk.duplex_state[k] for k in seq.duplex_state
                               if not hasattr(seq.duplex_state[k], "shape")},
        "kv_max_abs_diff": max(diffs),
        "kv_mean_rel_diff_max_layer": max(rel),
        "kv_mean_rel_diff_mean": sum(rel) / len(rel),
        "dtype": str(seq.decoder_cache.key_cache[0].dtype),
    }
    out = OUT_ROOT / "gander" / "prefix_equivalence.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps(result, indent=1, default=str))
    torch.cuda.empty_cache()


if __name__ == "__main__":
    main()
