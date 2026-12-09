# review fixes, the wall colour fallback for the few buildings the release gives only a roof colour
"""A copy of the 2D map's colour rules, so the 3D build reads nothing but the frozen release and this folder.

Copied from ``src/map2d/colour.py`` at commit e1fb301cdeac12be168e831b01ab4d186494bde8 (tag -map-2d-broadway,
the commit release the map2d release was frozen from; ``releases/the map2d release/manifest.json``), only the parts the 3D build uses:
the Landmarks Preservation Commission's materials and the palette by era and building class. It is a copy on
purpose: the 2D map may change after its release, and the 3D city must not change with it.

Used only where the release gives a building no wall colour of its own and its only colour is its roof's (two
buildings in the map2d release: Grand Central Terminal's green copper roof, the Secretariat's grey one).
"""
from __future__ import annotations

from typing import Optional

LPC_MATERIAL = [  # first word match wins, so the specific ones come first
    ("brownstone", "#6f4a3a"), ("red brick", "#9a5b45"), ("buff brick", "#c8ad86"), ("tan brick", "#c8ad86"),
    ("white brick", "#e2ddd2"), ("glazed brick", "#b9a58c"), ("brick", "#9e6650"), ("limestone", "#d6cdb6"),
    ("marble", "#e4e0d6"), ("pink granite", "#b9928a"), ("black granite", "#3e3d3c"), ("granite", "#9c9a96"),
    ("stucco", "#d9cfbd"), ("terra cotta", "#c47a54"), ("cast iron", "#7d7a74"), ("stainless", "#a7adb3"),
    ("steel", "#8e959b"), ("glass", "#8fa7b8"), ("concrete", "#b5b2aa"), ("sandstone", "#c5b08c"),
    ("stone", "#c5b79c"),
]

ERAS = [(1900, "before 1900"), (1930, "1900 to 1929"), (1960, "1930 to 1959"), (1990, "1960 to 1989"),
        (10000, "1990 on")]
GROUPS = {"residential": "ABCDRS", "office": "O", "hotel": "H", "commercial": "KL", "institutional": "IJMNPWY",
          "other": "EFGTUZQV"}
# era by group: masonry browns before the war, limestone and buff in the boom, steel and glass after
PALETTE = {
    "before 1900": {"residential": "#8a5a44", "office": "#9a7a62", "hotel": "#94705a", "commercial": "#8f6b55",
                    "institutional": "#a88f78", "other": "#7e6a5c"},
    "1900 to 1929": {"residential": "#a8705a", "office": "#c9b79a", "hotel": "#bfa284", "commercial": "#b59a7e",
                     "institutional": "#cfc2a8", "other": "#9c8a78"},
    "1930 to 1959": {"residential": "#b9a081", "office": "#cfc6b2", "hotel": "#c4b49a", "commercial": "#bcae98",
                     "institutional": "#d2cab8", "other": "#a59c8e"},
    "1960 to 1989": {"residential": "#a89f94", "office": "#8d969c", "hotel": "#9a9894", "commercial": "#a3a09a",
                     "institutional": "#b3aea4", "other": "#9a9890"},
    "1990 on": {"residential": "#93a3ad", "office": "#7fa3b8", "hotel": "#8aa0ae", "commercial": "#94a7b2",
                "institutional": "#a8b4b8", "other": "#9aa4a8"},
}
DEFAULT = "#b4b0a8"


def from_material(material: Optional[str]) -> Optional[str]:
    if not material:
        return None
    m = material.lower()
    for word, hexv in LPC_MATERIAL:
        if word in m:
            return hexv
    return None


def era_of(year: Optional[int]) -> Optional[str]:
    if not year or year < 1700:
        return None
    for limit, name in ERAS:
        if year < limit:
            return name
    return None


def group_of(bldgclass: Optional[str]) -> str:
    c = (bldgclass or " ")[0].upper()
    for g, letters in GROUPS.items():
        if c in letters:
            return g
    return "other"


def wall_of(material: Optional[str], year: Optional[int], bldgclass: Optional[str]) -> str:
    """A wall colour from the building's LPC material, else its era and class, else the default."""
    era = era_of(year)
    return from_material(material) or (PALETTE[era][group_of(bldgclass)] if era else DEFAULT)
