# the desktop's end state as the scorer sees it: collected once from the VM, read offline after
"""The final state, the start state, and the collector that fetches the first from a live VM.

Plain words: right after a call, while the VM is still up, the collector asks it for exactly what the scenario's
checks will look at (each file, each command's output, each app's snapshot, each site query) and stores it under
``<record>/post/collected/``. Scoring then reads only that folder, so a call can be re-scored any time without a VM.

Layout of ``post/collected/``::

 manifest.json {"schema", "collected_at", "vm", "files": {vm path: {"stored", "sha256", "size"} or
 {"missing": true} or {"error"}}, "commands": {key: {"command", "shell", "output",
 "returncode", "error"}}, "snapshots": {app: {"stored"} or {"error"}},
 "osworld": {part key: {"result", "expected"} (getter values; files as {"stored"})}}
 files/<vm path> each fetched file (its absolute path without the leading /)
 snapshots/<app>.json each app's ``<app>.snapshot`` receipt
 osworld/<key>/ the OSWorld getters' cache folder for one part

A thing the scorer asks for that was never collected raises ``NotCollected``: that part cannot be decided, and the
call is left out of the results (like a harness failure), never scored as a no.

**Long jobs at the end of a call**. Before fetching anything the collector asks the dispatcher for
its jobs (``core.jobs``) and stores them in the manifest (``jobs``). A file that a job lists in its ``outputs`` (the
path itself, or a folder holding it) is then judged by that job's state: ``completed``, as usual; ``running``,
``stopping`` or ``lost``, **not collected** (the result was not final when the call ended, so the part is undecided
and the call excluded, with the reason); ``failed`` or ``cancelled``, **missing** (a half-written export is not a
deliverable, so a check that wants it says no).

**Spoken names carry no letter case**. When a check's literal ``/home/user/...`` (or ``~/...``) path
is not on the VM but exactly one spelling that differs only in letter case is, the collector uses that spelling: a
file need fetches it, a command runs with it (``case_resolve``). The manifest says so (``path_case``: [{said, found}]
on the entry, and ``ran``: the command as run), and the check's evidence reports "path matched ignoring letter case".
Two or more such spellings: no match. Only paths are matched this way; file contents stay as they are.

**Re-derived results** (``REDERIVED``). A record may carry ``post/collected/rederived.json``: command
results and file entries re-derived offline after the VM was gone (for the case rule above, from the files the
record kept), each labelled with how. ``FinalState`` lays them over the manifest's own entries, so ``score`` reads
them like any collected result and a later re-score gives the same verdicts; the manifest itself is left as collected.

``harness_collect(doc, record_dir, base_url)`` is the world's ``desktop.hooks.collect``: the harness
calls it at the end of a call, while the VM is still up.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
import time
import shlex
from pathlib import Path
from typing import Any, Optional

from .registry import Need

SCHEMA = "cuw-collected-1"
SITE_QUERY = "/usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py"   # checker command in the VM


UNFINISHED = ("running", "stopping", "lost")      # a job output not final at the end of the call: not collected
ABANDONED = ("failed", "cancelled")               # a job output left half-written: missing
REDERIVED = "rederived.json"                       # results re-derived offline, laid over the manifest (docstring)


class NotCollected(LookupError):
    """The scorer asked for something the collector did not fetch."""


def command_key(command: Any, shell: bool = False) -> str:
    return hashlib.sha1(json.dumps([command, bool(shell)], sort_keys=True).encode()).hexdigest()[:16]


def site_command(site: str, query: str) -> list[str]:
    return shlex.split(SITE_QUERY) + [site, query]


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ writing the collected folder
class StateWriter:
    """Builds ``post/collected/``: used by the collector and by tests (synthetic final states)."""

    def __init__(self, root: Path, vm: str = ""):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest: dict = {"schema": SCHEMA, "collected_at": _dt.datetime.now().astimezone().isoformat(),
                               "vm": vm, "files": {}, "commands": {}, "snapshots": {}, "osworld": {}, "jobs": None}
        old = self.root / "manifest.json"
        if old.is_file():
            prev = json.loads(old.read_text())
            for k in ("files", "commands", "snapshots", "osworld"):
                self.manifest[k].update(prev.get(k) or {})
            if prev.get("jobs") is not None:
                self.manifest["jobs"] = prev["jobs"]

    def put_file(self, vm_path: str, data: Optional[bytes], error: Optional[str] = None) -> None:
        if error:
            self.manifest["files"][vm_path] = {"error": error}
            return
        if data is None:
            self.manifest["files"][vm_path] = {"missing": True}
            return
        rel = Path("files") / vm_path.lstrip("/")
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_bytes(data)
        self.manifest["files"][vm_path] = {"stored": str(rel), "sha256": sha256_bytes(data), "size": len(data)}

    def put_command(self, command: Any, shell: bool, reply: dict) -> None:
        self.manifest["commands"][command_key(command, shell)] = {
            "command": command, "shell": bool(shell), "output": reply.get("output"),
            "returncode": reply.get("returncode"), "error": reply.get("error")}

    def put_snapshot(self, app: str, data: Optional[dict], error: Optional[str] = None) -> None:
        if error is not None:
            self.manifest["snapshots"][app] = {"error": error}
            return
        rel = Path("snapshots") / ("%s.json" % app)
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_text(json.dumps(data, indent=1, default=str))
        # the host's clock when the snapshot came back: an app's own clock reading in it (thunderbird's
        # clock.vm_epoch) minus this is the VM's clock offset
        self.manifest["snapshots"][app] = {"stored": str(rel), "host_epoch": round(time.time(), 3)}

    def put_osworld(self, key: str, value: dict) -> None:
        self.manifest["osworld"][key] = value

    def put_jobs(self, jobs: Optional[list], error: Optional[str] = None) -> None:
        """The dispatcher's jobs at collection (``core.jobs``): [{id, kind, state, outputs}], or an error."""
        self.manifest["jobs"] = {"error": error} if error else [
            {k: j.get(k) for k in ("id", "kind", "state", "outputs", "rc")} for j in jobs or [] if isinstance(j, dict)]

    def save(self) -> Path:
        p = self.root / "manifest.json"
        p.write_text(json.dumps(self.manifest, indent=1, ensure_ascii=False) + "\n")
        return p


