"""Qwen3-Omni sidecar: one model process, a tiny HTTP API on 127.0.0.1, run in the qwen3omni env.

Why a sidecar and not in-process: the bridge server needs websockets, litellm and the minicpmo env; Qwen3-Omni needs
transformers 4.57 and qwen_omni_utils from the qwen3omni env. Two envs cannot share one interpreter, and a sidecar
also lets the 66 GB weights stay loaded across bridge restarts. The bridge backend (backends/qwen3omni.py) owns the
conversation and the turn-taking; this process is stateless per request: it gets the whole conversation, answers one
turn, and streams the answer as JSON lines.

 POST /v1/turn body: {system, tools, messages, frames, speak, speaker, max_new_tokens}
 reply (one JSON object per line): first_token, text (speech deltas), tool_call, audio, done, error
 GET /healthz {"ok": true, "model_loaded":..., "talker":..., "speaker":...}

Neutral messages (JSON): {"role":"user","content":[{"type":"audio","pcm16_16k_b64"}|{"type":"text","text"}]},
{"role":"assistant","content":str,"tool_calls":[{"id","name","arguments"}]}, {"role":"tool","tool_call_id","name","content"}.
``frames`` (base64 JPEG, newest last) are attached to the final user message, or to a new user message when the
conversation ends in tool results. Only those frames are ever sent to the model: earlier turns carry none.

Speech: ``speak=talker`` runs the thinker and then Qwen's talker (one fixed speaker) on the speech text only; the
tool-call JSON is cut off before the talker sees it. ``speak=text`` loads no talker (enable_audio_output false) and
returns text only.

Run: python -s -m live_bridge.qwen3omni_sidecar --port 8771 --speak talker (from avfd/omni-baselines)
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterator, Optional

LOG = logging.getLogger("live_bridge.qwen3omni_sidecar")

MODEL_DIR = ("var/hf_cache/hub/models--Qwen--Qwen3-Omni-30B-A3B-Instruct")
DEFAULT_SPEAKER = "Ethan"
TOOL_OPEN, TOOL_CLOSE = "<tool_call>", "</tool_call>"
SPECIAL_RE = re.compile(r"<\|[a-z_]+\|>")
THINK_RE = re.compile(r"<think>.*?</think>", re.S)
TOOL_RE = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)
MAX_TOOL_RESULT_CHARS = 6000


# ==================== pure logic (no torch)
def qwen_tools(tools: list[dict]) -> list[dict]:
    """Bridge tools (OpenAI function format, lower-case JSON schema) to Qwen's chat-template tools."""
    out = []
    for t in tools or []:
        fn = t.get("function") if isinstance(t, dict) and t.get("type") == "function" else None
        if not fn or not fn.get("name"):
            continue
        params = fn.get("parameters") or {"type": "object", "properties": {}}
        if params.get("type") == "object":
            params = {**params, "properties": params.get("properties") or {}}
        out.append({"type": "function", "function": {"name": fn["name"], "description": fn.get("description") or "",
                                                     "parameters": params}})
    return out


def _loads_lenient(s: str) -> Any:
    s = s.strip()
    try:
        return json.loads(s)
    except ValueError:
        pass
    import ast

    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        pass
    if s.count("{") > s.count("}"):  # cut off at the token limit
        try:
            return json.loads(s + "}" * (s.count("{") - s.count("}")))
        except ValueError:
            pass
    raise ValueError(s[:200])


def coerce_args(args: dict, tools: list[dict], name: str) -> dict:
    """Fix the usual small-model slips against the declared schema: numbers and booleans sent as strings."""
    schema = {}
    for t in tools or []:
        if t.get("function", {}).get("name") == name:
            schema = (t["function"].get("parameters") or {}).get("properties") or {}
    out = dict(args)
    for k, v in args.items():
        typ = (schema.get(k) or {}).get("type")
        if isinstance(v, str):
            try:
                if typ == "integer" and re.fullmatch(r"-?\d+", v.strip()):
                    out[k] = int(v)
                elif typ == "number":
                    out[k] = float(v)
                elif typ == "boolean" and v.strip().lower() in ("true", "false"):
                    out[k] = v.strip().lower() == "true"
            except ValueError:
                pass
    return out


