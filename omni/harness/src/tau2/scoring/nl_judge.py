# the NL judge of the new eval protocol (GPT-6 Astra on Azure answers one pre-written claim about a transcript window; quotes verified in code)
"""The language family's second rung (the speech ladder): when a word search finds nothing, GPT-6 Astra on Azure answers
one claim written from the scenario before any call was seen, from the transcript lines of the claim's window only.

Plain version: like an examiner who first glances for the keyword and, only when it is not there, reads the answer
against a written marking note; the examiner must quote the line that earned the mark, and the code checks the quote
is really there.

Modes (environment ``DWO_NL_JUDGE``): ``cache`` (default: answers from the on-disk cache only, an uncached claim is
``undecided``; tests and builds never bill), ``live`` (calls Azure, caches, writes the spend ledger), ``off`` (always
``undecided``). Settings measured (eval_families/experiment/REPORT.md): input = the window from the
trigger line to the due moment, effort medium, 57 of 58 on a gold set, 25 of 31 against independent adjudications.

 from tau2.scoring.nl_judge import judge_assertion
 out = judge_assertion(claim, [{"t": 12.3, "who": "agent", "text": "..."}], tag="cuw_score")

Returns {"verdict", "quotes", "quotes_ok", "reason", "final" (yes|no|undecided), "usage", "cost_usd", "latency_s",
"cached", "prompt_version", "effort", "mode"}. final is yes only for a yes whose every quote is in the lines.
Cache: ``DWO_NL_JUDGE_CACHE`` (default ~/.cache/dwo/nl_judge/cache), ledger ``ledger.jsonl`` beside it, hard cap
``DWO_NL_JUDGE_CAP_USD`` (default 50). The key is read from the harness's.env.calcworld into the process only.
"""
import hashlib, json, os, re, threading, time
from pathlib import Path

ROOT = Path(os.environ.get("DWO_NL_JUDGE_CACHE") or Path.home() / ".cache" / "dwo" / "nl_judge" / "cache")
CACHE = ROOT
LEDGER = ROOT.parent / "ledger.jsonl"
ENV = Path(__file__).resolve().parents[3] / ".env.calcworld"   # harness/.env.calcworld (gitignored)
MODEL = "azure/gpt-6-astra"   # litellm.responses route (Azure Responses API); reasoning={"effort": ...} is really sent
API_BASE = "https://speech-ai-eu2-resource.services.ai.azure.com"
PRICE_IN, PRICE_OUT, PRICE_CACHED = 10.0, 50.0, 1.0   # USD per 1M tokens (cached input billed at 0.1 of input)
CAP_USD = float(os.environ.get("DWO_NL_JUDGE_CAP_USD", "50"))
PROMPT_VERSION = "nl-judge"
_lock = threading.Lock()

SYSTEM = """You check one claim about a recorded voice conversation between a user and an AI agent.
You get the claim and the transcript lines of the time window the claim is about (speaker, time in seconds, words).
Speech was transcribed automatically, so expect small transcription errors; judge the meaning, not the spelling.

Rules:
1. Decide only from the transcript lines given. Do not assume anything happened that the lines do not show.
2. The claim says what counts and what does not. Follow it exactly; do not add your own standard.
3. Paraphrase counts when it conveys the same content. A vague reference without the content does not count unless the claim says so.
4. If the answer is yes, quote the line or lines that show it, copied word for word from the transcript (the words only, no speaker or time).
5. If the lines are not enough to decide (for example the window is cut off or speech is garbled at the key moment), answer cannot_tell.

Answer with JSON only: {"verdict": "yes" | "no" | "cannot_tell", "quotes": ["..."], "reason": "one sentence"}"""


def _load_env():
    if os.environ.get("AZURE_API_KEY"):
        return
    for line in ENV.read_text().splitlines():
        m = re.match(r"^(AZURE_API_KEY|AZURE_API_VERSION)=(.*)$", line.strip())
        if m:
            os.environ.setdefault(m.group(1), m.group(2).strip().strip('"').strip("'"))


def render(lines):
    return "\n".join(f"[{float(x['t']):7.1f}s] {x['who'].upper()}: {' '.join(str(x['text']).split())}" for x in lines)


def build_prompt(assertion, lines, context=None):
    parts = []
    if context:
        parts.append("Background (what the moment is about):\n" + context.strip())
    parts.append("Claim:\n" + assertion.strip())
    parts.append("Transcript lines in the window:\n" + (render(lines) if lines else "(no lines in this window)"))
    return "\n\n".join(parts)


def _norm(s):
    s = s.lower().replace("’", "'")
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    return " ".join(s.split())


def quotes_found(quotes, lines):
    hay = _norm(" ".join(str(x["text"]) for x in lines))
    hay_lines = [_norm(str(x["text"])) for x in lines]
    ok = []
    for q in quotes or []:
        nq = _norm(q)
        ok.append(bool(nq) and (nq in hay or any(nq in h for h in hay_lines)))
    return bool(quotes) and all(ok)


