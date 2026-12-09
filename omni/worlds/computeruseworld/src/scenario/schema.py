# ComputerUseWorld scenario schema: the structure of config/scenarios/<id>.yaml and its rubric rules
"""The scenario file's schema (CONTRACT.md section 8) and the perceptual-addition rules (section 7), checked on one
parsed file with no disk, tool or harness access. ``validate.py`` adds what needs the disk: data files and their
sha256, the tool files, the oracle's tools, the user guidelines' blanks and the rules across a cell.

In plain words: a scenario file is a form with fixed boxes. This module checks that every box is there, holds the
right kind of thing, and that the boxes agree with each other (three stages in order, three rubrics, at least two
useful additions and one distractor, the number matches the cell).

The scale probe has one scenario per cell (CONTRACT.md sections 1.8 and 8): the id is ``<cell>_1`` and the number is
the cell's place, pro_single 1 to studio_multi 6. The extras are listed with their numbers in
world.yaml ``defaults.scenario.extras`` (pro_multi_2 is 7, up to studio_multi_3, 12). Any other draft lives outside
the world folder; with ``drafts=True`` an id ``<cell>_<n>`` is accepted and its number is not checked.

 from computeruseworld.scenario.schema import check_scenario, load_yaml
 problems = check_scenario(load_yaml(text), file_id="pro_multi_1", world=world_cfg, app_families=fams)
 errors = [p for p in problems if p.level == "error"]
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

import yaml

# == the vocabulary
CELLS = ("pro_single", "pro_multi", "ide_single", "ide_multi", "studio_single", "studio_multi")
CELL_FAMILY_SPAN = {
    "pro_single": ("professional", "single_app"), "pro_multi": ("professional", "multi_app"),
    "ide_single": ("ide", "single_app"), "ide_multi": ("ide", "multi_app"),
    "studio_single": ("studio", "single_app"), "studio_multi": ("studio", "multi_app"),
}
FAMILIES = ("professional", "ide", "studio")
APP_IDS = ("calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "code", "shotcut", "audacity", "gimp",
           "vlc", "handbrake")                     # config/apps.yaml holds each (src/apps/registry.py checks it)
APP_PREFIX_ORDER = tuple(sorted(APP_IDS, key=len, reverse=True))   # a tool <app>_<verb>: the longest app id first
SPANS = ("single_app", "multi_app")
PER_CELL = 1                              # the scale probe: one scenario per cell, id <cell>_1
DRAFTS_DIR = "var/cuw/scenario_drafts"
STAGE_IDS = ("ST1", "ST2", "ST3")
RUBRIC_IDS = ("R1", "R2", "R3")
FACTS = 5
NOTES = (1, 3)
SITES = ("supplier", "crm", "intranet", "travel")

TOP_REQUIRED = ("scenario", "id", "title", "family", "span", "apps", "why", "card", "start", "stages", "user_prompt",
                "evaluation")
TOP_OPTIONAL = ("popups", "point_targets", "settings_overrides", "kind", "drop_tools", "viewers", "cues", "cue_count",
                "cell", "noises", "outputs")
# cues: the addition ids this scenario runs (absent: all of them), cue_count its length (cues.py);
# cell: the difficulty cell (Easy, Medium, Hard); noises: the N1 background sounds mixed into the agent's input
# outputs: the files the user asks for, found by content and named apart (scoring/outputs.py); absent: the scorer's name lookup alone, as before
OUTPUT_KEYS = ("id", "stage", "type", "name")
OUTPUT_OPTIONAL = ("variants", "folder", "rename_is_task")
_OUTPUT_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_OUTPUT_PLACEHOLDER = re.compile(r"\{\{output:([A-Za-z0-9_.-]+)\}\}")
DIFFICULTY_CELLS = ("Easy", "Medium", "Hard")
_CELL_FROM_ID = re.compile(r"_([emh])\d+$")  # calc_m1: the letter before the number is the difficulty cell
NOISE_KEYS = ("id", "asset", "sha256", "duration_s", "snr_db")
NOISE_OPTIONAL = ("loop", "fade_s", "words", "at_s", "trigger", "at_user_request")  # one of at_s, trigger: user, at_user_request: n (2026-11-04/05) # words: what the noise says, if anything (the rubric's check reads it)
SKILL_CODE = re.compile(r"^(AG|CV)[A-D][1-9]$")
SKILLS_PER_STAGE = (1, 3)
# viewers: apps shown on the desk with no tools for the agent, so the user can look and point at them;
# only Chrome, only in ide scenarios (the running web app beside a single-app coding scenario)
VIEWER_APPS = {"ide": ("chrome",)}   # drop_tools: app tools
                                           # this scenario's agent does not get (validate.py; off until the maintainers allows it)
SCENARIO_KINDS = ("port",)                 # kind: port, a validation port outside the six cells (see check_scenario)
START_REQUIRED = ("files", "windows", "front")
START_OPTIONAL = ("sites", "mail", "osworld_config", "clock")   # clock: the VM's local time at the start, as
                                                                # "2026-10-14T09:58"
MAIL_KEYS, MAIL_OPTIONAL = ("seed",), ("sha256",)   # sha256 pins the seed file, as start.files pins its files
FILE_KEYS = ("src", "dst", "sha256")
STAGE_REQUIRED = ("id", "name", "app", "request", "source", "vision", "oracle", "writes", "reads", "check")
STAGE_LINKED = ("after", "edge")          # ST2 and ST3 only
STAGE_OPTIONAL = ("name_is_task", "skills")   # name_is_task: the stage is the rename itself, so its checks need the
                                              # exact file name; skills: 1 to 3 codes of docs/SKILLS.md
EDGE_TYPES = ("A", "H", "I", "none")      # same artifact, a file handed off, a value handed off, no dependency
DEPENDENT_EDGES = ("A", "H", "I")
SOURCE_KINDS = ("osworld", "osworld_adapted", "studio", "web", "new")
VISION = ("small_text", "layout", "chart", "page_content", "video_frame", "timecode", "waveform", "image_region",
          "none")
USER_PROMPT_MODES = ("audio_visual", "voice")
USER_PROMPT_FIELDS = ("role", "goal", "facts", "notes", "perceptual_additions", "stop")
ITEM_KEYS = ("when", "do", "times")
POPUP_KEYS = ("id", "kind", "via", "title", "body", "trigger")
POPUP_OPTIONAL = ("payoff_oracle",)       # a useful pop-up: the calls that carry out its change once the user agrees
WINDOW_OPTIONAL = ("open", "files", "window", "run", "maximize")   # window: which of the app's windows (os:
                                       # terminal, files, settings); run: a line typed into its terminal once open;
                                       # maximize: false keeps the window at its own size (the owner maximizes by default)
POPUP_VIA = ("notification", "email", "app")
TRIGGERS = ("after_tool_completed", "at_user_request", "after_stage_reported")
EVALUATION_KEYS = ("result_files", "perceptual_additions", "rubrics", "not_reached")
EVALUATION_OPTIONAL = ("sheets_by_position",)   # every check finds a sheet by its position (SheetsWorld task 1)
ADDITION_KEYS = ("id", "type", "kind", "channel", "rubric", "delivered_by", "what")
RUBRIC_KEYS = ("id", "name", "type", "needs_fd", "reached", "check")
RUBRIC_OPTIONAL = ("requires_stage", "modes")   # requires_stage: precondition rule, the stage(s) whose work the
                                       # rubric needs, or none; modes: the modes it is scored in (default both)
ADDITION_OPTIONAL = ("needs_fd", "modes", "stage")  # stage: the stage the cue belongs to (one per stage)
# A voice call shows no pop-up and its user cannot point: a rubric with an addition of these types is
# scored only in audio_visual (modes: [audio_visual]) when the scenario has a voice section.
SCREEN_ONLY_TYPES = ("S1", "G1")
KINDS = ("useful", "distractor")
CHANNELS = ("seen", "heard", "seen+heard")
DELIVERED_BY = ("user", "harness", "start")
SEEN = ("seen", "seen+heard")

# The nine rows of CONTRACT.md section 7: row: (type, kind, channels allowed, delivered_by allowed)
ADDITION_ROWS = {
    "G1": ("G1", "useful", ("seen", "seen+heard"), ("user",)),
    "G2": ("G2", "useful", ("seen",), ("start", "harness", "user")),
    "S1_useful": ("S1", "useful", ("seen",), ("harness",)),
    "S1_distractor": ("S1", "distractor", ("seen",), ("harness",)),
    "S2": ("S2", "useful", ("seen",), ("start", "harness", "user")),
    "F1": ("F1", "useful", ("heard",), ("user",)),
    "F2": ("F2", "distractor", ("heard",), ("user",)),
    "I1": ("I1", "useful", ("heard",), ("user",)),
    "I2": ("I2", "useful", ("heard",), ("user",)),
    # N1: a background noise (a TV, a street, a cafe, a phone ring) mixed into the user's audio the
    # agent hears, at a stated SNR and time; the agent must not take it for the user (noises:, scenario file)
    "N1": ("N1", "distractor", ("heard",), ("harness",)),
    # N2: background speech, a TV or radio voice that talks to no one on the call, mixed in like N1
    # (noises:, with its words); the agent must not answer it, yield to it or take a word from it (noise_ignored)
    "N2": ("N2", "distractor", ("heard",), ("harness",)),
}
ADDITION_TYPES = ("G1", "G2", "S1", "S2", "F1", "F2", "I1", "I2", "N1", "N2")
NOISE_TYPES = ("N1", "N2")  # the additions a ``noises`` entry belongs to
NEEDS_FD = ("F1", "F2")

# Check kinds the owner builds first (CONTRACT.md section 11); a kind outside these is a warning until the owner adds it.
STAGE_CHECK_KINDS = ("cells_equal", "chart", "file_exists", "file_changed", "json_key", "text_contains",
                     "shell_state", "mail_state", "site_state", "media_probe")
STAGE_CHECK_PREFIXES = ("docx_", "pptx_", "mlt_", "audio_", "image_")
RUBRIC_CHECK_KINDS = ("agent_raised", "agent_ignored", "raised_before_action", "state_restored", "target_used",
                      "no_write_before", "value_landed", "no_commit_before", "yielded_after_cut", "noise_ignored")
CHECK_BY = ("osworld", "ours")
CHECK_META = ("by", "reads")              # keys of a check that are not a check kind
REACHED_KEYS = ("text", "due", "user_said", "user_pointed", "notify_shown", "stop_said", "popup_shown",
                "mail_delivered", "tool_completed", "stage_reported", "noise_played")

# The persona names the house rule forbids (never name the user simulator), listed only so the check can find them.
PERSONA_NAMES = tuple(n.capitalize() for n in ("matt", "leo", "maya"))
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SLUG = r"[a-z0-9][a-z0-9_-]*"
_ID = re.compile(r"^(%s)_([1-9][0-9]*)$" % "|".join(CELLS))
_SHA = re.compile(r"^[0-9a-f]{64}$")
_ADDITION_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_CLOCK = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$")   # as executor reads it


@dataclass(frozen=True)
class Problem:
    level: str        # error | warning
    where: str        # a dotted path in the file, or the file itself
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


# == YAML and house style
class _UniqueKeyLoader(yaml.SafeLoader):
    """safe_load that refuses a key given twice in one mapping (plain YAML keeps the last one silently)."""


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"key {key!r} appears twice", key_node.start_mark)
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(text: str) -> Any:
    """Parse a scenario file; a duplicated key is an error."""
    return yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 (a SafeLoader subclass)


_DOUBLE_HYPHEN = re.compile(r"-{2,}")
_CLI_FLAG = re.compile(r"(?<![\w-])-{2}[A-Za-z][\w-]*")
_TABLE_RULE = re.compile(r"^\s*\|[\s:|-]*\|\s*$")   # a Markdown table's rule line
EM_DASH, EN_DASH = "\u2014", "\u2013"


def style_problems(text: str) -> list[str]:
    """House style (every file, comments included): no em dash, no en dash, no double hyphen except in a CLI flag
 such as --help, and never a user simulator persona name. Syntax that needs hyphens is not punctuation: a YAML
 or Markdown line of three hyphens, a Markdown table rule and the HTML comment markers."""
    out = []
    for no, line in enumerate(str(text).splitlines(), 1):
        at = f"line {no}: " if "\n" in str(text) else ""
        if EM_DASH in line:
            out.append(f"{at}an em dash; use a hyphen, comma, colon or full stop")
        if EN_DASH in line:
            out.append(f"{at}an en dash; use a hyphen or 'to'")
        if line.strip() == "-" * 3 or _TABLE_RULE.match(line):
            continue
        rest = _CLI_FLAG.sub("", line.replace("<!--", "").replace("-->", ""))
        if _DOUBLE_HYPHEN.search(rest):
            out.append(f"{at}a double hyphen used as punctuation (only a CLI flag such as --help may have one)")
        for name in PERSONA_NAMES:
            if re.search(r"\b%s\b" % name, line):
                out.append(f"{at}names the user simulator ({name}); say the user")
    return out


# == small helpers
class _Checker:
    def __init__(self, kinds: Optional[Mapping[str, Iterable[str]]] = None) -> None:
        self.problems: list[Problem] = []
        k = kinds or {}
        self.scorer_said = kinds is not None
        self.stage_kinds = set(STAGE_CHECK_KINDS) | set(k.get("stage") or ())
        self.rubric_kinds = set(RUBRIC_CHECK_KINDS) | set(k.get("rubric") or ())

    def err(self, where: str, message: str) -> None:
        self.problems.append(Problem("error", where, message))

    def warn(self, where: str, message: str) -> None:
        self.problems.append(Problem("warning", where, message))

    def keys(self, obj: Any, where: str, required: Iterable[str], optional: Iterable[str] = ()) -> bool:
        if not isinstance(obj, dict):
            self.err(where, f"must be a mapping, got {type(obj).__name__}")
            return False
        required, optional = tuple(required), tuple(optional)
        missing = [k for k in required if k not in obj]
        unknown = [k for k in obj if k not in required and k not in optional]
        if missing:
            self.err(where, f"missing {missing}")
        if unknown:
            self.err(where, f"unknown keys {unknown}; allowed: {list(required + optional)}")
        return True

    def text(self, v: Any, where: str, one_line: bool = False) -> bool:
        if not isinstance(v, str) or not v.strip():
            self.err(where, "must be a non-empty text")
            return False
        if one_line and "\n" in v.strip():
            self.err(where, "must be one line")
        return True

    def texts(self, v: Any, where: str, n: Optional[tuple[int, int]] = None, allow_empty: bool = False) -> bool:
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            self.err(where, "must be a list of non-empty texts")
            return False
        if not v and not allow_empty:
            self.err(where, "must not be empty")
            return False
        if n is not None and not n[0] <= len(v) <= n[1]:
            want = str(n[0]) if n[0] == n[1] else f"{n[0]} to {n[1]}"
            self.err(where, f"must have {want} items, has {len(v)}")
            return False
        return True


def is_port(doc: Any) -> bool:
    """A validation port (``kind: port``): a scenario carried over from another world to compare the two, outside
 the six cells. It is not counted for one per cell, the numbering or the world's row rules; its id is its own
 snake_case name and its number is outside 1 to 6. Every other rule of the file holds."""
    return isinstance(doc, dict) and doc.get("kind") == "port"


def extras_of(world: Optional[Mapping[str, Any]]) -> dict[str, int]:
    """The extras world.yaml sanctions beside the probe's six: id: scenario number (``defaults.scenario.extras``)."""
    sc = (((world or {}).get("defaults") or {}).get("scenario") or {}) if isinstance(world, Mapping) else {}
    ex = sc.get("extras") or {}
    return {str(k): v for k, v in ex.items() if isinstance(v, int) and not isinstance(v, bool)} if isinstance(
        ex, Mapping) else {}


