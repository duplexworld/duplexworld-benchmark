"""Fetch the DuplexWorld-Omni tasks and everything they use from Hugging Face, and put each file where the code expects it.

    pip install huggingface_hub
    python scripts/fetch_tasks.py                       # every world (about 700 MB)
    python scripts/fetch_tasks.py --world homeworld     # one world (repeat --world for more; `harness` for the harness data)
    python scripts/fetch_tasks.py --check               # only verify what is already in place

The code repository holds code; the 360 task files and their inputs, media, maps, models and audio live in the
`benchmark/` folder of the dataset CentificResearchLab/duplex-world-omni, laid out exactly as in this folder. Which
paths those are is listed in scripts/benchmark_paths.txt, and git ignores them. Every file is checked against the
sha256 in benchmark/MANIFEST.json; files already in place and correct are left alone, so the script can be rerun.
If the dataset needs a login, run `huggingface-cli login` first or set HF_TOKEN."""
import argparse, hashlib, json, os, shutil, sys
from pathlib import Path

REPO = 'CentificResearchLab/duplex-world-omni'
ROOT = Path(__file__).resolve().parents[1]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def wanted(path: str, worlds: list[str]) -> bool:
    if not worlds:
        return True
    return any(path.startswith(f'worlds/{w}/') or (w == 'harness' and path.startswith('harness/')) for w in worlds)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--world', action='append', default=[], help='a world folder name (computeruseworld, homeworld, minecraftworld, '
                    'pedestrianworld, drivingworld) or harness; default: everything')
    ap.add_argument('--repo', default=REPO)
    ap.add_argument('--revision', default=None, help='a dataset commit or tag, for an exact version (default: main)')
    ap.add_argument('--check', action='store_true', help='verify the files in place; download nothing')
    a = ap.parse_args()

    try:
        from huggingface_hub import hf_hub_download, snapshot_download
    except ImportError:
        sys.exit('needs huggingface_hub: pip install huggingface_hub')

    manifest = json.load(open(hf_hub_download(a.repo, 'benchmark/MANIFEST.json', repo_type='dataset', revision=a.revision)))
    files = {p: e for p, e in manifest['files'].items() if wanted(p, a.world)}
    todo = [p for p, e in files.items() if not ((ROOT / p).is_file() and (ROOT / p).stat().st_size == e['bytes']
                                                 and sha256(ROOT / p) == e['sha256'])]
    print(f'{len(files)} files wanted, {len(files) - len(todo)} already in place')
    if a.check:
        for p in todo[:20]:
            print('  missing or changed:', p)
        return 1 if todo else 0
    if not todo:
        return 0

    patterns = ['benchmark/**'] if not a.world else \
        [f'benchmark/harness/**' if w == 'harness' else f'benchmark/worlds/{w}/**' for w in a.world]
    cache = Path(snapshot_download(a.repo, repo_type='dataset', revision=a.revision, allow_patterns=patterns))
    bad = []
    for p in todo:
        src, dst = cache / 'benchmark' / p, ROOT / p
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if sha256(dst) != files[p]['sha256']:
            bad.append(p)
    if bad:
        print(f'{len(bad)} files did not match their sha256, e.g. {bad[:3]}', file=sys.stderr)
        return 1
    print(f'fetched {len(todo)} files into {ROOT}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
