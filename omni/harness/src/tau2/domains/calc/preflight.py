# paid-run preflight for the calc domain (env names, prices, budget ledger, VM script); no calls
"""``python -m tau2.domains.calc.preflight --world <name or path> [--scenario ID] [--set k=v] [--calc-set k=v]``: is
everything a billed call of that world needs in place?

Loads ``.env.calcworld`` through ``tau2.domains.calc.envfile`` (so the aliases apply), then checks, with
file reads only (no billed call; the one network request is a ``GET /health`` of the local Fish server when
``user.tts.provider`` is fish_local):

1. every required environment variable is set. Only the NAME and "set" or "MISSING" are printed: never a
 value, a length or a prefix of one;
2. the world's calc config loads with the call's settings and ``--calc-set`` items, and ``USER_LLM_MODEL`` /
 ``ELEVENLABS_MODEL_ID`` (the latter for the elevenlabs provider only), when set, agree with it (compared here
 so that no value reaches the output); for fish_local, ``GET {base_url}/health`` answers 200, so a call never
 starts against a stopped server;
3. the budget: a positive per-episode cap and ledger cap, and every price the budget gate needs
 (``config.check_billed_run`` for the configured cohort);
4. the budget ledger: readable, its spent total, and headroom for one episode projection of the settings;
5. the VM bring-up script ``scripts/calcworld/vm_up.sh``, the measured VM notes and the OSWorld python.

Exit code 0 only when every check passes; 1 otherwise; 2 on a usage error.
"""

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from tau2.domains.calc.envfile import EnvLoadReport, load_calc_env

__all__ = ["PreflightResult", "required_env_names", "run_preflight", "main"]

_REPO_ROOT = Path(__file__).resolve().parents[4]
VM_UP_SCRIPT = _REPO_ROOT / "scripts" / "calcworld" / "vm_up.sh"
# compared against the config by name only (config.check_env_consistency would echo the values)
_MUST_EQUAL = (("USER_LLM_MODEL", "user.llm"), ("ELEVENLABS_MODEL_ID", "user.tts.model"))
RECOMMENDED_VM_URL = "http://127.0.0.1:15000"
# reported as set or unset, never gating (CALC_VM_PROVIDER and CALC_VM_URLS are printed with values)
OPTIONAL_ENV_NAMES = (
    "CALC_LUNA_AZURE_DEPLOYMENT",
    "CALC_OSWORLD_PYTHON",
    "CALCWORLD_CACHE",
    "CLIENT_PASSWORD",
    "TAU2_VOICE_ID_MATT_DELANEY",
    "USER_LLM_MODEL",
    "ELEVENLABS_MODEL_ID",
)


@dataclass
class PreflightResult:
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def good(self, text: str) -> None:
        self.lines.append(f"[ok]      {text}")

    def bad(self, text: str) -> None:
        self.lines.append(f"[FAIL]    {text}")
        self.problems.append(text)

    def note(self, text: str) -> None:
        self.lines.append(f"[info]    {text}")


def required_env_names(user_llm: str, live_key_env: str) -> tuple[str, ...]:
    """Variables a billed call cannot run without: the Live key, the user model route's keys, ElevenLabs."""
    names = [live_key_env]
    if user_llm.startswith("azure/"):
        names += ["AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION"]
    elif user_llm.startswith("openai/"):
        names += ["OPENAI_API_KEY"]
    names.append("ELEVENLABS_API_KEY")
    return tuple(names)


def _env_section(res: PreflightResult, env: Mapping[str, str], names: Sequence[str]) -> None:
    for name in names:
        if env.get(name):
            res.good(f"env {name}: set")
        else:
            res.bad(f"env {name}: MISSING")
    for name in OPTIONAL_ENV_NAMES:
        res.note(f"env {name}: {'set' if env.get(name) else 'unset'} (optional)")


