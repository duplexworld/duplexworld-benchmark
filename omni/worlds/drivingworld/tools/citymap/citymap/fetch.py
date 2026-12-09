# download one source file once, politely, and record its URL, date, licence, size and sha256
"""A source is downloaded to a temporary name and renamed when complete, so a broken download never looks like a
finished one. The provenance file is JSON: {"sources": {file name: {url, fetched, licence, size_bytes, sha256,
...}}}. A file already recorded with a matching sha256 is not downloaded again.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from pathlib import Path

import requests

CHUNK = 1 << 20


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def load_provenance(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {"sources": {}}


def save_provenance(path: Path, prov: dict) -> None:
    prov["sources"] = dict(sorted(prov["sources"].items()))
    path.write_text(json.dumps(prov, indent=1, ensure_ascii=False) + "\n")


def record(path: Path, provenance: Path, url: str, licence: str, **extra) -> dict:
    """Write (or refresh) the provenance entry of a file already on disk."""
    prov = load_provenance(provenance)
    entry = {"url": url, "fetched": dt.date.today().isoformat(), "licence": licence,
             "size_bytes": path.stat().st_size, "sha256": sha256(path), **extra}
    old = prov["sources"].get(path.name)
    if old and old.get("sha256") == entry["sha256"]:
        entry["fetched"] = old.get("fetched", entry["fetched"])
    prov["sources"][path.name] = entry
    save_provenance(provenance, prov)
    return entry


def download(url: str, out: Path, provenance: Path, licence: str, user_agent: str, retries: int = 4,
             **extra) -> dict:
    """Download url to out (unless it is already there and recorded), then record it."""
    prov = load_provenance(provenance)
    old = prov["sources"].get(out.name)
    if out.exists() and old and old.get("url") == url and old.get("size_bytes") == out.stat().st_size and \
            old.get("sha256") == sha256(out):
        print(f"{out.name}: already downloaded ({old['size_bytes']:,} bytes, sha256 as recorded)")
        return old
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    for attempt in range(retries):
        try:
            with requests.get(url, stream=True, timeout=120, headers={"User-Agent": user_agent}) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                n, t0 = 0, time.time()
                with open(part, "wb") as f:
                    for b in r.iter_content(CHUNK):
                        f.write(b)
                        n += len(b)
                if total and n != total:
                    raise IOError(f"short download: {n} of {total} bytes")
                print(f"{out.name}: {n:,} bytes in {time.time() - t0:.0f} s")
                last_modified = r.headers.get("Last-Modified")
            part.rename(out)
            break
        except requests.HTTPError as e:
            if e.response is not None and 400 <= e.response.status_code < 500:
                raise SystemExit(f"{out.name}: {e}") from e  # not there, or not for us: asking again will not help
            wait = 30 * 2 ** attempt
            print(f"{out.name}: {e}; again in {wait} s")
            time.sleep(wait)
        except (requests.RequestException, IOError) as e:
            wait = 30 * 2 ** attempt
            print(f"{out.name}: {e}; again in {wait} s")
            time.sleep(wait)
    else:
        raise SystemExit(f"{out.name}: could not download {url}")
    if last_modified:
        extra.setdefault("last_modified", last_modified)
    return record(out, provenance, url, licence, **extra)
