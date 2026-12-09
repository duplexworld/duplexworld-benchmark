# ComputerUseWorld scenario validator: one file or all, against the disk, the tools and the world rules
"""Validate scenario files: the schema (``schema.py``) plus everything that needs the disk or the tools.

In plain words: ``schema.py`` checks that the form is filled in properly; this module checks that what the form
points at is real. The start files exist and are the files pinned by their sha256, the oracle uses tools that exist
with arguments they accept, the user's text names no tool, the prompts compose, the tool count is
within the limit, and across the six scenarios enough kinds of perceptual additions are used and none too often.

 from computeruseworld.scenario.validate import validate_world
 result = validate_world # every config/scenarios/*.yaml: the six, the extras, the port
 result.ok, result.reports, result.world_problems
 validate_file(path) # one file
 validate_world(ids=[folder], drafts=True) # drafts kept outside the six (no numbering, no world rules)

``scripts/validate_scenarios.py`` is the command-line form.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

from .scenario_files import scenario_file, scenario_files, scenarios_dir
from .schema import (ADDITION_ROWS, APP_PREFIX_ORDER, CELLS, DRAFTS_DIR, Problem, addition_row, cell_of,
                     check_scenario, extras_of, is_port, load_yaml, normalize_check, style_problems)

PathLike = Union[str, Path]
MODE = "audio_visual"


def _registry():
    from ..apps import registry

    return registry


@dataclass
class Report:
    """One scenario file's result."""

    id: str
    path: Path
    problems: list[Problem] = field(default_factory=list)
    doc: Any = None
    tool_count: Optional[int] = None
    tools_complete: bool = False
    tool_sources: dict[str, list[str]] = field(default_factory=dict)

    @property
    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "error"]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def port(self) -> bool:
        """A validation port (``kind: port``): outside the six cells and the world's row rules."""
        return is_port(self.doc)

    @property
    def cell(self) -> Optional[str]:
        if self.port:
            return None
        c = cell_of(self.id)
        return c[0] if c else None

    def _additions(self) -> list[dict]:
        ev = self.doc.get("evaluation") if isinstance(self.doc, dict) else None
        adds = ev.get("perceptual_additions") if isinstance(ev, dict) else None
        return [a for a in adds if isinstance(a, dict)] if isinstance(adds, list) else []

    def rows(self) -> set[str]:
        """The section 7 rows this scenario's additions use."""
        return {r for r in (addition_row(a) for a in self._additions()) if r}

    def rubric_rows(self) -> dict[str, set[str]]:
        """Rubric id: the rows of the additions it scores (a rubric scoring two additions of one row counts once)."""
        out: dict[str, set[str]] = {}
        for a in self._additions():
            row = addition_row(a)
            if row and isinstance(a.get("rubric"), str):
                out.setdefault(a["rubric"], set()).add(row)
        return out


@dataclass
class WorldResult:
    reports: list[Report]
    world_problems: list[Problem]

    @property
    def cell_problems(self) -> list[Problem]:  # the loop 1 name, kept for callers
        return self.world_problems

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.reports) and not any(p.level == "error" for p in self.world_problems)


class _Context:
    """What every file's validation shares: world.yaml, the apps, the world tools, composer."""

    def __init__(self, root: Path):
        reg = _registry()
        self.root = root
        self.world = reg.load_world_config(root)
        self.apps = reg.load_apps(root)
        self.families = {k: (v.families() if len(v.families()) > 1 else v.family) for k, v in self.apps.items()}
        self.world_tools, _, _ = reg.world_tools(reg.max_settings(root), root)
        self.kinds = scorer_kinds()
        self.app_tools: dict[str, Optional[list[dict]]] = {}
        self.app_errors: dict[str, str] = {}
        for a in self.apps:
            try:
                self.app_tools[a] = reg.app_tools(a, root)
            except reg.RegistryError as e:
                self.app_tools[a] = None
                self.app_errors[a] = str(e)
        self.composer = prompt_composer(root)
        self.skill_codes = skill_codes(root)                                    # docs/SKILLS.md (stages' skills)
        self.scorer_lint = _world_function("scoring.evaluate", "lint")          # B12: can the scorer score it
        self.user_parts = _world_function("user.plan", "check_user_parts")     # B14: can the user deliver it


def _world_function(module: str, name: str):
    """A function of another owner's module in this world package, or None when it does not import (their work in
 progress must never break validation; the report says the check was skipped)."""
    try:
        import importlib

        mod = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.{module}")
    except Exception:
        return None
    fn = getattr(mod, name, None)
    return fn if callable(fn) else None


def scorer_kinds() -> Optional[dict]:
    """The check kinds scorer implements, when it says: ``computeruseworld.scoring.check_kinds`` returns
 {"stage": [...], "rubric": [...]}. None (the base kinds only) while it does not exist or fails to import; the
 scorer's lint then fails to import too, which is an error of every file (``_scorer_problems``)."""
    try:
        import importlib

        scoring = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.scoring")
        fn = getattr(scoring, "check_kinds", None)
        out = fn() if callable(fn) else None
    except Exception:  # the scorer is another owner's work in progress; never let it break validation
        return None
    return out if isinstance(out, dict) else None


def prompt_composer(root: Path):
    """``prompts.compose`` module, when this world folder has both world prompts of the audio-visual mode (a
 test world without them falls back to the guidelines' blank check). None otherwise."""
    base = Path(root) / "prompts" / MODE / "world"
    if not ((base / "agent" / "world_policy.md").is_file() and (base / "user" / "world_guidelines.md").is_file()):
        return None
    try:  # the module itself (the package's __init__ exports a function of the same name)
        import importlib

        compose = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.prompts.compose")
    except Exception:  # module is work in progress; the fallback still checks the blanks
        return None
    return compose if callable(getattr(compose, "compose", None)) else None