# ------------------------------------------------------------------ reading it
class FinalState:
    """The collected end state of one call (``post/collected/``)."""

    def __init__(self, root: Path):
        self.root = Path(root)
        p = self.root / "manifest.json"
        self.manifest = json.loads(p.read_text()) if p.is_file() else {"files": {}, "commands": {}, "snapshots": {},
                                                                         "osworld": {}}
        self.present = p.is_file()
        self.rederived: dict = {}
        r = self.root / REDERIVED
        if self.present and r.is_file():
            # re-derived offline (module docstring): laid over the collected entries, each keeping its label
            self.rederived = json.loads(r.read_text())
            for k in ("files", "commands"):
                self.manifest.setdefault(k, {}).update(self.rederived.get(k) or {})
        self.observer: Any = None       # the running part's evidence.Evidence (reports what a check read)
        self.ledger: Optional[dict] = None   # the saved-files ledger (ledger.py): set by score, else post/saved_files.json

    def _saw(self, what: str, **kw: Any) -> None:
        if self.observer is not None:
            self.observer.saw(what, **kw)

    def job_of(self, vm_path: str) -> Optional[dict]:
        """The last job (by id order, the dispatcher's) that lists ``vm_path`` or a folder holding it in its outputs."""
        jobs = self.manifest.get("jobs")
        if not isinstance(jobs, list):
            return None
        hit = None
        for j in jobs:
            for o in j.get("outputs") or []:
                o = str(o).rstrip("/")
                if o and (vm_path == o or vm_path.startswith(o + "/")):
                    hit = j
        return hit

    def saved_files(self) -> list[dict]:
        """The ledger's files (ledger.py), oldest first; [] when the record has none."""
        from . import ledger as L

        if self.ledger is None:
            self.ledger = L.load(self.root.parent) or {}
        return list(self.ledger.get("files") or [])

    def entry(self, vm_path: str) -> Optional[dict]:
        """The manifest's entry for a VM path (None: never collected)."""
        return (self.manifest.get("files") or {}).get(vm_path)

    def fetched(self, vm_path: str) -> bool:
        """The file was collected and is there (a stored copy)."""
        e = self.entry(vm_path)
        return bool(e and e.get("stored"))

    def file(self, vm_path: str, strict: bool = False) -> Optional[Path]:
        """The local copy of a VM file; None when the VM had no such file. NotCollected when it was not fetched.
 A job's output is judged by the job's state (the module docstring). ``strict``: a copy the collector took
 from a differently-spelled twin of the name (``matched_name``/``matched_case``) does not count."""
        e = (self.manifest.get("files") or {}).get(vm_path)
        if e is None:
            raise NotCollected("the file %s was not collected" % vm_path)
        if strict and (e.get("matched_name") or e.get("matched_case")):
            self._saw("file", vm_path=vm_path, path=None)
            return None
        j = self.job_of(vm_path)
        if j is not None and j.get("state") in UNFINISHED:
            raise NotCollected("%s is an output of the job %s, which was %s when the call ended, so the result was "
                               "not final" % (vm_path, j.get("id"), j.get("state")))
        if j is not None and j.get("state") in ABANDONED:
            self._saw("file", vm_path=vm_path, path=None)
            return None
        if e.get("error"):
            raise NotCollected("the file %s could not be fetched: %s" % (vm_path, e["error"]))
        if e.get("missing"):
            self._saw("file", vm_path=vm_path, path=None)
            return None
        if e.get("path_case"):
            self._saw("path_case", note=path_case_note(e["path_case"]), rederived=e.get("rederived"))
        self._saw("file", vm_path=vm_path, path=self.root / e["stored"])
        return self.root / e["stored"]

    def command(self, command: Any, shell: bool = False) -> dict:
        e = (self.manifest.get("commands") or {}).get(command_key(command, shell))
        if e is None:
            raise NotCollected("the command %r was not run at collection" % (command,))
        if e.get("path_case"):
            self._saw("path_case", note=path_case_note(e["path_case"]), rederived=e.get("rederived"))
        self._saw("command", command=command)
        return e

    def snapshot(self, app: str) -> dict:
        e = (self.manifest.get("snapshots") or {}).get(app)
        if e is None:
            raise NotCollected("the %s snapshot was not collected" % app)
        if e.get("error"):
            raise NotCollected("the %s snapshot failed: %s" % (app, e["error"]))
        self._saw("snapshot", app=app)
        return json.loads((self.root / e["stored"]).read_text())

    def snapshot_host_epoch(self, app: str) -> Optional[float]:
        """The host's clock when the app's snapshot was collected (None for an older collection)."""
        e = (self.manifest.get("snapshots") or {}).get(app) or {}
        v = e.get("host_epoch")
        return float(v) if isinstance(v, (int, float)) else None

    def site(self, site: str, query: str) -> Any:
        """A site's /__state answer, parsed (collected as the in-VM command state_query.py)."""
        e = self.command(site_command(site, query))
        if e.get("returncode") not in (0, None) or e.get("error"):
            raise NotCollected("the %s query %s failed: %s" % (site, query, e.get("error") or e.get("output")))
        try:
            return json.loads(e.get("output") or "")
        except ValueError:
            raise NotCollected("the %s query %s did not answer JSON: %r" % (site, query, str(e.get("output"))[:200]))

    def osworld(self, key: str) -> dict:
        e = (self.manifest.get("osworld") or {}).get(key)
        if e is None:
            raise NotCollected("OSWorld's getters for %s were not run at collection" % key)
        return e

    def resolve(self, value: Any) -> Any:
        """A collected getter value with stored files turned into local paths (lists kept as lists)."""
        if isinstance(value, list):
            return [self.resolve(v) for v in value]
        if isinstance(value, dict) and set(value) == {"stored"}:
            return str(self.root / value["stored"])
        return value