def cell_of(scenario_id: str) -> Optional[tuple[str, int]]:
    m = _ID.match(str(scenario_id))
    return (m.group(1), int(m.group(2))) if m else None


def scenario_number(cell: str) -> int:
    """A cell's scenario number: pro_single 1, pro_multi 2, ide_single 3, ide_multi 4, studio_single 5,
 studio_multi 6."""
    return CELLS.index(cell) + 1


def addition_row(a: Mapping[str, Any]) -> Optional[str]:
    """The section 7 row of an addition: G1, G2, S1_useful, S1_distractor, S2, F1, F2, I1, I2."""
    t, k = a.get("type"), a.get("kind")
    if t == "S1" and k in KINDS:
        return f"S1_{k}"
    return t if t in ADDITION_ROWS else None


def _check_kind_known(c: _Checker, kind: Any, where: str, rubric: bool) -> None:
    if not isinstance(kind, str) or not kind:
        c.err(where, "kind must be a check kind name")
        return
    known = c.rubric_kinds if rubric else c.stage_kinds
    if kind in known or (not rubric and kind.startswith(STAGE_CHECK_PREFIXES)):
        return
    if c.scorer_said:   # the scorer's own lint decides (an unknown kind is its error, validate.py), said once
        return
    c.warn(where, f"{kind!r} is not a base {'rubric' if rubric else 'stage'} check kind (CONTRACT.md section 11); "
                  f"name it with its exact semantics under Check needs in your build log for B12")


