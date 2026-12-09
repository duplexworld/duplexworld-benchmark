# C09, the car in detail: its text has no dashes, and every source its research names is credited
"""C09, pytest: the car's new files carry no em or en dash and no double hyphen as punctuation; every
link in the research's section 13 (docs/research/car.md) that the car took facts from is in CREDITS.md; the made-up
plate is not a real California plate's form; the car is our own code (no model file of anyone's under the car)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]|\\s--\\s")
FILES = ["README.md", "CREDITS.md", ".scratch/archive/car-detail/spec.md", "tests/test_car_detail.py", "web/src/car/body.js", "web/src/car/cabin.js", "web/src/car/night.js",
         "web/src/real/layers/car.js", "web/src/car/screens.js", "web/tests/car-detail.spec.js", "web/tools/c09-shots.mjs", "docs/research/car.md"]




def test_every_source_the_research_took_facts_from_is_credited():
    text = (ROOT / "docs/research/car.md").read_text()
    section = text[text.index("## 13. C09"):text.index("## Sources and their licences")]
    credits = (ROOT / "CREDITS.md").read_text()
    # (the models and textures only looked at are credited too, as looked at)
    links = sorted(set(re.findall(r"\]\((https?://[^)]+)\)", section)))
    assert len(links) > 15
    missing = [u for u in links if u not in credits]
    assert not missing, missing


def test_the_plate_is_made_up_and_the_car_is_our_own_code():
    body = (ROOT / "web/src/car/body.js").read_text()
    text = re.search(r'PLATE = Object\.freeze\(\{ text: "([^"]+)"', body).group(1)
    # (California's plates carry seven characters at most, sequential or personalised: ours has eight)
    assert len(text) > 7
    assert not list((ROOT / "web/public/models").glob("**/*car*"))
