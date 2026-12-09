"""Check a harness call's config against the bridge, with no VM and no billed call (run in the harness env).

Loads the world's calc config with the call's ``--set`` and ``--calc-set`` items exactly as the harness does,
builds the agent setup (B5) and the ``CalcGeminiAdapter`` (B6, which runs the setup and model checks), runs the
billed-run price check, and prices a sample bridge usage with the harness's own gate. With ``--connect`` it also
binds the adapter to fake harness parts and opens a real session to the running bridge with the call's real setup
(prompt and tools), streams two seconds of silence and closes.

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s \\
 baselines/live_bridge/check_harness_config.py \\
 --world worlds/computeruseworld --scenario pro_single_1 \\
 --set zoom=false --calc-set live.model=gander... [--connect]

The key variable named by ``live.api_key_env`` must be set when ``--connect`` is given; its value is never shown.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--set", dest="world_set", action="append", default=[])
    ap.add_argument("--calc-set", action="append", default=[])
    ap.add_argument("--calc-cohort", default=None)
    ap.add_argument("--connect", action="store_true", help="open one session to the running bridge")
    args = ap.parse_args(argv)

    from tau2.data_model.audio import AudioEncoding, AudioFormat
    from tau2.desktop.call import open_call
    from tau2.domains.calc.config import check_billed_run, load_calc_config
    from tau2.domains.calc.gates import BudgetGate
    from tau2.voice.audio_native.gemini.arms import AgentSetup
    from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter

    overrides = list(args.calc_set)
    if args.calc_cohort:
        overrides.append(f"run.cohort={args.calc_cohort}")
    call = open_call(args.world, args.scenario, list(args.world_set))
    cfg = load_calc_config(call, overrides)
    live = cfg.calc.live
    print(f"[ok] calc config loaded: {call.name} {call.scenario} settings {call.label}, {len(overrides)} overrides")
    print(f"[info] live.endpoint {live.endpoint}")
    print(f"[info] live.model {live.model}, api_key_env {live.api_key_env}, setup_timeout_s {live.setup_timeout_s}")
    tmp = Path(tempfile.mkdtemp(prefix="bridge_check_", dir="var/tmp"))
    setup = AgentSetup.from_config(cfg, setup_file=tmp / "setup_sent.json")
    msg = setup.bundle_setup().message()["setup"]
    names = [d["name"] for t in msg.get("tools") or [] for d in t.get("functionDeclarations") or []]
    print(f"[ok] agent setup built: setup.model {msg['model']}, {len(names)} tools, setup_go {setup.setup_go} "
          f"({setup.setup_go_source}), frames {setup.frames_enabled}")
    pcm16 = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)
    kwargs = dict(
        tick_duration_ms=int(round(cfg.calc.run.tick_s * 1000)), audio_format=pcm16, agent_setup=setup,
        send_audio_instant=False, transport="wire",
        mirror_scheduling_in_response=bool(dict(setup.decisions or {}).get("mirror_scheduling_in_response", False)),
        **CalcGeminiAdapter.config_kwargs(cfg),
    )
    adapter = CalcGeminiAdapter(**kwargs)
    print(f"[ok] CalcGeminiAdapter built for {adapter.model} (validate_for and the allowlist passed)")
    try:
        check_billed_run(cfg)
        print(f"[ok] billed-run price check passed (cohort {cfg.calc.run.cohort})")
    except Exception as e:
        print(f"[FAIL] billed-run price check: {e}")
        return 1
    g = cfg.calc.prices.gemini_live
    print(f"[info] prices.gemini_live audio_in {g.audio_in_per_mtok} image_video_in {g.image_video_in_per_mtok} "
          f"text_in {g.text_in_per_mtok} audio_out {g.audio_out_per_mtok} text_out {g.text_out_per_mtok}")
    sample = {"prompt_token_count": 10000, "response_token_count": 200,
              "prompt_tokens_details": [{"modality": "TEXT", "token_count": 10000}],
              "response_tokens_details": [{"modality": "TEXT", "token_count": 200}]}
    usd, breakdown = BudgetGate.price_gemini(SimpleNamespace(_p=cfg.calc.prices), sample)
    want = 10000 * 0.22e-6 + 200 * 1.32e-6
    ok = usd is not None and abs(usd - want) < 1e-9
    print(f"[{'ok' if ok else 'FAIL'}] a bridge usage of 10000 TEXT in, 200 TEXT out prices at {usd} USD "
          f"(Luna rates give {want:.6f}); breakdown {breakdown}")
    if not ok:
        return 1
    if args.connect:
        from tau2.desktop.testing.wire_fakes import (
            FakeActionRecord, FakeArtifacts, FakeClock, FakeLane, FakePerception, FakeSender, FakeSink,
        )
        from tau2.voice.audio_native.gemini.host_tools import HostToolRouter

        clock = FakeClock()
        lane = FakeLane(clock)
        adapter.bind(lane=lane, router=HostToolRouter(lane, set(setup.host_tools)), perception=FakePerception(),
                     sender=FakeSender(), clock=clock, sink=FakeSink(), record_factory=FakeActionRecord,
                     artifacts=FakeArtifacts())
        adapter.connect("ignored", [])
        print(f"[ok] the bridge accepted the call's setup (sha256 {adapter.setup_sha256[:12]})")
        silence = b"\x00\x00" * (16000 * kwargs["tick_duration_ms"] // 1000)
        for k in range(int(2000 / kwargs["tick_duration_ms"])):
            adapter.run_tick(silence, k)
        rtt = adapter.ping_rtt_ms()
        adapter.disconnect()
        print(f"[ok] streamed 2 s of silence; ping RTT {rtt:.1f} ms; closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