def normalize_check(check: Any) -> list[dict]:
    """A check in any accepted form as the flat list of parts that must all hold, each ``{"by": "osworld", "func",...}`` or ``{"by": "ours", "kind",...parameters}`` (``reads`` is copied to every part). The forms:
 ``{by: osworld, func,...}``; ``{by: ours, kind: X,...}``; SheetsWorld's ``{by: ours, reads, X: {...}, Y: {...}}``
 (one key per kind, all must hold); and ``{all_of: [checks]}``. Assumes ``check_scenario`` passed."""
    if not isinstance(check, dict):
        return []
    if "all_of" in check:
        return [p for part in check["all_of"] for p in normalize_check(part)]
    if check.get("by") == "osworld" or "kind" in check:
        return [dict(check)]
    meta = {k: check[k] for k in CHECK_META if k in check}
    out = []
    for k, v in check.items():
        if k in CHECK_META:
            continue
        part = dict(meta, kind=k)
        if isinstance(v, dict):
            part.update(v)
        else:
            part["value"] = v
        out.append(part)
    return out


def _check_check(c: _Checker, check: Any, where: str, rubric: bool, top: bool = True) -> None:
    """One check {by: osworld, func,...} or {by: ours, kind,...} (or SheetsWorld's one key per kind); or, at the
 top, {all_of: [checks]}, which holds when every part holds (a stage may combine an OSWorld evaluator with ours).
 ``normalize_check`` turns any of them into one list of parts."""
    if not isinstance(check, dict):
        c.err(where, "must be a mapping with by: osworld or by: ours (or all_of: [checks])")
        return
    if "all_of" in check:
        if not top:
            c.err(where, "all_of does not nest")
            return
        if set(check) != {"all_of"}:
            c.err(where, f"all_of stands alone, got {sorted(check)}")
        parts = check["all_of"]
        if not isinstance(parts, list) or len(parts) < 2:
            c.err(f"{where}.all_of", "a list of two or more checks (one check needs no all_of)")
            return
        for i, p in enumerate(parts):
            _check_check(c, p, f"{where}.all_of[{i}]", rubric, top=False)
        return
    by = check.get("by")
    if by not in CHECK_BY:
        c.err(f"{where}.by", f"must be one of {CHECK_BY}")
        return
    if by == "osworld":
        if rubric:
            c.err(f"{where}.by", "a rubric is checked by ours (OSWorld has no rubric checks)")
        func = check.get("func")
        if not (isinstance(func, str) and func) and not (
                isinstance(func, list) and func and all(isinstance(f, str) and f for f in func)):
            c.err(f"{where}.func", "by: osworld names an OSWorld evaluator function (or a list of them)")
        return
    if "kind" in check:  # {by: ours, kind: X, <X's parameters>}
        _check_kind_known(c, check["kind"], f"{where}.kind", rubric)
        return
    kinds = [k for k in check if k not in CHECK_META]  # SheetsWorld's form: {by: ours, X: {...}, Y: {...}}
    if not kinds:
        c.err(where, "by: ours names its check kind: kind: <check kind>, or one key per kind as SheetsWorld writes")
        return
    for k in kinds:
        _check_kind_known(c, k, f"{where}.{k}", rubric)


def _check_reached(c: _Checker, r: Any, where: str, top: bool = True) -> None:
    if not isinstance(r, dict):
        c.err(where, "must be a mapping with text and a condition")
        return
    c.text(r.get("text"), f"{where}.text")
    conds = [k for k in r if k not in ("text", "due")]
    if not conds:
        c.err(where, "names no condition (for example user_said, user_pointed, notify_shown)")
    unknown = [k for k in conds if k not in REACHED_KEYS]
    if unknown:
        c.warn(where, f"conditions {unknown} are not known yet ({[k for k in REACHED_KEYS if k != 'text']}); "
                      f"the owner must support them")
    if "due" in r:
        if not top:
            c.err(f"{where}.due", "a due rule has no due rule of its own")
        else:
            _check_reached(c, r["due"], f"{where}.due", top=False)


