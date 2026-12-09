# full ground-truth capture of one ComputerUseWorld scenario: the start and the state after each stage (files, site databases, mail, app state, stage checks), checksummed
"""Captures the ground truth of one scenario on one VM slot, generic for every app.

Plain words: lay out the scenario's start on a fresh VM, then photograph everything that matters (every file the
start placed and every file made or changed in the home folder since, the result files, every table of every site
database, the mailbox, each app's own state read-out, and each stage check's verdict on that state). Then play each
stage's oracle tool calls in order and take the same photograph after every stage. Each photograph is a folder with
a MANIFEST.json (path, bytes, sha256, source per file); gold.json at the top ties them together.

 cd harness
 env PYTHONNOUSERSITE=1 TMPDIR=var/tmp var/envs/tau2av/bin/python -s ../worlds/computeruseworld/scripts/capture_gold.py --slot $SLOT --scenario calc_e1

Output: var/cuw/gold/<id>/{start,after_ST1,after_ST2,after_ST3}/ and gold.json, plus a pointer
data/scenarios/<id>/gold/GOLD_POINTER.json. Reads only: site queries are GETs through the sites' /__state door, app
state through the read-only <app>.snapshot ops. No model is called. The VM is booted fresh in the slot ;
the caller tears it down. Last line: GOLD <id> VERDICT PASS|FAIL (oracle passes all after the last
stage, do-nothing start fails all).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import os
import shlex
import shutil
import sys
import tarfile
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORLD = HERE.parent

def _load_scenario_files():  # the one resolver of scenario files (src/scenario/scenario_files.py)
    import importlib.util as _u
    _s = _u.spec_from_file_location("cuw_scenario_files", Path(__file__).resolve().parents[1] / "src" / "scenario" / "scenario_files.py")
    _m = _u.module_from_spec(_s)
    _s.loader.exec_module(_m)
    return _m


SF = _load_scenario_files()
os.environ.setdefault("DWO_KEY_FILE", "")
os.environ.setdefault("CALC_ENV_FILE", "")
sys.path.insert(0, str(WORLD / "tests"))
sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))

from tau2.worlds import activate, load_world  # noqa: E402

activate(load_world(WORLD))

import yaml  # noqa: E402
from scoring_kit import Rec  # noqa: E402
from session import VMSession  # noqa: E402

from computeruseworld.scoring import evaluate as E  # noqa: E402
from computeruseworld.scoring.state import SITE_QUERY, StartState, VMPort, collect  # noqa: E402
# the capture helpers shared with the run bundle (scoring/bundle.py): cache skips, the home listing, the mail root
from computeruseworld.scoring.bundle import SKIP_PARTS, find_mail_root, home_listing, skipped_cache  # noqa: E402,F401

GOLD_ROOT = Path("var/cuw/gold")
BLOB_PREFIX = "exp/duplex-world-omni/cuw-work/gold"
VM_DIR = Path("var/vm")
DOCKER_IMAGE = "happysixd/osworld-docker@sha256:0e6497a9295647cf05bf2b2af522fdd79bdeba2737595259cab310a3bcf6baa9"
HOME = "/home/user"
MAX_FILE = 300 * 1024 * 1024
SCHEMA = "cuw-gold-1"
def sha256_path(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def jdump(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n")


# ------------------------------------------------------------------ the VM side of one capture
class Capture:
    """One capture folder: files, collected, sites, mail, apps, checks, MANIFEST.json."""

    def __init__(self, s: VMSession, doc: dict, root: Path, label: str, baseline: dict):
        self.s, self.c, self.doc, self.label, self.baseline = s, s.client, doc, label, baseline
        self.listing: dict = {}
        self.root = root / label
        if self.root.exists():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True)
        self.entries: dict[str, dict] = {}     # stored rel path -> entry
        self.skipped: list[dict] = []
        self.errors: list[str] = []

    def add(self, rel: str, source: str, vm_path: str | None = None) -> None:
        p = self.root / rel
        e = {"path": rel, "bytes": p.stat().st_size, "sha256": sha256_path(p), "source": source}
        if vm_path:
            e["vm_path"] = vm_path
        if rel in self.entries and self.entries[rel]["source"] != source:
            e["source"] = self.entries[rel]["source"] + "+" + source
        self.entries[rel] = e

    def put_json(self, rel: str, obj, source: str) -> None:
        jdump(self.root / rel, obj)
        self.add(rel, source)

    # -- files: start files, the home sweep, result files, the mail root, in one tar
    def files(self, extra_dirs: list[str]) -> None:
        start = [str(f["dst"]) for f in (self.doc.get("start") or {}).get("files") or [] if isinstance(f, dict)
                 and f.get("dst")]
        results = [str(x) for x in (self.doc.get("evaluation") or {}).get("result_files") or []]
        want: dict[str, str] = {}
        for p in start:
            want[p] = "start_file"
        for p in results:
            want[p] = want.get(p, "") + ("+" if p in want else "") + "result_file"
        # every file under the home folder created or changed since setup ended (new, or its size or mtime differs
        # from the baseline listing taken then; a listing, not find -newer, because a scenario's start.clock can set
        # the VM clock back past the image's own files), plus the extra dirs (the mail root) whole
        now = home_listing(self.c)
        self.listing = now
        found: dict[str, int] = {}
        for path, (size, mtime) in now.items():
            inx = any(path.startswith(d.rstrip("/") + "/") for d in extra_dirs)
            if not inx and (self.baseline.get(path) == (size, mtime) or skipped_cache(path)):
                continue
            found[path] = size
            src = "mail_root" if inx else ("home_new" if path not in self.baseline else "home_changed")
            want[path] = want.get(path, "") + ("+" if path in want else "") + src
        # sizes of the named files (start and result files may be older than the marker or missing)
        named = [p for p in want if p not in found]
        if named:
            r = self.c.sh("for f in %s; do [ -f \"$f\" ] && printf '%%s\\t%%s\\n' \"$(stat -c %%s \"$f\")\" \"$f\"; "
                          "done; true" % " ".join(shlex.quote(p) for p in named), timeout=120)
            for ln in (r.get("output") or "").splitlines():
                n, _, path = ln.partition("\t")
                if path and n.isdigit():
                    found[path] = int(n)
        missing = sorted(p for p in want if p not in found)
        take = []
        for p in sorted(want):
            if p not in found:
                continue
            if found[p] > MAX_FILE:
                self.skipped.append({"vm_path": p, "bytes": found[p], "source": want[p],
                                     "why": "over the %d byte cap" % MAX_FILE})
                continue
            take.append(p)
        self.missing = [{"vm_path": p, "source": want[p]} for p in missing]
        if not take:
            return
        lst = "/tmp/cuw_gold_list.txt"
        tar = "/tmp/cuw_gold_%s.tar" % self.label
        self.c.upload_bytes(("\n".join(take) + "\n").encode(), lst)
        r = self.c.sh("rm -f %s; tar -cf %s --ignore-failed-read --verbatim-files-from -T %s 2>&1; echo RC=$?"
                      % (tar, tar, lst), timeout=900)
        if "RC=0" not in (r.get("output") or "") and "RC=1" not in (r.get("output") or ""):
            self.errors.append("tar: %s" % (r.get("output") or r.get("error"))[-500:])
        resp = self.c.session.post(self.c.base_url + "/file", data={"file_path": tar}, timeout=1800, stream=True)
        resp.raise_for_status()
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            tp = Path(td) / "c.tar"
            with open(tp, "wb") as f:
                for chunk in resp.iter_content(1 << 20):
                    f.write(chunk)
            with tarfile.open(tp) as tf:
                tf.extractall(self.root / "files", filter="data")
        self.c.sh("rm -f %s %s" % (tar, lst), timeout=60)
        for p in take:
            rel = "files/" + p.lstrip("/")
            if (self.root / rel).is_file():
                self.add(rel, want[p], vm_path=p)
            else:
                self.missing.append({"vm_path": p, "source": want[p], "why": "not in the tar (vanished or unreadable)"})

    # -- sites: every table, plus the event log, the diff, the history and the mail they sent
    def sites(self, sites: list[str]) -> None:
        for site in sites:
            tok = "/opt/cuw/sites/%s/state/state.token" % site
            if self.c.sh("test -f %s && echo YES || echo NO" % tok, timeout=30).get("output", "").strip() != "YES":
                # a site without the sitekit state door (search, lookalike: static pages, no database)
                self.put_json("sites/%s/_no_state_door.json" % site,
                              {"site": site, "note": "no %s: this site keeps no database, nothing to dump" % tok},
                              "site_dump")
                continue

            def q(path):
                r = self.c.execute(shlex.split(SITE_QUERY) + [site, path], timeout=120)
                try:
                    return json.loads(r.get("output") or "")
                except ValueError:
                    return {"ok": False, "error": "not JSON", "output": str(r.get("output"))[:2000],
                            "returncode": r.get("returncode")}
            info = q("/info")
            self.put_json("sites/%s/_info.json" % site, info, "site_dump")
            tables = sorted(((info.get("result") or {}).get("tables") or {}).keys()) if info.get("ok") else []
            if not info.get("ok"):
                self.errors.append("site %s info: %s" % (site, str(info)[:300]))
            for t in tables:
                self.put_json("sites/%s/tables/%s.json" % (site, t), q("/table/%s" % t), "site_dump")
            for name, path in (("_events", "/events?since=0"), ("_diff", "/diff"), ("_history", "/history?since=0"),
                               ("_mail", "/mail?since=0")):
                self.put_json("sites/%s/%s.json" % (site, name), q(path), "site_dump")

    # -- app state: each app's read-only snapshot (the thunderbird one is the mail state the scorer reads)
    def apps(self, apps: list[str]) -> None:
        for app in apps:
            name = "vscode" if app == "vscode" else app
            try:
                rep = self.s.op("%s.snapshot" % name, {}, transport="execute", timeout=300)
                src = "mail_state" if app == "thunderbird" else "app_state"
                if str((rep.get("error") or {}).get("code")) == "ambiguous":
                    # several documents open (an office app): the not_found reply to an unknown name lists their
                    # titles; then one snapshot per document
                    probe = self.s.op("%s.snapshot" % name, {"document": "__cuw_gold_no_such_document__"},
                                      transport="execute", timeout=120)
                    msg = str((probe.get("error") or {}).get("message") or "")
                    titles = re.findall(r"'([^']+)'", msg.split(";", 1)[-1])
                    for ti in titles:
                        r1 = self.s.op("%s.snapshot" % name, {"document": ti}, transport="execute", timeout=300)
                        self.put_json("apps/%s/%s.json" % (app, re.sub(r"[^A-Za-z0-9._-]+", "_", ti)), r1, src)
                        if r1.get("status") != "completed":
                            self.errors.append("snapshot %s %s: %s" % (app, ti, json.dumps(r1.get("error"))[:300]))
                    if titles:
                        continue
                self.put_json(("mail/thunderbird_snapshot.json" if app == "thunderbird" else "apps/%s.json" % app),
                              rep, src)
                if rep.get("status") != "completed":
                    self.errors.append("snapshot %s: %s" % (app, json.dumps(rep.get("error"))[:300]))
            except Exception as e:  # noqa: BLE001
                self.errors.append("snapshot %s: %s: %s" % (app, type(e).__name__, e))

    # -- the scorer's own collection and the stage checks on it
    def checks(self, rec: Rec) -> dict:
        rec.write()
        collect(self.doc, rec.dir, VMPort(self.c))
        lint = None
        try:
            ev = E.score(rec.dir, scenario=self.doc, write=True)
        except ValueError as e:
            lint = str(e)[:800]
            ev = E.score(rec.dir, scenario=self.doc, write=True, force=True)
        out = {"lint": lint, "stages": {}, "rubrics": {}}
        for st in self.doc["stages"]:
            x = ev.get(st["id"]) or {}
            out["stages"][st["id"]] = {"check_pass": x.get("check_pass"), "pass": x.get("pass"),
                                       "undecided": x.get("undecided"), "note": str(x.get("note") or "")[:1500],
                                       "parts": x.get("parts")}
        for rb in (self.doc.get("evaluation") or {}).get("rubrics") or []:
            x = ev.get(rb["id"]) or {}
            out["rubrics"][rb["id"]] = {"pass": x.get("pass"), "check_pass": x.get("check_pass"),
                                        "note": str(x.get("note") or "")[:600]}
        # keep the scorer's collected folder and the record it scored
        col = rec.dir / "post" / "collected"
        shutil.copytree(col, self.root / "collected")
        for p in sorted((self.root / "collected").rglob("*")):
            if p.is_file():
                self.add(str(p.relative_to(self.root)), "scorer_collected")
        shutil.copytree(rec.dir, self.root / "record", ignore=shutil.ignore_patterns("collected"))
        for p in sorted((self.root / "record").rglob("*")):
            if p.is_file():
                self.add(str(p.relative_to(self.root)), "call_record")
        self.put_json("checks.json", dict(out, evaluation=ev), "stage_checks")
        return out

    def finish(self, extra: dict) -> dict:
        try:
            (self.root / "screen.png").write_bytes(self.c.screenshot())
            self.add("screen.png", "screenshot")
        except Exception:  # noqa: BLE001 - a picture is a convenience
            pass
        if self.listing:
            self.put_json("home_listing.json", {
                "files": {p: {"bytes": v[0], "mtime": v[1]} for p, v in sorted(self.listing.items())},
                "deleted_since_setup": sorted(p for p in self.baseline if p not in self.listing)}, "home_listing")
        ents = [self.entries[k] for k in sorted(self.entries)]
        man = dict({"schema": SCHEMA, "scenario": self.doc["id"], "capture": self.label,
                    "files": ents, "count": len(ents), "bytes": sum(e["bytes"] for e in ents),
                    "skipped": self.skipped, "missing": getattr(self, "missing", []), "errors": self.errors}, **extra)
        jdump(self.root / "MANIFEST.json", man)
        return {"files": len(ents), "bytes": man["bytes"], "skipped": len(self.skipped), "errors": self.errors,
                "manifest_sha256": sha256_path(self.root / "MANIFEST.json")}


# ------------------------------------------------------------------ inputs and provenance
def input_hashes(doc: dict) -> dict:
    sid = doc["id"]
    st = StartState(doc, WORLD)
    out = {"start_files": {}, "scenario_data": {}}
    for f in (doc.get("start") or {}).get("files") or []:
        if isinstance(f, dict) and f.get("src"):
            p = st.local(str(f["src"]))
            out["start_files"][str(f.get("dst"))] = {"src": str(f["src"]), "sha256": sha256_path(p) if p.is_file()
                                                     else None, "declared_sha256": f.get("sha256")}
    d = WORLD / "data" / "scenarios" / sid
    for sub in ("inputs", "sites", "mail", "osworld"):
        for p in sorted((d / sub).rglob("*")) if (d / sub).is_dir() else []:
            if p.is_file():
                out["scenario_data"][str(p.relative_to(d))] = sha256_path(p)
    for site in (doc.get("start") or {}).get("sites") or []:
        sp = WORLD / "data" / "sites" / site / "seed.json"
        if sp.is_file():
            out.setdefault("site_seeds", {})[site] = sha256_path(sp)
    return out


def disk_info(disk: str) -> dict:
    m = VM_DIR / (disk + ".manifest.json")
    out = {"disk": disk, "docker_image": DOCKER_IMAGE}
    if m.is_file():
        d = json.loads(m.read_text())
        out.update({k: d.get(k) for k in ("disk_sha256", "disk_bytes", "version", "built_at", "base_sha256")})
    return out


# ------------------------------------------------------------------ the run
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--disk", default="cuw.qcow2")
    ap.add_argument("--out", default=str(GOLD_ROOT))
    ap.add_argument("--no-pointer", action="store_true", help="do not write data/scenarios/<id>/gold/GOLD_POINTER.json")
    a = ap.parse_args(argv)
    sid = a.scenario
    ypath = SF.scenario_file(WORLD, sid)
    doc = yaml.safe_load(ypath.read_text())
    root = Path(a.out) / sid
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob("*"):
        if old.is_dir():
            shutil.rmtree(old)
    t0 = time.time()
    gold = {"schema": SCHEMA, "scenario": sid, "scenario_number": doc.get("scenario"),
            "yaml": str(ypath.relative_to(WORLD)), "yaml_sha256": sha256_path(ypath), "inputs": input_hashes(doc),
            "vm": disk_info(a.disk), "slot": a.slot, "started": dt.datetime.now().astimezone().isoformat(),
            "captures": {}, "calls": [], "errors": []}
    apps = list(doc.get("apps") or [])
    sites = list((doc.get("start") or {}).get("sites") or [])
    s = VMSession(slot=a.slot, owner=os.environ.get("CUW_AGENT", "lead"), disk=a.disk, keep=True,
                  log=lambda m: None)
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
        try:
            rep = s.reset_scenario(sid, boot=True)
            gold["setup"] = {"ok": rep.get("ok"), "s": rep.get("s"), "boot_s": s.timings.get("boot_s"),
                             "image": rep.get("image"), "clock_offset": rep.get("clock_offset"),
                             "steps": {k: {"ok": v.get("ok"), "s": v.get("s")} for k, v in rep["steps"].items()}}
            ao = (rep["steps"].get("app_ops") or {}).get("result") or {}
            gold["app_ops"] = {"version": ao.get("version"), "table_sha256": ao.get("table_sha256"),
                               "files": ao.get("files")}
            if not gold["app_ops"]["version"]:
                r = s.op("core.info", {}, transport="execute")
                rc = r.get("receipt") or {}
                gold["app_ops"]["version"] = rc.get("version") or (rc.get("_detail") or {}).get("version")
            time.sleep(2.0)
            baseline = home_listing(s.client)
            jdump(root / "baseline_listing.json", {p: {"bytes": v[0], "mtime": v[1]} for p, v in sorted(baseline.items())})
            gold["baseline_listing"] = {"files": len(baseline), "sha256": sha256_path(root / "baseline_listing.json")}
            mail_dirs = find_mail_root(s.client) if "thunderbird" in apps else []
            gold["mail_roots"] = mail_dirs
            rec = Rec(Path(td) / "rec", scenario_id=sid, scenario_number=doc.get("scenario"),
                      settings={"audio_visual": True})
            t = 1.0
            last_job = None

            def capture(label):
                cap = Capture(s, doc, root, label, baseline)
                t1 = time.time()
                cap.files(mail_dirs)
                cap.sites(sites)
                cap.apps(apps)
                # the record so far, stopped now (a copy, so later stages extend the original)
                r2 = Rec(Path(td) / ("rec_" + label), scenario_id=sid, scenario_number=doc.get("scenario"),
                         settings={"audio_visual": True})
                r2.events, r2.actions, r2.snaps, r2.n = (list(rec.events), list(rec.actions), list(rec.snaps), rec.n)
                r2.stop(t + 2.0)
                chk = cap.checks(r2)
                summ = cap.finish({"checks": {k: v["check_pass"] for k, v in chk["stages"].items()},
                                   "captured_at": dt.datetime.now().astimezone().isoformat()})
                summ.update(checks={k: v["check_pass"] for k, v in chk["stages"].items()},
                            notes={k: v["note"][:400] for k, v in chk["stages"].items()}, lint=chk["lint"],
                            s=round(time.time() - t1, 1))
                gold["captures"][label] = summ
                print("== %s %s: %s  (%d files, %d bytes, %.0f s)" % (
                    sid, label, ", ".join("%s %s" % (k, {True: "PASS", False: "fail", None: "undecided"}[v])
                                          for k, v in summ["checks"].items()), summ["files"], summ["bytes"], summ["s"]),
                      flush=True)
                for k, v in summ["notes"].items():
                    print("     %s: %s" % (k, v[:300]), flush=True)

            capture("start")
            for st in doc["stages"]:
                rec.user(t, " ".join(str(st.get("request") or st.get("name")).split())[:400])
                t += 8.0
                for call in st.get("oracle") or []:
                    if call["tool"] == "code_job" and last_job and \
                            str((call.get("args") or {}).get("job_id", "")).startswith("job-"):
                        call = dict(call, args=dict(call["args"], job_id=last_job))   # the oracle's placeholder
                    t1 = time.time()
                    r = s.run([call])[0]
                    fin = r.get("final") or {}
                    rc = r.get("receipt") if isinstance(r.get("receipt"), dict) else {}
                    det = r.get("detail") if isinstance(r.get("detail"), dict) else {}
                    if call["tool"] == "code_run" and (det.get("job") or rc.get("id")):
                        last_job = det.get("job") or rc.get("id")
                    ok = bool(r.get("ok")) and fin.get("state") not in ("failed", "timeout")
                    gold["calls"].append({"stage": st["id"], "tool": call["tool"], "args": call.get("args"), "ok": ok,
                                          "status": r.get("status"), "final_state": fin.get("state"),
                                          "error": r.get("error"), "s": round(time.time() - t1, 1)})
                    rec.call(t, call["tool"], call.get("args") or {}, state="COMPLETED" if ok else "FAILED",
                             result=r.get("receipt"))
                    if call["tool"].startswith("shotcut_") and "shotcut" in apps:
                        try:
                            rec.snap(t + 1.2, "shotcut", s.snapshot("shotcut"), action_id=rec.actions[-1]["action_id"])
                        except Exception:  # noqa: BLE001
                            pass
                    print("   %s %-26s %s %s" % (st["id"], call["tool"], "ok" if ok else "FAILED",
                                                 json.dumps(fin.get("summary") or rc.get("summary") or r.get("error"),
                                                            default=str)[:180]), flush=True)
                    t += 3.0
                    time.sleep(1.0)
                rec.event("stage_reported", t, stage=st["id"])
                rec.agent(t, "That is done.")
                t += 4.0
                time.sleep(1.5)
                capture("after_%s" % st["id"])
        except Exception as e:  # noqa: BLE001 - recorded in gold.json
            gold["errors"].append("%s: %s" % (type(e).__name__, e))
            gold["trace"] = traceback.format_exc()[-3000:]
            traceback.print_exc()
    last = "after_%s" % doc["stages"][-1]["id"]
    start_ck = (gold["captures"].get("start") or {}).get("checks") or {}
    end_ck = (gold["captures"].get(last) or {}).get("checks") or {}
    stage_ids = [st["id"] for st in doc["stages"]]
    gold["do_nothing_at_start"] = start_ck
    gold["stage_checks"] = {k: v.get("checks") for k, v in gold["captures"].items()}
    gold["oracle_calls"] = {"n": len(gold["calls"]), "failed": [c for c in gold["calls"] if not c["ok"]]}
    gold["verdict"] = {
        "oracle_passes_all": bool(end_ck) and all(end_ck.get(k) is True for k in stage_ids),
        "do_nothing_fails_all": bool(start_ck) and all(start_ck.get(k) is False for k in stage_ids),
        "complete": all(("after_%s" % k) in gold["captures"] for k in stage_ids) and "start" in gold["captures"]}
    gold["verdict"]["pass"] = all(gold["verdict"].values())
    gold["finished"] = dt.datetime.now().astimezone().isoformat()
    gold["captured_at"] = gold["finished"]
    gold["s"] = round(time.time() - t0, 1)
    gold["bytes"] = sum(v.get("bytes", 0) for v in gold["captures"].values())
    jdump(root / "gold.json", gold)
    gsha = sha256_path(root / "gold.json")
    if not a.no_pointer:
        jdump(WORLD / "data" / "scenarios" / sid / "gold" / "GOLD_POINTER.json",
              {"scenario": sid, "path": str(root), "blob_set": "dwo-cuw-work", "blob_prefix": "%s/%s" % (BLOB_PREFIX, sid),
               "gold_json_sha256": gsha, "yaml_sha256": gold["yaml_sha256"], "captured_at": gold["captured_at"],
               "verdict": gold["verdict"], "bytes": gold["bytes"],
               "captures": sorted(gold["captures"])})
    print("GOLD %s VERDICT %s (oracle passes all %s, do-nothing fails all %s, %d bytes, %.0f s)" % (
        sid, "PASS" if gold["verdict"]["pass"] else "FAIL", gold["verdict"]["oracle_passes_all"],
        gold["verdict"]["do_nothing_fails_all"], gold["bytes"], gold["s"]), flush=True)
    return 0 if gold["verdict"]["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
