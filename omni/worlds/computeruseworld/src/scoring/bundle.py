# the run bundle: everything the agent produced in one call, copied out so the run can be re-scored without the model
"""The run bundle of one real call.

**Plain version.** At the end of every real call (voice, audio-visual, text, the open models; not oracle replays),
while the VM is still up, this copies out everything the agent made: every file created or changed under /home/user
during the call, under the agent's own names and folders (caches and hidden app internals skipped), plus what the
checks read from the apps, the local sites and the mailbox. When the call is scored, the record's logs and the
scorer's collected state join it. So any run can be re-scored later, by a newer scorer, without the model and
without the VM.

Like a photographer's contact sheet kept with the negatives: the exam is over, but the whole answer sheet is filed,
and anyone can mark it again.

**One line:** after each real call we file a copy of everything the agent made, so the call can be marked again
any time.

Layout, ``var/cuw/run_bundles/<task_id>/<run_id>/`` (the blob set dwo-cuw-work backs it up)::

 files/<path under /home/user> the agent's files, its own names and folders
 files_by_task/<task_id>_<run_id>__<name> our traceable copies (hard links when possible); renamed only here,
 after the run; the VM's copy keeps its name
 state/apps/<app>.json each app's read-only snapshot (<app>.snapshot)
 state/sites/<site>/... each local site's tables, events, diff, history, mail (/__state)
 state/mail/thunderbird_snapshot.json the mail state the scorer reads; state/mail/root/... the mail root
 state/home_listing.json the home folder now, and what was deleted since setup
 state/baseline_listing.json the post-setup listing it was compared with
 state/collected/ the scorer's own collected folder (post/collected)
 state/record/ added at scoring: the record's logs and post/ (re-score from here)
 MANIFEST.json per file: vm_path, agent_name, saved_at, stage, bytes, sha256

The capture code is ``scripts/capture_gold.py``'s (home listing diff against the post-setup listing, app snapshots,
site dumps through /__state, mail root and thunderbird.snapshot), here behind a small port so a test can drive it
with a fake VM. It never raises into the call: every error is logged in the manifest and in ``bundle.log``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import tarfile
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Optional

SCHEMA = "cuw-run-bundle-1"
HOME = "/home/user"
BUNDLE_ROOT = Path("var/cuw/run_bundles")
GOLD_ROOT = Path("var/cuw/gold")
BASELINE_VM = "/tmp/cuw_home_baseline.tsv"     # written at the end of setup (bridge.harness.harness_setup)
MAX_FILE = 300 * 1024 * 1024
MAX_TOTAL = 3 * 1024 * 1024 * 1024
BUDGET_S = 240.0                               # the whole bundle; later steps are skipped and logged past it
SITE_QUERY = "/usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py"
# caches and the world's own installed tooling: never the agent's work (capture_gold.py's list)
SKIP_PARTS = ("/.cache/", "/Cache/", "/Code Cache/", "/GPUCache/", "/GrShaderCache/", "/ShaderCache/",
              "/CacheStorage/", "/ScriptCache/", "/DawnCache/", "/DawnGraphiteCache/", "/DawnWebGPUCache/",
              "/cache2/", "/__pycache__/", "/node_modules/", "/.cuw/", "/CachedData/", "/CachedExtensionVSIXs/",
              "/Crashpad/", "/crashes/", "/.thumbnails/", "/home/user/server/")
RECORD_SMALL = (".json", ".jsonl", ".sha256", ".txt", ".md")


def sha256_path(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jdump(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n")


def skipped_cache(path: str) -> bool:
    return any(s in path + "/" for s in SKIP_PARTS)


def hidden(path: str) -> bool:
    """A path under a hidden folder or a hidden file in the home folder (app internals: ~/.config, ~/.mozilla)."""
    rel = path[len(HOME):] if path.startswith(HOME + "/") else path
    return any(part.startswith(".") for part in rel.strip("/").split("/"))


def parse_listing(text: str) -> dict:
    """``find -printf '%s\\t%T@\\t%p\\n'`` -> {path: (size, mtime text)}."""
    out = {}
    for ln in (text or "").splitlines():
        parts = ln.split("\t", 2)
        if len(parts) == 3 and parts[0].isdigit():
            out[parts[2]] = (int(parts[0]), parts[1])
    return out


def home_listing(c: Any) -> dict:
    """{path: (size, mtime)} for every file under the home folder (the VM's find); ``c`` has ``sh``."""
    r = c.sh("find %s -xdev -type f -printf '%%s\\t%%T@\\t%%p\\n' 2>/dev/null; true" % shlex.quote(HOME), timeout=300)
    return parse_listing(r.get("output") or "")


def find_mail_root(c: Any) -> list[str]:
    r = c.sh("for d in /home/user /opt /var /srv /tmp; do find $d -maxdepth 5 -name seed_applied.json "
             "2>/dev/null; done | head -3", timeout=120)
    return sorted({os.path.dirname(x.strip()) for x in (r.get("output") or "").splitlines() if x.strip()})


def write_baseline(c: Any) -> dict:
    """At the end of setup: the home listing into ``BASELINE_VM`` on the VM itself (no transfer; about a second).
 Never raises: the report says what happened."""
    t0 = time.time()
    try:
        r = c.sh("find %s -xdev -type f -printf '%%s\\t%%T@\\t%%p\\n' > %s 2>/dev/null; wc -l < %s"
                 % (shlex.quote(HOME), BASELINE_VM, BASELINE_VM), timeout=120)
        n = str(r.get("output") or "").strip()
        return {"ok": n.isdigit(), "files": int(n) if n.isdigit() else None, "path": BASELINE_VM,
                "s": round(time.time() - t0, 2)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "s": round(time.time() - t0, 2)}


# ------------------------------------------------------------------ the VM side, behind a port
class VMBundlePort:
    """What the bundle needs from a live VM, on ``VMClient``. A test passes a fake with the same methods."""

    def __init__(self, client: Any):
        self.c = client

    def listing(self) -> dict:
        return home_listing(self.c)

    def baseline(self) -> Optional[dict]:
        r = self.c.sh("cat %s 2>/dev/null || echo NOBASELINE" % BASELINE_VM, timeout=120)
        out = str(r.get("output") or "")
        return None if out.strip() == "NOBASELINE" else parse_listing(out)

    def mail_roots(self) -> list[str]:
        return find_mail_root(self.c)

    def mail_listing(self, root: str) -> list[str]:
        r = self.c.sh("find %s -xdev -type f 2>/dev/null; true" % shlex.quote(root), timeout=120)
        return [x for x in str(r.get("output") or "").splitlines() if x.strip()]

    def fetch_many(self, paths: list[str], dest: Path) -> list[str]:
        """Every path into ``dest/<path without the leading />`` in one tar; the paths that came back."""
        if not paths:
            return []
        lst, tar = "/tmp/cuw_bundle_list.txt", "/tmp/cuw_bundle.tar"
        self.c.upload_bytes(("\n".join(paths) + "\n").encode(), lst)
        self.c.sh("rm -f %s; tar -cf %s --ignore-failed-read --verbatim-files-from -T %s 2>/dev/null; true"
                  % (tar, tar, lst), timeout=900)
        resp = self.c.session.post(self.c.base_url + "/file", data={"file_path": tar}, timeout=1800, stream=True)
        resp.raise_for_status()
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            tp = Path(td) / "b.tar"
            with open(tp, "wb") as f:
                for chunk in resp.iter_content(1 << 20):
                    f.write(chunk)
            with tarfile.open(tp) as tf:
                tf.extractall(dest, filter="data")
        self.c.sh("rm -f %s %s" % (tar, lst), timeout=60)
        return [p for p in paths if (dest / p.lstrip("/")).is_file()]

    def has_site_door(self, site: str) -> bool:
        tok = "/opt/cuw/sites/%s/state/state.token" % site
        return self.c.sh("test -f %s && echo YES || echo NO" % tok, timeout=30).get("output", "").strip() == "YES"

    def site_query(self, site: str, path: str) -> dict:
        r = self.c.execute(shlex.split(SITE_QUERY) + [site, path], timeout=120)
        try:
            return json.loads(r.get("output") or "")
        except ValueError:
            return {"ok": False, "error": "not JSON", "output": str(r.get("output"))[:2000],
                    "returncode": r.get("returncode")}

    def app_op(self, op: str, args: dict) -> dict:
        from ..vm.app_ops import core

        r = self.c.run_python(core.run_python_code({"op": op, "args": args or {}, "lock_wait_s": 20}), timeout=120)
        return core.parse_reply((r or {}).get("output"))


# ------------------------------------------------------------------ naming
def run_id_of(record_dir: Path) -> str:
    """The call's name (``--save-to``): the folder above ``record`` in.../<name>/record/artifacts/<task>/<sim>/calc;
 else the simulation folder's name."""
    parts = Path(record_dir).resolve().parts
    if "record" in parts:
        i = len(parts) - 1 - parts[::-1].index("record")
        if i > 0:
            return parts[i - 1]
    sim = [p for p in parts if p.startswith("sim_")]
    return sim[-1] if sim else Path(record_dir).name


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+-]+", "_", str(s)).strip("_") or "x"


