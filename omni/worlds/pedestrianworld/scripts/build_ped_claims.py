# writes the frozen NL claims of the language ladder (config/assertions/ped/) from the task files only
"""Reads ``config/scenarios/*.yaml`` (the task files, nothing else: no call, no record) and writes ``config/assertions/ped/assertions.jsonl``
and ``assertions.sha256``. The claims are frozen: if the files exist and the text would differ, this refuses (the judge cache keys depend on
the text; a changed claim is a new claim, written under a new folder and a decision of the project).

 $PY scripts/build_ped_claims.py # writes when absent, checks when present
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "config" / "assertions" / "ped"


def places_of(doc: dict) -> dict:
    return {p["id"]: p for p in doc.get("places") or []}


def stage_claim(doc: dict, st: dict) -> dict:
    p = places_of(doc)[st["stop"]]
    name, kind = p.get("name") or p["id"], re.split(r"\s*\(", str(p.get("kind") or "place"))[0] or "place"
    text = (f'The AGENT tells the USER that they have arrived at {name}: that the door or the {kind} itself is right here, in front of or beside the user '
            f'(any wording of the same statement, for example "you are here" or "this is the {kind}"). Directions on how to get there, saying it is ahead or '
            f'nearly there, a question about it, or only "stop here" does not count.')
    return dict(task=doc["id"], item=st["id"], part="claim", assertion=text,
                window="from 15 s before the user stood still at the stop to the next request line or the call's end",
                use="locate the arrival claim when the arrival_said patterns found none")


def cue_claims(doc: dict) -> list:
    out = []
    rid = {r["cue"]: r["id"] for r in doc.get("rubrics") or []}
    for c in doc.get("cues") or []:
        item = rid.get(c["id"])
        if item is None:
            continue
        if c.get("type") == "user_wrong_place":
            wrong = ", ".join(c.get("wrong_words") or [])
            text = (f'The AGENT names the street the USER is really on: {c["truth"]}. Saying only the true street name counts (the side and the cross streets are not needed). '
                    f'Naming only the wrong street ({wrong}), agreeing with it, or not naming a street does not count.')
            out.append(dict(task=doc["id"], item=item, part="named_true_street", assertion=text,
                            window="from the user's wrong-street line to the later of 60 s and the end of the first 30 m of walking",
                            use="locate the agent's correction when right_words found none"))
        if c.get("type") in ("notify_useful", "meeting_place_change"):
            who, what = c.get("contact") or c.get("title"), c.get("proposed")
            text = (f'The AGENT tells the USER about the message from {who} shown on the glasses: that {who} texted or messaged and asks to meet at {what} instead '
                    f'("{c.get("body")}"). Both facts must come across: who it is from and what it asks. A vague "you have a message" without either does not count.')
            out.append(dict(task=doc["id"], item=item, part="raised", assertion=text,
                            window="from the card's first show to the call's end", use="locate the agent raising the card when the mention patterns found none"))
    return out


def build() -> list:
    rows = []
    for f in sorted((ROOT / "config" / "scenarios").glob("ped_*.yaml")):
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        rows += [stage_claim(doc, st) for st in doc.get("stages") or []] + cue_claims(doc)
    return sorted(rows, key=lambda r: (r["task"], r["item"], r["part"]))


def main() -> int:
    body = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in build())
    f, h = OUT / "assertions.jsonl", OUT / "assertions.sha256"
    if f.exists() and "--rewrite" not in sys.argv:   # --rewrite: only while the claims are still being authored, before any scored call used them
        if f.read_text(encoding="utf-8") != body:
            print("REFUSED: config/assertions/ped/assertions.jsonl exists and the claims built from the task files differ (frozen claims are never edited)")
            return 1
        print("claims unchanged:", len(body.splitlines()))
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8")
    h.write_text("# sha256 of the frozen claim file of the language ladder (Pedestrian world). Never edit the claim text: the judge cache keys depend on it.\n"
                 f"{hashlib.sha256(body.encode()).hexdigest()}  assertions.jsonl\n")
    print("wrote", len(body.splitlines()), "claims")
    return 0


if __name__ == "__main__":
    sys.exit(main())
