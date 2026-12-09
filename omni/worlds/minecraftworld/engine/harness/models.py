# Model backends. Each exposes one method:
#     chat(messages, tool_schemas) -> {"text": str, "tool_calls": [{"name", "args", "id"}]}
# The internal message format is the neutral one the runner builds:
#   {"role":"system"|"user"|"assistant","content":str}
#   {"role":"assistant","content":None,"tool_call":{"name","args","id"}}
#   {"role":"tool","name","tool_call_id","content"}
# Each backend converts that to its provider's wire format. All calls go over REST (requests), so no
# provider SDK is required. The agent models under test are wired here; gpt-5.6-luna drives the user.
from __future__ import annotations

import json
from typing import Any

import requests

from .env import get

TIMEOUT = 90


# --------------------------------------------------------------------------------------
# OpenAI-compatible chat (Azure OpenAI, xAI, OpenRouter all speak this).
# --------------------------------------------------------------------------------------
def _to_openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content"), "tool_calls": [
                {"id": tc["id"], "type": "function",
                 "function": {"name": tc["name"], "arguments": json.dumps(tc.get("args", {}))}}
                for tc in m["tool_calls"]]})
        elif m["role"] == "tool_batch":
            for resp in m["responses"]:
                out.append({"role": "tool", "tool_call_id": resp["id"], "content": resp["content"]})
        elif m.get("image_b64"):   # a frame of the player's screen (the user model sees what she sees)
            parts = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + m["image_b64"], "detail": "high"}}]
            out.append({"role": m["role"], "content": parts})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def _to_openai_tools(schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": s} for s in schemas]


def _parse_openai_reply(data: dict[str, Any]) -> dict[str, Any]:
    msg = data["choices"][0]["message"]
    calls = []
    for tc in (msg.get("tool_calls") or []):
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        calls.append({"name": tc["function"]["name"], "args": args, "id": tc.get("id", "")})
    return {"text": msg.get("content") or "", "tool_calls": calls}


class OpenAICompatBackend:
    def __init__(self, url: str, headers: dict[str, str], model: str, label: str, extra: dict | None = None):
        self.url, self.headers, self.model, self.label = url, headers, model, label
        self.extra = extra or {}

    def chat(self, messages, tool_schemas):
        body = {"model": self.model, "messages": _to_openai_messages(messages), **self.extra}
        if tool_schemas:
            body["tools"] = _to_openai_tools(tool_schemas)
            body["tool_choice"] = "auto"
        r = requests.post(self.url, headers=self.headers, json=body, timeout=TIMEOUT)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.label} HTTP {r.status_code}: {r.text[:400]}")
        return _parse_openai_reply(r.json())


def azure_backend(deployment_env: str, label: str) -> OpenAICompatBackend:
    """Azure OpenAI chat completions for a named deployment (e.g. gpt-5.6-luna, gpt-realtime)."""
    endpoint = (get("AZURE_OPENAI_ENDPOINT") or get("AZURE_API_BASE") or "").rstrip("/")
    key = get("AZURE_OPENAI_API_KEY") or get("AZURE_API_KEY")
    api_version = get("AZURE_OPENAI_API_VERSION") or get("AZURE_API_VERSION") or "2024-10-01-preview"
    deployment = get(deployment_env) or deployment_env
    url = f"{endpoint}/openai/deployments/{deployment}/chat/completions?api-version={api_version}"
    return OpenAICompatBackend(url, {"api-key": key, "Content-Type": "application/json"}, deployment, label)


def xai_backend(model: str = "grok-4", label: str = "aura") -> OpenAICompatBackend:
    """xAI (OpenAI-compatible). Stands in for the third voice agent, labelled AURA."""
    key = get("XAI_API_KEY")
    return OpenAICompatBackend("https://api.x.ai/v1/chat/completions",
                               {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, model, label)


def openrouter_backend(model: str, label: str) -> OpenAICompatBackend:
    key = get("OPENROUTER_API_KEY")
    return OpenAICompatBackend("https://openrouter.ai/api/v1/chat/completions",
                               {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, model, label)


# --------------------------------------------------------------------------------------
# Gemini (Google Generative Language API) native function calling.
# --------------------------------------------------------------------------------------
class GeminiBackend:
    def __init__(self, model: str = "gemini-flash-latest", label: str = "gemini-live"):
        self.model, self.label = model, label
        self.key = get("GEMINI_API_KEY")

    def chat(self, messages, tool_schemas):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system" and m.get("content"))
        contents = self._to_contents(messages)
        # Turn thinking off: Gemini 3 otherwise requires a per-call thought_signature to be replayed
        # through the whole history, which is fragile to reconstruct. Budget 0 removes that need.
        body: dict[str, Any] = {"contents": contents, "generationConfig": {"thinkingConfig": {"thinkingBudget": 0}}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tool_schemas:
            body["tools"] = [{"functionDeclarations": tool_schemas}]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.key}"
        r = requests.post(url, json=body, timeout=TIMEOUT)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.label} HTTP {r.status_code}: {r.text[:400]}")
        return self._parse(r.json())

    def _to_contents(self, messages) -> list[dict[str, Any]]:
        contents = []
        for m in messages:
            if m["role"] == "system":
                continue
            if m["role"] == "user":
                parts: list[dict[str, Any]] = [{"text": m.get("content") or ""}]
                if m.get("image_b64"):   # the game frame, audio-visual mode
                    parts.append({"inlineData": {"mimeType": "image/jpeg", "data": m["image_b64"]}})
                contents.append({"role": "user", "parts": parts})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                parts = []
                for tc in m["tool_calls"]:
                    part: dict[str, Any] = {"functionCall": {"name": tc["name"], "args": tc.get("args", {})}}
                    # Gemini 3 signs only the first of a parallel batch; echo whatever signature we got.
                    if tc.get("thought_signature"):
                        part["thoughtSignature"] = tc["thought_signature"]
                    parts.append(part)
                contents.append({"role": "model", "parts": parts})
            elif m["role"] == "assistant":
                contents.append({"role": "model", "parts": [{"text": m.get("content") or ""}]})
            elif m["role"] == "tool_batch":
                parts = []
                for resp in m["responses"]:
                    try:
                        payload = json.loads(resp["content"])
                    except (json.JSONDecodeError, TypeError):
                        payload = {"result": resp["content"]}
                    if not isinstance(payload, dict):
                        payload = {"result": payload}
                    parts.append({"functionResponse": {"name": resp["name"], "response": payload}})
                contents.append({"role": "user", "parts": parts})
        return contents

    def _parse(self, data: dict[str, Any]) -> dict[str, Any]:
        cands = data.get("candidates") or []
        if not cands:
            return {"text": "", "tool_calls": []}
        parts = cands[0].get("content", {}).get("parts", []) or []
        text, calls = "", []
        for p in parts:
            if "text" in p:
                text += p["text"]
            if "functionCall" in p:
                fc = p["functionCall"]
                call = {"name": fc["name"], "args": fc.get("args", {}) or {}, "id": fc["name"]}
                if p.get("thoughtSignature"):
                    call["thought_signature"] = p["thoughtSignature"]
                calls.append(call)
        return {"text": text, "tool_calls": calls}


# --------------------------------------------------------------------------------------
# A plain text backend (no tools) for the user simulator and quick smoke tests.
# --------------------------------------------------------------------------------------
def complete_text(backend, system: str, user: str) -> str:
    reply = backend.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], [])
    return reply.get("text", "")


