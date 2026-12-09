# shared helpers of the universal call viewer: tolerant readers, paths kept relative, the check model
"""Helpers every world reader of the universal call viewer shares.

Nothing here names a machine path: the worlds folder is found from this file (``harness/../worlds``) or from
``$DWO_WORLDS_ROOT``, and every path that reaches a page is made relative (``rel_source``) or scrubbed (``scrub``).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from tau2.demo.core import nodash

HARNESS_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = HARNESS_ROOT.parent

YES, NO, NA = "yes", "no", "n/a"


# ------------------------------------------------------------------ files
def jload(p: Any, default: Any = None) -> Any:
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def jl(p: Any) -> list[dict]:
    out: list[dict] = []
    try:
        for ln in Path(p).read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                x = json.loads(ln)
            except ValueError:
                continue
            if isinstance(x, dict):
                out.append(x)
    except (OSError, TypeError):
        pass
    return out


def yload(p: Any, default: Any = None) -> Any:
    import yaml

    try:
        return yaml.safe_load(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return default


def fnum(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def r3(x: Any) -> Optional[float]:
    v = fnum(x)
    return None if v is None else round(v, 3)


def nd(x: Any) -> str:
    """Text for the page: no em or en dash, no run of hyphens (house rule)."""
    return nodash("" if x is None else str(x))


def cap1(s: Any) -> str:
    s = "" if s is None else str(s)
    return s[:1].upper() + s[1:]


def short(s: Any, n: int = 300) -> str:
    s = "" if s is None else (s if isinstance(s, str) else json.dumps(s, ensure_ascii=False))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def fmt_t(t: Any) -> str:
    v = fnum(t)
    if v is None:
        return ""
    m, s = divmod(int(round(v)), 60)
    return "%d:%02d" % (m, s)


# ------------------------------------------------------------------ where things are
def worlds_root() -> Path:
    env = os.environ.get("DWO_WORLDS_ROOT")
    return Path(env) if env else PROJECT_ROOT / "worlds"


def world_root(world: str) -> Path:
    return worlds_root() / world


def scenario_file(world: str, scenario: str, prefer: Iterable[str] = ()) -> Optional[Path]:
    """The scenario's yaml in the world's own config (``config/scenarios``, any depth, the shallowest first)."""
    base = world_root(world) / "config" / "scenarios"
    for sub in prefer:
        p = base / sub / ("%s.yaml" % scenario)
        if p.is_file():
            return p
    p = base / ("%s.yaml" % scenario)
    if p.is_file():
        return p
    hits = sorted(base.rglob("%s.yaml" % scenario), key=lambda x: (len(x.parts), str(x))) if base.is_dir() else []
    return hits[0] if hits else None


_ROOTS = re.compile(r"(?:/mnt|/media|/srv|/data[a-z0-9]*|/home/(?!user/)[^/\s\"'<>]+|/Users/[^/\s\"'<>]+)/[^\s\"'<>()\]\[,;]*")  # any machine's roots


def rel_source(p: Any) -> str:
    """A path as the page may show it: relative to the project folder when it is inside it, else its last two parts."""
    if p is None:
        return ""
    s = str(p)
    try:
        rp = Path(s).resolve()
        return str(rp.relative_to(PROJECT_ROOT.resolve()))
    except (ValueError, OSError):
        pass
    if s.startswith(str(PROJECT_ROOT) + "/"):
        return s[len(str(PROJECT_ROOT)) + 1:]
    parts = Path(s).parts
    return "/".join(parts[-2:]) if s.startswith("/") else s


def scrub(text: Any) -> str:
    """Text with every machine path made relative (inside the project) or cut to its last two parts."""
    s = "" if text is None else str(text)
    proj = str(PROJECT_ROOT) + "/"
    s = s.replace(proj, "")
    return _ROOTS.sub(lambda m: "<local>/" + (Path(m.group(0)).name or "folder"), s)


# ------------------------------------------------------------------ tiles
def tile(label: str, value: Any, tone: Optional[str] = None, title: Any = None) -> dict:
    t = {"label": label, "value": "" if value is None else str(value)}
    if tone:
        t["tone"] = tone
    if title:
        t["title"] = str(title)
    return t


def voice_tile(record_dir: Path) -> dict:
    try:
        from tau2.user.voices import page_tile

        return dict(tone="user", **page_tile(record_dir))
    except Exception as exc:  # noqa: BLE001 - a tile, never a reason to lose the page
        return tile("Voices", "not recorded", "user", "voice record unreadable: %s" % exc)


def silence_tile(record_dir: Path) -> dict:
    try:
        from tau2.user.silence import page_tile

        return dict(tone="user", **page_tile(record_dir))
    except Exception as exc:  # noqa: BLE001
        return tile("Silence notes / nudges", "not recorded", "user", "silence record unreadable: %s" % exc)


def money(usd: Any) -> str:
    v = fnum(usd)
    return "not recorded" if v is None else "%.2f USD" % v


# ------------------------------------------------------------------ the check model (stages and cues)
def evidence_block(title: Any, rows: Iterable[dict], model_label: Any = None, truth_label: Any = None,
                   moments: Iterable[dict] = ()) -> dict:
    """One evidence table: rows of what is compared, the model's output beside the ground truth."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        truth = r.get("truth")
        if isinstance(truth, dict) and set(truth) == {"pattern"}:
            truth = "matches %s" % truth["pattern"]
        out.append(dict(key=short(r.get("key"), 240), model=short(r.get("model"), 600), truth=short(truth, 600),
                        same=r.get("same") if isinstance(r.get("same"), bool) else None,
                        t=fnum(r.get("t"))))
    return dict(title=short(title, 200), model_label=model_label or "Model output", truth_label=truth_label or "Ground truth",
                rows=out, moments=[dict(t=fnum(m.get("t")), who=m.get("who"), text=short(m.get("text"), 300))
                                   for m in (moments or []) if isinstance(m, dict)])