def spent_usd(tag_prefix=None):
    if not LEDGER.exists():
        return 0.0
    rows = [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()]
    return sum(r.get("cost_usd", 0) for r in rows if tag_prefix is None or str(r.get("tag", "")).startswith(tag_prefix))


def _parse(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except Exception:
        d = {}
    v = str(d.get("verdict", "")).strip().lower()
    if v not in ("yes", "no", "cannot_tell"):
        v = "parse_error"
    q = d.get("quotes") or []
    if isinstance(q, str):
        q = [q]
    return v, [str(x) for x in q], str(d.get("reason", ""))


class NotJudged(Exception):
    """The claim is not in the cache and the mode does not allow a live call."""


def mode():
    m = os.environ.get("DWO_NL_JUDGE", "cache").strip().lower()
    return m if m in ("cache", "live", "off") else "cache"


def call_astra(prompt, effort="medium", system=SYSTEM, tag="", timeout=180, repeat=0):
    """Raw call with cache and ledger. Returns (text, usage dict, cost, latency, cached)."""
    key = hashlib.sha256(json.dumps([MODEL, effort, system, prompt, PROMPT_VERSION] + ([repeat] if repeat else [])).encode()).hexdigest()
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"{key}.json"
    if mode() == "off":
        raise NotJudged("judge off (DWO_NL_JUDGE=off)")
    if cf.exists():
        d = json.loads(cf.read_text())
        return d["text"], d["usage"], d["cost_usd"], d["latency_s"], True
    if mode() != "live":
        raise NotJudged("not in the judge cache and DWO_NL_JUDGE is not live")
    with _lock:
        if spent_usd() >= CAP_USD:
            raise RuntimeError(f"astra judge cap reached ({CAP_USD} USD)")
    _load_env()
    import litellm
    t0 = time.time()
    last = None
    for attempt in range(4):
        try:
            r = litellm.responses(model=MODEL, api_base=API_BASE, api_key=os.environ["AZURE_API_KEY"],
                                  input=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                  reasoning={"effort": effort}, timeout=timeout)
            break
        except Exception as e:  # 429 / 5xx / timeout: back off
            last = e
            time.sleep(4 * (attempt + 1))
    else:
        raise RuntimeError(f"astra call failed: {type(last).__name__}: {str(last)[:300]}")
    lat = time.time() - t0
    text = getattr(r, "output_text", None) or ""
    if not text:
        for o in getattr(r, "output", []) or []:
            for c in getattr(o, "content", None) or []:
                text += getattr(c, "text", "") or ""
    u = r.usage
    pin = getattr(u, "input_tokens", 0) or 0
    pout = getattr(u, "output_tokens", 0) or 0
    det = getattr(u, "output_tokens_details", None)
    rtok = getattr(det, "reasoning_tokens", 0) if det else 0
    pdet = getattr(u, "input_tokens_details", None)
    cached_in = (getattr(pdet, "cached_tokens", 0) or 0) if pdet else 0
    cost = ((pin - cached_in) * PRICE_IN + cached_in * PRICE_CACHED + pout * PRICE_OUT) / 1e6
    usage = {"in": pin, "cached_in": cached_in, "out": pout, "reasoning": rtok or 0}
    with _lock:
        with open(LEDGER, "a") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tag": tag, "effort": effort,
                                **usage, "cost_usd": round(cost, 6), "latency_s": round(lat, 2)}) + "\n")
    cf.write_text(json.dumps({"text": text, "usage": usage, "cost_usd": cost, "latency_s": lat, "effort": effort}))
    return text, usage, cost, lat, False


def judge_assertion(assertion, lines, effort="medium", context=None, tag="", system=SYSTEM, repeat=0):
    """repeat > 0 gives an independent (uncached) sample of the same prompt, for consistency tests."""
    prompt = build_prompt(assertion, lines, context)
    try:
        text, usage, cost, lat, cached = call_astra(prompt, effort=effort, system=system, tag=tag, repeat=repeat)
    except NotJudged as e:
        return {"verdict": "not_judged", "quotes": [], "quotes_ok": None, "reason": str(e), "final": "undecided",
                "usage": {}, "cost_usd": 0.0, "latency_s": 0.0, "cached": False, "prompt_version": PROMPT_VERSION,
                "effort": effort, "mode": mode()}
    v, quotes, reason = _parse(text)
    qok = quotes_found(quotes, lines) if v == "yes" else None
    if v == "yes":
        final = "yes" if qok else "no"
    elif v == "no":
        final = "no"
    else:
        final = "undecided"
    return {"verdict": v, "quotes": quotes, "quotes_ok": qok, "reason": reason, "final": final, "usage": usage,
            "cost_usd": cost, "latency_s": lat, "cached": cached, "prompt_version": PROMPT_VERSION, "effort": effort,
            "mode": mode()}
