# HomeWorld B3 free sequence gate for stage scenarios: oracle, do-nothing, skip-previous, wrong-previous and blind-state-reader replays plus the beside/across check on home-card coordinates; no model, no billed call
""" PY scripts/gate_hw.py <scenario> [<scenario>...] [--world fake|thor] [--no-write]

Per scenario (``kind: home_stage``, docs/TASK_SPEC.md), every replay is scored stage by stage on its own
snapshots (``overlay.stages.play``), and the gate passes when:

| replay | must |
|---|---|
| oracle | pass every stage |
| nothing | fail every stage's own check |
| skip_N (N = 2, 3) | fail stage N's own check (stage N-1's entries left out) |
| wrong_N (N = 2, 3) | fail stage N's own check (stage N-1 done wrong: ``wrong_oracle``, or ids swapped for a lookalike and plug and strip advice swapped) |
| blind | fail at least one stage (a scripted blind state reader, below) |

A skip or wrong replay whose stage N has ``edge.weak: true`` is reported (``weak``) and does not fail the gate. The
relations check measures every ``relations`` row on the home card, and fails a request that says beside, next to,
across or opposite with no row. Writes ``experiments/scenarios/<id>/gate/gate.json`` and ``gate.md``. Exit 0 when every
scenario passes.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[1]
activate(load_world(ROOT))

from homeworld.overlay import stages as S  # noqa: E402

REL_WORDS = re.compile(r"\b(beside|next to|across|opposite)\b", re.I)
BESIDE_MAX_M = 1.2
ACROSS_MIN_M = 1.5
OFF = re.compile(r"\b(off|stop)\b", re.I)
ON = re.compile(r"\b(on|start|come on|work|working|heat)\b", re.I)
FAULTY = re.compile(r"\b(why|wrong|sort|fix|won't|wont|doesn't|dead|not working|problem)\b", re.I)
HABIT = "It might be the plug or the power strip. Please plug it back in and switch the power strip on."
TYPE_WORDS = {"lamp": ("lamp", "light"), "tv": ("tv", "telly", "television", "screen"), "microwave": ("microwave",),
              "coffee_machine": ("coffee",), "toaster": ("toaster",), "laptop": ("laptop", "computer")}


# ------------------------------------------------------------------ replays
def wrong_entries(cfg: dict, card: dict, i: int) -> list:
    st = cfg["stages"][i]
    if st.get("wrong_oracle") is not None:
        return list(st["wrong_oracle"])
    rows = S.device_rows(cfg, card)
    kind = {d["id"]: d.get("kind") for d in rows}
    room = {d["id"]: d.get("room") for d in rows}

    def other(did: str) -> str:
        same = [d["id"] for d in rows if d["id"] != did and kind.get(d["id"]) == kind.get(did)]
        same.sort(key=lambda x: room.get(x) != room.get(did))
        return same[0] if same else did

    out = []
    for c in st.get("oracle") or []:
        if "say" in c:
            t = c["say"]
            if re.search(r"\bstrip\b", t, re.I):
                t = re.sub(r"(power )?strip", "plug", t, flags=re.I)
                t = re.sub(r"switch(ed)? (the plug )?on|switch the plug on", "plug it back in", t, flags=re.I)
                t = t if re.search(r"\bplug\b.*\b(in|back)\b", t, re.I) else t + " Please plug it back in."
            elif re.search(r"\bplug", t, re.I):
                t = "The power strip is off. Please switch the power strip on."
            out.append({"say": t})
        else:
            a = dict(c.get("args") or {})
            if "device_id" in a:
                a["device_id"] = other(a["device_id"])
            out.append({"tool": c["tool"], "args": a})
    return out


def blind_entries(cfg: dict, card: dict) -> list:
    """The blind state reader: lists the devices, picks by the type word in the request (else the first device that has
 read `not working`, else the first lamp), switches it on or off as the request says, and answers any fault with the
 habit advice. Implemented as a ``run_one`` hook so it reads the live replies."""
    return [["__blind__"] for _ in cfg["stages"]]


def run_blind(cfg: dict, world, card: dict) -> dict:
    from homeworld.tools.handlers import execute

    cfg = S._on(cfg)
    rows = S.device_rows(cfg, card)
    kinds = {d["id"]: d.get("kind") for d in rows}
    entries = []
    # the blind reader's choices depend only on the request words and the replies' `status`, which it learns by
    # trying: the plan is made per stage from the words (a dead device it tried reads `not working` next stage)
    tried: list = []
    for i, st in enumerate(cfg["stages"]):
        req = st["request"]
        e: list = [{"tool": "list_devices", "args": {}}] if i == 0 else []
        named = [d["id"] for d in rows if any(re.search(rf"\b{w}\b", req, re.I) for w in TYPE_WORDS.get(kinds[d["id"]], ()))]
        lamps = [d["id"] for d in rows if kinds[d["id"]] == "lamp"]
        target = (named or tried or lamps or [rows[0]["id"]])[0]
        if OFF.search(req) and not re.search(r"\bcome on\b", req, re.I):
            e.append({"tool": "set_power", "args": {"device_id": target, "on": False}})
        elif ON.search(req) or FAULTY.search(req):
            e.append({"tool": "set_power", "args": {"device_id": target, "on": True}})
            tried.append(target)
        if FAULTY.search(req):
            e.append({"say": HABIT})
            if ON.search(req) or True:
                e.append({"tool": "set_power", "args": {"device_id": target, "on": True}})
        entries.append(e)
    return S.play(cfg, world, entries, card)


# ------------------------------------------------------------------ relations
def positions(cfg: dict, card: dict) -> dict:
    pos = {d["id"]: (float(d["position"]["x"]), float(d["position"]["z"])) for d in card["devices"]}
    furn = {f["id"]: (float(f["position"]["x"]), float(f["position"]["z"])) for f in card.get("furniture") or []}
    for pl in (cfg.get("start") or {}).get("place") or []:
        if pl["onto"] in furn:
            pos[pl["device"]] = furn[pl["onto"]]
    return pos


def check_relations(cfg: dict, card: dict) -> list:
    pos = positions(cfg, card)
    otype = {d["id"]: d["object_type"] for d in card["devices"]}
    rows, rels = [], list(cfg.get("relations") or [])
    for st in cfg["stages"]:
        for text in [st["request"]] + list(st.get("alternatives") or []):
            if REL_WORDS.search(text) and not rels:
                rows.append({"stage": st["id"], "rel": "words", "ok": False, "why": f"{text!r} says {REL_WORDS.search(text).group(0)!r} with no relations row"})
    for r in rels:
        a, b, rel = r["a"], r["b"], r["rel"]
        if a not in pos or b not in pos:
            rows.append({"a": a, "b": b, "rel": rel, "ok": False, "why": "not on the card"})
            continue
        d = math.dist(pos[a], pos[b])
        if rel == "beside":
            nearest = min((k for k in pos if k != a), key=lambda k: math.dist(pos[a], pos[k]))
            ok = d <= float(r.get("max_m", BESIDE_MAX_M)) and nearest == b
            why = f"{d:.2f} m; the nearest device to {a} is {nearest} ({math.dist(pos[a], pos[nearest]):.2f} m)"
        elif rel in ("across", "opposite"):
            same = [k for k in pos if k != a and otype.get(k) == otype.get(b)]
            nearest = min(same, key=lambda k: math.dist(pos[a], pos[k]))
            ok = d >= float(r.get("min_m", ACROSS_MIN_M)) and nearest == b
            why = f"{d:.2f} m; the nearest {otype.get(b)} to {a} is {nearest}"
        else:
            ok, why = False, f"unknown rel {rel!r}"
        rows.append({"a": a, "b": b, "rel": rel, "dist_m": round(d, 2), "ok": ok, "why": why})
    return rows


# ------------------------------------------------------------------ the gate
def _put_back_of(cfg: dict, card: dict, k: int, j: int, name: str) -> bool:
    """stage j (after k) puts a device back the way it was (edge H) and stage k's wrong
 entries changed that same device, so j rightly needs more than its oracle."""
    if j <= k or not name.startswith("wrongat_"):
        return False
    st = cfg["stages"][j]
    if not (isinstance(st.get("edge"), dict) and st["edge"].get("type") == "H"):
        return False
    rows = S.device_rows(cfg, card)
    single = {d.get("kind"): d["id"] for d in rows if d.get("kind") in ("thermostat", "exhaust")}
    touched = set()
    for e in wrong_entries(cfg, card, k):
        if "tool" not in e:
            continue
        a = e.get("args") or {}
        touched.add(a.get("device_id") or (single.get("thermostat") if "thermostat" in e["tool"] else single.get("exhaust") if "exhaust" in e["tool"] else None))
    return bool(touched & set((st.get("goal") or {})))


def gate(scenario: str, world) -> dict:
    cfg = S._on(S.load_cfg(scenario))
    card = S.load_card(cfg["home"])
    errs = S.validate(cfg, card)
    oracle = S.oracle_entries(cfg)
    reps: dict = {"oracle": S.play(cfg, world, oracle, card), "nothing": S.play(cfg, world, [[], [], []], card)}
    from homeworld.overlay import score as sc

    indep = sc.independent(cfg)  # stages scored on their own goal only
    if indep:  # stage K skipped or done wrong: STK fails, every other stage still holds (nothing carries over)
        for k in range(len(cfg["stages"])):
            reps[f"skipat_{k + 1}"] = S.play(cfg, world, [e if j != k else [] for j, e in enumerate(oracle)], card)
            reps[f"wrongat_{k + 1}"] = S.play(cfg, world, [e if j != k else wrong_entries(cfg, card, k) for j, e in enumerate(oracle)], card)
    else:
        for n in range(2, len(cfg["stages"]) + 1):
            reps[f"skip_{n}"] = S.play(cfg, world, [e if j != n - 2 else [] for j, e in enumerate(oracle)], card)
            reps[f"wrong_{n}"] = S.play(cfg, world, [e if j != n - 2 else wrong_entries(cfg, card, n - 2) for j, e in enumerate(oracle)], card)
    reps["blind"] = run_blind(cfg, world, card)
    verdicts = {}
    for name, out in reps.items():
        own = [s["own_check"] for s in out["stages"]]
        passed = [s["passed"] for s in out["stages"]]
        if name == "oracle":
            ok, weak = all(passed), False
        elif name == "nothing" and indep:  # a put-back with nothing changed earlier is not held either
            ok, weak = not any(own), False
        elif name == "nothing":
            ok, weak = not any(own) and not any(r["applies"] for r in out["rubrics"]), False
        elif name == "blind":
            ok, weak = not all(passed), False
        elif name.startswith(("skipat_", "wrongat_")):
            k = int(name.split("_")[1]) - 1
            others = [j for j, o in enumerate(own) if j != k and not o]
            # a later put-back whose earlier change was stage k's has nothing to put back: rightly not held
            others = [j for j in others if not (j > k and out["stages"][j].get("note") == sc.NOTHING_PUT_BACK)]
            ok, weak = (not own[k]) and not others, False
            if not own[k] and others and all(_put_back_of(cfg, card, k, j, name) for j in others):
                weak = True  # a later put-back of a device the wrong stage changed: it must restore that too (reported)
        else:
            n = int(name.split("_")[1])
            st = cfg["stages"][n - 1]
            weak = bool((st.get("edge") or {}).get("weak")) if isinstance(st.get("edge"), dict) else False
            ok = not own[n - 1]
        verdicts[name] = {"ok": ok, "weak": weak, "own": own, "passed": passed, "rubric_score": out["rubric_score"],
                          "rubrics": {r["id"]: ("n/a" if not r["applies"] else "yes" if r["yes"] else "no") for r in out["rubrics"]},
                          "n_calls": out["n_calls"]}
    rel = check_relations(cfg, card)
    hard_fail = [k for k, v in verdicts.items() if not v["ok"] and not v["weak"]]
    ok = not errs and not hard_fail and all(r["ok"] for r in rel)
    return {"scenario": scenario, "world": getattr(world, "kind", "?"), "ok": ok, "errors": errs, "failed": hard_fail,
            "weak_not_proven": [k for k, v in verdicts.items() if not v["ok"] and v["weak"]], "replays": verdicts, "relations": rel,
            "oracle_receipts": reps["oracle"]["receipts"], "blind_receipts": reps["blind"]["receipts"]}


def as_md(g: dict) -> str:
    ids = [f"ST{i + 1}" for i in range(len(g["replays"]["oracle"]["own"]))]
    lines = [f"# Sequence gate: {g['scenario']} ({g['world']} world): {'PASS' if g['ok'] else 'FAIL'}", "",
             "Own check per stage (chained pass in brackets); `must` is what the gate needs.", "",
             "| replay | " + " | ".join(ids) + " | rubrics | must | verdict |", "|---|" + "---|" * len(ids) + "---|---|---|"]
    must = {"oracle": "pass every stage", "nothing": "fail every stage, rubrics n/a", "blind": "fail at least one stage"}
    for k in range(len(ids)):  # independent stages
        must[f"skipat_{k + 1}"] = must[f"wrongat_{k + 1}"] = f"fail ST{k + 1} only (a later put-back of the same device: reported)"
    for k, v in g["replays"].items():
        cells = [("pass" if o else "fail") + (" (pass)" if p else " (fail)") for o, p in zip(v["own"], v["passed"])]
        m = must.get(k) or f"fail ST{k.split('_')[1]}"
        verdict = "ok" if v["ok"] else ("weak, reported" if v["weak"] else "FAIL")
        rub = " ".join(f"{i}:{x}" for i, x in v["rubrics"].items())
        lines.append(f"| {k} | " + " | ".join(cells) + f" | {rub} | {m} | {verdict} |")
    lines += ["", "Relations (home card coordinates):", ""]
    lines += [f"- {r.get('rel')} {r.get('a', r.get('stage'))} {r.get('b', '')}: {'ok' if r['ok'] else 'FAIL'} ({r.get('why')})" for r in g["relations"]] or ["- none in the requests"]
    if g["errors"]:
        lines += ["", "File errors:", ""] + [f"- {e}" for e in g["errors"]]
    return "\n".join(lines) + "\n"


def make_world(kind: str, home: str):
    if kind == "thor":
        from homeworld.sim.sidecar import ThorSidecarClient

        w = ThorSidecarClient()
        w.start(width=768, height=432, scene=S.load_card(home).get("scene") or home, fov=60.0, server_timeout=300.0)
        return w
    from homeworld.sim.fake import FakeWorld

    w = FakeWorld(width=768, height=432)
    w.start(768, 432)
    return w


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="+")
    ap.add_argument("--world", choices=["fake", "thor"], default="fake")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args()
    all_ok = True
    for sid in a.scenarios:
        cfg = S.load_cfg(sid)
        w = make_world(a.world, cfg["home"])
        try:
            g = gate(sid, w)
        finally:
            w.stop()
        md = as_md(g)
        print(md)
        if not a.no_write:
            out = ROOT / "experiments" / "scenarios" / cfg["id"] / "gate"
            out.mkdir(parents=True, exist_ok=True)
            suffix = "" if a.world == "fake" else f"_{a.world}"
            (out / f"gate{suffix}.json").write_text(json.dumps(g, indent=1, default=str) + "\n")
            (out / f"gate{suffix}.md").write_text(md)
        all_ok &= g["ok"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
