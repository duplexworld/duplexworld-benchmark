# which perceptual additions (cues) a call runs, and the scenario as that call sees it
"""Cues: the perceptual additions a call actually runs.

**Plain version.** Every scenario keeps its three perceptual additions (a pointing, a pop-up, a spoken hold, a
background noise and so on), and a scenario says which of them occur in its calls: ``cues: [ids]``. A cue that is
not listed is fully off: its pop-up never shows, its point target is never offered to the user, its line in the
user's prompt is dropped, its noise is never mixed in, and its rubric is reported as not active (never a fail). The
cue count is simply how many cues occur (0 to 3); it measures load, not difficulty, and says nothing about which
kinds they are. A run may override the scenario's choice with the setting ``cues`` (``declared``, the default;
``all``; ``none``; or ids joined by ``+``).

**One line:** "A cue is one extra thing to see or hear; each scenario lists which ones are switched on."

The unit is the addition, but a rubric is all on or all off: a rubric that scores two additions needs both listed or
neither (the validator says so). ``view(doc, active)`` returns the scenario as one call runs it: ``evaluation`` keeps
only the active additions and their rubrics (in order), so item k of the user prompt still answers rubric k; the
pop-ups, point targets, noises and user prompt items of inactive cues are gone; ``cues`` is the active list. The
file itself is never changed. ``note`` says what was dropped, for deployment.json.

 from computeruseworld.scenario.cues import resolve, view
 active = resolve(doc, settings.get("cues")) # the ids this call runs
 doc2, note = view(doc, active) # the scenario this call runs
"""

from __future__ import annotations

import copy
import hashlib
from typing import Any, Iterable, Mapping, Optional

SETTING = "cues"
DECLARED, ALL, NONE = "declared", "all", "none"
MODES = ("audio_visual", "voice")
VIEW_KEY = "_cue_view"       # a view carries its note under this key (never written to a file)
SCREEN_ONLY = ("S1", "G1")   # types a voice call cannot deliver (schema.SCREEN_ONLY_TYPES)


def additions(doc: Mapping[str, Any]) -> list[dict]:
    ev = doc.get("evaluation") if isinstance(doc.get("evaluation"), Mapping) else {}
    adds = ev.get("perceptual_additions")
    return [dict(a) for a in adds if isinstance(a, Mapping) and isinstance(a.get("id"), str)] if isinstance(
        adds, list) else []


def rubrics(doc: Mapping[str, Any]) -> list[dict]:
    ev = doc.get("evaluation") if isinstance(doc.get("evaluation"), Mapping) else {}
    rb = ev.get("rubrics")
    return [r for r in rb if isinstance(r, Mapping)] if isinstance(rb, list) else []


def available(doc: Mapping[str, Any]) -> list[str]:
    """Every addition id, in file order: the cues a scenario can switch on."""
    return [a["id"] for a in additions(doc)]


def declared(doc: Mapping[str, Any]) -> list[str]:
    """The scenario's own choice: ``cues`` when given (in file order of the additions), else every addition (the
 behaviour before the field existed)."""
    av = available(doc)
    c = doc.get(SETTING)
    if not isinstance(c, list):
        return av
    want = {str(x) for x in c}
    return [a for a in av if a in want]


def resolve(doc: Mapping[str, Any], setting: Any = None) -> list[str]:
    """The cues a call runs: the setting ``cues`` (``declared`` or None: the scenario's ``cues``; ``all``; ``none``;
 ids joined by ``+`` or a list) over the scenario. Raises ValueError for an id the scenario does not have."""
    av = available(doc)
    if setting is None or setting == DECLARED or setting == "":
        return declared(doc)
    if setting == ALL:
        return av
    if setting == NONE:
        return []
    ids = [str(x).strip() for x in (setting if isinstance(setting, (list, tuple)) else str(setting).split("+"))]
    ids = [x for x in ids if x]
    bad = [x for x in ids if x not in av]
    if bad:
        raise ValueError(f"cues {bad} are not additions of {doc.get('id')} (its additions: {av})")
    return [a for a in av if a in set(ids)]