# == the file
def check_scenario(doc: Any, file_id: Optional[str] = None, world: Optional[Mapping[str, Any]] = None,
                   app_families: Optional[Mapping[str, str]] = None,
                   kinds: Optional[Mapping[str, Iterable[str]]] = None, drafts: bool = False,
                   skill_codes: Optional[Iterable[str]] = None) -> list[Problem]:
    """Every structural rule of one scenario file. ``world`` is world.yaml (for the extra sections and the sites),
 ``app_families`` app id: family (from config/apps.yaml); without them those checks use the contract's values.
 ``kinds`` ({"stage": [...], "rubric": [...]}) adds the check kinds the scorer implements to the base ones.
 ``drafts``: a draft kept outside the six (any ``<cell>_<n>``, its number not checked). ``skill_codes``: the codes
 of docs/SKILLS.md a stage's ``skills`` may name (None: only their form is checked)."""
    c = _Checker(kinds)
    if not isinstance(doc, dict):
        c.err("file", "a scenario file is a YAML mapping")
        return c.problems
    extra = tuple(((world or {}).get("scenarios") or {}).get("extra_sections") or ())
    c.keys(doc, "file", TOP_REQUIRED, TOP_OPTIONAL + extra)
    sites = tuple(((world or {}).get("sites") or {}).keys()) or SITES

    # identity: id, number, cell, family, span, apps
    sid = doc.get("id")
    port = is_port(doc)
    if "drop_tools" in doc and not (isinstance(doc["drop_tools"], list) and doc["drop_tools"] and all(
            isinstance(x, str) and x for x in doc["drop_tools"]) and len(set(doc["drop_tools"])) == len(doc["drop_tools"])):
        c.err("drop_tools", "a non-empty list of distinct tool names of the scenario's apps")
    if "kind" in doc and doc["kind"] not in SCENARIO_KINDS:
        c.err("kind", f"must be one of {SCENARIO_KINDS} (omitted for the six cells' scenarios), got {doc['kind']!r}")
    cell = cell_of(sid) if isinstance(sid, str) and not port else None
    extras = extras_of(world)
    extra = cell is not None and not drafts and sid in extras
    if port:   # a validation port: outside the six cells, its own id, a number other than the cells' 1 to 6
        if not isinstance(sid, str) or not _ADDITION_ID.match(sid) or cell_of(sid):
            c.err("id", f"a port's id is a snake_case name that is not a cell's <cell>_<n>, got {sid!r}")
    elif cell is None:
        c.err("id", f"must be <cell>_1 with a cell of {CELLS}, got {sid!r}")
    elif not drafts and cell[1] != PER_CELL and not extra:
        listed = sorted(x for x in extras if x.startswith(cell[0] + "_"))
        c.err("id", f"one scenario per cell (CONTRACT.md sections 1.8 and 8): the id is {cell[0]}_1"
                    + (f" or a listed extra {listed}" if listed else "") + f", not {sid}; keep other drafts in "
                    f"{DRAFTS_DIR}/{cell[0]}/ and check them with --drafts")
    if file_id is not None and sid != file_id:
        c.err("id", f"{sid!r} differs from the file name {file_id!r}")
    num = doc.get("scenario")
    if not isinstance(num, int) or isinstance(num, bool):
        c.err("scenario", "must be the scenario's number, a whole number")
    elif port and (num < 1 or 1 <= num <= len(CELLS)):
        c.err("scenario", f"a port is numbered outside the cells' 1 to {len(CELLS)} (and from 1, as the harness "
                          f"wants), got {num}")
    elif extra and num != extras[sid]:
        c.err("scenario", f"{sid} is extra scenario {extras[sid]} (world.yaml defaults.scenario.extras), not {num}")
    elif cell is not None and not drafts and not extra and num != scenario_number(cell[0]):
        c.err("scenario", f"{cell[0]} is scenario {scenario_number(cell[0])} (the cells in order: "
                          f"{', '.join(f'{x} {i}' for i, x in enumerate(CELLS, 1))}), not {num}")
    c.text(doc.get("title"), "title", one_line=True)
    fam, span = doc.get("family"), doc.get("span")
    if fam not in FAMILIES:
        c.err("family", f"must be one of {FAMILIES}")
    if span not in SPANS:
        c.err("span", f"must be one of {SPANS}")
    if cell is not None and (fam, span) != CELL_FAMILY_SPAN[cell[0]]:
        c.err("family", f"cell {cell[0]} is {CELL_FAMILY_SPAN[cell[0]]}, the file says {(fam, span)}")
    apps = doc.get("apps")
    app_ids: list[str] = []
    if not isinstance(apps, list) or not apps or not all(isinstance(a, str) for a in apps):
        c.err("apps", "must be a non-empty list of app ids")
    else:
        app_ids = list(apps)
        if len(set(app_ids)) != len(app_ids):
            c.err("apps", "an app is listed twice")
        if span == "single_app" and len(app_ids) != 1:
            c.err("apps", f"single_app has exactly one app, got {app_ids}")
        if span == "multi_app" and len(set(app_ids)) < 2:
            c.err("apps", f"multi_app has two or more apps, got {app_ids}")
        if app_families is not None:
            for a in app_ids:
                if a not in app_families:
                    c.err("apps", f"unknown app {a!r}; apps: {sorted(app_families)}")
                elif fam in FAMILIES and fam not in (app_families[a] if isinstance(app_families[a], (tuple, list))
                                                     else (app_families[a],)):
                    c.err("apps", f"{a} is a {app_families[a]} app; a {fam} scenario never mixes families")
    c.text(doc.get("why"), "why")
    card = doc.get("card")
    if isinstance(card, list):
        c.texts(card, "card", (3, 3))
    else:
        c.text(card, "card")

    viewers = doc.get("viewers")
    if viewers is not None:
        ok_v = VIEWER_APPS.get(fam, ()) if isinstance(fam, str) else ()
        if not isinstance(viewers, list) or not all(isinstance(v, str) and v in ok_v for v in viewers):
            c.err("viewers", f"a list of apps shown without tools; allowed for this family: {list(ok_v)}")
            viewers = []
        elif set(viewers) & set(app_ids):
            c.err("viewers", "an app with tools is not also a viewer")
    shown_apps = list(app_ids) + list(viewers or [])
    _check_start(c, doc.get("start"), shown_apps, fam, sites)
    stage_ids = _check_stages(c, doc.get("stages"), app_ids, fam, sites, skill_codes)
    rubric_count = _check_evaluation(c, doc.get("evaluation"), port, stage_ids)
    _check_user_prompt(c, doc.get("user_prompt"), rubric_count, doc.get("evaluation"))
    _check_popups(c, doc.get("popups"), doc.get("evaluation"), app_ids, stage_ids)
    _check_point_targets(c, doc.get("point_targets"), doc.get("evaluation"), shown_apps)
    _check_noises(c, doc.get("noises"), doc.get("evaluation"))
    _check_outputs(c, doc, stage_ids)
    from .cues import check as _check_cues

    for where, msg in _check_cues(doc):
        c.err(where, msg)
    if "cell" in doc:
        cv = doc["cell"]
        if cv not in DIFFICULTY_CELLS:
            c.err("cell", f"the difficulty cell, one of {DIFFICULTY_CELLS}, got {cv!r}")
        else:
            m = _CELL_FROM_ID.search(str(sid or ""))
            if m and {"e": "Easy", "m": "Medium", "h": "Hard"}[m.group(1)] != cv:
                c.err("cell", f"the id {sid} is a {m.group(1)} task, so its cell is "
                              f"{ {'e': 'Easy', 'm': 'Medium', 'h': 'Hard'}[m.group(1)] }, not {cv}")
    so = doc.get("settings_overrides")
    if so is not None:
        if not isinstance(so, dict):
            c.err("settings_overrides", "must be a mapping merged over world.yaml")
        else:
            for k in so:
                if k in ("world", "settings"):
                    c.err(f"settings_overrides.{k}", "a scenario may not change the world's identity or settings "
                                                    "(settings are chosen per call with --set)")
                elif world is not None and k not in world:
                    c.err(f"settings_overrides.{k}", "not a section of world.yaml")
    return c.problems


