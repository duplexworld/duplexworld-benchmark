# a footprint's colour and where it came from (OSM colour tags, else a palette by year built and use)
"""First iteration, the quickest legal source (spec C01): OSM `building:colour` or `roof:colour` where tagged;
otherwise a palette by the year built and use on the city's Assessor roll; otherwise by OSM building type.
Never Street View or Google. Each footprint records its colour_source.
"""
from __future__ import annotations

import re

DEFAULT = "#c9c3b8"

# base colour by the Assessor's use, a plain reading of downtown San Francisco's materials
USE = {
    "Single Family Residential": "#d9c7a7",   # painted wood and stucco
    "Multi-Family Residential": "#d4bc98",    # stucco and brick flats
    "Commercial Retail": "#cdb79a",
    "Commercial Office": "#a9b2bb",           # stone, concrete, glass
    "Commercial Hotel": "#c8ad8c",            # brick and terracotta
    "Commercial Misc": "#c2b8aa",
    "Miscellaneous/Mixed-Use": "#c9b9a3",
    "Industrial": "#b39a86",
    "Government": "#d3d0c4",
}

# base colour by OSM building type, where the roll has nothing
OSM_TYPE = {
    "apartments": USE["Multi-Family Residential"], "residential": USE["Multi-Family Residential"],
    "house": USE["Single Family Residential"], "retail": USE["Commercial Retail"],
    "commercial": USE["Commercial Misc"], "office": USE["Commercial Office"], "hotel": USE["Commercial Hotel"],
    "church": "#d8d2c2", "cathedral": "#d8d2c2", "school": "#cfc3ad", "university": "#cfc3ad",
    "government": USE["Government"], "parking": "#a7a7a2", "industrial": USE["Industrial"], "roof": "#b5b5ad",
}


def _era_shift(year: int | None) -> float:
    """Lightness by era: the brick and terracotta rebuild after 1906 darker, post-war concrete and glass lighter."""
    if year is None:
        return 0.0
    if year < 1920:
        return -0.08
    if year < 1946:
        return -0.03
    if year < 1980:
        return 0.04
    return 0.08


def _shade(hex_colour: str, k: float) -> str:
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    if k >= 0:
        r, g, b = (round(v + (255 - v) * k) for v in (r, g, b))
    else:
        r, g, b = (round(v * (1 + k)) for v in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def _valid(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}|#[0-9a-f]{3}|[a-z]+", v):
        return v
    return None


def pick(osm_tags: dict, year: int | None, use: str | None) -> tuple[str, str]:
    c = _valid(osm_tags.get("building:colour"))
    if c:
        return c, "osm:building:colour"
    c = _valid(osm_tags.get("roof:colour"))
    if c:
        return c, "osm:roof:colour"
    if use in USE:
        return _shade(USE[use], _era_shift(year)), "palette:assessor year built and use"
    t = osm_tags.get("building")
    if t in OSM_TYPE:
        return _shade(OSM_TYPE[t], _era_shift(year)), "palette:osm building type"
    if year:
        return _shade(DEFAULT, _era_shift(year)), "palette:assessor year built"
    return DEFAULT, "palette:default"