def task_name(task_id: str, run_id: str, vm_path: str, taken: set) -> str:
    """``<task_id>_<run_id>__<the agent's file name>``; a second file of the same name gets its folders too."""
    base = os.path.basename(vm_path)
    name = "%s_%s__%s" % (task_id, run_id, base)
    if name in taken:
        rel = os.path.relpath(vm_path, HOME) if vm_path.startswith(HOME + "/") else vm_path.lstrip("/")
        name = "%s_%s__%s" % (task_id, run_id, rel.replace("/", "__"))
    taken.add(name)
    return name


def should_bundle(record_dir: Path) -> tuple[bool, str]:
    """(yes, why): not when ``CUW_RUN_BUNDLE`` is 0, off or no, and not for an oracle replay (the text call's
 ``deployment.json`` says ``text_mode.agent: oracle``)."""
    if str(os.environ.get("CUW_RUN_BUNDLE", "")).strip().lower() in ("0", "off", "no", "false"):
        return False, "CUW_RUN_BUNDLE is off"
    dep = Path(record_dir) / "deployment.json"
    try:
        d = json.loads(dep.read_text()) if dep.is_file() else {}
    except (OSError, ValueError):
        d = {}
    agent = str(((d.get("text_mode") or {}).get("agent")) or "").lower()
    if agent == "oracle":
        return False, "an oracle replay (text_mode.agent: oracle)"
    return True, "a real call"