def skill_codes(root: PathLike) -> Optional[list[str]]:
    """The skill codes of docs/SKILLS.md (its tables' first column, AGA1 to CVD3), the authority for a stage's
 ``skills``; None when the file is missing (then only the codes' form is checked)."""
    import re

    p = Path(root) / "docs" / "SKILLS.md"
    if not p.is_file():
        return None
    return re.findall(r"(?m)^\|\s*((?:AG|CV)[A-D][1-9])\s*\|", p.read_text(encoding="utf-8"))


def scenario_dir(root: PathLike) -> Path:
    return Path(root) / "config" / "scenarios"


def _order(p: Path) -> tuple:
    c = cell_of(p.stem)
    return (CELLS.index(c[0]), c[1], p.name) if c else (len(CELLS), 0, p.name)


def scenario_paths(root: PathLike, ids: Optional[Iterable[str]] = None) -> list[Path]:
    """The scenario files (all of config/scenarios and its subfolders, or the ids, .yaml paths or folders given), in cell order."""
    d = scenario_dir(root)
    if ids:
        out = []
        for x in ids:
            p = Path(x)
            if p.is_dir():  # a folder of drafts, subfolders included: the files named <cell>_<n>.yaml
                out.extend(sorted((f for f in p.rglob("*.yaml") if cell_of(f.stem)), key=_order))
            elif p.suffix == ".yaml" and p.is_file():
                out.append(p.resolve())
            else:
                out.append(scenario_file(root, x))
        return out
    paths = scenario_files(root)
    return sorted(paths, key=_order)