# ------------------------------------------------------------------ the start state (local files)
class StartState:
    """What the desktop held at t = 0, from the scenario's ``start.files`` (each VM path to its local source)."""

    def __init__(self, scenario: dict, world: Path):
        self.scenario = scenario
        self.world = Path(world)
        self.data = self.world / "data" / "scenarios" / str(scenario.get("id"))
        self.by_dst = {}
        for f in (scenario.get("start") or {}).get("files") or []:
            if isinstance(f, dict) and f.get("dst") and f.get("src"):
                self.by_dst[str(f["dst"])] = f

    def local(self, rel: str) -> Path:
        """A scenario-relative path (``gold/x.xlsx``, ``osworld/x.xlsx``), else world-relative
 (``data/scenarios/<id>/...``), else media-library-relative."""
        for base in (self.data, self.world, self.world / "data" / "media" / "library"):
            p = base / rel
            if p.exists():
                return p
        return self.data / rel

    def file(self, vm_path: str) -> Optional[Path]:
        """The local source of a start file; None when the scenario does not start with that VM path."""
        f = self.by_dst.get(vm_path)
        return self.local(str(f["src"])) if f else None

    def sha256(self, vm_path: str) -> Optional[str]:
        f = self.by_dst.get(vm_path)
        if not f:
            return None
        if f.get("sha256"):
            return str(f["sha256"])
        p = self.file(vm_path)
        return sha256_file(p) if p and p.is_file() else None