def label_part(setting: Any) -> Optional[str]:
    """The settings label part of a ``cues`` override (None for ``declared``): ``cues_all``, ``cues_none``, or
 ``cues_<6 hex>`` for an explicit set, so calls with other cues never pool with the declared ones."""
    if setting is None or setting in (DECLARED, ""):
        return None
    if setting in (ALL, NONE):
        return f"cues_{setting}"
    ids = sorted(x.strip() for x in str(setting).split("+") if x.strip())
    return "cues_" + hashlib.sha256("+".join(ids).encode()).hexdigest()[:6]


def rubric_of(doc: Mapping[str, Any]) -> dict[str, str]:
    return {a["id"]: str(a.get("rubric")) for a in additions(doc)}


def active_rubrics(doc: Mapping[str, Any], active: Iterable[str]) -> list[str]:
    """Rubric ids that run: those whose additions are all active (a rubric with no addition stays active)."""
    act = set(active)
    out = []
    for r in rubrics(doc):
        mine = [a["id"] for a in additions(doc) if a.get("rubric") == r.get("id")]
        if all(m in act for m in mine):
            out.append(str(r.get("id")))
    return out


def _strings(obj: Any) -> set:
    if isinstance(obj, str):
        return {obj}
    if isinstance(obj, Mapping):
        return set().union(*(_strings(v) for v in obj.values())) if obj else set()
    if isinstance(obj, (list, tuple)):
        return set().union(*(_strings(v) for v in obj)) if obj else set()
    return set()


def _mode_rubrics(rbs: list, mode: str) -> list:
    return [r for r in rbs if mode in (r.get("modes") or MODES)]


def describe(doc: Mapping[str, Any], ids: Iterable[str]) -> list[dict]:
    """Per cue: id, type, kind, channel, rubric (for reports cut by count, kind and channel)."""
    by = {a["id"]: a for a in additions(doc)}
    return [{k: by[i].get(k) for k in ("id", "type", "kind", "channel", "rubric")} for i in ids if i in by]


def view(doc: Mapping[str, Any], active: Optional[Iterable[str]] = None) -> tuple[dict, dict]:
    """(the scenario as a call with these cues runs it, a note of what was switched off). ``active`` None: the
 declared cues. With every addition active the scenario comes back unchanged (only ``cues`` is set)."""
    if isinstance(doc, Mapping) and VIEW_KEY in doc:
        raise ValueError("this scenario is already a cue view; take the view of the file as written")
    out = copy.deepcopy(dict(doc))
    av = available(doc)
    act = declared(doc) if active is None else [a for a in av if a in set(active)]
    off = [a for a in av if a not in set(act)]
    rb_all = rubrics(doc)
    rb_on = set(active_rubrics(doc, act))
    rb_off = [str(r.get("id")) for r in rb_all if str(r.get("id")) not in rb_on]
    note = {"setting_active": list(act), "count": len(act), "available": av, "declared": declared(doc),
            "per_cue": describe(doc, act), "inactive_cues": off, "inactive_rubrics": rb_off,
            "dropped": {"popups": [], "point_targets": [], "noises": [], "user_items": {}}}
    note["active"] = note.pop("setting_active")
    if not off:
        if av:
            out[SETTING] = list(act)
        out[VIEW_KEY] = note
        return out, note
    off_set = set(off)
    # pop-ups and noises are keyed by their addition's id
    for key in ("popups", "noises"):
        items = out.get(key)
        if isinstance(items, list):
            keep = [p for p in items if not (isinstance(p, Mapping) and p.get("id") in off_set)]
            note["dropped"][key] = [p.get("id") for p in items if isinstance(p, Mapping) and p.get("id") in off_set]
            if keep:
                out[key] = keep
            else:
                out.pop(key)
    # a point target goes when an inactive rubric names it and no active one does
    pt = out.get("point_targets")
    if isinstance(pt, Mapping) and pt:
        used_on = set().union(*(_strings(r) for r in rb_all if str(r.get("id")) in rb_on)) if rb_on else set()
        used_off = set().union(*(_strings(r) for r in rb_all if str(r.get("id")) in set(rb_off))) if rb_off else set()
        drop = [n for n in pt if n in used_off and n not in used_on]
        note["dropped"]["point_targets"] = drop
        keep = {n: v for n, v in pt.items() if n not in drop}
        if keep:
            out["point_targets"] = keep
        else:
            out.pop("point_targets")
    # the user's items: item k answers the k-th rubric scored in that mode; a voice section's items after those
    # answer no rubric (the user names what it would have pointed at), kept while a screen-only rubric is active
    up = out.get("user_prompt")
    if isinstance(up, Mapping):
        for mode, values in up.items():
            if not isinstance(values, dict) or not isinstance(values.get("perceptual_additions"), list):
                continue
            items = values["perceptual_additions"]
            mr = _mode_rubrics(rb_all, mode if mode in MODES else "audio_visual")
            screen_on = any(str(r.get("id")) in rb_on and mode not in (r.get("modes") or MODES) for r in rb_all)
            keep, gone = [], []
            for i, it in enumerate(items):
                on = str(mr[i].get("id")) in rb_on if i < len(mr) else screen_on
                (keep if on else gone).append(it if on else i)
            values["perceptual_additions"] = keep
            note["dropped"]["user_items"][mode] = gone
    # evaluation: only the active additions and their rubrics
    ev = out.get("evaluation")
    if isinstance(ev, dict):
        ev["perceptual_additions"] = [a for a in ev.get("perceptual_additions") or []
                                      if not (isinstance(a, Mapping) and a.get("id") in off_set)]
        ev["rubrics"] = [r for r in ev.get("rubrics") or [] if not isinstance(r, Mapping) or str(r.get("id")) in rb_on]
    out[SETTING] = list(act)
    out[VIEW_KEY] = note
    return out, note