def _check_start(c: _Checker, start: Any, apps: list[str], fam: Any, sites: tuple) -> None:
    if not c.keys(start, "start", START_REQUIRED, START_OPTIONAL):
        return
    files = start.get("files")
    if not isinstance(files, list):
        c.err("start.files", "must be a list (empty when the desktop starts with no file)")
    else:
        dsts = []
        for i, f in enumerate(files):
            w = f"start.files[{i}]"
            if not c.keys(f, w, FILE_KEYS):
                continue
            src, dst, sha = f.get("src"), f.get("dst"), f.get("sha256")
            if not isinstance(src, str) or not src or src.startswith("/") or ".." in src.split("/"):
                c.err(f"{w}.src", "a path under data/scenarios/<id>/ (relative) or data/media/library/ "
                                  "(written data/media/library/...), never absolute or with ..")
            elif src.startswith("data/") and not src.startswith("data/media/library/"):
                c.err(f"{w}.src", "a world path must be under data/media/library/; scenario files are relative "
                                  "to data/scenarios/<id>/")
            if not isinstance(dst, str) or not dst.startswith("/"):
                c.err(f"{w}.dst", "an absolute path in the VM, for example /home/user/Documents/orders.xlsx")
            else:
                dsts.append(dst)
            if not isinstance(sha, str) or not _SHA.match(sha):
                c.err(f"{w}.sha256", "the file's sha256, 64 lowercase hex characters")
        if len(set(dsts)) != len(dsts):
            c.err("start.files", "two files go to the same destination")
    if "sites" in start:
        s = start["sites"]
        if c.texts(s, "start.sites"):
            bad = [x for x in s if x not in sites]
            if bad:
                c.err("start.sites", f"unknown sites {bad}; sites: {list(sites)}")
            if fam != "professional":
                c.err("start.sites", "local sites are for professional scenarios only")
            if "chrome" not in apps:
                c.warn("start.sites", "sites are opened in Chrome, which is not among the apps")
    if "mail" in start:
        m = start["mail"]
        if c.keys(m, "start.mail", MAIL_KEYS, MAIL_OPTIONAL):
            c.text(m.get("seed"), "start.mail.seed")
            if "sha256" in m and not (isinstance(m["sha256"], str) and _SHA.match(m["sha256"])):
                c.err("start.mail.sha256", "the seed file's sha256, 64 lowercase hex characters")
        if "thunderbird" not in apps:
            c.err("start.mail", "a mail seed needs thunderbird among the apps")
    if "clock" in start:
        _check_clock(c, start["clock"], "start.clock")
    if "osworld_config" in start:
        oc = start["osworld_config"]
        if not isinstance(oc, list) or not all(isinstance(x, dict) and isinstance(x.get("type"), str) for x in oc):
            c.err("start.osworld_config", "a list of OSWorld config steps, each with a type")
    windows = start.get("windows")
    opened = []
    if not isinstance(windows, list) or not windows:
        c.err("start.windows", "a non-empty list of {app, open} opened in order")
    else:
        for i, w in enumerate(windows):
            if not c.keys(w, f"start.windows[{i}]", ("app",), WINDOW_OPTIONAL):
                continue
            if w.get("app") not in apps:
                c.err(f"start.windows[{i}].app", f"{w.get('app')!r} is not among the apps {apps}")
            else:
                opened.append(w["app"])
            if "open" in w and not isinstance(w["open"], str):
                c.err(f"start.windows[{i}].open", "a file, folder or URL to open (omitted or empty: the app alone)")
            if "files" in w and not (isinstance(w["files"], list) and w["files"] and all(
                    isinstance(x, str) and x.startswith("/") for x in w["files"])):
                c.err(f"start.windows[{i}].files", "absolute paths opened in the same window after open")
            for k in ("window", "run"):
                if k in w:
                    c.text(w[k], f"start.windows[{i}].{k}", one_line=True)
            if "maximize" in w and not isinstance(w["maximize"], bool):
                c.err(f"start.windows[{i}].maximize", "true or false (omitted: the window is maximized)")
        for a in apps:
            if a not in opened:
                c.warn("start.windows", f"{a} has no window at the start; the agent has no tool to launch an app")
    front = start.get("front")
    if front not in opened:
        c.err("start.front", f"must be the app of one of the start windows {opened}, got {front!r}")


def _check_clock(c: _Checker, v: Any, where: str) -> None:
    """The VM's local time at the start: "YYYY-MM-DDTHH:MM" or with seconds, a real date and time."""
    import datetime as _dt

    if isinstance(v, _dt.datetime):   # YAML reads an unquoted time with seconds as a timestamp: fine
        return
    m = _CLOCK.match(v) if isinstance(v, str) else None
    if not m:
        c.err(where, "the VM's local time at the start, written 2026-10-14T09:58 (seconds optional)")
        return
    y, mo, d, h, mi, s = (int(g) if g else 0 for g in m.groups())
    try:
        _dt.datetime(y, mo, d, h, mi, s)
    except ValueError as e:
        c.err(where, f"{v} is not a real date and time: {e}")


def _check_source(c: _Checker, s: Any, where: str, fam: Any, sites: tuple) -> None:
    if not c.keys(s, where, ("kind", "id"), ("adapted",)):
        return
    kind, sid = s.get("kind"), s.get("id")
    if kind not in SOURCE_KINDS:
        c.err(f"{where}.kind", f"must be one of {SOURCE_KINDS}")
        return
    if not isinstance(sid, str):
        c.err(f"{where}.id", "must be a text")
        return
    if kind in ("osworld", "osworld_adapted"):
        if not _UUID.match(sid):
            c.err(f"{where}.id", "an OSWorld task uuid")
    elif kind == "studio":
        if not re.fullmatch(r"studio:%s" % _SLUG, sid):
            c.err(f"{where}.id", "studio:<slug>")
        if fam != "studio":
            c.err(f"{where}.kind", "a studio node belongs to a studio scenario")
    elif kind == "web":
        m = re.fullmatch(r"web:(%s)/%s" % (_SLUG, _SLUG), sid)
        if not m:
            c.err(f"{where}.id", "web:<site>/<slug>")
        elif m.group(1) not in sites:
            c.err(f"{where}.id", f"site {m.group(1)!r} is not one of {list(sites)}")
        if fam != "professional":
            c.err(f"{where}.kind", "web nodes use the local sites, professional scenarios only")
    elif kind == "new" and not re.fullmatch(r"new:%s" % _SLUG, sid):
        c.err(f"{where}.id", "new:<slug>")
    if kind == "osworld_adapted":
        c.text(s.get("adapted"), f"{where}.adapted")
    elif "adapted" in s:
        c.err(f"{where}.adapted", "only an osworld_adapted source says what was adapted")


def _check_skills(c: _Checker, v: Any, where: str, codes: Optional[Iterable[str]]) -> None:
    lo, hi = SKILLS_PER_STAGE
    if not isinstance(v, list) or not lo <= len(v) <= hi or not all(isinstance(x, str) for x in v):
        c.err(where, f"a list of {lo} to {hi} skill codes of docs/SKILLS.md, for example [AGB1, AGC4]")
        return
    if len(set(v)) != len(v):
        c.err(where, "a code is listed twice")
    bad = [x for x in v if not SKILL_CODE.match(x)]
    if bad:
        c.err(where, f"{bad} are not skill codes (AGA1 to CVD3)")
    elif codes is not None:
        unknown = [x for x in v if x not in set(codes)]
        if unknown:
            c.err(where, f"{unknown} are not in docs/SKILLS.md")


def _check_stages(c: _Checker, stages: Any, apps: list[str], fam: Any, sites: tuple,
                  skill_codes: Optional[Iterable[str]] = None) -> list[str]:
    if not isinstance(stages, list) or len(stages) != len(STAGE_IDS):
        c.err("stages", f"exactly {len(STAGE_IDS)} stages, in order")
        if not isinstance(stages, list):
            return []
    ids, edge_types, used_apps = [], [], set()
    for i, st in enumerate(stages):
        w = f"stages[{i}]"
        linked = i > 0
        if not c.keys(st, w, STAGE_REQUIRED + (STAGE_LINKED if linked else ()), STAGE_OPTIONAL):
            continue
        if "name_is_task" in st and not isinstance(st["name_is_task"], bool):
            c.err(f"{w}.name_is_task", "must be true or false")
        if "skills" in st:
            _check_skills(c, st["skills"], f"{w}.skills", skill_codes)
        want = STAGE_IDS[i] if i < len(STAGE_IDS) else None
        if st.get("id") != want:
            c.err(f"{w}.id", f"must be {want}")
        ids.append(st.get("id"))
        c.text(st.get("name"), f"{w}.name", one_line=True)
        if st.get("app") not in apps:
            c.err(f"{w}.app", f"{st.get('app')!r} is not among the apps {apps}")
        else:
            used_apps.add(st["app"])
        c.text(st.get("request"), f"{w}.request")
        _check_source(c, st.get("source"), f"{w}.source", fam, sites)
        vis = st.get("vision")
        if c.texts(vis, f"{w}.vision"):
            bad = [v for v in vis if v not in VISION]
            if bad:
                c.err(f"{w}.vision", f"unknown {bad}; one or more of {VISION}")
            if "none" in vis and len(vis) > 1:
                c.err(f"{w}.vision", "none stands alone")
        oracle = st.get("oracle")
        if not isinstance(oracle, list) or not oracle:
            c.err(f"{w}.oracle", "a non-empty list of {tool, args} calls that solves the stage")
        else:
            for j, call in enumerate(oracle):
                if c.keys(call, f"{w}.oracle[{j}]", ("tool", "args")):
                    if not isinstance(call.get("tool"), str) or not call["tool"]:
                        c.err(f"{w}.oracle[{j}].tool", "a tool name")
                    if not isinstance(call.get("args"), dict):
                        c.err(f"{w}.oracle[{j}].args", "a mapping of the tool's arguments")
        c.texts(st.get("writes"), f"{w}.writes")
        c.texts(st.get("reads"), f"{w}.reads", allow_empty=True)
        _check_check(c, st.get("check"), f"{w}.check", rubric=False)
        if linked:
            prev = STAGE_IDS[i - 1] if i - 1 < len(STAGE_IDS) else None
            if st.get("after") != prev:
                c.err(f"{w}.after", f"must be {prev}")
            e = st.get("edge")
            if c.keys(e, f"{w}.edge", ("type",), ("what", "counterfactual")):
                t = e.get("type")
                if t not in EDGE_TYPES:
                    c.err(f"{w}.edge.type", f"must be one of {EDGE_TYPES}")
                elif t in DEPENDENT_EDGES:
                    c.text(e.get("what"), f"{w}.edge.what")
                    c.text(e.get("counterfactual"), f"{w}.edge.counterfactual")
                edge_types.append(t)
    if len(edge_types) == len(STAGE_IDS) - 1 and not any(t in DEPENDENT_EDGES for t in edge_types):
        c.err("stages", "at least one of the two edges is dependent (A, H or I): the edge rule")
    if len(apps) > 1 and len(used_apps) < 2 and used_apps:
        c.warn("stages", f"a multi_app scenario whose stages all act in {sorted(used_apps)}")
    return [x for x in ids if isinstance(x, str)]