def parse_model_output(raw: str, tools: Optional[list[dict]] = None) -> tuple[str, list[dict], list[str]]:
    """Split Qwen's raw text into (speech text, tool calls [{name, arguments}], parse errors)."""
    calls, errors = [], []
    for m in TOOL_RE.finditer(raw):
        body = m.group(1)
        if not body:
            continue
        try:
            obj = _loads_lenient(body)
            name = obj["name"]
            args = obj.get("arguments", obj.get("parameters", {})) or {}
            if isinstance(args, str):
                args = _loads_lenient(args)
            if not isinstance(args, dict):
                raise ValueError("arguments is not an object")
            calls.append({"name": str(name), "arguments": coerce_args(args, tools or [], str(name))})
        except (ValueError, KeyError, TypeError) as e:
            errors.append(f"unparsed tool call: {str(e)[:120]}")
    speech = TOOL_RE.sub("", raw)
    speech = THINK_RE.sub("", speech)
    speech = SPECIAL_RE.sub("", speech).replace(TOOL_OPEN, "").replace(TOOL_CLOSE, "").strip()
    return speech, calls, errors


class SpeechSplitter:
    """Turns streamed raw text into speech-only deltas: stops at <tool_call>, drops special tokens and <think>."""

    def __init__(self) -> None:
        self.raw = ""
        self.emitted = 0
        self.in_tool = False

    def feed(self, piece: str) -> str:
        self.raw += piece
        if self.in_tool:
            return ""
        text = THINK_RE.sub("", self.raw)
        cut = text.find(TOOL_OPEN)
        if cut >= 0:
            self.in_tool = True
            text = text[:cut]
        else:  # hold back a possible partial tag or special token
            tail = max(text.rfind("<"), -1)
            if tail >= 0 and ">" not in text[tail:]:
                text = text[:tail]
        text = SPECIAL_RE.sub("", text)
        delta = text[self.emitted:]
        self.emitted = len(text)
        return delta

    def finish(self) -> str:
        speech, _, _ = parse_model_output(self.raw)
        return speech[self.emitted:] if len(speech) > self.emitted else ""


def build_qwen_messages(system: str, messages: list[dict], frames_b64: list[str]) -> tuple[list[dict], list, list]:
    """Neutral messages to Qwen chat messages. Returns (messages, audio arrays 16 kHz float32, PIL images).

 The audio and image objects are placed inline in the content parts; the lists give the processor the same
 objects in order of appearance.
 """
    import numpy as np
    from PIL import Image

    audios: list = []
    images: list = []
    out: list[dict] = [{"role": "system", "content": system or ""}]
    for m in messages:
        role = m["role"]
        if role == "user":
            parts = []
            for p in m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]:
                if p["type"] == "audio":
                    a = np.frombuffer(base64.b64decode(p["pcm16_16k_b64"]), dtype="<i2").astype(np.float32) / 32768.0
                    audios.append(a)
                    parts.append({"type": "audio", "audio": a})
                else:
                    parts.append({"type": "text", "text": p["text"]})
            out.append({"role": "user", "content": parts})
        elif role == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                                     for c in m["tool_calls"]]
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "content": str(m.get("content", ""))[:MAX_TOOL_RESULT_CHARS]})
        else:
            raise ValueError(f"unknown role {role!r}")
    if frames_b64:
        imgs = []
        for f in frames_b64:
            im = Image.open(io.BytesIO(base64.b64decode(f))).convert("RGB")
            images.append(im)
            imgs.append({"type": "image", "image": im})
        if out[-1]["role"] == "user":
            out[-1]["content"] = list(out[-1]["content"]) + imgs
        else:
            out.append({"role": "user", "content": [{"type": "text", "text": "Current screen:"}] + imgs})
    return out, audios, images


# ==================== the engine (GPU)
def fp8_skip_modules(path: str, cfg: Any) -> list[str]:
    """Names of the Linear layers a block-wise FP8 checkpoint left in bf16 (no ``weight_scale_inv`` tensor).

 The checkpoint (marksverdhei/Qwen3-Omni-30B-A3B-FP8) names its skipped layers in ``ignored_layers``, a key
 transformers 4.57 does not read, so the list is rebuilt from the safetensors index: every Linear without a scale
 stays bf16. Built on the meta device, no weights are touched."""
    import torch
    from accelerate import init_empty_weights
    from transformers import Qwen3OmniMoeForConditionalGeneration

    with open(path + "/model.safetensors.index.json") as f:
        keys = json.load(f)["weight_map"]
    scaled = {k[: -len(".weight_scale_inv")] for k in keys if k.endswith(".weight_scale_inv")}
    with init_empty_weights():
        m = Qwen3OmniMoeForConditionalGeneration(cfg)
    return sorted(n for n, x in m.named_modules() if isinstance(x, torch.nn.Linear) and n not in scaled)