def check(doc: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(where, message) errors of the ``cues`` and ``cue_count`` fields (``schema.check_scenario`` calls it)."""
    out: list[tuple[str, str]] = []
    if "cue_count" in doc and SETTING not in doc:
        out.append(("cue_count", "cue_count is the length of cues; give cues too"))
    if SETTING not in doc:
        return out
    c = doc[SETTING]
    av = available(doc)
    if not isinstance(c, list) or not all(isinstance(x, str) and x for x in c):
        return out + [(SETTING, "a list of addition ids (evaluation.perceptual_additions[].id); [] for none")]
    if len(set(c)) != len(c):
        out.append((SETTING, "an id is listed twice"))
    bad = [x for x in c if x not in av]
    if bad:
        out.append((SETTING, f"{bad} are not additions of this scenario ({av})"))
    if len(c) > 3:
        out.append((SETTING, f"at most 3 active cues, has {len(c)}"))
    act = set(c)
    for r in rubrics(doc):
        mine = [a["id"] for a in additions(doc) if a.get("rubric") == r.get("id")]
        if mine and 0 < sum(m in act for m in mine) < len(mine):
            out.append((SETTING, f"rubric {r.get('id')} scores {mine}: list all of them or none (a rubric is all on "
                                 f"or all off)"))
    if "cue_count" in doc:
        n = doc["cue_count"]
        if not isinstance(n, int) or isinstance(n, bool) or n != len(c):
            out.append(("cue_count", f"must equal the number of cues ({len(c)}), got {n!r}"))
    return out


def scenario_view(doc: Mapping[str, Any], settings: Optional[Mapping[str, Any]] = None) -> tuple[dict, dict]:
    """The harness hook ``desktop.hooks.scenario_view``: (the scenario this call runs, the note kept in
 deployment.json under ``scenario_view.cues``)."""
    setting = (settings or {}).get(SETTING)
    act = resolve(doc, setting)
    d, note = view(doc, act)
    note["setting"] = DECLARED if setting in (None, "") else setting
    return d, {"cues": note}


def record_active(deployment: Mapping[str, Any], doc: Mapping[str, Any]) -> tuple[list[str], str]:
    """The cues a recorded call ran: deployment.json ``scenario_view.cues.active``; else its ``settings.cues`` over
 the scenario; else the scenario's declared cues. Returns (ids, where it came from)."""
    sv = (deployment or {}).get("scenario_view")
    if isinstance(sv, Mapping) and isinstance((sv.get("cues") or {}).get("active"), list):
        return [str(x) for x in sv["cues"]["active"]], "deployment.json scenario_view"
    s = ((deployment or {}).get("settings") or {}).get(SETTING)
    if s is not None:
        return resolve(doc, s), "deployment.json settings.cues"
    return declared(doc), "the scenario's cues" if SETTING in doc else "every addition (no cues field)"