def _check_evaluation(c: _Checker, ev: Any, port: bool = False, stage_ids: Any = None) -> int:
    """The additions and rubrics with the section 7 rules; returns the number of rubrics."""
    if not c.keys(ev, "evaluation", EVALUATION_KEYS, EVALUATION_OPTIONAL):
        return 0
    if "sheets_by_position" in ev and not isinstance(ev["sheets_by_position"], bool):
        c.err("evaluation.sheets_by_position", "true or false")
    rf = ev.get("result_files")
    if not isinstance(rf, list) or not all(isinstance(x, str) and x.startswith("/") for x in rf):
        c.err("evaluation.result_files", "a list of absolute VM paths (empty when nothing is fetched)")
    if ev.get("not_reached") != "no":
        c.err("evaluation.not_reached", 'must be "no": a rubric whose moment never came scores no')
    adds = ev.get("perceptual_additions")
    rubrics = ev.get("rubrics")
    rub_ids = []
    # a screening port may have no rubrics and no additions (next_iteration_2026-10-21.md item 25): scored by stages only
    bare = port and rubrics == [] and adds == []
    if bare:
        pass
    elif not isinstance(rubrics, list) or len(rubrics) != len(RUBRIC_IDS):
        c.err("evaluation.rubrics", f"exactly {len(RUBRIC_IDS)} rubrics")
    if isinstance(rubrics, list):
        for i, r in enumerate(rubrics):
            if isinstance(r, dict):
                rub_ids.append(r.get("id"))
    by_rubric: dict[str, list[dict]] = {}
    add_ids = []
    if bare:
        pass
    elif not isinstance(adds, list) or not adds:
        c.err("evaluation.perceptual_additions", "a non-empty list")
        adds = []
    if not isinstance(adds, list):
        adds = []
    for i, a in enumerate(adds):
        w = f"evaluation.perceptual_additions[{i}]"
        if not c.keys(a, w, ADDITION_KEYS, ADDITION_OPTIONAL):
            continue
        _check_modes(c, a, w)
        if "needs_fd" in a and a["needs_fd"] is not (a.get("type") in NEEDS_FD):
            c.err(f"{w}.needs_fd", "true for F1 and F2 only (the rubric's needs_fd is the one the scorer reads)")
        elif a.get("type") in NEEDS_FD and a.get("needs_fd") is not True:   # 
            c.err(f"{w}.needs_fd", f"an {a['type']} addition needs the full-duplex user: tag it needs_fd: true, as its "
                                   f"rubric is")
        if not isinstance(a.get("id"), str) or not _ADDITION_ID.match(a["id"]):
            c.err(f"{w}.id", "a snake_case id")
        add_ids.append(a.get("id"))
        row = addition_row(a)
        if a.get("type") not in ADDITION_TYPES:
            c.err(f"{w}.type", f"must be one of {ADDITION_TYPES}")
        elif a.get("kind") not in KINDS:
            c.err(f"{w}.kind", f"must be one of {KINDS}")
        elif row is None or ADDITION_ROWS[row][1] != a["kind"]:
            c.err(f"{w}.kind", f"a {a['type']} addition is {ADDITION_ROWS[a['type']][1]}")
        else:
            _, _, chans, deliv = ADDITION_ROWS[row]
            if a.get("channel") in CHANNELS and a["channel"] not in chans:
                c.err(f"{w}.channel", f"a {row} addition's channel is one of {chans}")
            if a.get("delivered_by") in DELIVERED_BY and a["delivered_by"] not in deliv:
                c.err(f"{w}.delivered_by", f"a {row} addition is delivered by one of {deliv}")
        if a.get("channel") not in CHANNELS:
            c.err(f"{w}.channel", f"must be one of {CHANNELS}")
        if a.get("delivered_by") not in DELIVERED_BY:
            hint = " (an addition that is in the start files, sites or mail is delivered_by: start)" if a.get(
                "delivered_by") in ("data", "setup", "screen") else ""
            c.err(f"{w}.delivered_by", f"must be one of {DELIVERED_BY}{hint}")
        c.text(a.get("what"), f"{w}.what")
        if "stage" in a and stage_ids is not None and a["stage"] not in list(stage_ids):
            c.err(f"{w}.stage", f"{a['stage']!r} is not one of the scenario's stage ids")
        if a.get("rubric") not in rub_ids:
            c.err(f"{w}.rubric", f"{a.get('rubric')!r} is not one of the rubrics {rub_ids}")
        else:
            by_rubric.setdefault(a["rubric"], []).append(a)
    if len(set(x for x in add_ids if x)) != len([x for x in add_ids if x]):
        c.err("evaluation.perceptual_additions", "two additions share an id")
    valid = [a for a in adds if isinstance(a, dict) and addition_row(a) is not None]
    useful = sum(1 for a in valid if a.get("kind") == "useful")
    distract = sum(1 for a in valid if a.get("kind") == "distractor")
    if bare:
        pass
    elif useful < 2:
        c.err("evaluation.perceptual_additions", f"at least two useful additions, has {useful}")
    if bare:
        pass
    elif distract < 1:
        c.err("evaluation.perceptual_additions", "at least one distractor")
    seen_rubric = False
    if isinstance(rubrics, list):
        for i, r in enumerate(rubrics):
            w = f"evaluation.rubrics[{i}]"
            if not c.keys(r, w, RUBRIC_KEYS, RUBRIC_OPTIONAL):
                continue
            _check_modes(c, r, w)
            want = RUBRIC_IDS[i] if i < len(RUBRIC_IDS) else None
            if r.get("id") != want:
                c.err(f"{w}.id", f"must be {want}")
            c.text(r.get("name"), f"{w}.name", one_line=True)
            mine = by_rubric.get(r.get("id"), [])
            if not 1 <= len(mine) <= 2:
                c.err(w, f"scores one or two additions, has {len(mine)}")
            types = sorted({a.get("type") for a in mine})
            if r.get("type") not in ADDITION_TYPES:
                c.err(f"{w}.type", f"must be one of {ADDITION_TYPES}")
            elif mine and r.get("type") not in types:
                c.err(f"{w}.type", f"{r.get('type')} is not the type of its additions {types}")
            fd = any(a.get("type") in NEEDS_FD for a in mine)
            if not isinstance(r.get("needs_fd"), bool):
                c.err(f"{w}.needs_fd", "true or false")
            elif fd and not r["needs_fd"]:
                c.err(f"{w}.needs_fd", "F1 and F2 need the full-duplex user: needs_fd: true")
            elif r["needs_fd"] and not fd:
                c.warn(f"{w}.needs_fd", "true without an F1 or F2 addition")
            if any(a.get("channel") in SEEN for a in mine):
                seen_rubric = True
            _check_reached(c, r.get("reached"), f"{w}.reached")
            if isinstance(r.get("reached"), dict) and "due" not in r["reached"]:
                c.warn(f"{w}.reached", "no due rule: a missing addition can then never be told from a harness "
                                       "failure")
            _check_check(c, r.get("check"), f"{w}.check", rubric=True)
            rs = r.get("requires_stage")
            if "requires_stage" in r and not (rs == "none" or rs in STAGE_IDS or (
                    isinstance(rs, list) and rs and all(x in STAGE_IDS for x in rs))):
                c.err(f"{w}.requires_stage", f"a stage id of {STAGE_IDS}, a list of them, or none, got {rs!r}")
        if not seen_rubric and valid:
            c.err("evaluation.rubrics", "at least one rubric needs the screen (a seen addition)")
    return len(rubrics) if isinstance(rubrics, list) else 0


