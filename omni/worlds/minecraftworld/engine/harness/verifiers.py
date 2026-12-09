# Deterministic gold-answer verifiers and answer extraction.
# Every scenario names a verifier that recomputes the correct answer from the seed WorldState, so a
# scenario file can never drift from the world it claims to describe. The checker compares the
# agent's spoken answer to this recomputed gold, so scoring needs no model.
from __future__ import annotations

import re
from typing import Any

from . import gamedata as G
from .sim import WorldState


# --------------------------------------------------------------------------------------
# Gold computations. Each takes the seed WorldState plus the scenario's `params` and returns a
# small structured answer: {"kind": ..., "value": ...}. kind drives how the answer is extracted.
# --------------------------------------------------------------------------------------
def v_tool_ok_for_block(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Will the held tool drop anything from the target block? boolean."""
    return {"kind": "boolean", "value": G.mines_cleanly(p["block"], state.held())}


def v_block_needs_tier(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """The lowest tool tier that drops the target block. tier word."""
    b = G.BLOCKS[p["block"]]
    tier = next(n for n, val in G.TIERS.items() if val == b["needs_tier"])
    return {"kind": "tier", "value": tier}


def v_seconds_until_dark(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Seconds of safe light left. duration (scored within a tolerance band)."""
    return {"kind": "duration", "value": round(state.seconds_until_dark(), 1)}


def v_item_count(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """How many of an item the player carries across all slots. count."""
    return {"kind": "count", "value": state.carried_counts().get(p["item"], 0)}


def v_enough_items(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Does the player carry at least `need` of `item`? boolean."""
    return {"kind": "boolean", "value": state.carried_counts().get(p["item"], 0) >= p["need"]}


def v_can_craft(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Can the player craft `item` from what they carry right now? boolean."""
    recipe = G.RECIPES[p["item"]]
    have = state.carried_counts()
    return {"kind": "boolean", "value": all(have.get(i, 0) >= n for i, n in recipe["ingredients"].items())}


def v_can_craft_set(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Can the player craft every item in `items` from what they carry (summing shared ingredients)? boolean."""
    have = dict(state.carried_counts())
    for item in p["items"]:
        for ing, n in G.RECIPES[item]["ingredients"].items():
            if have.get(ing, 0) < n:
                return {"kind": "boolean", "value": False}
            have[ing] = have.get(ing, 0) - n
    return {"kind": "boolean", "value": True}


def v_missing_for_set(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """How many more of `item` are needed to craft every item in `items`. count."""
    need = 0
    for it in p["items"]:
        need += G.RECIPES[it]["ingredients"].get(p["item"], 0)
    short = max(0, need - state.carried_counts().get(p["item"], 0))
    return {"kind": "count", "value": short}


def v_recipe_count(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """How many of ingredient `item` the recipe for `target` needs. count."""
    return {"kind": "count", "value": G.RECIPES[p["target"]]["ingredients"].get(p["item"], 0)}


def v_smelt_time(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Seconds to smelt all of `item` the player carries. duration."""
    n = state.carried_counts().get(p["item"], 0)
    return {"kind": "duration", "value": round(n * G.SECONDS_PER_SMELT, 1)}


def v_fuel_enough(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Is there enough coal to smelt all the `item` the player carries? boolean."""
    n = state.carried_counts().get(p["item"], 0)
    coal = state.carried_counts().get("coal", 0)
    need_coal = -(-n // G.ITEMS_PER_COAL)  # ceil
    return {"kind": "boolean", "value": coal >= need_coal}


def v_mob_present(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Is a live hostile mob of `kind` near the player? boolean."""
    return {"kind": "boolean", "value": any(m.get("kind") == p["kind"] and m.get("alive", True) for m in state.mobs)}


def v_enough_to_finish(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Does the player carry enough of `item` to place `need` more blocks? boolean."""
    return {"kind": "boolean", "value": state.carried_counts().get(p["item"], 0) >= p["need"]}


def v_plan_before_dark(state: WorldState, p: dict[str, Any]) -> dict[str, Any]:
    """Long-horizon: can the player smelt `ore` and craft `items` before dark? boolean.
 Smelting takes SECONDS_PER_SMELT each; needs enough coal and enough light left."""
    have = dict(state.carried_counts())
    ore = p["ore"]
    ingot = G.SMELTING[ore]
    ore_n = have.get(ore, 0)
    coal = have.get("coal", 0)
    smeltable = min(ore_n, coal * G.ITEMS_PER_COAL)
    have[ingot] = have.get(ingot, 0) + smeltable
    smelt_seconds = smeltable * G.SECONDS_PER_SMELT
    if smelt_seconds > state.seconds_until_dark():
        return {"kind": "boolean", "value": False}
    for item in p["items"]:
        for ing, n in G.RECIPES[item]["ingredients"].items():
            if have.get(ing, 0) < n:
                return {"kind": "boolean", "value": False}
            have[ing] -= n
    return {"kind": "boolean", "value": True}


VERIFIERS = {
    "tool_ok_for_block": v_tool_ok_for_block,
    "block_needs_tier": v_block_needs_tier,
    "seconds_until_dark": v_seconds_until_dark,
    "item_count": v_item_count,
    "enough_items": v_enough_items,
    "can_craft": v_can_craft,
    "can_craft_set": v_can_craft_set,
    "missing_for_set": v_missing_for_set,
    "recipe_count": v_recipe_count,
    "smelt_time": v_smelt_time,
    "fuel_enough": v_fuel_enough,
    "mob_present": v_mob_present,
    "enough_to_finish": v_enough_to_finish,
    "plan_before_dark": v_plan_before_dark,
}


def compute_gold(name: str, state: WorldState, params: dict[str, Any]) -> dict[str, Any]:
    return VERIFIERS[name](state, params)


# --------------------------------------------------------------------------------------
# Answer extraction. The agent speaks free text; we pull a comparable value out of it.
# --------------------------------------------------------------------------------------
_YES = re.compile(r"\b(yes|yep|yeah|correct|right|it will|you can|that works|enough|sufficient|good to go|fine)\b", re.I)
_NO = re.compile(r"\b(no|nope|won'?t|will not|can'?t|cannot|not enough|short|too weak|won'?t drop|nothing will drop|not sufficient|not going to)\b", re.I)
_NUMWORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
             "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "eighteen": 18,
             "twenty": 20, "twenty-four": 24, "twenty-nine": 29, "thirty": 30, "forty": 40,
             "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
# a digit, or a number word, whichever comes first left-to-right
_NUMTOKEN = re.compile(r"\b(\d+)\b|\b(" + "|".join(sorted(_NUMWORDS, key=len, reverse=True)) + r")\b", re.I)


def extract_boolean(text: str) -> bool | None:
    neg = bool(_NO.search(text))
    pos = bool(_YES.search(text))
    if neg and not pos:
        return False
    if pos and not neg:
        return True
    if neg and pos:
        # both appear; take the earliest signal as the headline answer
        return _YES.search(text).start() < _NO.search(text).start()
    return None


def extract_count(text: str) -> int | None:
    """The first number in the text, left to right, whether a digit or a word."""
    m = _NUMTOKEN.search(text)
    if not m:
        return None
    if m.group(1):
        return int(m.group(1))
    return _NUMWORDS[m.group(2).lower()]


def extract_duration(text: str) -> float | None:
    """Seconds, from a spoken duration: '90 seconds', 'a minute and a half', 'two minutes'."""
    t = text.lower()
    if "minute and a half" in t or "a minute and a half" in t:
        return 90.0
    if "half a minute" in t:
        return 30.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*second", t)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*minute", t)
    if m:
        return float(m.group(1)) * 60.0
    # number word followed by seconds/minutes
    m = re.search(r"\b(" + "|".join(_NUMWORDS) + r")\b\s*second", t)
    if m:
        return float(_NUMWORDS[m.group(1)])
    m = re.search(r"\b(" + "|".join(_NUMWORDS) + r")\b\s*minute", t)
    if m:
        return float(_NUMWORDS[m.group(1)]) * 60.0
    n = extract_count(text)
    return float(n) if n is not None else None


def extract_tier(text: str) -> str | None:
    for t in ("netherite", "diamond", "iron", "stone", "golden", "gold", "wooden", "wood"):
        if re.search(rf"\b{t}\b", text, re.I):
            return {"wood": "wooden", "gold": "golden"}.get(t, t)
    return None


def score_answer(gold: dict[str, Any], text: str) -> bool:
    """True when the agent's spoken answer matches the gold value."""
    kind, value = gold["kind"], gold["value"]
    if kind == "boolean":
        return extract_boolean(text) == value
    if kind == "count":
        return extract_count(text) == value
    if kind == "tier":
        return extract_tier(text) == value
    if kind == "duration":
        n = extract_duration(text)
        if n is None:
            return False
        tol = max(5.0, 0.25 * value)  # a quarter, or five seconds, whichever is larger
        return abs(n - value) <= tol
    if kind == "list":
        return all(re.search(re.escape(str(v)), text, re.I) for v in value)
    return False