# --------------------------------------------------------------------------------------
# Registry of the agent models under test, by the labels the goal uses.
# --------------------------------------------------------------------------------------
def build_agent_backend(label: str):
    label = label.lower()
    if label in ("gemini", "gemini-live", "gemini-3.8-live"):
        return GeminiBackend(get("GEMINI_AGENT_MODEL") or "gemini-flash-latest", "gemini-live")
    if label in ("venus", "realtime-venus", "realtime"):
        return azure_backend("TAU2_OPENAI_REALTIME_MODEL", "realtime-venus")
    if label in ("aura", "grok", "xai"):
        return xai_backend(get("XAI_AGENT_MODEL") or "grok-4", "aura")
    if label in ("luna", "gpt-luna", "gpt-5.6-luna"):
        return azure_backend("AZURE_OPENAI_GPT_56_LUNA_DEPLOYMENT", "gpt-luna")
    raise ValueError(f"unknown agent label {label}")


def build_user_backend():
    """The simulated player, gpt-5.6-luna, as the goal specifies."""
    return azure_backend("AZURE_OPENAI_GPT_56_LUNA_DEPLOYMENT", "gpt-luna")


# --------------------------------------------------------------------------------------
# Azure OpenAI Responses API (GPT-6 Luna with function tools: its chat endpoint refuses tools, so the harness calls it
# as azure/responses/gpt-6-luna; reasoning effort none, as the harness sets it).
# --------------------------------------------------------------------------------------
class AzureResponsesBackend:
    def __init__(self, model: str = "gpt-6-luna", label: str = "gpt-6-luna", effort: str | None = "none", timeout: float = TIMEOUT):
        self.endpoint = (get("AZURE_OPENAI_ENDPOINT") or get("AZURE_API_BASE") or "").rstrip("/")
        self.key = get("AZURE_OPENAI_API_KEY") or get("AZURE_API_KEY")
        self.model, self.label, self.effort, self.timeout = model, label, effort, timeout

    def _input(self, messages):
        out = []
        for m in messages:
            role = m["role"]
            if role == "tool_batch":
                for r in m["responses"]:
                    out.append({"type": "function_call_output", "call_id": r["id"], "output": r["content"]})
                continue
            if role == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    out.append({"type": "function_call", "call_id": tc["id"], "name": tc["name"],
                                "arguments": json.dumps(tc.get("args", {}))})
                continue
            if m.get("image_b64"):
                parts = ([{"type": "input_text", "text": m["content"]}] if m.get("content") else []) + [
                    {"type": "input_image", "image_url": "data:image/jpeg;base64," + m["image_b64"], "detail": "high"}]
                out.append({"role": role, "content": parts})
            else:
                out.append({"role": role, "content": m.get("content") or ""})
        return out

    def chat(self, messages, tool_schemas):
        body: dict[str, Any] = {"model": self.model, "input": self._input(messages)}
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        if tool_schemas:
            body["tools"] = [{"type": "function", "name": s["name"], "description": s.get("description", ""),
                              "parameters": s.get("parameters", {"type": "object", "properties": {}})} for s in tool_schemas]
        r = requests.post(f"{self.endpoint}/openai/v1/responses", headers={"api-key": self.key}, json=body, timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.label} HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        text, calls = "", []
        for it in data.get("output") or []:
            if it.get("type") == "function_call":
                try:
                    args = json.loads(it.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                calls.append({"name": it["name"], "args": args, "id": it.get("call_id", "")})
            elif it.get("type") == "message":
                for c in it.get("content") or []:
                    if c.get("type") in ("output_text", "text"):
                        text += c.get("text", "")
        return {"text": text, "tool_calls": calls, "usage": data.get("usage")}
