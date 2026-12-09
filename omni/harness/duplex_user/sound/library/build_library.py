# lab sound library, licensed room beds and sound events, each with source, author and licence
"""Build ``harness/duplex_user/sound/library/wav/*.wav`` and ``manifest.json`` from clearly licensed files only.

Plain version: a shelf of real sounds (air conditioning, a ticking clock, a dog, a door, a kettle, a phone), each
with a label that says where it came from, who made it and what the licence lets us do.

Rules: CC0 or public domain preferred, CC BY with attribution accepted; nothing NC, ND or SA;
no file without a published source and licence (so none of Tau's noise files). Sources used:
- Wikimedia Commons (licence read from each file page's machine-readable metadata at build time; a file whose
 licence is not one of the allowed ones is refused);
- OpenGameArt (one CC0 dog recording; licence read from its page by hand, recorded below);
- our own CUW assets made by ``worlds/computeruseworld/data/media/library/make_noise.py`` (CC0, ours), copied;
- one sound synthesized here (phone vibration), CC0, ours.

Every output is 16 kHz mono 16-bit, RMS-normalised to -20 dBFS (the mixer sets the final level), with 20 ms fades.
Downloads go to ``raw/`` (untrusted input: only ffmpeg reads them, never an interpreter).

 python build_library.py # fetch what is missing, rebuild wav/ and manifest.json
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RAW, OUT = HERE / "raw", HERE / "wav"
ROOT = HERE.parents[2]  # duplex-world-omni
CUW_NOISE = ROOT / "worlds/computeruseworld/data/media/library/audio/noise"
SR = 16000
UA = {"User-Agent": "DuplexLabSoundLibrary/0.1 (academic research; low volume; python-urllib)"}
ALLOWED = {"CC0", "Public domain", "Public Domain", "CC BY 4.0", "CC BY 3.0", "CC BY 2.0", "CC BY 2.5"}

# id, kind, Commons title, cut: ("all") | ("loudest", seconds) | ("range", start_s, end_s), worlds, description
COMMONS = [
    ("room_ac_hum_a", "room", "File:Air conditioner hum (Gravity Sound).wav", ("all",), ["office", "home"], "air conditioner hum"),
    ("room_ac_hum_b", "room", "File:Air conditioner hum 2 (Gravity Sound).wav", ("all",), ["office", "home"], "air conditioner hum, second unit"),
    ("room_ac_outdoor", "room", "File:Resident air-conditioned out door unit.ogg", ("all",), ["office", "home"], "outdoor AC unit through a window"),
    ("room_typing", "room", "File:Typing medium speed.ogg", ("all",), ["office"], "someone typing at medium speed"),
    ("room_typing_laptop", "room", "File:Laptop keyboard.ogg", ("all",), ["office"], "laptop keyboard typing"),
    ("room_clock_kitchen", "room", "File:LA2 kitchen clock.ogg", ("all",), ["home"], "plastic kitchen wall clock ticking"),
    ("room_clock", "room", "File:Clock ticking.ogg", ("all",), ["home"], "clock ticking"),
    ("room_fridge", "room", "File:Inside of refrigerator.ogg", ("all",), ["home"], "refrigerator buzz"),
    ("event_door_close", "event", "File:Close door (Gravity Sound).wav", ("all",), ["office", "home"], "a door closing"),
    ("event_door_old", "event", "File:Closing an old door.ogg", ("all",), ["home"], "an old door closing"),
    ("event_door_squeak", "event", "File:Squeaky door.ogg", ("loudest", 4.0), ["home"], "a squeaky door"),
    ("event_kettle_whistle", "event", "File:WWS Whistlingkettle.ogg", ("loudest", 6.0), ["home", "office"], "a stovetop kettle whistling"),
    ("event_kettle_boil", "event", "File:Electric kettle and a gastherme.ogg", ("loudest", 8.0), ["home", "office"], "an electric kettle coming to the boil"),
    ("event_doorbell", "event", "File:Electronic doorbell.ogg", ("all",), ["home"], "an electronic doorbell"),
    ("event_phone_ring_desk", "event", "File:WWS Telephone8211ringing.ogg", ("loudest", 6.0), ["office"], "a desk telephone ringing"),
    ("event_microwave", "event", "File:Microwave oven.ogg", ("range", 25.5, 32.0), ["home", "office"], "a microwave finishing and beeping"),
]
# OpenGameArt: licence read from the page (dual OGA-BY 3.0 and CC0; we take CC0),
OGA = [
    ("event_dog_bark", "event", "https://opengameart.org/sites/default/files/dog_barking_mono.wav",
     "https://opengameart.org/content/dog-barking-mono", "Brandon Morris (submitted by HaelDB)", "CC0",
     "https://creativecommons.org/publicdomain/zero/1.0/", ("loudest", 4.0), ["home", "office"], "a dog barking"),
]
OWN = [  # our own CC0 files made by CUW make_noise.py (worlds/computeruseworld/data/media/library/LICENSES.md)
    ("room_street", "room", "noise_street_bed.wav", ["office", "home"], "a street outside the window (synthesized)"),
    ("event_phone_ring", "event", "noise_phone_ring.wav", ["office", "home"], "a phone ringing twice (synthesized)"),
    ("event_door_knock", "event", "noise_door_knock.wav", ["office", "home"], "three knocks on a door (synthesized)"),
]


def _get(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        return
    for k in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url.split("?")[0], headers=UA), timeout=60) as r:
                data = r.read()
            dest.write_bytes(data)
            time.sleep(6)  # Wikimedia's upload servers answer 429 with Retry-After 600 to fast clients
            return
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(min(660, int(e.headers.get("Retry-After") or 30) + 15))
    raise RuntimeError(f"could not fetch {url}")


def _commons_meta(titles: list[str]) -> dict:
    p = {"action": "query", "format": "json", "titles": "|".join(titles), "prop": "imageinfo",
         "iiprop": "url|extmetadata|sha1", "iiextmetadatafilter": "LicenseShortName|Artist|LicenseUrl|Credit|ImageDescription"}
    u = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(p)
    d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30))
    strip = lambda s: unescape(re.sub(r"<[^>]+>", "", s or "")).strip()  # noqa: E731
    out = {}
    for pg in d["query"]["pages"].values():
        ii = pg["imageinfo"][0]
        em = ii.get("extmetadata", {})
        out[pg["title"]] = {"licence": strip(em.get("LicenseShortName", {}).get("value")),
                            "author": strip(em.get("Artist", {}).get("value")) or "not stated on the file page",
                            "licence_url": strip(em.get("LicenseUrl", {}).get("value")) or None,
                            "credit": strip(em.get("Credit", {}).get("value"))[:200],
                            "url": ii["url"], "page": ii["descriptionurl"], "source_sha1": ii.get("sha1")}
    return out


def _decode(src: Path) -> np.ndarray:
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0


def _cut(x: np.ndarray, cut: tuple) -> np.ndarray:
    if cut[0] == "range":
        return x[int(cut[1] * SR): int(cut[2] * SR)]
    if cut[0] == "loudest":
        n = int(cut[1] * SR)
        if len(x) <= n:
            return x
        e = np.convolve(x ** 2, np.ones(SR // 10), "same")
        c = np.cumsum(np.concatenate([[0], e]))
        hop = SR // 20
        starts = np.arange(0, len(x) - n, hop)
        best = starts[int(np.argmax(c[starts + n] - c[starts]))]
        return x[best: best + n]
    return x


def _finish(x: np.ndarray, kind: str) -> np.ndarray:
    if kind == "room":  # trim 0.3 s each end (recording handling noise)
        x = x[int(0.3 * SR): len(x) - int(0.3 * SR)] if len(x) > SR else x
    else:  # events: trim leading and trailing near-silence (40 dB under the peak frame)
        hop = SR // 100
        fr = x[: len(x) // hop * hop].reshape(-1, hop)
        db = 20 * np.log10(np.sqrt((fr ** 2).mean(1)) + 1e-9)
        on = np.nonzero(db > db.max() - 40)[0]
        if len(on):
            x = x[max(0, on[0] * hop - 800): min(len(x), (on[-1] + 1) * hop + 1600)]
    x = x - float(np.mean(x))
    rms = float(np.sqrt(np.mean(x ** 2))) or 1.0
    x = x * (10 ** (-20 / 20) / rms)
    peak = float(np.max(np.abs(x)))
    if peak > 0.98:  # keep peaks under full scale; such a file sits under -20 dBFS RMS and is levelled by the mixer
        x = x * (0.98 / peak)
    f = int(0.02 * SR)
    ramp = np.linspace(0, 1, f, dtype=np.float32)
    x[:f] *= ramp
    x[-f:] *= ramp[::-1]
    return x.astype(np.float32)


def _write(path: Path, x: np.ndarray) -> str:
    b = np.round(np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _phone_buzz() -> np.ndarray:
    """A phone vibrating on a desk: two 0.4 s buzzes, 0.25 s apart, repeated twice with a 1 s gap; a 165 Hz motor
 with harmonics and a little table rattle. Deterministic (seed 7). Ours, CC0."""
    rng = np.random.default_rng(7)
    t = np.arange(int(0.4 * SR)) / SR
    motor = sum(a * np.sin(2 * np.pi * f * t) for f, a in [(165, 1.0), (330, 0.5), (495, 0.3), (1320, 0.08)])
    rattle = rng.standard_normal(len(t)) * 0.15 * (np.sin(2 * np.pi * 165 * t) > 0.6)
    env = np.minimum(1, np.minimum(t / 0.02, (0.4 - t) / 0.03))
    buzz = (motor + rattle) * env
    gap, pause = np.zeros(int(0.25 * SR)), np.zeros(int(1.0 * SR))
    one = np.concatenate([buzz, gap, buzz])
    return np.concatenate([one, pause, one]).astype(np.float32)


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    meta = _commons_meta([c[2] for c in COMMONS])
    items = []
    for cid, kind, title, cut, worlds, desc in COMMONS:
        m = meta[title]
        if m["licence"] not in ALLOWED:
            print(f"REFUSED {cid}: licence {m['licence']!r}")
            continue
        src = RAW / (cid + Path(urllib.parse.urlparse(m["url"]).path).suffix)
        _get(m["url"], src)
        x = _finish(_cut(_decode(src), cut), kind)
        sha = _write(OUT / f"{cid}.wav", x)
        items.append({"id": cid, "kind": kind, "worlds": worlds, "description": desc, "file": f"wav/{cid}.wav",
                      "sha256": sha, "duration_s": round(len(x) / SR, 2), "source": "Wikimedia Commons",
                      "title": title, "page_url": m["page"], "file_url": m["url"], "source_sha1": m["source_sha1"],
                      "author": m["author"], "licence": m["licence"], "licence_url": m["licence_url"],
                      "attribution_required": m["licence"].startswith("CC BY"),
                      "modifications": f"decoded to 16 kHz mono, cut {list(cut)}, trimmed, RMS-normalised to -20 dBFS, 20 ms fades"})
    for cid, kind, url, page, author, lic, lic_url, cut, worlds, desc in OGA:
        src = RAW / f"{cid}.wav"
        _get(url, src)
        x = _finish(_cut(_decode(src), cut), kind)
        sha = _write(OUT / f"{cid}.wav", x)
        items.append({"id": cid, "kind": kind, "worlds": worlds, "description": desc, "file": f"wav/{cid}.wav", "sha256": sha,
                      "duration_s": round(len(x) / SR, 2), "source": "OpenGameArt", "page_url": page, "file_url": url,
                      "author": author, "licence": lic, "licence_url": lic_url, "attribution_required": False,
                      "licence_note": "the page lists OGA-BY 3.0 and CC0; used under CC0",
                      "modifications": f"decoded to 16 kHz mono, cut {list(cut)}, trimmed, RMS-normalised to -20 dBFS"})
    for cid, kind, name, worlds, desc in OWN:
        x = _finish(_decode(CUW_NOISE / name), kind)
        sha = _write(OUT / f"{cid}.wav", x)
        items.append({"id": cid, "kind": kind, "worlds": worlds, "description": desc, "file": f"wav/{cid}.wav", "sha256": sha,
                      "duration_s": round(len(x) / SR, 2), "source": "ours: CUW make_noise.py",
                      "page_url": None, "file_url": f"worlds/computeruseworld/data/media/library/audio/noise/{name}",
                      "author": "duplex-world-omni project", "licence": "CC0", "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                      "attribution_required": False, "modifications": "copied, RMS-normalised to -20 dBFS"})
    x = _finish(_phone_buzz(), "event")
    sha = _write(OUT / "event_phone_buzz.wav", x)
    items.append({"id": "event_phone_buzz", "kind": "event", "worlds": ["office", "home"],
                  "description": "a phone vibrating on a desk (synthesized)", "file": "wav/event_phone_buzz.wav", "sha256": sha,
                  "duration_s": round(len(x) / SR, 2), "source": "ours: build_library.py _phone_buzz", "page_url": None,
                  "file_url": None, "author": "duplex-world-omni project", "licence": "CC0",
                  "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/", "attribution_required": False,
                  "modifications": "synthesized, seed 7"})
    doc = {"built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "sample_rate": SR, "level": "-20 dBFS RMS",
           "rules": "CC0 or public domain preferred; CC BY with attribution accepted; no NC, ND or SA; no Tau files",
           "items": items}
    (HERE / "manifest.json").write_text(json.dumps(doc, indent=1))
    lines = ["# Lab sound library: licences and attribution", "",
             f"Built {doc['built_utc']} by build_library.py. One row per file in wav/. CC BY rows need the credit "
             "line shown in any release that includes the audio or a mix of it.", "",
             "| id | kind | licence | author | source |", "|---|---|---|---|---|"]
    for it in items:
        src = it["page_url"] or it["file_url"] or it["source"]
        lines.append(f"| {it['id']} | {it['kind']} | {it['licence']} | {it['author']} | {src} |")
    lines += ["", "Credit lines for CC BY files:", ""]
    for it in items:
        if it["attribution_required"]:
            lines.append(f"- \"{it['title'][5:]}\" by {it['author']}, {it['licence']} ({it['licence_url']}), "
                         f"{it['page_url']}; modified: {it['modifications']}.")
    (HERE / "LICENSES.md").write_text("\n".join(lines) + "\n")
    print(f"{len(items)} items")
    for it in items:
        print(f"  {it['id']:24s} {it['kind']:5s} {it['duration_s']:6.2f}s {it['licence']:14s} {it['author'][:40]}")


if __name__ == "__main__":
    main()