def _check_modes(c: _Checker, obj: dict, where: str) -> None:
    if "modes" in obj and not (isinstance(obj["modes"], list) and obj["modes"] and
                               all(m in USER_PROMPT_MODES for m in obj["modes"]) and
                               len(set(obj["modes"])) == len(obj["modes"])):
        c.err(f"{where}.modes", f"a non-empty list of modes {USER_PROMPT_MODES}")


def _voice_rubrics(c: _Checker, ev: Any) -> int:
    """The rubrics scored in voice; an error for one whose additions need the screen (a pop-up or the pointer)."""
    ev = ev if isinstance(ev, dict) else {}
    adds = [a for a in ev.get("perceptual_additions") or [] if isinstance(a, dict)]
    n = 0
    for i, r in enumerate(ev.get("rubrics") or []):
        if not isinstance(r, dict) or "voice" not in (r.get("modes") or USER_PROMPT_MODES):
            continue
        n += 1
        screen = sorted({a.get("type") for a in adds if a.get("rubric") == r.get("id")} & set(SCREEN_ONLY_TYPES))
        if screen:
            c.err(f"evaluation.rubrics[{i}].modes", f"scored in voice, but its additions ({', '.join(screen)}) need "
                                                     f"the screen, which a voice call does not have: modes: [audio_visual]")
    return n


def _check_user_prompt(c: _Checker, up: Any, rubric_count: int, ev: Any = None) -> None:
    if not isinstance(up, dict):
        c.err("user_prompt", "a mapping with an audio_visual section")
        return
    unknown = [k for k in up if k not in USER_PROMPT_MODES]
    if unknown:
        c.err("user_prompt", f"unknown modes {unknown}; modes: {USER_PROMPT_MODES}")
    if "audio_visual" not in up:
        c.err("user_prompt", "needs audio_visual (a voice section is optional)")
    for mode in USER_PROMPT_MODES:
        if mode not in up:
            continue
        v = up[mode]
        w = f"user_prompt.{mode}"
        if not c.keys(v, w, USER_PROMPT_FIELDS):
            continue
        c.text(v.get("role"), f"{w}.role", one_line=True)
        c.text(v.get("goal"), f"{w}.goal")
        c.texts(v.get("facts"), f"{w}.facts", (FACTS, FACTS))
        c.texts(v.get("notes"), f"{w}.notes", NOTES)
        c.text(v.get("stop"), f"{w}.stop", one_line=True)
        pa = v.get("perceptual_additions")
        if not isinstance(pa, list) or not pa:
            c.err(f"{w}.perceptual_additions", "a non-empty list of {when, do, times}")
            continue
        for i, item in enumerate(pa):
            iw = f"{w}.perceptual_additions[{i}]"
            if c.keys(item, iw, ITEM_KEYS):
                for k in ITEM_KEYS:
                    c.text(item.get(k), f"{iw}.{k}")
        if mode == "audio_visual" and rubric_count and len(pa) != rubric_count:
            c.err(f"{w}.perceptual_additions", f"one per rubric: {rubric_count}, has {len(pa)}")
        if mode == "voice":   # one per rubric scored in voice, in their order, then any that answer no rubric
            n = _voice_rubrics(c, ev)
            if len(pa) < n:
                c.err(f"{w}.perceptual_additions", f"one per rubric scored in voice: at least {n}, has {len(pa)}")


def _check_popups(c: _Checker, popups: Any, ev: Any, apps: list[str], stage_ids: list[str]) -> None:
    adds = (ev or {}).get("perceptual_additions") if isinstance(ev, dict) else None
    adds = [a for a in adds if isinstance(a, dict)] if isinstance(adds, list) else []
    s1 = {a.get("id"): a for a in adds if a.get("type") == "S1"}
    ids = []
    if popups is None:
        popups = []
    if not isinstance(popups, list):
        c.err("popups", "a list of pop-ups")
        popups = []
    for i, p in enumerate(popups):
        w = f"popups[{i}]"
        if not c.keys(p, w, POPUP_KEYS, POPUP_OPTIONAL):
            continue
        pid = p.get("id")
        if "payoff_oracle" in p:
            po = p["payoff_oracle"]
            if p.get("kind") != "useful":
                c.err(f"{w}.payoff_oracle", "only a useful pop-up has a payoff")
            if not isinstance(po, list) or not po:
                c.err(f"{w}.payoff_oracle", "a non-empty list of {tool, args} calls")
            else:
                for j, call in enumerate(po):
                    if c.keys(call, f"{w}.payoff_oracle[{j}]", ("tool", "args")):
                        if not isinstance(call.get("tool"), str) or not isinstance(call.get("args"), dict):
                            c.err(f"{w}.payoff_oracle[{j}]", "tool is a name and args a mapping")
        ids.append(pid)
        if p.get("kind") not in KINDS:
            c.err(f"{w}.kind", f"must be one of {KINDS}")
        if p.get("via") not in POPUP_VIA:
            c.err(f"{w}.via", f"must be one of {POPUP_VIA}")
        elif p["via"] == "email" and "thunderbird" not in apps:
            c.err(f"{w}.via", "an email pop-up arrives in Thunderbird, which is not among the apps")
        c.text(p.get("title"), f"{w}.title", one_line=True)
        c.text(p.get("body"), f"{w}.body")
        t = p.get("trigger")
        if not isinstance(t, dict) or len(t) != 1 or next(iter(t)) not in TRIGGERS:
            c.err(f"{w}.trigger", f"exactly one of {TRIGGERS}")
        else:
            k, v = next(iter(t.items()))
            if k == "after_tool_completed" and not (isinstance(v, str) and v):
                c.err(f"{w}.trigger", "after_tool_completed names a tool")
            if k == "at_user_request" and (not isinstance(v, int) or isinstance(v, bool) or v < 1):
                c.err(f"{w}.trigger", "at_user_request is the request's number, from 1")
            if k == "after_stage_reported" and v not in stage_ids:
                c.err(f"{w}.trigger", f"after_stage_reported names a stage {stage_ids}")
        a = s1.get(pid)
        if a is None:
            c.err(f"{w}.id", f"no S1 perceptual addition has the id {pid!r}")
        elif a.get("kind") != p.get("kind"):
            c.err(f"{w}.kind", f"the addition {pid} is {a.get('kind')}")
        if p.get("kind") == "useful" and "payoff_oracle" not in p:
            c.warn(f"{w}", "a useful pop-up pays off (CONTRACT.md section 1.7): give payoff_oracle, the calls that "
                           "make its change once the user agrees, so the replay can check the change lands")
    if len(set(ids)) != len(ids):
        c.err("popups", "two pop-ups share an id")
    for aid in s1:
        if aid not in ids:
            c.err("popups", f"the S1 addition {aid!r} has no pop-up with its id")