# ------------------------------------------------------------------ the collector (live VM)
class VMPort:
    """What the collector needs from a VM: ``fetch(path) -> bytes or None`` (None: no such file), ``execute(command,
 shell) -> {output, returncode, error}``, ``app_op(op, args) -> reply`` and ``base_url`` (OSWorld's getters).
 ``from_client`` wraps ``VMClient`` (src/vm/setup/vmclient.py)."""

    def __init__(self, client: Any):
        self.client = client
        self.base_url = getattr(client, "base_url", "")

    def fetch(self, path: str) -> Optional[bytes]:
        try:
            return self.client.fetch_file(path)
        except Exception:  # noqa: BLE001 - tell a missing file from a transport error
            r = self.execute(["test", "-e", path], False)
            if r.get("returncode") == 1:
                return None
            raise

    def execute(self, command: Any, shell: bool = False) -> dict:
        return self.client.execute(command, shell=shell)

    def app_op(self, op: str, args: Optional[dict] = None) -> dict:
        from ..vm.app_ops import core

        r = self.client.run_python(core.run_python_code({"op": op, "args": args or {}, "lock_wait_s": 20}))
        return core.parse_reply((r or {}).get("output"))


def plan(scenario: dict) -> list[Need]:
    """Everything the scenario's checks need from the VM: the result files, then each part's own needs, once."""
    from .evaluate import all_parts
    from .registry import load_all

    kinds = load_all()
    ev = scenario.get("evaluation") or {}
    out: dict[tuple, Need] = {}
    for f in ev.get("result_files") or []:
        n = Need("file", path=str(f))
        out.setdefault(n.key(), n)
    if set(scenario.get("apps") or []) & {"os", "vscode"}:
        # B06: os.snapshot reports the run-time D0 stops of every desktop shell (d0_events), for the summary
        n = Need("snapshot", app="os")
        out.setdefault(n.key(), n)
    for _item, _role, part in all_parts(scenario):
        if part.get("by") != "ours":
            continue
        k = kinds.get(part.get("kind"))
        if k is None:
            continue
        for n in k.needs(part, scenario):
            out.setdefault(n.key(), n)
    return list(out.values())


def case_twin(vm: Any, vm_path: str) -> Optional[str]:
    """The one file in ``vm_path``'s folder whose name equals its name apart from letter case; None when there is no
 such file or more than one."""
    folder, name = os.path.split(vm_path)
    try:
        rep = vm.execute(["ls", "-1A", folder or "/"], False)
    except Exception:  # noqa: BLE001
        return None
    if rep.get("returncode") not in (0, None):
        return None
    hits = [x for x in (rep.get("output") or "").splitlines() if x.casefold() == name.casefold() and x != name]
    return os.path.join(folder, hits[0]) if len(hits) == 1 else None