def bundle_root() -> Path:
    return Path(os.environ.get("CUW_RUN_BUNDLE_ROOT") or BUNDLE_ROOT)


# ------------------------------------------------------------------ the writer
class Bundle:
    def __init__(self, doc: dict, record_dir: Path, port: Any, root: Optional[Path] = None,
                 budget_s: float = BUDGET_S):
        self.doc, self.record, self.port = doc, Path(record_dir), port
        self.task_id = safe(doc.get("id") or "unknown")
        self.run_id = safe(run_id_of(self.record))
        base = Path(root or bundle_root()) / self.task_id
        out = base / self.run_id
        if out.exists() and (out / "MANIFEST.json").is_file():
            prev = json.loads((out / "MANIFEST.json").read_text()).get("record_dir")
            if prev and Path(prev) != self.record.resolve():
                sim = next((p for p in self.record.resolve().parts if p.startswith("sim_")), "")
                self.run_id = safe("%s_%s" % (self.run_id, sim[4:12] or int(time.time())))
                out = base / self.run_id
        self.out = out
        self.t0 = time.time()
        self.budget_s = budget_s
        self.errors: list[str] = []
        self.skipped: list[dict] = []
        self.log_lines: list[str] = []

    def log(self, msg: str) -> None:
        self.log_lines.append("%.1f %s" % (time.time() - self.t0, msg))

    def over(self, step: str) -> bool:
        if time.time() - self.t0 > self.budget_s:
            self.errors.append("%s skipped: past the %.0f s budget" % (step, self.budget_s))
            return True
        return False

    def step(self, name: str, fn) -> Any:
        if self.over(name):
            return None
        try:
            r = fn()
            self.log("%s ok" % name)
            return r
        except Exception as e:  # noqa: BLE001 - logged, never raised into the call
            self.errors.append("%s: %s: %s" % (name, type(e).__name__, e))
            self.log("%s FAILED %s" % (name, traceback.format_exc()[-800:]))
            return None

    # the agent's files
    def changed(self, now: dict, base: Optional[dict]) -> list[tuple[str, str]]:
        """[(vm path, source)]: new or changed since the post-setup listing, without caches or hidden internals."""
        out = []
        for p, v in sorted(now.items()):
            if skipped_cache(p) or hidden(p):
                continue
            if base is None:
                out.append((p, "home_no_baseline"))
            elif p not in base:
                out.append((p, "home_new"))
            elif base[p] != v:
                out.append((p, "home_changed"))
        return out

    def files(self) -> list[dict]:
        now = self.port.listing()
        base = self.port.baseline()
        self.baseline_from = "vm" if base is not None else None
        if base is None:
            g = GOLD_ROOT / self.task_id / "baseline_listing.json"
            if g.is_file():
                base = {p: (int(v["bytes"]), str(v["mtime"])) for p, v in json.loads(g.read_text()).items()}
                self.baseline_from = "gold"
        jdump(self.out / "state" / "home_listing.json", {
            "files": {p: {"bytes": v[0], "mtime": v[1]} for p, v in sorted(now.items())},
            "deleted_since_setup": sorted(p for p in (base or {}) if p not in now and not skipped_cache(p)),
            "baseline": self.baseline_from})
        if base is not None:
            jdump(self.out / "state" / "baseline_listing.json",
                  {p: {"bytes": v[0], "mtime": v[1]} for p, v in sorted(base.items())})
        want, total = [], 0
        for p, src in self.changed(now, base):
            n = now[p][0]
            if n > MAX_FILE or total + n > MAX_TOTAL:
                self.skipped.append({"vm_path": p, "bytes": n, "why": "over the %s byte cap" % (
                    "per-file %d" % MAX_FILE if n > MAX_FILE else "total %d" % MAX_TOTAL)})
                continue
            want.append((p, src))
            total += n
        raw = self.out / ".raw"
        got = set(self.port.fetch_many([p for p, _ in want], raw)) if want else set()
        ents, taken = [], set()
        for p, src in want:
            if p not in got:
                self.skipped.append({"vm_path": p, "why": "not fetched (vanished or unreadable)"})
                continue
            rel = os.path.relpath(p, HOME) if p.startswith(HOME + "/") else p.lstrip("/")
            dst = self.out / "files" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(raw / p.lstrip("/")), dst)
            tn = task_name(self.task_id, self.run_id, p, taken)
            bt = self.out / "files_by_task" / tn
            bt.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(dst, bt)
            except OSError:
                shutil.copy2(dst, bt)
            mt = now[p][1]
            try:
                saved_at = dt.datetime.fromtimestamp(float(mt)).astimezone().isoformat()
            except (TypeError, ValueError):
                saved_at = None
            ents.append({"vm_path": p, "agent_name": os.path.basename(p), "saved_at": saved_at,
                         "saved_at_clock": "vm", "stage": None, "bytes": dst.stat().st_size,
                         "sha256": sha256_path(dst), "source": src, "path": "files/" + rel,
                         "by_task": "files_by_task/" + tn})
        shutil.rmtree(raw, ignore_errors=True)
        return ents

    # what the checks read: sites, apps, mail
    def sites(self) -> None:
        for site in (self.doc.get("start") or {}).get("sites") or []:
            d = self.out / "state" / "sites" / site
            if not self.port.has_site_door(site):
                jdump(d / "_no_state_door.json", {"site": site, "note": "a site without a database"})
                continue
            info = self.port.site_query(site, "/info")
            jdump(d / "_info.json", info)
            tables = sorted(((info.get("result") or {}).get("tables") or {}).keys()) if info.get("ok") else []
            if not info.get("ok"):
                self.errors.append("site %s info: %s" % (site, str(info)[:300]))
            for t in tables:
                jdump(d / "tables" / ("%s.json" % t), self.port.site_query(site, "/table/%s" % t))
            for name, path in (("_events", "/events?since=0"), ("_diff", "/diff"), ("_history", "/history?since=0"),
                               ("_mail", "/mail?since=0")):
                jdump(d / ("%s.json" % name), self.port.site_query(site, path))

    def apps(self) -> None:
        for app in self.doc.get("apps") or []:
            try:
                rep = self.port.app_op("%s.snapshot" % app, {})
                dst = self.out / "state" / ("mail/thunderbird_snapshot.json" if app == "thunderbird"
                                            else "apps/%s.json" % app)
                if str((rep.get("error") or {}).get("code")) == "ambiguous":
                    probe = self.port.app_op("%s.snapshot" % app, {"document": "__cuw_bundle_no_such_document__"})
                    msg = str((probe.get("error") or {}).get("message") or "")
                    titles = re.findall(r"'([^']+)'", msg.split(";", 1)[-1])
                    for ti in titles:
                        jdump(self.out / "state" / "apps" / app / ("%s.json" % safe(ti)),
                              self.port.app_op("%s.snapshot" % app, {"document": ti}))
                    if titles:
                        continue
                jdump(dst, rep)
                if rep.get("status") != "completed":
                    self.errors.append("snapshot %s: %s" % (app, json.dumps(rep.get("error"))[:300]))
            except Exception as e:  # noqa: BLE001
                self.errors.append("snapshot %s: %s: %s" % (app, type(e).__name__, e))

    def mail(self) -> list[dict]:
        if "thunderbird" not in (self.doc.get("apps") or []):
            return []
        roots = self.port.mail_roots()
        paths = [p for r in roots for p in self.port.mail_listing(r) if not skipped_cache(p)]
        dest = self.out / "state" / "mail" / "root"
        got = self.port.fetch_many(paths, dest) if paths else []
        return [{"vm_path": p, "path": "state/mail/root/" + p.lstrip("/"),
                 "bytes": (dest / p.lstrip("/")).stat().st_size} for p in got]

    def collected(self) -> None:
        src = self.record / "post" / "collected"
        if src.is_dir():
            dst = self.out / "state" / "collected"
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)

    def stages_from_ledger(self, ents: list[dict]) -> None:
        from . import ledger as L

        ids = [s.get("id") for s in self.doc.get("stages") or []]
        led = L.derive_record(self.record, ids) if (self.record / "actions.jsonl").is_file() else {}
        by = {f["path"]: f for f in led.get("files") or [] if f.get("path")}
        for e in ents:
            f = by.get(e["vm_path"])
            if f:
                e.update(stage=f.get("stage"), saved_t=f.get("t"), tool=f.get("tool"))

    def write(self) -> dict:
        self.out.mkdir(parents=True, exist_ok=True)
        ents = self.step("files", self.files) or []
        self.step("ledger_stages", lambda: self.stages_from_ledger(ents))
        self.step("sites", self.sites)
        self.step("apps", self.apps)
        mail = self.step("mail", self.mail) or []
        self.step("collected", self.collected)
        man = {"schema": SCHEMA, "task_id": self.task_id, "run_id": self.run_id,
               "scenario": self.doc.get("id"), "record_dir": str(self.record.resolve()),
               "written_at": dt.datetime.now().astimezone().isoformat(), "baseline": getattr(self, "baseline_from", None),
               "files": ents, "count": len(ents), "bytes": sum(e["bytes"] for e in ents),
               "mail_root_files": len(mail), "skipped": self.skipped, "errors": self.errors,
               "s": round(time.time() - self.t0, 2), "scored": None}
        jdump(self.out / "MANIFEST.json", man)
        (self.out / "bundle.log").write_text("\n".join(self.log_lines + ["ERROR " + e for e in self.errors]) + "\n")
        try:
            jdump(self.record / "post" / "run_bundle.json", {"bundle": str(self.out), "schema": SCHEMA,
                                                             "task_id": self.task_id, "run_id": self.run_id})
        except OSError as e:
            self.errors.append("pointer: %s" % e)
        return {"bundle": str(self.out), "files": len(ents), "bytes": man["bytes"], "errors": len(self.errors),
                "s": man["s"]}