class QwenEngine:
    """Loads Qwen3-Omni once and answers turns. ``turn`` yields event dicts.

 ``quant="fp8"`` loads a block-wise FP8 checkpoint (weights stay FP8 on the GPU, dequantised per matmul by
 transformers' FineGrainedFP8 Triton kernels); the default loads bf16 as before."""

    def __init__(self, model_dir: str, speak: str, speaker: str, max_pixels: int, device: str = "cuda:0",
                 quant: str = "none", processor_path: Optional[str] = None) -> None:
        self.processor_path = processor_path
        self.model_dir, self.speak, self.speaker, self.quant = model_dir, speak, speaker, quant
        self.max_pixels, self.device = max_pixels, device
        self.model = None
        self.processor = None
        self.load_s: Optional[float] = None
        self.lock = threading.Lock()  # one turn at a time on the GPU
        self.talker_max_new_tokens = 1500  # about 2 minutes of speech at 12.5 codec frames per second

    def load(self) -> None:
        import glob

        import torch
        from transformers import AutoConfig, Qwen3OmniMoeForConditionalGeneration, Qwen3OmniMoeProcessor

        t0 = time.perf_counter()
        path = (glob.glob(self.model_dir + "/snapshots/*") or [self.model_dir])[0]
        cfg = AutoConfig.from_pretrained(path, local_files_only=True)
        cfg.enable_audio_output = self.speak == "talker"
        extra: dict = {}
        if self.quant == "fp8":
            skip = fp8_skip_modules(path, cfg)
            # transformers uses the checkpoint's own quantization_config over one passed to from_pretrained (FP8 is not
            # in its overridable list), so the skip list goes into the config dict itself.
            qc = dict(cfg.quantization_config)
            qc["modules_to_not_convert"] = skip
            cfg.quantization_config = qc
            LOG.info("fp8: %d Linear layers stay bf16", len(skip))
        self.model = Qwen3OmniMoeForConditionalGeneration.from_pretrained(
            path, config=cfg, dtype=torch.bfloat16, device_map={"": self.device}, attn_implementation="sdpa",
            local_files_only=True, **extra).eval()
        # the FP8 repo ships no chat_template.json: the processor always comes from the original checkpoint
        ppath = (glob.glob(self.processor_path + "/snapshots/*") or [self.processor_path])[0] if self.processor_path else path
        self.processor = Qwen3OmniMoeProcessor.from_pretrained(ppath, local_files_only=True)
        if self.quant == "fp8":
            # This checkpoint's "weight_scale_inv" is the quantisation multiplier (w_fp8 = w * scale, block max 448 / amax, values in
            # the thousands), the opposite of transformers' convention (w = w_fp8 * scale_inv). Loaded as is, the model emits only
            # "!" (NaN logits). Invert once; checked against a float reference matmul: relative error 2.6 percent.
            from transformers.integrations.finegrained_fp8 import FP8Linear

            n_inv = 0
            with torch.no_grad():
                for m in self.model.modules():
                    if isinstance(m, FP8Linear):
                        m.weight_scale_inv.data = 1.0 / m.weight_scale_inv.data.float()
                        n_inv += 1
            LOG.info("fp8: inverted %d weight scales", n_inv)
            # PreTrainedModel.dtype is the dtype of the FIRST floating parameter, which is FP8 for the talker; the model code
            # builds activations with it (user_talker_part), so report bf16, the real compute dtype.
            for sub in (self.model.thinker, getattr(self.model, "talker", None)):
                if sub is not None:
                    type(sub).dtype = property(lambda _s: torch.bfloat16)
        self.processor.image_processor.max_pixels = self.max_pixels
        self.load_s = time.perf_counter() - t0
        LOG.info("loaded in %.1f s, talker %s", self.load_s, cfg.enable_audio_output)

    def health(self) -> dict:
        h = {"ok": self.model is not None, "model_loaded": self.model is not None,
             "talker": self.speak == "talker", "speaker": self.speaker, "load_s": self.load_s, "quant": self.quant}
        if self.model is not None:
            try:
                import torch

                h["gpu_max_alloc_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
            except Exception:  # noqa: BLE001
                pass
        return h

    def turn(self, req: dict) -> Iterator[dict]:
        import torch
        from transformers.generation.streamers import BaseStreamer

        t0 = time.perf_counter()
        tools = qwen_tools(req.get("tools") or [])
        msgs, audios, images = build_qwen_messages(req.get("system", ""), req["messages"], req.get("frames") or [])
        text = self.processor.apply_chat_template(msgs, tools=tools or None, add_generation_prompt=True, tokenize=False)
        inputs = self.processor(text=text, audio=audios or None, images=images or None, return_tensors="pt",
                                padding=True, use_audio_in_video=False)
        inputs = inputs.to(self.model.thinker.device)
        for k, v in list(inputs.items()):  # floating features to the model dtype
            if hasattr(v, "is_floating_point") and v.is_floating_point():
                inputs[k] = v.to(torch.bfloat16 if self.quant == "fp8" else self.model.thinker.dtype)
        n_prompt = int(inputs["input_ids"].shape[1])
        tok = self.processor.tokenizer
        cfg = self.model.config.thinker_config
        n_audio = int((inputs["input_ids"] == cfg.audio_token_id).sum())
        n_image = int((inputs["input_ids"] == cfg.image_token_id).sum())
        splitter = SpeechSplitter()
        events: list[dict] = []  # filled by the streamer, drained by the loop below
        state = {"first": None, "ids": []}
        cv = threading.Condition()
        stop = threading.Event()  # set when the client went away (barge-in cancel): generate stops at its next token

        class _Cancelled(Exception):
            pass

        class Streamer(BaseStreamer):
            def __init__(self) -> None:
                self.skipped = False

            def put(self, value) -> None:
                if stop.is_set():
                    raise _Cancelled()
                if not self.skipped:  # the first call carries the prompt
                    self.skipped = True
                    return
                ids = value.reshape(-1).tolist()
                with cv:
                    if state["first"] is None:
                        state["first"] = time.perf_counter() - t0
                        events.append({"ev": "first_token", "t_s": round(state["first"], 4)})
                    state["ids"] += ids
                    d = splitter.feed(tok.decode(state["ids"], skip_special_tokens=False)[len(splitter.raw):])
                    if d:
                        events.append({"ev": "text", "text": d})
                    cv.notify()

            def end(self) -> None:
                with cv:
                    events.append({"ev": "_end"})
                    cv.notify()

        max_new = int(req.get("max_new_tokens") or 512)
        want_audio = self.speak == "talker"
        result_box: dict = {}

        def run() -> None:
            try:
                with torch.inference_mode():
                    kw = dict(**inputs, max_new_tokens=max_new, do_sample=False, streamer=Streamer(),
                              eos_token_id=151645, use_audio_in_video=False)
                    if want_audio:
                        kw.update(output_hidden_states=True, return_dict_in_generate=True)
                    r = self.model.thinker.generate(**kw)
                    result_box["r"] = r
            except _Cancelled:
                result_box["err"] = "cancelled"
                with cv:
                    events.append({"ev": "_end"})
                    cv.notify()
            except Exception as e:  # noqa: BLE001
                result_box["err"] = f"{type(e).__name__}: {e}"
                with cv:
                    events.append({"ev": "_end"})
                    cv.notify()

        with self.lock:
            th = threading.Thread(target=run, daemon=True)
            th.start()
            try:
                done = False
                while not done:
                    with cv:
                        while not events:
                            cv.wait(0.5)
                        batch, events[:] = list(events), []
                    for ev in batch:
                        if ev["ev"] == "_end":
                            done = True
                        else:
                            yield ev
                th.join()
                if "err" in result_box:
                    yield {"ev": "error", "message": result_box["err"]}
                    return
                thinker_s = time.perf_counter() - t0
                raw = tok.decode(state["ids"], skip_special_tokens=False)
                speech, calls, errors = parse_model_output(raw, tools)
                tail = splitter.finish()
                if tail:
                    yield {"ev": "text", "text": tail}
                for c in calls:
                    yield {"ev": "tool_call", "name": c["name"], "arguments": c["arguments"]}
                talker_s = 0.0
                if want_audio and speech.strip():
                    t1 = time.perf_counter()
                    wav = self._talk(result_box["r"], inputs["input_ids"], raw, req)
                    talker_s = time.perf_counter() - t1
                    pcm = (wav.clamp(-1, 1) * 32767).round().short().cpu().numpy().reshape(-1).astype("<i2").tobytes()
                    yield {"ev": "audio", "pcm24_b64": base64.b64encode(pcm).decode("ascii"), "talker_s": round(talker_s, 3)}
                yield {"ev": "done", "text": speech, "raw": raw, "parse_errors": errors,
                       "metrics": {"prompt_tokens": n_prompt, "audio_tokens": n_audio, "image_tokens": n_image,
                                   "completion_tokens": len(state["ids"]), "first_token_s": state["first"],
                                   "thinker_s": round(thinker_s, 3), "talker_s": round(talker_s, 3),
                                   "total_s": round(time.perf_counter() - t0, 3), "speaker": self.speaker}}
            finally:
                # a client that went away (the bridge cancels a turn on barge-in) closes this generator; stop the
                # generation and wait for it before the lock is released, so an abandoned turn never runs beside the next
                # one (before this, abandoned generations ran on to max_new_tokens and stalled the turns after them)
                if th.is_alive():
                    stop.set()
                    th.join(60)
                    LOG.info("turn cancelled: generation stopped")

    def _talk(self, thinker_result, input_ids, raw: str, req: dict):
        """Run the talker on the speech part only: replay the thinker result, cut before <tool_call>, through generate."""
        import torch

        res = thinker_result
        seq = res.sequences
        n_prompt = input_ids.shape[1]
        gen = seq[0, n_prompt:].tolist()
        tok = self.processor.tokenizer
        tool_id = tok.convert_tokens_to_ids(TOOL_OPEN)
        if tool_id in gen:
            m = gen.index(tool_id)
            while m > 0 and tok.decode(gen[m - 1:m]).strip() == "":  # drop trailing blank tokens before the tag
                m -= 1
            res = type(res)(**{**dict(res.items()), "sequences": seq[:, : n_prompt + m],
                               "hidden_states": res.hidden_states[:m]}) if m > 0 else res
        thinker = self.model.thinker
        original = thinker.generate
        thinker.generate = lambda *a, **k: res  # the real generate then runs only the talker and code2wav
        try:
            with torch.inference_mode():
                _, wav = self.model.generate(input_ids=input_ids, speaker=self.speaker, return_audio=True,
                                             thinker_max_new_tokens=1,
                                             talker_max_new_tokens=int(req.get("talker_max_new_tokens") or self.talker_max_new_tokens))
        finally:
            thinker.generate = original
        return wav


# ==================== http layer
def make_handler(engine: Any) -> type:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, fmt, *args) -> None:  # noqa: D401
            LOG.debug(fmt, *args)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?")[0] != "/healthz":
                self.send_error(404)
                return
            body = json.dumps(engine.health()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/turn":
                self.send_error(404)
                return
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            except ValueError:
                self.send_error(400, "bad json")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            gen = engine.turn(req)
            try:
                for ev in gen:
                    self.wfile.write((json.dumps(ev) + "\n").encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                LOG.warning("client went away mid-turn")
                gen.close()  # stops the generation now (engine.turn's finally), instead of letting it run on
            except Exception as e:  # noqa: BLE001
                LOG.exception("turn failed")
                try:
                    self.wfile.write((json.dumps({"ev": "error", "message": f"{type(e).__name__}: {e}"}) + "\n").encode())
                except OSError:
                    pass

    return Handler


def serve(engine: Any, port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("the sidecar binds loopback only")
    srv = ThreadingHTTPServer((host, port), make_handler(engine))
    srv.daemon_threads = True
    return srv


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8771)
    ap.add_argument("--speak", choices=["talker", "text"], default="talker")
    ap.add_argument("--speaker", default=DEFAULT_SPEAKER)
    ap.add_argument("--model-path", default=MODEL_DIR)
    ap.add_argument("--max-pixels", type=int, default=1280 * 720)
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--processor-path", default=MODEL_DIR, help="where the processor and chat template come from")
    ap.add_argument("--quant", choices=["none", "fp8"], default="none", help="fp8: block-wise FP8 checkpoint (see README)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    engine = QwenEngine(a.model_path, a.speak, a.speaker, a.max_pixels, a.device, a.quant, a.processor_path)
    engine.load()
    srv = serve(engine, a.port)
    LOG.info("sidecar ready on 127.0.0.1:%d (speak=%s, speaker=%s)", a.port, a.speak, a.speaker)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