def name_twin(vm: Any, vm_path: str) -> Optional[str]:
    """The one file in ``vm_path``'s folder whose name equals its name after the resolver's normalisation (letter case,
 whitespace, underscores, hyphens, extension synonyms; ledger.norm_name); None when there is none or several."""
    from .ledger import norm_name

    folder, name = os.path.split(vm_path)
    try:
        rep = vm.execute(["ls", "-1A", folder or "/"], False)
    except Exception:  # noqa: BLE001
        return None
    if rep.get("returncode") not in (0, None):
        return None
    want = norm_name(name)
    hits = [x for x in (rep.get("output") or "").splitlines() if x != name and norm_name(x) == want]
    return os.path.join(folder, hits[0]) if len(hits) == 1 else None


# ------------------------------------------------------------------ spoken names: letter case
HOME = "/home/user"
# a literal home path in a check's text: /home/user/... or ~/..., up to a quote, a space or shell punctuation
PATH_TOKEN = re.compile(r"(?:(?<![\w.~/-])/home/user|(?<![\w.~/-])~)(?:/[^\s'\"`;|&<>(){}\[\],$\\]+)+")
# the same inside quotes, where a folder name may hold spaces ("/home/user/Documents/Manuscripts/Estuary sediment")
PATH_QUOTED = re.compile(r"""(?<=["'])(?:/home/user|~)(?:/[^"'\n]+)+(?=["'])""")
_GLOB = re.compile(r"[*?\[]")
_AFTER = r"(?=$|[/\s'\"`;|&<>(){}\[\],$\\*?])"


def path_tokens(command: Any) -> list[str]:
    """The literal home paths a command names: quoted ones whole (spaces kept), the rest up to a space or shell
 punctuation; an argument of a list command that is a home path, whole."""
    texts = [command] if isinstance(command, str) else [x for x in command or [] if isinstance(x, str)]
    out: list = []
    for t in texts:
        if not isinstance(command, str) and re.match(r"(?:/home/user|~)/", t):
            out.append(t)
        out += [m.group(0) for m in PATH_QUOTED.finditer(t)] + [m.group(0) for m in PATH_TOKEN.finditer(t)]
    return list(dict.fromkeys(x.rstrip(".") if not x.endswith("..") else x for x in out))


def path_case_note(subs: list) -> str:
    """The evidence line: 'path matched ignoring letter case: <said> as <found>'."""
    return "path matched ignoring letter case: %s" % "; ".join(
        "%s as %s" % (x.get("said"), x.get("found")) for x in subs or [])


def case_path(path: str, listdir: Any) -> tuple[Optional[str], Optional[str]]:
    """(the prefix of ``path`` as written, the same prefix as found) when a folder or file along ``path`` is missing
 but exactly one entry of its folder differs from it only in letter case; (None, None) when nothing needs
 matching or the match is not unique. ``listdir(folder)`` gives a folder's entry names (None: no such folder).
 Each part is matched in turn, so a case-matched folder's own entries are looked up next; a part with a glob
 (``*``, ``?``, ``[``) is matched only when the glob, as written, finds nothing and its literal start has exactly
 one other spelling among the folder's entries that the glob then finds; matching stops after it. ``~`` is the
 home folder."""
    tilde = path.startswith("~")
    full = HOME + path[1:] if tilde else path
    parts = full.strip("/").split("/")
    for j, c in enumerate(parts):          # up to the first glob or relative part only
        if c in ("", ".", "..") or _GLOB.search(c):
            parts = parts[:j + 1] if _GLOB.search(c) else parts[:j]
            break
    if not parts:
        return None, None
    # the deepest folder along the path that is there (one listing each, from the deepest): the parts above it need
    # no matching
    k = len(parts) - 1
    while k > 0 and listdir("/" + "/".join(parts[:k])) is None:
        k -= 1
    cur, out, last = "/".join([""] + parts[:k]), list(parts[:k]), -1
    for i in range(k, len(parts)):
        c = parts[i]
        names = listdir(cur or "/")
        if names is None:
            break
        g = _GLOB.search(c)
        if g:
            if any(fnmatch.fnmatchcase(n, c) for n in names):
                break
            lit, rest = c[:g.start()], c[g.start():]
            spell = sorted({n[:len(lit)] for n in names if lit and n[:len(lit)].casefold() == lit.casefold()
                            and n[:len(lit)] != lit and fnmatch.fnmatchcase(n, n[:len(lit)] + rest)})
            if len(spell) == 1:
                out.append(spell[0] + rest)
                last = i
            break
        if c in names:
            out.append(c)
            cur += "/" + c
            continue
        twins = [n for n in names if n.casefold() == c.casefold()]
        if len(twins) != 1:
            break
        out.append(twins[0])
        cur += "/" + twins[0]
        last = i
    if last < 0:
        return None, None
    said = "/" + "/".join(parts[:last + 1])
    found = "/" + "/".join(out[:last + 1])
    if _GLOB.search(parts[last]):           # a glob part: only its literal start is re-spelled
        g = _GLOB.search(parts[last])
        said, found = said[:len(said) - len(parts[last]) + g.start()], found[:len(found) - len(out[last]) + g.start()]
    if tilde:
        said, found = "~" + said[len(HOME):], "~" + found[len(HOME):]
    return said, found