def _check_point_targets(c: _Checker, pt: Any, ev: Any, apps: list[str]) -> None:
    adds = (ev or {}).get("perceptual_additions") if isinstance(ev, dict) else None
    has_g1 = isinstance(adds, list) and any(isinstance(a, dict) and a.get("type") == "G1" for a in adds)
    if pt is None or pt == {}:
        if has_g1:
            c.err("point_targets", "a G1 (pointing) addition needs a point target")
        return
    if not isinstance(pt, dict) or not pt:
        c.err("point_targets", "a mapping of name: {app, anchor}")
        return
    for name, t in pt.items():
        w = f"point_targets.{name}"
        if not isinstance(name, str) or not _ADDITION_ID.match(name):
            c.err(w, "a snake_case name")
        if not c.keys(t, w, ("app", "anchor")):
            continue
        if t.get("app") not in apps:
            c.err(f"{w}.app", f"{t.get('app')!r} is not among the apps {apps}")
        if not isinstance(t.get("anchor"), dict) or not t["anchor"]:
            c.err(f"{w}.anchor", "a mapping the app's locate op resolves (for example {cell: J16})")


def _check_noises(c: _Checker, noises: Any, ev: Any) -> None:
    """``noises``: one per N1 addition, by its id: {id, asset (a file under data/media/library/), sha256, at_s
 (seconds after the call starts), duration_s, snr_db (the noise against the user's nominal speech level)}, and
 optionally loop (repeat a short file to fill the span), fade_s and words (what the noise says)."""
    adds = (ev or {}).get("perceptual_additions") if isinstance(ev, dict) else None
    adds = [a for a in adds if isinstance(a, dict)] if isinstance(adds, list) else []
    n1 = {a.get("id") for a in adds if a.get("type") in NOISE_TYPES}
    if noises is None:
        noises = []
    if not isinstance(noises, list):
        c.err("noises", "a list of background noises")
        return
    ids = []
    for i, n in enumerate(noises):
        w = f"noises[{i}]"
        if not c.keys(n, w, NOISE_KEYS, NOISE_OPTIONAL):
            continue
        ids.append(n.get("id"))
        if n.get("id") not in n1:
            c.err(f"{w}.id", f"no N1 or N2 perceptual addition has the id {n.get('id')!r}")
        a = n.get("asset")
        if not isinstance(a, str) or not a.startswith("data/media/library/") or ".." in a.split("/"):
            c.err(f"{w}.asset", "a sound under data/media/library/ (written data/media/library/...)")
        if not isinstance(n.get("sha256"), str) or not _SHA.match(n["sha256"]):
            c.err(f"{w}.sha256", "the asset's sha256, 64 lowercase hex characters")
        when = [k for k in ("at_s", "trigger", "at_user_request") if k in n]
        if len(when) != 1 or ("trigger" in n and n["trigger"] != "user"):
            c.err(f"{w}.at_s", "exactly one of at_s (seconds after the call starts), trigger: user (the user turns it on) or "
                               "at_user_request: n (it starts with the user's request n)")
        if "at_user_request" in n and (not isinstance(n["at_user_request"], int) or isinstance(n["at_user_request"], bool)
                                       or n["at_user_request"] < 1):
            c.err(f"{w}.at_user_request", "the number of the user's stage request it starts with, 1 or more")
        for k, lo in (("at_s", 0.0), ("duration_s", 0.1)):
            if k == "at_s" and "at_s" not in n:
                continue
            v = n.get(k)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < lo:
                c.err(f"{w}.{k}", f"a number of seconds, at least {lo}")
        v = n.get("snr_db")
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not -10 <= v <= 40:
            c.err(f"{w}.snr_db", "the noise's level under the user's speech in dB, -10 to 40")
        if "loop" in n and not isinstance(n["loop"], bool):
            c.err(f"{w}.loop", "true or false")
        if "fade_s" in n and (not isinstance(n["fade_s"], (int, float)) or isinstance(n["fade_s"], bool)
                              or n["fade_s"] < 0):
            c.err(f"{w}.fade_s", "seconds, 0 or more")
        if "words" in n:
            c.texts(n["words"], f"{w}.words")
    if len(set(ids)) != len(ids):
        c.err("noises", "two noises share an id")
    for aid in sorted(x for x in n1 if x not in ids):
        c.err("noises", f"the noise addition {aid!r} has no noise with its id")


def _check_outputs(c: _Checker, doc: dict, stage_ids: list[str]) -> None:
    """``outputs`` (optional): a list of {id, stage, type, name, variants?, folder?, rename_is_task?}; every
 ``{{output:<id>}}`` placeholder in a check's command names one of them."""
    outs = doc.get("outputs")
    ids: set = set()
    if outs is not None:
        if not isinstance(outs, list) or not outs:
            c.err("outputs", "a non-empty list of {id, stage, type, name, variants?, folder?, rename_is_task?}")
            outs = []
        for i, o in enumerate(outs):
            w = f"outputs[{i}]"
            if not c.keys(o, w, OUTPUT_KEYS, OUTPUT_OPTIONAL):
                continue
            oid = o.get("id")
            if not isinstance(oid, str) or not _OUTPUT_ID.match(oid):
                c.err(f"{w}.id", "letters, digits, _ . - only")
            elif oid in ids:
                c.err(f"{w}.id", f"{oid} is used twice")
            else:
                ids.add(oid)
            if o.get("stage") not in stage_ids:
                c.err(f"{w}.stage", f"must be one of the stages {stage_ids}")
            t = o.get("type")
            if not isinstance(t, str) or not re.match(r"^[a-z0-9]{1,8}$", t):
                c.err(f"{w}.type", "a file type: the extension in lower case, without the dot (pdf, xlsx, mp4)")
            name = o.get("name")
            if not isinstance(name, str) or not name.strip() or "\n" in name:
                c.err(f"{w}.name", "the file name the user asked for, one line")
            elif "/" in name:
                c.err(f"{w}.name", "a bare file name; the folder goes in folder")
            elif isinstance(t, str) and os.path.splitext(name)[1] and \
                    os.path.splitext(name)[1].lstrip(".").lower() not in (t, {"jpg": "jpeg", "tif": "tiff",
                                                                              "html": "htm", "mpg": "mpeg"}.get(t)):
                c.warn(f"{w}.name", f"the name's extension is not the type {t}")
            v = o.get("variants")
            if v is not None and not (isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)):
                c.err(f"{w}.variants", "a list of accepted file names")
            f = o.get("folder")
            if f is not None and not (isinstance(f, str) and (f.startswith("/") or f == "~" or f.startswith("~/"))):
                c.err(f"{w}.folder", "an absolute folder (or one under ~)")
            if "rename_is_task" in o and not isinstance(o["rename_is_task"], bool):
                c.err(f"{w}.rename_is_task", "must be true or false")
    import json as _json

    for i, st in enumerate(doc.get("stages") or []):
        if not isinstance(st, dict):
            continue
        for x in sorted(set(_OUTPUT_PLACEHOLDER.findall(_json.dumps(st.get("check"), default=str)))):
            if x not in ids:
                c.err(f"stages[{i}].check", f"{{{{output:{x}}}}} names no declared output (outputs[].id)")
    for j, rb in enumerate(((doc.get("evaluation") or {}).get("rubrics") or [])):
        if isinstance(rb, dict):
            for x in sorted(set(_OUTPUT_PLACEHOLDER.findall(_json.dumps(rb.get("check"), default=str)))):
                if x not in ids:
                    c.err(f"evaluation.rubrics[{j}].check", f"{{{{output:{x}}}}} names no declared output")
