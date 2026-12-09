# offline voices for California World's clips: each line said by Kokoro-82M on the CPU, from phonemes of our own (CMUdict), into a wav each
# copied from NYC World's scripts/speak.py (worlds/nycworld/scripts/speak.py, N15) changed: the
# interpreter and the model folder are config paths (paths.tts_python, paths.tts_data) with environment overrides, and
# speak runs this file in that interpreter from the harness's
"""Say lines with Kokoro-82M (hexgrad, Apache-2.0 weights; the ONNX export of kokoro-onnx, MIT) on the CPU, in an
environment of its own (onnxruntime and numpy; never the harness's interpreter).

From Python (the harness's interpreter)::

 from speak import speak, available
 speak([{"id": "radio_ad", "text": "...", "voice": "am_michael"}], out_dir)

runs this file in the interpreter of config ``paths.tts_python`` (``CALIFORNIAWORLD_TTS_PYTHON``), with the model folder
of ``paths.tts_data`` (``CALIFORNIAWORLD_TTS_DATA``). Both are empty by default: not available on this machine, and
``speak`` raises. From the shell::

 CALIFORNIAWORLD_TTS_DATA=<folder> <tts python> scripts/speak.py lines.json out_dir/

``lines.json`` is ``[{"id", "text", "voice"}]``; each line goes to ``out_dir/<id>.wav`` (24 kHz, mono, 16 bit), and
``out_dir/spoken.json`` lists what was said with which voice and its length. The words become Kokoro's phonemes
here, not by its usual front end (misaki, with espeak-ng and num2words, GPL and LGPL: not licences this world takes
for software): numbers and ordinals are spelled out in words, each word looked up in CMUdict (Carnegie Mellon
University, BSD-style licence) and its ARPAbet turned into Kokoro's American phonemes; a word not in it is spelled
letter by letter. The model folder holds ``kokoro-v1.0.onnx``, ``voices-v1.0.bin``, ``config.json`` and
``cmudict.dict`` (not in git; its ``provenance.json`` says where each came from). Nothing here is billed or goes over
the network."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {"tts_python": "CALIFORNIAWORLD_TTS_PYTHON", "tts_data": "CALIFORNIAWORLD_TTS_DATA"}
RATE = 24000
MAX_TOKENS = 500      # Kokoro takes at most 510 tokens a line, the start and end marks included
# ARPAbet to Kokoro's American phonemes (misaki's set: diphthongs as one letter, A eɪ, I aɪ, O oʊ, W aʊ, Y ɔɪ)
VOWELS = {"AA": "ɑ", "AE": "æ", "AH": "ʌ", "AO": "ɔ", "AW": "W", "AY": "I", "EH": "ɛ", "ER": "ɜɹ", "EY": "A",
          "IH": "ɪ", "IY": "i", "OW": "O", "OY": "Y", "UH": "ʊ", "UW": "u"}
CONSONANTS = {"B": "b", "CH": "ʧ", "D": "d", "DH": "ð", "F": "f", "G": "ɡ", "HH": "h", "JH": "ʤ", "K": "k", "L": "l",
              "M": "m", "N": "n", "NG": "ŋ", "P": "p", "R": "ɹ", "S": "s", "SH": "ʃ", "T": "t", "TH": "θ", "V": "v",
              "W": "w", "Y": "j", "Z": "z", "ZH": "ʒ"}
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}


# ---------------------------------------------------------------- the config (harness side; no yaml in the voices' environment)
def config_path(name: str) -> Path | None:
    """``paths.<name>`` of config/world.yaml, its environment variable first; None when both are empty."""
    value = os.environ.get(ENV[name])
    if not value:
        import yaml

        value = ((yaml.safe_load((ROOT / "config" / "world.yaml").read_text()) or {}).get("paths") or {}).get(name) or ""
    if not str(value).strip():
        return None
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


def available() -> bool:
    py, data = config_path("tts_python"), config_path("tts_data")
    return bool(py and data and py.exists() and (data / "kokoro-v1.0.onnx").is_file())


def speak(lines: list, out_dir: Path) -> list:
    """Say ``lines`` into ``out_dir`` in the voices' own interpreter; returns spoken.json's rows. Raises when the
 interpreter or the model folder is not configured (config paths.tts_python and paths.tts_data)."""
    py, data = config_path("tts_python"), config_path("tts_data")
    if not available():
        raise RuntimeError("no offline voices here: set config paths.tts_python and paths.tts_data "
                           "(CALIFORNIAWORLD_TTS_PYTHON, CALIFORNIAWORLD_TTS_DATA) to an onnxruntime environment and the Kokoro folder")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(lines, f)
    try:
        env = {**os.environ, ENV["tts_data"]: str(data)}
        subprocess.run([str(py), "-s", str(Path(__file__).resolve()), f.name, str(out_dir)], check=True, env=env, cwd=str(ROOT))
    finally:
        os.unlink(f.name)
    return json.loads((out_dir / "spoken.json").read_text())


# ---------------------------------------------------------------- the words as phonemes
def words_of(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " and " + words_of(n % 100))
    return words_of(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + words_of(n % 1000))


def ordinal(n: int) -> str:
    w = words_of(n).split()
    last = w[-1]
    w[-1] = ORD.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join(w)


def spell_numbers(text: str) -> str:
    text = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: ordinal(int(m.group(1))), text)
    text = re.sub(r"\b\d+\b", lambda m: words_of(int(m.group(0))), text)
    text = re.sub(r"\bE\b(?= )", "East", text)
    return re.sub(r"\bW\b(?= )", "West", text)


def load_dict(data: Path) -> dict:
    out = {}
    for line in (data / "cmudict.dict").read_text(encoding="utf-8").splitlines():
        parts = line.split("#")[0].split()
        if parts and "(" not in parts[0]:
            out.setdefault(parts[0].lower(), parts[1:])
    return out


def phonemes(word: str, cmu: dict) -> str:
    arpa = cmu.get(word.lower())
    if arpa is None and "'" in word:  # (you're, it's: the dictionary has them with the apostrophe, else without)
        arpa = cmu.get(word.lower().replace("'", ""))
    if arpa is None:  # (not in the dictionary: letter by letter)
        return " ".join(phonemes(ch, cmu) for ch in word.lower() if ch.isalpha() and ch in cmu)
    out = []
    for p in arpa:
        base, stress = re.match(r"([A-Z]+)(\d?)", p).groups()
        if base in VOWELS:
            v = VOWELS[base]
            if stress == "0" and base == "AH":
                v = "ə"
            if stress == "0" and base == "ER":
                v = "əɹ"
            out.append(("ˈ" if stress == "1" else "ˌ" if stress == "2" else "") + v)
        else:
            out.append(CONSONANTS.get(base, ""))
    return "".join(out)


def to_phonemes(text: str, cmu: dict) -> str:
    text = spell_numbers(text)
    out = []
    for tok in re.findall(r"[A-Za-z']+|[.,!?;:]", text):
        out.append(tok if tok in ".,!?;:" else phonemes(tok.strip("'"), cmu))
    s = " ".join(out)
    return re.sub(r" ([.,!?;:])", r"\1", s)


# ---------------------------------------------------------------- the voices' side (run in paths.tts_python)
def main() -> int:
    import numpy as np
    import onnxruntime as ort

    data = Path(os.environ.get(ENV["tts_data"]) or "")
    if not (data / "kokoro-v1.0.onnx").is_file():
        print(f"speak.py: no Kokoro model in {ENV['tts_data']} ({data})", file=sys.stderr)
        return 2
    lines = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    vocab = json.loads((data / "config.json").read_text())["vocab"]
    voices = np.load(data / "voices-v1.0.bin")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4  # (the CPU, shared: the GPU is busy)
    sess = ort.InferenceSession(str(data / "kokoro-v1.0.onnx"), opts, providers=["CPUExecutionProvider"])
    cmu = load_dict(data)
    spoken = []
    for ln in lines:
        ph = to_phonemes(ln["text"], cmu)
        ids = [vocab[c] for c in ph if c in vocab][:MAX_TOKENS]
        style = voices[ln["voice"]][len(ids)]
        audio = sess.run(None, {"tokens": np.array([[0, *ids, 0]], dtype=np.int64), "style": style.astype(np.float32),
                                "speed": np.array([float(ln.get("speed", 1.0))], dtype=np.float32)})[0].reshape(-1)
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
        with wave.open(str(out / f"{ln['id']}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm.tobytes())
        spoken.append({"id": ln["id"], "voice": ln["voice"], "seconds": round(len(pcm) / RATE, 3), "phonemes": ph})
    (out / "spoken.json").write_text(json.dumps(spoken, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