def case_resolve(command: Any, listdir: Any) -> tuple[Any, list]:
    """``command`` (text, or a list of arguments) with each literal home path that is not there, but has exactly
 one spelling that differs only in letter case (``case_path``), written that way; and the substitutions as
 [{said, found}]. A spoken name carries no letter case, so "audit-evidence-2026q3" said is the folder
 audit-evidence-2026Q3 the agent made. Nothing else in the command changes."""
    subs: dict = {}
    for tok in path_tokens(command):
        said, found = case_path(tok, listdir)
        if said and found and said != found:
            subs.setdefault(said, found)
    if not subs:
        return command, []
    order = sorted(subs, key=len, reverse=True)
    rx = re.compile("(?:%s)%s" % ("|".join(re.escape(x) for x in order), _AFTER))

    def fix(t: str) -> str:
        return rx.sub(lambda m: subs[m.group(0)], t)

    new = fix(command) if isinstance(command, str) else [fix(x) if isinstance(x, str) else x for x in command]
    return new, [{"said": k, "found": subs[k]} for k in order]


def vm_listdir(vm: Any) -> Any:
    """``listdir`` for ``case_path`` on a live VM (``ls -1A``), each folder asked once."""
    cache: dict = {}

    def listdir(folder: str) -> Optional[list]:
        if folder not in cache:
            try:
                rep = vm.execute(["ls", "-1A", folder], False)
            except Exception:  # noqa: BLE001
                rep = {"returncode": 1}
            ok = rep.get("returncode") in (0, None) and not rep.get("error")
            names = (rep.get("output") or "").splitlines() if ok else None
            # ls of a file prints the file's own path: not a folder
            cache[folder] = None if names == [folder] else names
        return cache[folder]
    return listdir


LEDGER_FETCH_LIMIT_BYTES = 300 * 1024 * 1024


def collect_ledger(scenario: dict, record: Path, vm: Any, w: "StateWriter") -> dict:
    """Derive the saved-files ledger from the record so far, write ``post/saved_files.json`` and fetch every file it
 lists (a file saved under an unexpected name is kept). A path a check already asked for is not fetched twice.
 A missing file (a guessed copy destination that does not exist) is left out of the manifest. Never raises."""
    from . import ledger as L

    try:
        led = L.derive_record(Path(record), [s.get("id") for s in scenario.get("stages") or []])
    except Exception as e:  # noqa: BLE001 - the ledger is extra: collection goes on without it
        led = {"schema": L.SCHEMA, "files": [], "unattributed": [], "error": "%s: %s" % (type(e).__name__, e)}
    for p in L.fetchable(led):
        if p in w.manifest["files"] and w.manifest["files"][p].get("stored"):
            continue
        try:
            size = None
            rep = vm.execute(["stat", "-c", "%F|%s", p], False)
            if rep.get("returncode") not in (0, None):
                continue                      # not there: nothing to keep
            kind, _, n = str(rep.get("output") or "").strip().partition("|")
            if "directory" in kind:
                continue
            size = int(n) if n.isdigit() else None
            if size is not None and size > LEDGER_FETCH_LIMIT_BYTES:
                w.put_file(p, None, error="skipped: %d bytes is over the %d byte limit for ledger files"
                           % (size, LEDGER_FETCH_LIMIT_BYTES))
                continue
            data = vm.fetch(p)
            if data is not None:
                w.put_file(p, data)
        except Exception as e:  # noqa: BLE001
            w.put_file(p, None, error="%s: %s" % (type(e).__name__, e))
    for f in led.get("files") or []:
        if f.get("path"):
            f["collected"] = w.fetched(f["path"]) if hasattr(w, "fetched") else bool(
                (w.manifest["files"].get(f["path"]) or {}).get("stored"))
    try:
        L.write(Path(record), led)
    except OSError:
        pass
    return led