def _ledger_section(res: PreflightResult, cfg) -> None:
    from tau2.domains.calc.gates import BudgetGate

    b = cfg.calc.budget
    path = cfg.resolve_path(b.ledger_path)
    label = cfg.call.label
    projection = (
        b.projection_for(label) * cfg.calc.run.horizon_s / b.projection_ref_s
        + b.user_side_bound_usd
    )
    entries: list[dict] = []
    if path.exists():
        try:
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip():
                    entries.append(json.loads(line))
        except (OSError, ValueError) as e:
            res.bad(f"budget ledger unreadable or corrupt ({type(e).__name__}); the gate refuses every episode")
            return
        res.good(f"budget ledger present, {len(entries)} line(s)")
    else:
        res.good("budget ledger absent: the first episode creates it (spent 0.00 USD)")
    spent = BudgetGate._spent_of(entries)
    headroom = b.ledger_cap_usd - spent
    line = (
        f"ledger spent {spent:.4f} USD of cap {b.ledger_cap_usd:.2f}; headroom {headroom:.4f}; "
        f"{label} episode projection {projection:.4f}"
    )
    runs = BudgetGate._runs_of(entries)  # runs as well as USD
    run_cap = getattr(b, "ledger_cap_runs", None)
    line += f"; runs {runs}" + (f" of cap {run_cap}" if run_cap is not None else " (no run cap)")
    if run_cap is not None and runs + 1 > run_cap:
        res.bad(line + ": the next episode would be refused (run cap)")
    elif spent + projection > b.ledger_cap_usd:
        res.bad(line + ": the next episode would be refused")
    else:
        res.good(line + f" (about {int(headroom // projection)} more episode(s) at the projection)")


def _fish_section(res: PreflightResult, tts, fish_health) -> None:
    """fish_local: the server answers ``GET {base_url}/health`` with 200 and the voice's reference files exist."""
    f = tts.fish_local
    if f is None:  # the config check refuses this already; kept so the section never raises
        res.bad("user.tts.fish_local is missing for provider fish_local")
        return
    if fish_health is None:
        from tau2.desktop.tts import FishLocalTTSBackend

        def fish_health(url: str) -> tuple[bool, str]:
            return FishLocalTTSBackend(url, voices_dir=f.voices_dir).health()

    ok, detail = fish_health(f.base_url)
    if ok:
        res.good(f"Fish TTS server {f.base_url}/health: {detail} (model {tts.model}, not billed)")
    else:
        res.bad(f"Fish TTS server {f.base_url}/health: {detail}; start it with fish_drama3/serve.sh")
    voices = Path(f.voices_dir)
    if (voices / f"{f.voice}.wav").is_file() and (voices / f"{f.voice}.txt").is_file():
        res.good(f"Fish voice {f.voice!r}: reference wav and txt present")
    else:
        res.bad(f"Fish voice {f.voice!r}: {f.voice}.wav and {f.voice}.txt missing in {f.voices_dir}")


