"""BILLED smoke (about 0.001 USD): one real delegation through the bridge to Azure Luna. Not collected by pytest.

Starts the bridge (fake backend, one ``Delegate`` at step 1, no tool call, no speech) with ``--env-file``, opens a
session with the harness's ``GeminiWireProvider``, answers each ``echo`` tool call the back-end agent makes, and
waits for the final text to come back as the fake backend's ``backend:...`` transcript. Prints the tokens and
cost from the bridge's session log. Run in the harness env:

 cd baselines
 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s -m live_bridge.tests.smoke_luna \\
 --env-file harness/.env.calcworld
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from tau2.voice.audio_native.gemini.events import GeminiFunctionCallDoneEvent

from .conftest import run_bridge
from .test_wire import Client, tiny_jpeg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", required=True)
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="luna_smoke_", dir="var/tmp"))
    request = "Use the echo tool once with the text ready, then say in one sentence what it returned."
    extra = ("--env-file", args.env_file, "--luna-image-detail", "low", "--backend-opt", "speak_at=-1",
             "--backend-opt", "tool_at=-1", "--backend-opt", "delegate_at=1", "--backend-opt", f"delegate_text={request}")
    os.environ.pop("PYTHONPATH", None)
    with run_bridge(tmp, *extra, stub=False) as b:
        assert b.health()["delegation"] is True, "delegation is off: the env file gave no Azure credentials"
        jpeg = tiny_jpeg()

        async def scenario() -> None:
            c = Client(b, tmp)
            assert (await c.provider.connect()).accepted
            answered: set[str] = set()
            end = time.monotonic() + 150
            while time.monotonic() < end:
                await c.session.send_video(jpeg)
                await c.stream(0.5, frame_every_s=10.0, realtime=True)
                for se in c.events:
                    ev = se.event
                    if isinstance(ev, GeminiFunctionCallDoneEvent) and ev.call_id not in answered:
                        answered.add(ev.call_id)
                        out = {"status": "completed", "echo": ev.arguments.get("text")} if ev.name == "echo" else None
                        body = {"output": out} if out else {"error": {"message": f"unknown tool {ev.name}"}}
                        await c.session.send_tool_response(ev.call_id, ev.name, body)
                        print(f"answered {ev.call_id} {ev.name} {json.dumps(ev.arguments)}")
                if any(t and t.startswith("backend:") for t in c.texts()):
                    break
                await asyncio.sleep(0.1)
            print("final transcript:", [t for t in c.texts() if t and t.startswith("backend:")])
            await c.provider.close()

        asyncio.run(scenario())
        (log,) = b.wait_closed(1, timeout=30)
    close = log[-1]
    replies = [r for r in log if r["kind"] == "luna_reply"]
    for r in replies:
        print(f"luna_reply: tool_calls={[(c['name'], c['arguments']) for c in r['tool_calls']]} "
              f"content={r['content']!r} prompt={r['prompt_tokens']} completion={r['completion_tokens']} "
              f"(reasoning {r['reasoning_tokens']}) latency={r['latency_s']} s usd={r['usd']:.6f}")
    print("delegations:", close.get("delegations"))
    print(f"Luna tokens: prompt {close['luna_prompt_tokens']} completion {close['luna_completion_tokens']} "
          f"cost {close['luna_usd']:.6f} USD; usage messages sent {close['usage_messages']}")
    print("session log:", b.log_dir)
    d = close.get("delegations", {})
    ok = (d.get("n") == 1 and d.get("errors") == 0 and d.get("luna_calls", 0) >= 1 and d.get("tool_calls", 0) >= 1
          and any(r["kind"] == "backend_text_injected" for r in log))
    print("RESULT:", "ok" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