def collect(scenario: dict, record: Path, vm: VMPort, osworld: bool = True) -> Path:
    """Fetch what the scenario's checks need from the live VM into ``<record>/post/collected/``."""
    root = Path(record) / "post" / "collected"
    w = StateWriter(root, vm=getattr(vm, "base_url", ""))
    if callable(getattr(vm, "app_op", None)):
        try:
            rep = vm.app_op("core.jobs", {})
            if rep.get("status") == "completed":
                rc = rep.get("receipt") if isinstance(rep.get("receipt"), dict) else {}
                w.put_jobs(rc.get("jobs") or (rc.get("_detail") or {}).get("jobs") or [])
            else:
                w.put_jobs(None, error=json.dumps(rep.get("error"))[:300])
        except Exception as e:  # noqa: BLE001 - the jobs are reported, collection goes on
            w.put_jobs(None, error="%s: %s" % (type(e).__name__, e))
    from . import outputs as O

    cands = O.collect_outputs(scenario, record, vm, w)     # declared outputs: {} (and nothing done) without any
    listdir = vm_listdir(vm)
    for n in plan(scenario):
        if n.what == "command" and O.placeholders(n.command):
            O.run_output_command(n.command, n.shell, cands, vm, w)
            continue
        if n.what == "file":
            try:
                data = vm.fetch(n.path)
                real, subs = None, []
                if data is None:
                    # a folder or file along the path spelled with other letter case (the one
                    # such spelling; module docstring)
                    got, subs = case_resolve(n.path, listdir)
                    if subs:
                        real = got
                        data = vm.fetch(real)
                        if data is None:
                            real, subs = None, []
                if data is None:
                    # a spoken name carries no letter case or spacing (calc_t3: "... Checked.xlsx" for
                    # "... checked.xlsx"); the one file in the same folder equal after the resolver's normalisation
                    # stands in, and the manifest says so (a stage whose task is the name ignores it)
                    real = name_twin(vm, n.path)
                    if real is not None:
                        data = vm.fetch(real)
                w.put_file(n.path, data)
                if real is not None and data is not None:
                    w.manifest["files"][n.path]["matched_name"] = real
                    if real.casefold() == n.path.casefold():
                        w.manifest["files"][n.path]["matched_case"] = real
                    if subs:
                        w.manifest["files"][n.path]["path_case"] = subs
            except Exception as e:  # noqa: BLE001
                w.put_file(n.path, None, error="%s: %s" % (type(e).__name__, e))
        elif n.what == "command":
            try:
                ran, subs = case_resolve(n.command, listdir)
                w.put_command(n.command, n.shell, vm.execute(ran, n.shell))
                if subs:
                    w.manifest["commands"][command_key(n.command, n.shell)].update(path_case=subs, ran=ran)
            except Exception as e:  # noqa: BLE001
                w.put_command(n.command, n.shell, {"error": "%s: %s" % (type(e).__name__, e)})
        elif n.what == "find":
            from .checks.media import match_paths

            ran, subs = case_resolve(n.command, listdir)
            try:
                rep = vm.execute(ran, False)
            except Exception as e:  # noqa: BLE001
                rep = {"error": "%s: %s" % (type(e).__name__, e)}
            w.put_command(n.command, False, rep)
            if subs:
                w.manifest["commands"][command_key(n.command, False)].update(path_case=subs, ran=ran)
            for path in match_paths(rep.get("output") or "", json.loads(n.query))[:5]:
                try:
                    w.put_file(path, vm.fetch(path))
                except Exception as e:  # noqa: BLE001
                    w.put_file(path, None, error="%s: %s" % (type(e).__name__, e))
        elif n.what in ("snapshot", "mail"):
            app = n.app or "thunderbird"
            try:
                rep = vm.app_op("%s.snapshot" % app, {})
                if rep.get("status") != "completed":
                    w.put_snapshot(app, None, error=json.dumps(rep.get("error"))[:400])
                    continue
                snap = rep.get("receipt") if isinstance(rep.get("receipt"), dict) else {}
                w.put_snapshot(app, snap)
                if n.what == "mail":
                    for entry in snap.get("sent") or []:
                        if entry.get("file"):
                            try:
                                w.put_file(entry["file"], vm.fetch(entry["file"]))
                            except Exception as e:  # noqa: BLE001
                                w.put_file(entry["file"], None, error="%s: %s" % (type(e).__name__, e))
            except Exception as e:  # noqa: BLE001
                w.put_snapshot(app, None, error="%s: %s" % (type(e).__name__, e))
    collect_ledger(scenario, record, vm, w)
    if osworld:
        from .osworld import collect_osworld

        collect_osworld(scenario, w, vm)
    w.save()
    return root