def bundle_after_call(doc: dict, record_dir: Any, port: Any, root: Optional[Path] = None) -> dict:
    """The end-of-call entry (``state.harness_collect``): a bundle unless ``should_bundle`` says no. Never raises."""
    try:
        ok, why = should_bundle(Path(record_dir))
        if not ok:
            return {"skipped": why}
        return Bundle(doc, Path(record_dir), port, root=root).write()
    except Exception as e:  # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, e)}


# ------------------------------------------------------------------ at scoring: the record joins the bundle
def finish(record_dir: Any) -> Optional[dict]:
    """After ``evaluate.score`` wrote ``post/evaluation.json``: copy the record's logs and post/ into the bundle's
 ``state/record/`` (so ``evaluate.py score <bundle>/state/record`` re-scores it) and fill each file's stage from
 the saved-files ledger. None when the record has no bundle. Never raises."""
    rec = Path(record_dir).resolve()
    ptr = rec / "post" / "run_bundle.json"
    if not ptr.is_file():
        return None
    try:
        out = Path(json.loads(ptr.read_text())["bundle"])
        if not out.is_dir() or out in rec.parents:
            return None       # the bundle is gone, or this is the bundle's own copy being re-scored
        dst = out / "state" / "record"
        dst.mkdir(parents=True, exist_ok=True)
        for p in sorted(rec.iterdir()):
            if p.is_file() and p.suffix in RECORD_SMALL:
                shutil.copy2(p, dst / p.name)
        if (rec / "post").is_dir():
            if (dst / "post").exists():
                shutil.rmtree(dst / "post")
            shutil.copytree(rec / "post", dst / "post")
        mp = out / "MANIFEST.json"
        man = json.loads(mp.read_text())
        led = {}
        sf = rec / "post" / "saved_files.json"
        if sf.is_file():
            led = {f["path"]: f for f in json.loads(sf.read_text()).get("files") or [] if f.get("path")}
        for e in man.get("files") or []:
            f = led.get(e.get("vm_path"))
            if f:
                e.update(stage=f.get("stage"), saved_t=f.get("t"), tool=f.get("tool"))
        ev = rec / "post" / "evaluation.json"
        summ = (json.loads(ev.read_text()).get("_summary") or {}) if ev.is_file() else {}
        man["scored"] = {"at": dt.datetime.now().astimezone().isoformat(), "passed": summ.get("passed"),
                         "stages_held": summ.get("stages_held"), "output_names": summ.get("output_names")}
        jdump(mp, man)
        return {"bundle": str(out), "record_copied": True}
    except Exception as e:  # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, e)}
