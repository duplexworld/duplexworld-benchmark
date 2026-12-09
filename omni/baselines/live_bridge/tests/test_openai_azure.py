"""``provider=azure`` of the ``openai`` backend (Realtime on Azure OpenAI), offline: a fake server on 127.0.0.1.

Checks the GA and preview websocket paths, that the key goes in an ``api-key`` header (never ``Authorization``),
that the endpoint and key come from the environment by name, that the key never reaches a log, that the session
config is the plain Realtime one, and the option validation. No network, no key, no cost.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.server import serve

from live_bridge.backends.openai_rt import OpenaiBackend

from .conftest import free_port

FAKE_KEY = "azure-fake-key-0123456789abcdef"


class FakeAzure:
    def __init__(self):
        self.seen: list[dict] = []

    async def handler(self, ws) -> None:
        rec = {"path": ws.request.path, "api_key": ws.request.headers.get("api-key"),
               "auth": ws.request.headers.get("Authorization"), "events": []}
        self.seen.append(rec)
        ev = json.loads(await ws.recv())
        rec["events"].append(ev)
        await ws.send(json.dumps({"type": "session.updated", "session": {"model": "gpt-realtime-2.1",
                                                                         "reasoning": ev["session"].get("reasoning")}}))
        with pytest.raises(Exception):
            while True:
                rec["events"].append(json.loads(await ws.recv()))


async def _start(backend: OpenaiBackend, logs: list) -> None:
    s = backend.open_session(log=lambda kind, **f: logs.append({"kind": kind, **f}))

    async def emit(evs):
        return None

    await s.start("You help the user.", [{"type": "function", "function": {"name": "zoom", "description": "Zoom.",
                                                                         "parameters": {"type": "object"}}}], emit)
    await s.close()


@pytest.mark.parametrize("api_version, want", [
    (None, "/openai/v1/realtime?model=gpt-realtime-2.1"),
    ("2025-04-01-preview", "/openai/realtime?api-version=2025-04-01-preview&deployment=gpt-realtime-2.1"),
])
def test_azure_path_header_and_config(monkeypatch, api_version, want):
    port = free_port()
    monkeypatch.setenv("TEST_AZ_ENDPOINT", f"http://127.0.0.1:{port}/")
    monkeypatch.setenv("TEST_AZ_KEY", FAKE_KEY)
    fake, logs = FakeAzure(), []
    opts = dict(protocol="realtime", provider="azure", model="gpt-realtime-2.1", azure_endpoint_env="TEST_AZ_ENDPOINT",
                api_key_env="TEST_AZ_KEY", frames="on", connect_timeout_s=5)
    if api_version:
        opts["azure_api_version"] = api_version
    backend = OpenaiBackend(**opts)

    async def main():
        async with serve(fake.handler, "127.0.0.1", port):
            await _start(backend, logs)
            await asyncio.sleep(0.1)

    asyncio.run(main())
    rec = fake.seen[0]
    assert rec["path"] == want
    assert rec["api_key"] == FAKE_KEY and rec["auth"] is None
    first = rec["events"][0]
    assert first["type"] == "session.update" and first["session"]["type"] == "realtime"
    assert first["session"]["reasoning"] == {"effort": "medium"}
    assert first["session"]["audio"]["input"]["turn_detection"]["create_response"] is False   # frames=on
    assert [t["name"] for t in first["session"]["tools"]] == ["zoom"]
    assert FAKE_KEY not in json.dumps(logs)
    assert any(x["kind"] == "openai_connect" and x.get("provider") == "azure" for x in logs)


def test_azure_deployment_name_differs_from_model():
    b = OpenaiBackend(protocol="realtime", provider="azure", model="gpt-realtime-2.1", azure_deployment="rt21-prod",
                      url="https://example.openai.azure.com")
    assert b.open_session().url() == "wss://example.openai.azure.com/openai/v1/realtime?model=rt21-prod"


def test_azure_defaults_and_validation(monkeypatch):
    b = OpenaiBackend(protocol="realtime", provider="azure", model="gpt-realtime-2.1")
    assert b.api_key_env == "AZURE_OPENAI_API_KEY" and b.azure_endpoint_env == "AZURE_OPENAI_ENDPOINT"
    assert b.azure_deployment == "gpt-realtime-2.1" and b.azure_api_version is None
    assert OpenaiBackend(protocol="realtime").api_key_env == "OPENAI_API_KEY"
    with pytest.raises(ValueError, match="realtime only"):
        OpenaiBackend(protocol="live", provider="azure")
    with pytest.raises(ValueError, match="provider"):
        OpenaiBackend(protocol="realtime", provider="aws")
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    with pytest.raises(RuntimeError, match="AZURE_OPENAI_ENDPOINT is not set"):
        b.open_session().url()


def test_openai_path_unchanged():
    b = OpenaiBackend(protocol="realtime", model="gpt-realtime-2")
    assert b.open_session().url() == "wss://api.openai.com/v1/realtime?model=gpt-realtime-2"