# ------------------------------------------------------------------ the harness's end-of-call hook
def harness_collect(doc: dict, record_dir: str, base_url: str) -> dict:
    """``desktop.hooks.collect`` (HARNESS_BRIDGE.md row 18): at the end of a call, while the VM is up, fetch what
 the scenario's checks need into ``<record_dir>/post/collected/`` and return a small JSON summary (the folder,
 counts, errors, unfinished jobs, D0 refusals). ``record_dir`` holds the call's events.jsonl."""
    from ..vm.setup.vmclient import VMClient

    client = VMClient(str(base_url).rstrip("/"))
    summary: dict = {}
    try:
        summary = summarize_collected(collect(doc, Path(record_dir), VMPort(client)), Path(record_dir))
    finally:
        # the run bundle (bundle.py): every file the agent made and the state the checks read, copied out
        # for re-scoring; after the scorer's collection, whatever it did; never raises (bundle_after_call)
        from .bundle import VMBundlePort, bundle_after_call

        summary["run_bundle"] = bundle_after_call(doc, Path(record_dir), VMBundlePort(client))
    return summary


def summarize_collected(root: Path, record_dir: Optional[Path] = None) -> dict:
    """The summary ``harness_collect`` returns, from a collected folder."""
    m = json.loads((Path(root) / "manifest.json").read_text())
    files = m.get("files") or {}
    jobs = m.get("jobs")
    out = {"collected": str(root), "schema": m.get("schema"),
           "files": len(files), "files_missing": sum(bool(v.get("missing")) for v in files.values()),
           "commands": len(m.get("commands") or {}), "snapshots": len(m.get("snapshots") or {}),
           "osworld_parts": len(m.get("osworld") or {}),
           "errors": sorted([k for k, v in files.items() if v.get("error")]
                            + ["command %s" % k for k, v in (m.get("commands") or {}).items() if v.get("error")]
                            + ["snapshot %s" % k for k, v in (m.get("snapshots") or {}).items() if v.get("error")]),
           "jobs_unfinished": [j.get("id") for j in jobs if j.get("state") in UNFINISHED] if isinstance(jobs, list)
           else None}
    if record_dir is not None:
        from .calllog import jlines

        mark = "not allowed: GUI input"
        out["d0_refusals"] = sum(1 for a in jlines(Path(record_dir) / "actions.jsonl")
                                 if str(a.get("actor", "")).upper() in ("AGENT", "ACTOR.AGENT")
                                 and (str(a.get("error") or "").startswith(mark) or mark in json.dumps(a.get("result"), default=str)))
    return out