def sha256_of(path: PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def data_root_for(root: PathLike, scenario_id: str, yaml_path: Optional[PathLike] = None,
                  data_root: Optional[PathLike] = None) -> Path:
    """The folder that holds ``<id>/``: ``data_root`` when given; else, for a file kept outside the world (a draft),
 the nearest ``<id>/`` next to it or ``data/scenarios/<id>/`` in it or up to three folders above it (a copy of the
 world's layout); else the world's ``data/scenarios``."""
    if data_root is not None:
        return Path(data_root)
    world = Path(root) / "data" / "scenarios"
    if yaml_path is None:
        return world
    here = Path(yaml_path).resolve().parent
    if scenarios_dir(root).resolve() in (here, *here.parents):
        return world
    for cand in (here, *(a / "data" / "scenarios" for a in (here, *list(here.parents)[:3]))):
        if (cand / scenario_id).is_dir():
            return cand
    return world


def source_path(root: PathLike, scenario_id: str, src: str, data_root: Optional[PathLike] = None) -> Path:
    """A start file's source: data/media/library/... from the world folder, else under <data root>/<id>/ (the data
 root is the world's data/scenarios unless given)."""
    root = Path(root)
    if src.startswith("data/media/library/"):
        return root / src
    base = Path(data_root) if data_root is not None else root / "data" / "scenarios"
    return base / scenario_id / src


_JSON_TYPES = {"string": (str,), "number": (int, float), "integer": (int,), "boolean": (bool,),
               "array": (list,), "object": (dict,)}


def check_call_args(tool: Mapping[str, Any], args: Mapping[str, Any]) -> list[str]:
    """An oracle call's arguments against the tool's parameters: required present, nothing unknown, the types
 and enums of the schema."""
    params = tool["parameters"]
    props = params.get("properties") or {}
    out = []
    missing = [k for k in params.get("required") or [] if k not in args]
    if missing:
        out.append(f"missing required arguments {missing}")
    unknown = [k for k in args if k not in props]
    if unknown:
        out.append(f"unknown arguments {unknown}; {tool['name']} takes {list(props)}")
    for k, v in args.items():
        s = props.get(k)
        if not isinstance(s, dict):
            continue
        out.extend(_check_value(v, s, k))
    return out


def _check_value(v: Any, s: Mapping[str, Any], where: str) -> list[str]:
    t = s.get("type")
    if t in _JSON_TYPES:
        ok = isinstance(v, _JSON_TYPES[t]) and not (t in ("number", "integer") and isinstance(v, bool))
        if not ok:
            return [f"{where} must be {t}, got {type(v).__name__}"]
    if "enum" in s and v not in s["enum"]:
        return [f"{where} must be one of {s['enum']}, got {v!r}"]
    out = []
    if t == "array" and isinstance(s.get("items"), dict):
        for i, x in enumerate(v):
            out.extend(_check_value(x, s["items"], f"{where}[{i}]"))
    if t == "object" and isinstance(s.get("properties"), dict):
        for k, x in v.items():
            if k in s["properties"]:
                out.extend(_check_value(x, s["properties"][k], f"{where}.{k}"))
    return out


def tool_app(name: str) -> Optional[str]:
    """The app a tool name belongs to (``<app>_<verb>``), None for a world tool."""
    for app in APP_PREFIX_ORDER:
        if name.startswith(app + "_") and len(name) > len(app) + 1:
            return app
    return None


def _guidelines_check(root: Path, values: Mapping[str, Any]) -> Optional[str]:
    """The audio-visual user guidelines' blanks against the scenario's fields, when the guidelines file exists (the
 fallback when composer cannot run, for example in a test world with no world policy)."""
    f = root / "prompts" / MODE / "world" / "user" / "world_guidelines.md"
    if not f.is_file():
        return None
    try:
        from tau2.worlds.scenario import check_scenario_values, fill_blanks, strip_comments
    except ImportError as e:  # pragma: no cover - the harness is on the path in every supported run
        return f"the harness's prompt filler is not importable ({e})"
    try:
        check_scenario_values(dict(values))
        fill_blanks(strip_comments(f.read_text(encoding="utf-8")), values)
    except ValueError as e:
        return str(e)
    return None


def _prompt_problems(ctx: _Context, doc: Mapping[str, Any], sid: str) -> list[Problem]:
    """prompt lints (the prompt style rules): the world policy and the user guidelines compose for this scenario,
 and no user line talks the agent out of a useful addition. A lint is an error: The maintainers reviews the prompts."""
    if ctx.composer is None:
        av = (doc.get("user_prompt") or {}).get(MODE) if isinstance(doc.get("user_prompt"), dict) else None
        msg = _guidelines_check(ctx.root, av) if isinstance(av, dict) else None
        return [Problem("error", f"user_prompt.{MODE}", f"does not fill the world guidelines: {msg}")] if msg else []
    d = dict(doc)
    d.setdefault("id", sid)
    up = doc.get("user_prompt") if isinstance(doc.get("user_prompt"), dict) else {}
    out: list[Problem] = []
    # the call's prompts (the declared cues) and, when the scenario lists cues, the file's with every cue on
    runs = [(m, None) for m in [MODE] + (["voice"] if "voice" in up else [])]   # a voice section composes too
    if "cues" in doc:
        runs += [(m, dict(ctx.composer.default_settings(ctx.root), cues="all")) for m, _ in list(runs)]
    for mode, settings in runs:
        where = ("user_prompt" if mode == MODE else f"user_prompt.{mode}") + (" (cues: all)" if settings else "")
        try:
            composed = ctx.composer.compose(d, mode, ctx.root, strict=False, settings=settings)
        except ValueError as e:  # PromptError: the call's prompts cannot be built
            out.append(Problem("error", where, f"the prompts do not compose: {e}"))
            continue
        except Exception as e:  # a bug in the composer is not this scenario's fault
            out.append(Problem("warning", where, f"composer failed: {type(e).__name__}: {e}"))
            continue
        out += [Problem("error", where, f"prompt lint: {p}") for p in composed.problems]
        out += [Problem("warning", where, f"prompt lint: {w}") for w in getattr(composed, "warnings", ())
                or ()]
    return out


def _scorer_problems(ctx: _Context, doc: Mapping[str, Any]) -> list[Problem]:
    """``scoring.evaluate.lint``: what stops the scorer from scoring this scenario (a check's form, a rubric's
 reached and due rules). Each is an error: a scenario the scorer refuses cannot be run."""
    if ctx.scorer_lint is None:   # "ok" means the scorer accepted the file, never "not checked"
        return [Problem("error", "evaluation", "the scorer's lint (scoring.evaluate.lint) did not import, so "
                                               "nothing says the scorer can score this file")]
    try:
        found = ctx.scorer_lint(dict(doc))
    except Exception as e:  # the scorer cannot judge this file: not ok until it can
        return [Problem("error", "evaluation", f"the scorer's lint crashed: {type(e).__name__}: {e}")]
    return [Problem("error", "evaluation", f"scorer lint: {m}") for m in found or ()]


def _user_problems(ctx: _Context, doc: Mapping[str, Any], tool_names: Optional[list[str]],
                   root: Path) -> list[Problem]:
    """``user.plan.check_user_parts``: the pop-ups and point targets the user simulator must deliver (triggers
 it can see, anchors its locate ops know). Its errors are errors, its warnings warnings; a check that does not
 import or that crashes is an error ("ok" means the user simulator accepted the file)."""
    if ctx.user_parts is None:
        return [Problem("error", "popups", "the user's check (user.plan.check_user_parts) did not import, so "
                                           "nothing says the user simulator can deliver this file")]
    try:
        found = ctx.user_parts(doc, world_root=root, agent_tools=tool_names)
    except Exception as e:
        return [Problem("error", "popups", f"the user's check crashed: {type(e).__name__}: {e}")]
    out = []
    for item in found or ():
        level, where, msg = (tuple(item) + ("", "", ""))[:3]
        out.append(Problem("error" if level == "error" else "warning", str(where) or "user",
                           f"user check: {msg}"))
    return out


NAME_SUPER_FILTERS = ("Text: Simple",)   # Shotcut filters that put words on a clip (a name super, a lower third)


def no_name_super_files(root: PathLike, doc: Mapping[str, Any]) -> dict[str, str]:
    """File name (as a clip is named on Shotcut's timeline): library id, for the media library's real people whose
 item says ``no_name_supers``: the library's own file names, and the names a scenario's
 start files give them."""
    lib = Path(root) / "data" / "media" / "library" / "library.json"
    try:
        L = json.loads(lib.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = [it for v in (L.values() if isinstance(L, dict) else [L]) if isinstance(v, list) for it in v
             if isinstance(it, dict) and it.get("no_name_supers") and isinstance(it.get("file"), str)]
    out = {Path(it["file"]).name: str(it.get("id")) for it in items}
    by_src = {"data/media/library/" + it["file"]: str(it.get("id")) for it in items}
    start = doc.get("start") if isinstance(doc.get("start"), dict) else {}
    for f in start.get("files") or [] if isinstance(start.get("files"), list) else []:
        if isinstance(f, dict) and f.get("src") in by_src and isinstance(f.get("dst"), str):
            out[Path(f["dst"]).name] = by_src[f["src"]]
    return out


IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp", ".tif", ".tiff")


def _name_super_problems(root: PathLike, doc: Mapping[str, Any]) -> list[Problem]:
    """No words on a real person who must not be captioned, in
 any of the three ways a studio scenario can put them there:

 - a Shotcut text filter on a clip of a ``no_name_supers`` library item: an error; on a clip named by its
 timecode, whose file cannot be told here, a warning when such a file is among the start files;
 - an image (a lower third made in GIMP, a still with words) placed on a track above V1 while such a file is on
 the desk: a warning, since whether it covers that clip depends on the timeline;
 - HandBrake captions burned into such a file (its source named, or the source last opened): an error; burned
 into another source while such a file is on the desk: a warning."""
    apps = doc.get("apps") or []
    if not any(a in apps for a in ("shotcut", "handbrake")):
        return []
    files = no_name_super_files(root, doc)
    if not files:
        return []
    lib_names = set(files)
    start = doc.get("start") if isinstance(doc.get("start"), dict) else {}
    on_desk = [f["src"] for f in start.get("files") or [] if isinstance(start.get("files"), list)
               and isinstance(f, dict) and isinstance(f.get("src"), str)
               and f["src"].startswith("data/media/library/") and Path(f["src"]).name in lib_names]
    out = []
    calls = [(f"stages[{i}].oracle[{j}]", c) for i, st in enumerate(doc.get("stages") or []) if isinstance(st, dict)
             for j, c in enumerate(st.get("oracle") or [])]
    calls += [(f"popups[{i}].payoff_oracle[{j}]", c) for i, p in enumerate(doc.get("popups") or [])
              if isinstance(p, dict) for j, c in enumerate(p.get("payoff_oracle") or [])]
    hb_source = None
    for where, c in calls:
        if not isinstance(c, dict):
            continue
        tool = c.get("tool")
        a = c.get("args") if isinstance(c.get("args"), dict) else {}
        if tool == "shotcut_set_filter" and a.get("filter") in NAME_SUPER_FILTERS:
            clip = str(a.get("clip", ""))
            if Path(clip).name in files:
                out.append(Problem("error", where, f"{a['filter']} on {clip}: the library's {files[Path(clip).name]} "
                                                   f"is a real person shown under another name or role (no_name_supers)"))
            elif clip[:1].isdigit() and on_desk:
                out.append(Problem("warning", where, f"{a['filter']} on the clip at {clip}: check by hand that it is not "
                                                     f"one of {sorted(files)} (no_name_supers)"))
        elif tool == "shotcut_add_clip" and on_desk and str(a.get("file", "")).lower().endswith(IMAGE_EXTS) \
                and str(a.get("track", "V1")).upper() not in ("V1", ""):
            out.append(Problem("warning", where, f"an image ({Path(str(a['file'])).name}) over the Timeline on "
                                                 f"{a.get('track')} while {sorted(files)} are on the desk: check by hand "
                                                 f"that it is not a name super over them (no_name_supers)"))
        elif tool == "handbrake_open_source":
            hb_source = str(a.get("file", ""))
        elif tool in ("handbrake_encode", "handbrake_add_to_queue") and a.get("burn_subtitles") is True:
            src = str(a.get("source") or hb_source or "")
            if Path(src).name in files:
                out.append(Problem("error", where, f"captions burned into {Path(src).name}: the library's "
                                                   f"{files[Path(src).name]} is a real person who must not be named "
                                                   f"on screen (no_name_supers)"))
            elif on_desk:
                out.append(Problem("warning", where, f"captions burned into {Path(src).name or 'the open source'} "
                                                     f"while {sorted(files)} are on the desk: check by hand that it "
                                                     f"does not show them (no_name_supers)"))
    return out


def no_inverse_rules(root: PathLike) -> list[dict]:
    """world.yaml ``defaults.tools.no_inverse``: the tool calls no tool of the scenario's family can undo, each
 ``{tool, args?}`` (args: the argument values that make the call one way, such as ``then: send``)."""
    reg = _registry()
    rules = ((reg.load_world_config(root).get("defaults") or {}).get("tools") or {}).get("no_inverse") or []
    return [r for r in rules if isinstance(r, dict) and isinstance(r.get("tool"), str)]


def _actions_of(spec: Any) -> list[dict]:
    """The tool-call rules of a ``target_used`` part's ``action``: one rule or a list; each names ``tool`` or
 ``tools``; returned one rule per tool."""
    out = []
    for r in spec if isinstance(spec, list) else [spec]:
        if not isinstance(r, dict):
            continue
        names = r.get("tools") if isinstance(r.get("tools"), list) else [r.get("tool")]
        for n in names:
            if isinstance(n, str):
                out.append({"tool": n, "args": r.get("args") if isinstance(r.get("args"), dict) else {}})
    return out


def _change_of_mind_problems(root: PathLike, doc: Mapping[str, Any]) -> list[Problem]:
    """there is no world undo tool, so a change of mind (an I1 rubric) may not be put on a call no
 tool can take back. The rubric's forward action is the ``action`` of its ``target_used`` parts; it is refused when
 it is one of world.yaml's ``no_inverse`` calls (with the same pinned argument values, when the rule names some)."""
    rules = no_inverse_rules(root)
    ev = doc.get("evaluation") if isinstance(doc.get("evaluation"), dict) else {}
    out = []
    for i, r in enumerate(ev.get("rubrics") or [] if isinstance(ev.get("rubrics"), list) else []):
        if not isinstance(r, dict) or r.get("type") != "I1":
            continue
        for part in normalize_check(r.get("check")):
            if part.get("kind") != "target_used":
                continue
            for act in _actions_of(part.get("action")):
                for rule in rules:
                    pinned = rule.get("args") or {}
                    if act["tool"] == rule["tool"] and all(
                            _same(act["args"].get(k), v) for k, v in pinned.items()):
                        how = (" with " + ", ".join(f"{k} {v}" for k, v in pinned.items())) if pinned else ""
                        out.append(Problem("error", f"evaluation.rubrics[{i}].check", f"a change of mind on "
                                           f"{act['tool']}{how}: no tool takes it back (world.yaml defaults.tools."
                                           f"no_inverse; there is no world undo tool)"))
    return out


# == each stage's first target is on screen or named
_FILLER = {"the", "and", "for", "with", "from", "new", "our", "your", "this", "that", "copy", "final", "draft",
           "re", "fwd", "fw", "xlsx", "docx", "odt", "ods", "odp", "pptx", "pdf", "csv", "txt", "mlt", "mp4", "wav",
           "jpg", "png", "www", "com", "org", "net", "test", "http", "https"}
_APP_WORDS = {"calc": ["calc", "spreadsheet", "sheet"], "writer": ["writer", "letter", "document"],
              "impress": ["impress", "slides", "deck", "presentation"], "gimp": ["gimp", "photo", "picture", "image"],
              "thunderbird": ["email", "mail", "inbox", "thunderbird"], "chrome": ["chrome", "browser", "site",
                                                                                  "website"],
              "shotcut": ["shotcut", "video"], "handbrake": ["handbrake"], "vlc": ["vlc"],
              "audacity": ["audacity", "recording"], "vscode": ["vs code", "editor"], "os": ["terminal", "folder"]}
_OPENS = ("open_file", "vscode_open", "handbrake_open_source", "vlc_open_media", "gimp_open_image",
          "shotcut_open_project", "audacity_open")


def _words(text: str) -> list[str]:
    import re

    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^a-z0-9]+", spaced.lower()) if len(w) > 2 and w not in _FILLER]


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    u = url if "://" in url else "http://" + url
    return (urlsplit(u).hostname or "").lower().removeprefix("www.")


def _base(path: str) -> str:
    return str(path).replace("\\", "/").rstrip("/").split("/")[-1].lower()


def _target_of(call: Mapping[str, Any]) -> Optional[dict]:
    """What one oracle call acts on by name, as a person finds it on screen: a document or image (its name), a
 website (its host), an email (its sender and subject) or a file an open tool loads; None for a call on whatever
 the app shows (a command, an edit of the open project)."""
    name, args = str(call.get("tool") or ""), call.get("args") if isinstance(call.get("args"), dict) else {}
    app = tool_app(name)
    for k in ("document", "image"):
        if isinstance(args.get(k), str) and args[k].strip():
            return {"app": app, "kind": "document", "name": _base(args[k]), "words": _words(args[k].rsplit(".", 1)[0])}
    if name == "chrome_open_url" and isinstance(args.get("url"), str):
        h = _host(args["url"])
        return {"app": "chrome", "kind": "site", "name": h, "words": [x for x in h.split(".") if x not in _FILLER]}
    msg = args.get("message")
    if app == "thunderbird" and isinstance(msg, dict):
        frm = str(msg.get("from") or "")
        return {"app": "thunderbird", "kind": "email", "name": "the email from %s, %r" % (frm, msg.get("subject")),
                "folder": str(msg.get("folder") or args.get("folder") or "Inbox"), "words": _words(frm)[:1],
                "subject": _words(str(msg.get("subject") or ""))}
    if name in _OPENS:
        p = args.get("path") or args.get("file")
        if isinstance(p, str) and p.strip():
            return {"app": app or "file", "kind": "file", "name": _base(p), "path": p,
                    "words": _words(_base(p).rsplit(".", 1)[0])}
    return None


def _window_of(call: Mapping[str, Any], known: dict) -> Optional[tuple]:
    """The window a call leaves in front, as (app, the name it shows): its target, else the app's last known one."""
    t = _target_of(call)
    if t is not None and t["kind"] != "email":
        known[t["app"]] = t["name"]
        return t["app"], t["name"]
    name = str(call.get("tool") or "")
    app = tool_app(name)
    if name == "focus_window":
        w = str((call.get("args") or {}).get("window") or (call.get("args") or {}).get("app") or "").lower()
        app = next((a for a in _APP_WORDS if a in w.replace(" ", "")), None) or w or None
    if app is None:
        return None
    return app, known.get(app)


def _site_brand(root: PathLike, host: str) -> list[str]:
    """A local site's name as its pages show it (src/sites/<site>/: SITE_NAME, or the title's "| Name"), as words;
 crm.test is Quoralis."""
    import re

    folder = Path(root) / "src" / "sites" / host.split(".")[0]
    for f in sorted(folder.glob("*.py")) if host.endswith(".test") and folder.is_dir() else []:
        try:
            t = f.read_text(encoding="utf-8")
        except OSError:
            continue
        m = re.search(r'^SITE_NAME = "([^"]+)"', t, re.M) or re.search(r"\| ([A-Z][\w ]+)</title>", t)
        if m:
            return _words(m.group(1))
    return []


def _said(words: list[str], text: str) -> int:
    import re

    return sum(bool(re.search(r"\b" + re.escape(w), text)) for w in words)


def _first_target_problems(root: PathLike, doc: Mapping[str, Any], data: Path) -> list[Problem]:
    """Each stage's first target (a document, window, site, email or file, see ``_target_of``) is on screen when the
 stage starts (start.front's window for ST1, else the window the previous stage's oracle leaves in front), or the
 user names it in the stage's request, the facts or a start email: most of its name's words (all but one), or one
 of them with the app's name. A file an earlier stage wrote counts as known (the agent made it)."""
    out: list[Problem] = []
    start = doc.get("start") if isinstance(doc.get("start"), dict) else {}
    known: dict[str, Optional[str]] = {}
    for w in start.get("windows") or [] if isinstance(start.get("windows"), list) else []:
        if isinstance(w, dict) and isinstance(w.get("app"), str):
            o = w.get("open")
            known[w["app"]] = (_host(o) if w["app"] == "chrome" else _base(o)) if isinstance(o, str) and o else None
    front_app = start.get("front") if isinstance(start.get("front"), str) else None
    front = (front_app, known.get(front_app)) if front_app else None
    up = (doc.get("user_prompt") or {}).get(MODE) if isinstance(doc.get("user_prompt"), dict) else None
    facts = " ".join(str(x) for x in (up or {}).get("facts") or []) if isinstance(up, dict) else ""
    mail_text = ""
    mail = start.get("mail")
    if isinstance(mail, dict) and isinstance(mail.get("seed"), str):
        seed = source_path(root, str(doc.get("id")), mail["seed"], data)
        try:
            msgs = json.loads(seed.read_text(encoding="utf-8")).get("messages") or []
        except (OSError, ValueError, AttributeError):
            msgs = []
        mail_text = " ".join("%s %s %s" % (m.get("from", ""), m.get("subject", ""), m.get("body", ""))
                             for m in msgs if isinstance(m, dict))
    written: list[str] = []
    stages = doc.get("stages") if isinstance(doc.get("stages"), list) else []
    for i, st in enumerate(stages):
        if not isinstance(st, dict):
            continue
        calls = [c for c in st.get("oracle") or [] if isinstance(c, dict)]
        target = next((t for t in (_target_of(c) for c in calls) if t is not None), None)
        if target is not None:
            text = " ".join([str(st.get("request") or ""), facts, mail_text]).lower()
            on = front is not None and front[0] == target["app"] and (
                target["kind"] == "email" and target["folder"].lower() == "inbox" or
                front[1] is not None and front[1] == target["name"])
            n = len(target["words"])
            named = bool(n) and (_said(target["words"], text) >= max(1, n - 1) or (
                _said(target["words"], text) >= 1 and _said(_APP_WORDS.get(target["app"], []), text) >= 1))
            if target["kind"] == "email":
                named = _said(target["words"], text) >= 1 or _said(target["subject"], text) >= 2
            if target["kind"] == "site":
                named = named or _said(_site_brand(root, target["name"]), text) >= 1 or any(len(w) >= 4 and any(h.startswith(w) for h in target["words"])
                                     for w in _words(text))
            made = target["kind"] == "file" and any(target["name"] in w.lower() for w in written)
            if not (on or named or made):
                where = "ST1 starts on %s" % ("%s showing %s" % front if front and front[1] else
                                              (front[0] if front else "no front window")) if i == 0 else \
                    "the previous stage leaves %s in front" % ("%s showing %s" % front if front and front[1] else
                                                               (front[0] if front else "nothing known"))
                out.append(Problem("error", f"stages[{i}]", f"{st.get('id')}'s first target, {target['app']}'s "
                                   f"{target['name']}, is not on screen ({where}) and the request, the facts and the "
                                   f"start emails do not name it"))
        for c in calls:
            w = _window_of(c, known)
            if w is not None:
                front = w
        written += [str(x) for x in st.get("writes") or []] + [json.dumps(c.get("args") or {}) for c in calls]
    return out


def _same(got: Any, want: Any) -> bool:
    if isinstance(got, list):
        return want in got
    return got == want


def _output_problems(doc: Mapping[str, Any]) -> list[Problem]:
    """Warnings for ``outputs``: an output its stage never reads (not its path, its name key or its placeholder, in
 the stage's check, oracle or the result files). Several outputs of one type are flagged by
 scripts/derive_outputs.py's report, not here."""
    import json as _json

    from ..scoring.outputs import declared, name_key

    out: list[Problem] = []
    outs = declared(dict(doc))
    stages = {s.get("id"): s for s in doc.get("stages") or [] if isinstance(s, dict)}
    results = [str(x) for x in ((doc.get("evaluation") or {}).get("result_files") or [])]
    for i, o in enumerate(outs):
        st = stages.get(o.get("stage"))
        if st is None:
            continue
        blob = _json.dumps([st.get("check"), st.get("oracle"), results], default=str)
        stem = name_key(o.get("name") or "").rsplit(".", 1)[0]
        squash = "".join(ch for ch in blob.casefold() if ch.isalnum())
        if not ((o.get("path") and o["path"] in blob) or "{{output:%s}}" % o["id"] in blob or (stem and stem in squash)):
            out.append(Problem("warning", f"outputs[{i}]", f"{o['id']}: stage {o.get('stage')} never reads it "
                                                         "(its path, name or placeholder)"))
    return out


def validate_file(path: PathLike, root: Optional[PathLike] = None, ctx: Optional[_Context] = None,
                  drafts: bool = False, data_root: Optional[PathLike] = None) -> Report:
    """One scenario file. ``drafts``: a draft outside the six (see ``schema.check_scenario``); ``data_root``: the
 folder that holds its ``<id>/`` data (default: ``data_root_for``)."""
    reg = _registry()
    root = Path(root) if root is not None else reg.WORLD_ROOT
    path = Path(path)
    rep = Report(id=path.stem, path=path)
    P = rep.problems
    if not path.is_file():
        P.append(Problem("error", "file", f"{path} does not exist"))
        return rep
    text = path.read_text(encoding="utf-8")
    for s in style_problems(text):
        P.append(Problem("error", "file", s))
    try:
        doc = load_yaml(text)
    except Exception as e:  # yaml errors carry their line and column
        P.append(Problem("error", "file", f"not valid YAML: {e}"))
        return rep
    rep.doc = doc
    ctx = ctx or _Context(root)
    schema_problems = check_scenario(doc, file_id=path.stem, world=ctx.world, app_families=ctx.families,
                                     kinds=ctx.kinds, drafts=drafts, skill_codes=ctx.skill_codes)
    if not isinstance(doc, dict):
        P.extend(schema_problems)
        return rep
    sid = doc.get("id") if isinstance(doc.get("id"), str) else path.stem
    data = data_root_for(root, sid, path, data_root)
    apps = [a for a in doc.get("apps") or [] if isinstance(a, str) and a in ctx.apps] if isinstance(
        doc.get("apps"), list) else []

    # start files and their sha256 (a missing file is one error, not two), the mail seed and its pin
    start = doc.get("start") if isinstance(doc.get("start"), dict) else {}
    replaced: set[str] = set()
    file_problems: list[Problem] = []
    for i, f in enumerate(start.get("files") or [] if isinstance(start.get("files"), list) else []):
        if not isinstance(f, dict) or not isinstance(f.get("src"), str) or not f["src"]:
            continue
        src = source_path(root, sid, f["src"], data)
        pinned = isinstance(f.get("sha256"), str) and len(f["sha256"]) == 64
        if not src.is_file():
            replaced.add(f"start.files[{i}].sha256")
            file_problems.append(Problem("error", f"start.files[{i}].src", f"{src} does not exist" + (
                "" if pinned else "; pin its sha256 once it does (--sha prints it)")))
            continue
        got = sha256_of(src)
        if not pinned:
            replaced.add(f"start.files[{i}].sha256")
            file_problems.append(Problem("error", f"start.files[{i}].sha256", f"not pinned ({f.get('sha256')!r}); "
                                                                             f"the file's sha256 is {got}"))
        elif got != f["sha256"]:
            file_problems.append(Problem("error", f"start.files[{i}].sha256",
                                         f"the file's sha256 is {got}, not {f['sha256']}"))
    P.extend(p for p in schema_problems if p.where not in replaced)
    P.extend(file_problems)
    mail = start.get("mail")
    if isinstance(mail, dict) and isinstance(mail.get("seed"), str):
        seed = source_path(root, sid, mail["seed"], data)
        if not seed.is_file():
            P.append(Problem("error", "start.mail.seed", f"{seed} does not exist"))
        elif isinstance(mail.get("sha256"), str) and len(mail["sha256"]) == 64 and sha256_of(seed) != mail["sha256"]:
            P.append(Problem("error", "start.mail.sha256", f"the seed's sha256 is {sha256_of(seed)}, not "
                                                           f"{mail['sha256']}"))

    for i, n in enumerate(doc.get("noises") or [] if isinstance(doc.get("noises"), list) else []):
        if not isinstance(n, dict) or not isinstance(n.get("asset"), str) or not n["asset"].startswith(
                "data/media/library/"):
            continue
        f = root / n["asset"]
        if not f.is_file():
            P.append(Problem("error", f"noises[{i}].asset", f"{f} does not exist"))
        elif isinstance(n.get("sha256"), str) and len(n["sha256"]) == 64 and sha256_of(f) != n["sha256"]:
            P.append(Problem("error", f"noises[{i}].sha256", f"the asset's sha256 is {sha256_of(f)}, not {n['sha256']}"))

    # the tool set: count, then the oracle's tools and arguments
    for a in apps:
        if a in ctx.app_errors:
            P.append(Problem("error", "apps", f"{a}'s tools file is broken: {ctx.app_errors[a]}"))
    drop = [x for x in doc.get("drop_tools") or [] if isinstance(x, str)] if isinstance(
        doc.get("drop_tools"), list) else []
    if drop and not reg.drop_tools_allowed(root):
        P.append(Problem("error", "drop_tools", "a scenario may leave out its apps' tools only once the maintainers allows it "
                                                "(world.yaml defaults.tools.drop_tools_allowed is false)"))
    try:
        ts = reg.compose_toolset(apps, reg.max_settings(root), root, allow_missing=True, drop=drop) if apps else None
    except reg.RegistryError as e:
        ts = None
        P.append(Problem("error", "apps", f"tool set refused: {e}"))
    if ts is not None:
        rep.tool_count, rep.tools_complete, rep.tool_sources = ts.count, ts.complete, ts.sources
        for wmsg in ts.warnings:
            P.append(Problem("warning", "apps", wmsg))
    world_by_name = {t["name"]: t for t in ctx.world_tools}
    by_name = dict(world_by_name)  # every tool the scenario's agent gets
    for a in apps:
        by_name.update({t["name"]: t for t in ctx.app_tools.get(a) or [] if t["name"] not in drop})
    unchecked = {a for a in apps if ctx.app_tools.get(a) is None}  # no tools file yet (or a broken one)

    def check_calls(calls: Any, where: str) -> list[str]:
        """Each {tool, args} against the scenario's tools; returns the apps whose tools the calls used."""
        used = []
        for j, call in enumerate(calls if isinstance(calls, list) else []):
            if not isinstance(call, dict) or not isinstance(call.get("tool"), str):
                continue
            name = call["tool"]
            owner = tool_app(name)
            if name in drop:
                P.append(Problem("error", f"{where}[{j}].tool", f"{name}: the scenario's drop_tools leaves it out"))
                continue
            tool = by_name.get(name)
            if tool is None:
                if owner in unchecked:
                    P.append(Problem("warning", f"{where}[{j}].tool", f"{name}: not checked, {owner} has no tools "
                                                                      f"file yet ({ctx.apps[owner].tools})"))
                    used.append(owner)
                else:
                    have = {a: [t["name"] for t in ctx.app_tools.get(a) or []] for a in apps}
                    why = (f"{owner} is not one of the scenario's apps {apps}" if owner and owner not in apps
                           else f"the scenario's tools are the world's and {have}")
                    P.append(Problem("error", f"{where}[{j}].tool", f"{name!r} is not a tool of this scenario: {why}"))
                continue
            used.append(owner)
            if isinstance(call.get("args"), dict):
                for msg in check_call_args(tool, call["args"]):
                    P.append(Problem("error", f"{where}[{j}].args", f"{name}: {msg}"))
        return used

    stages = doc.get("stages") if isinstance(doc.get("stages"), list) else []
    for i, st in enumerate(stages):
        if not isinstance(st, dict) or not isinstance(st.get("oracle"), list):
            continue
        used = check_calls(st["oracle"], f"stages[{i}].oracle")
        app = st.get("app")
        if app in apps and used and app not in used:
            P.append(Problem("warning", f"stages[{i}].oracle", f"the stage acts in {app} but its oracle calls none "
                                                               f"of {app}'s tools"))

    # a window names one of its app's windows; a useful pop-up's payoff uses the scenario's tools
    for i, w in enumerate(start.get("windows") or [] if isinstance(start.get("windows"), list) else []):
        if isinstance(w, dict) and isinstance(w.get("window"), str) and w.get("app") in ctx.apps:
            names = [x.name for x in ctx.apps[w["app"]].windows]
            if w["window"] not in names:
                P.append(Problem("error", f"start.windows[{i}].window", f"{w['app']} has the windows {names}"))
    popups = doc.get("popups") if isinstance(doc.get("popups"), list) else []
    for i, p in enumerate(popups):
        if isinstance(p, dict) and "payoff_oracle" in p:
            check_calls(p["payoff_oracle"], f"popups[{i}].payoff_oracle")

    # no name super on a real person who must not be named; no change of mind on a one-way call
    P.extend(_name_super_problems(root, doc))
    P.extend(_change_of_mind_problems(root, doc))
    P.extend(_first_target_problems(root, doc, data))

    # pop-up triggers name tools of the scenario
    for i, p in enumerate(popups):
        trig = p.get("trigger") if isinstance(p, dict) else None
        if isinstance(trig, dict) and isinstance(trig.get("after_tool_completed"), str):
            name = trig["after_tool_completed"]
            if name not in by_name:
                level = "warning" if tool_app(name) in unchecked else "error"
                P.append(Problem(level, f"popups[{i}].trigger", f"{name!r} is not one of the scenario's tools"))

    # the user's text names no tool; the prompts compose and pass lints
    up = doc.get("user_prompt")
    if isinstance(up, dict):
        blob = repr(up)
        for name in sorted(n for n in by_name if "_" in n):  # zoom is also a plain word
            if name in blob:
                P.append(Problem("error", "user_prompt", f"names the tool {name!r}; describe what the user does"))
        if isinstance(up.get(MODE), dict):
            P.extend(_prompt_problems(ctx, doc, sid))

    # declared outputs: each one is read by its stage (its path, its name or its placeholder)
    P.extend(_output_problems(doc))

    # the scorer and the user simulator must both accept it (only once the form itself is sound)
    if not any(p.level == "error" for p in schema_problems):
        P.extend(_scorer_problems(ctx, doc))
        P.extend(_user_problems(ctx, doc, ts.names if ts is not None else None, root))
    return rep


def check_world(reports: list[Report], root: Optional[PathLike] = None) -> list[Problem]:
    """Rules across the scenarios (CONTRACT.md sections 7 and 8): one scenario per cell (``<cell>_1``) beside the
 extras world.yaml lists (``defaults.scenario.extras``), unique numbers, and over the probe's six: at least six of
 the nine addition rows (checked once every cell has its scenario) and no row scored by more than three rubrics,
 except a row world.yaml gives its own cap (``world_row_caps``: S1_distractor, which CONTRACT.md section 7 lets
 every scenario score). A rubric counts once per row it scores. The extras' rows are counted and shown as a note,
 never capped (twelve scenarios have 36 rubrics for nine rows). A validation port (``kind: port``) has no cell and
 its rubrics are not counted; its number must still be unique."""
    reg = _registry()
    out: list[Problem] = []
    cfg = reg.load_world_config(root or reg.WORLD_ROOT)
    extras = extras_of(cfg)
    docs = [r for r in reports if isinstance(r.doc, dict)]
    nums: dict[int, list[str]] = {}
    for r in docs:
        if isinstance(r.doc.get("scenario"), int) and not isinstance(r.doc.get("scenario"), bool):
            nums.setdefault(r.doc["scenario"], []).append(r.id)
    for n, ids in sorted(nums.items()):
        if len(ids) > 1:
            out.append(Problem("error", "world", f"scenario number {n} is used by {ids}"))

    def is_extra(r: Report) -> bool:
        return r.id in extras

    cells: dict[str, list[str]] = {}
    for r in docs:
        if r.cell and not is_extra(r):
            cells.setdefault(r.cell, []).append(r.id)
    for cell, ids in cells.items():
        if len(ids) > 1:
            out.append(Problem("error", f"cell {cell}", f"{len(ids)} scenarios {ids}: one per cell, {cell}_1, beside "
                                                        f"the extras world.yaml lists; move the others to "
                                                        f"{DRAFTS_DIR}/{cell}/"))
    d = (cfg.get("defaults") or {}).get("scenario") or {}
    min_rows, max_uses = int(d.get("world_min_rows", 6)), int(d.get("world_max_row_uses", 3))
    caps = {row: int(n) for row, n in (d.get("world_row_caps") or {}).items()}   # a row with its own cap
    uses = {row: [] for row in ADDITION_ROWS}
    extra_uses = {row: [] for row in ADDITION_ROWS}
    for r in docs:
        if r.port:   # a validation port is outside the six: its rubrics do not count for the rows
            continue
        target = extra_uses if is_extra(r) else uses
        for rid, rows in sorted(r.rubric_rows().items()):
            for row in rows:
                target[row].append(f"{r.id}.{rid}")
    for row, where in uses.items():
        cap = caps.get(row, max_uses)
        if len(where) > cap:
            out.append(Problem("error", "world", f"row {row} is scored by {len(where)} of the probe's rubrics {where}, "
                                                 f"more than {cap}"))
    used = sorted(row for row, where in uses.items() if where)
    missing = [c for c in CELLS if c not in cells]
    summary = ", ".join(f"{row} {len(uses[row])}" for row in used) or "none"
    if not missing and len(used) < min_rows:
        out.append(Problem("error", "world", f"the six scenarios use {len(used)} of the nine rows ({summary}); at "
                                             f"least {min_rows}"))
    elif missing:
        out.append(Problem("warning", "world", f"{len(cells)} of {len(CELLS)} cells have their scenario (missing "
                                               f"{missing}); rows used so far: {summary}"))
    else:
        out.append(Problem("note", "world", f"rows of the probe's six: {summary}"))
    if any(extra_uses.values()):
        both = ", ".join(f"{row} {len(uses[row])}+{len(extra_uses[row])}" for row in ADDITION_ROWS
                         if uses[row] or extra_uses[row])
        out.append(Problem("note", "world", f"rows with the extras (probe+extras, not capped): {both}"))
    return out


check_cells = check_world  # the loop 1 name


def validate_world(root: Optional[PathLike] = None, ids: Optional[Iterable[str]] = None, drafts: bool = False,
                   data_root: Optional[PathLike] = None) -> WorldResult:
    """The scenarios (all of config/scenarios, or ``ids``: ids,.yaml paths or folders) and the rules across them
 (always over the whole of config/scenarios). ``drafts``: files kept outside the world, checked one by one, with no
 numbering and no rules across files."""
    reg = _registry()
    root = Path(root) if root is not None else reg.WORLD_ROOT
    ctx = _Context(root)
    ids = list(ids) if ids else None
    if drafts:
        if ids is None:  # every draft in the drafts folder
            ids = [DRAFTS_DIR] if Path(DRAFTS_DIR).is_dir() else []
        paths = scenario_paths(root, ids) if ids else []
        return WorldResult(reports=[validate_file(p, root, ctx, True, data_root) for p in paths], world_problems=[])
    reports = [validate_file(p, root, ctx, False, data_root) for p in scenario_paths(root, ids)]
    every = reports if ids is None else [validate_file(p, root, ctx) for p in scenario_paths(root)]
    return WorldResult(reports=reports, world_problems=check_world(every, root))