def run_preflight(
    *,
    env_file: Optional[str] = None,
    call=None,
    env: Optional[dict] = None,
    vm_up_script: Path = VM_UP_SCRIPT,
    calc_set: Sequence[str] = (),
    fish_health=None,
) -> PreflightResult:
    """Every check; ``env`` defaults to ``os.environ`` (filled from the env file first). ``calc_set``: the call's
 ``--calc-set`` items; ``fish_health``: ``(base_url) -> (ok, detail)``, default a real ``GET /health`` (tests)."""
    from tau2.domains.calc.config import check_billed_run, load_calc_config
    from tau2.domains.calc.errors import CalcConfigError, CalcError

    env = os.environ if env is None else env
    res = PreflightResult()
    rep: EnvLoadReport = load_calc_env(env_file, env=env)
    if rep.disabled:
        res.note("env file step disabled (CALC_ENV_FILE is empty): relying on the shell environment")
    elif rep.found:
        res.good(
            f"env file read: {len(rep.loaded)} name(s) loaded, {len(rep.kept)} already set in the shell"
        )
    else:
        res.note("env file not found or disabled: relying on the shell environment")
    for target, alias in rep.aliased:
        res.note(f"env {target} taken from alias {alias}")
    for name in rep.defaulted:
        res.note(f"env {name} was unset: set to azure/<CALC_LUNA_AZURE_DEPLOYMENT or its default>")

    # config: loaded without the two "must equal" names, which are compared below by name only
    load_env = {k: v for k, v in env.items() if k not in dict(_MUST_EQUAL)}
    try:
        cfg = load_calc_config(call, tuple(calc_set), env=load_env)
    except CalcConfigError as e:
        res.bad(f"calc config refused: {e}")
        _env_section(res, env, ("GEMINI_API_KEY", "ELEVENLABS_API_KEY"))
        return res
    res.good(f"calc config loads: {cfg.source_path} (cohort {cfg.calc.run.cohort}, settings {cfg.call.label})")
    c = cfg.calc
    _env_section(res, env, required_env_names(c.user.llm, c.live.api_key_env))
    for name, key in _MUST_EQUAL:
        if name == "ELEVENLABS_MODEL_ID" and c.user.tts.provider != "elevenlabs":
            continue  # the env's ElevenLabs model says nothing about another provider's model
        got = env.get(name)
        want = c.user.llm if key == "user.llm" else c.user.tts.model
        if got and got != want:
            res.bad(f"env {name} is set but differs from calc.{key}: the loader refuses the run (fix or unset it)")
        elif got and name == "USER_LLM_MODEL":
            res.good(
                "USER_LLM_MODEL equals calc.user.llm; tau2 run --world uses it as --user-llm when that "
                "flag is left out, so all three agree"
            )
        elif name == "USER_LLM_MODEL":
            res.note('USER_LLM_MODEL unset: pass --user-llm equal to calc.user.llm (azure/<deployment>)')
    if c.user.tts.provider == "fish_local":
        _fish_section(res, c.user.tts, fish_health)
    provider, urls = env.get("CALC_VM_PROVIDER", ""), env.get("CALC_VM_URLS", "")
    res.note(f"CALC_VM_PROVIDER={provider!r} CALC_VM_URLS={urls!r} (config vm.provider {c.vm.provider})")
    if c.vm.provider != "urls" or c.vm.url_list != (RECOMMENDED_VM_URL,):
        res.note(
            f"recommended: CALC_VM_PROVIDER=urls CALC_VM_URLS={RECOMMENDED_VM_URL} after "
            f"scripts/calcworld/vm_up.sh --world {cfg.call.name} --setup {cfg.call.seed or '<seed>'}"
        )
    try:
        osworld_py = cfg.osworld_python(env)
    except CalcError:
        res.bad("OSWorld root unresolved: set CALC_OSWORLD_ROOT or OSWORLD_ROOT (grading needs it)")
    else:
        if Path(osworld_py).exists():
            res.good("OSWorld python exists")
        else:
            res.bad("OSWorld python does not exist (CALC_OSWORLD_PYTHON or <root>/.venv/bin/python)")

    # budget and prices
    b, p = c.budget, c.prices
    res.good(
        f"budget: cap {(format(b.cap_usd_per_episode, '.2f') + ' USD') if b.cap_usd_per_episode is not None else 'none'} per episode, ledger cap {b.ledger_cap_usd:.2f} USD"
    )
    try:
        check_billed_run(cfg)
    except CalcConfigError as e:
        res.bad(str(e))
    else:
        g = p.gemini_live
        res.good(
            "prices: gemini_live audio_in {} image_video_in {} text_in {} audio_out {} text_out {} per M; "
            "luna in {} out {} per M; tts {} per 1k chars".format(
                g.audio_in_per_mtok, g.image_video_in_per_mtok, g.text_in_per_mtok,
                g.audio_out_per_mtok, g.text_out_per_mtok, p.luna.in_per_mtok,
                p.luna.out_per_mtok, p.tts.per_kchar_usd,
            )
        )
    _ledger_section(res, cfg)

    # VM and files
    if vm_up_script.is_file():
        res.good(f"VM bring-up script present: {vm_up_script.relative_to(_REPO_ROOT) if vm_up_script.is_relative_to(_REPO_ROOT) else vm_up_script}")
    else:
        res.bad(f"VM bring-up script missing: {vm_up_script}")
    notes = cfg.resolve_path(c.vm.notes_path)
    if notes.is_file():
        res.good(f"VM notes present: {c.vm.notes_path}")
    else:
        res.bad(f"VM notes missing: {c.vm.notes_path}")
    return res


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m tau2.domains.calc.preflight",
        description="Check that a billed call of a desktop-VM world has every key, price, budget and VM file it "
        "needs. Prints variable names only, never values. Makes no network call.",
    )
    ap.add_argument("--env-file", default=None, help="env file (default: $CALC_ENV_FILE, else <repo>/.env.calcworld)")
    ap.add_argument("--world", required=True, help="a world name under the worlds folder, or a world folder")
    ap.add_argument("--scenario", default=None, help="a scenario id (default: the world's pilot scenario)")
    ap.add_argument("--set", dest="settings", action="append", default=[], metavar="NAME=VALUE",
                    help="a settings override, repeatable")
    ap.add_argument("--calc-set", dest="calc_set", action="append", default=[], metavar="KEY=VALUE",
                    help="a calc config override, as the run's --calc-set, repeatable")
    args = ap.parse_args(argv)
    from tau2.desktop.call import open_call

    world_call = open_call(args.world)
    scenario = args.scenario or world_call.desktop_value("pilot_scenario")
    call = open_call(world_call.world, scenario, args.settings)
    res = run_preflight(env_file=args.env_file, call=call, calc_set=args.calc_set)
    for line in res.lines:
        print(line)
    if res.ok:
        print(f"PREFLIGHT PASS: ready for a {call.name} {call.scenario} {call.label} episode")
        return 0
    print(f"PREFLIGHT FAIL: {len(res.problems)} problem(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