def check(id: str, kind: str, name: Any, verdict: Optional[str], *, not_reached: bool = False, note: Any = "",
          what: Any = "", evidence: Optional[list] = None, scope: Any = "", t_met: Any = None, extra: Any = None) -> dict:
    """One stage or cue: ``verdict`` yes, no, n/a or None (not scored)."""
    return dict(id=str(id), kind=kind, name=nd(name), verdict=verdict, not_reached=bool(not_reached), note=nd(note),
                what=nd(what), evidence=evidence or [], scope=nd(scope), t_met=fnum(t_met), extra=extra or {})


def reach_items(reach: Any) -> dict:
    """``{id: item}`` of a reach block (``tau2.scoring.reach``), the one verdict every world writes."""
    if not isinstance(reach, dict):
        return {}
    return {str(i.get("id")): i for i in reach.get("items") or [] if isinstance(i, dict)}


def headline(checks: list[dict], void: bool) -> dict:
    """The three rates of one call, from its checks: all stages, all cues (applicable only), both.
 A call with no applicable cue has all cues = no (``tau2.scoring.reach`` DEFAULTS["no_rubrics"])."""
    st = [c for c in checks if c["kind"] == "stage"]
    cu = [c for c in checks if c["kind"] != "stage" and c["verdict"] in (YES, NO)]
    scored = [c for c in st if c["verdict"] in (YES, NO)]
    held = sum(1 for c in st if c["verdict"] == YES)
    yes = sum(1 for c in cu if c["verdict"] == YES)
    all_st = bool(st) and held == len(st)
    all_cu = bool(cu) and yes == len(cu)
    return dict(stages=len(st), stages_held=held, stages_scored=len(scored), cues=len(cu), cues_yes=yes,
                cues_na=sum(1 for c in checks if c["kind"] != "stage" and c["verdict"] == NA),
                all_stages=all_st, all_cues=all_cu, both=all_st and all_cu, void=bool(void),
                not_reached=[c["id"] for c in checks if c["not_reached"]])


def verdict_of(item: Any, default: Optional[str] = None) -> Optional[str]:
    v = (item or {}).get("verdict") if isinstance(item, dict) else None
    return v if v in (YES, NO, NA) else default
