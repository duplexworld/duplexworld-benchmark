# offline tests of the office backends (calc, writer, impress): tools files vs ops, pure helpers, fakes
"""Offline: no LibreOffice, no VM, no network. The office modules import without the `uno` bridge (the host's
python has none), so these tests check what does not need a running soffice:

- each app's tools file against the ops it registers (names, arguments, required ones, enums, counts, background);
- the pure helpers (A1 ranges, typed entries, chart blocks, colours, save targets, slide and object references,
 line spacing, case changes, placement);
- the document lookup by file or window name and the healer, on fake UNO objects;
- the dispatcher's reply when LibreOffice is not reachable.

The live tests (tests/test_office_live.py, CUW_OFFICE_LIVE=1) run the same ops on a real LibreOffice 7.3.
"""

import json
import re
from pathlib import Path

import pytest

from computeruseworld.vm.app_ops import core
from computeruseworld.vm.app_ops import office_calc as C
from computeruseworld.vm.app_ops import office_impress as I
from computeruseworld.vm.app_ops import office_uno as U
from computeruseworld.vm.app_ops import office_writer as W

WORLD = Path(__file__).resolve().parents[1]
MODULES = {"calc": C, "writer": W, "impress": I}
LIMITS = {"calc": (5, 11), "writer": (5, 9), "impress": (5, 9)}  # plus the one read-only <app>_properties tool (contract section 6)


def tools_of(app):
    return json.loads((WORLD / "tools" / "apps" / app / "agent" / "tools.json").read_text(encoding="utf-8"))


# == tools files vs registered ops
@pytest.mark.parametrize("app", sorted(MODULES))
def test_tools_file_matches_specs(app):
    m = MODULES[app]
    doc = tools_of(app)
    assert doc["format"] == "duplexworld-tools/1"
    names = [t["name"] for t in doc["tools"]]
    lo, hi = LIMITS[app]
    assert lo <= len(names) <= hi, "%s has %d tools" % (app, len(names))
    assert len(set(names)) == len(names)
    assert sorted(n.split("_", 1)[1] for n in names) == sorted(m.AGENT_TOOLS)
    for t in doc["tools"]:
        verb = t["name"][len(app) + 1:]
        assert t["name"] == "%s_%s" % (app, verb) and len(t["name"]) <= 64
        cls, req, opt, internal = m.SPECS[verb]
        assert not internal
        props = t["parameters"]["properties"]
        assert set(props) == set(req) | set(opt), t["name"]
        assert sorted(t["parameters"].get("required", [])) == sorted(req), t["name"]
        assert t["background"] is True and t["returns_image"] is False
        assert "document" in (req + opt if verb == "properties" else req), "%s must name its document" % t["name"]
        assert "file name" in props["document"]["description"] and "window title" in props["document"]["description"]
        for k, p in props.items():
            assert p.get("description"), "%s.%s has no description" % (t["name"], k)


@pytest.mark.parametrize("app", sorted(MODULES))
def test_locate_snapshot_ping_are_internal_ops(app):
    m = MODULES[app]
    for verb in ("locate", "snapshot", "ping"):
        assert m.SPECS[verb][3] is True and m.SPECS[verb][0] == "read"
    core.load_apps()
    for verb in list(m.SPECS):
        spec = core.DEFAULT.ops["%s.%s" % (app, verb)]
        assert spec.cls == m.SPECS[verb][0]
        assert list(spec.args) == list(m.SPECS[verb][1]) and list(spec.optional) == list(m.SPECS[verb][2])
    assert app in core.DEFAULT.healers
    assert app not in core.DEFAULT.missing_required()


ENUMS = {  # (app, tool, parameter) -> the values the op accepts
    ("calc", "calc_sort_range", "order"): list(C._ORDER),
    ("calc", "calc_format_range", "align"): list(C.ALIGN),
    ("calc", "calc_edit_rows_columns", "action"): C.ROWCOL_ACTIONS,
    ("calc", "calc_manage_sheet", "action"): C.SHEET_ACTIONS,
    ("calc", "calc_insert_chart", "chart_type"): list(C.CHART_TYPES),
    ("calc", "calc_edit_chart", "chart_type"): list(C.CHART_TYPES),
    ("calc", "calc_insert_chart", "series_in"): list(C.SERIES_IN),
    ("calc", "calc_insert_pivot_table", "function"): list(C.PIVOT_FUNCS),
    ("calc", "calc_insert_pivot_table", "show_as"): list(C.PIVOT_SHOW_AS) + ["value"],
    ("calc", "calc_save", "format"): list(U.SAVE_FILTERS["calc"]),
    ("writer", "writer_format_text", "scope"): ["matches", "paragraphs", "document"],
    ("writer", "writer_format_text", "only_text_that_is"): W.FORMAT_FILTERS,
    ("writer", "writer_format_text", "position"): list(W.POSITIONS),
    ("writer", "writer_format_text", "case"): W.CASES,
    ("writer", "writer_format_paragraph", "scope"): ["paragraphs", "document"],
    ("writer", "writer_format_paragraph", "alignment"): list(W.ALIGN),
    ("writer", "writer_insert_table", "where"): [w for w in W.WHERE if w != "replace_paragraphs"],
    ("writer", "writer_insert_image", "where"): [w for w in W.WHERE if w != "replace_paragraphs"],
    ("writer", "writer_set_page", "page_numbers"): W.PAGE_NUMBERS,
    ("writer", "writer_set_page", "orientation"): ["portrait", "landscape"],
    ("writer", "writer_save", "format"): list(U.SAVE_FILTERS["writer"]),
    ("impress", "impress_write_text", "mode"): ["replace", "append"],
    ("impress", "impress_format_text", "alignment"): list(I.ALIGN),
    ("impress", "impress_edit_slides", "action"): I.SLIDE_ACTIONS,
    ("impress", "impress_edit_slides", "layout"): list(I.LAYOUTS),
    ("impress", "impress_format_slide", "layout"): list(I.LAYOUTS),
    ("impress", "impress_format_slide", "transition"): list(I.TRANSITIONS),
    ("impress", "impress_format_slide", "orientation"): ["portrait", "landscape"],
    ("impress", "impress_insert_object", "kind"): ["image", "text_box", "table", "audio", "video"],
    ("impress", "impress_insert_object", "position"): I.POSITIONS,
    ("impress", "impress_arrange_object", "position"): I.POSITIONS,
    ("impress", "impress_save", "format"): list(U.SAVE_FILTERS["impress"]),
}


@pytest.mark.parametrize("app", sorted(MODULES))
def test_every_enum_value_is_accepted_by_its_op(app):
    for t in tools_of(app)["tools"]:
        for k, p in t["parameters"]["properties"].items():
            if "enum" not in p:
                continue
            accepted = ENUMS.get((app, t["name"], k))
            assert accepted is not None, "no test mapping for %s.%s" % (t["name"], k)
            for v in p["enum"]:
                assert U.enum_arg({k: v}, k, accepted) == v, (t["name"], k, v)


@pytest.mark.parametrize("app", sorted(MODULES))
def test_tool_texts_follow_house_style(app):
    raw = (WORLD / "tools" / "apps" / app / "agent" / "tools.json").read_text(encoding="utf-8")
    assert "\u2014" not in raw and "\u2013" not in raw
    assert not re.search(r"\s--\s", raw)
    for name in ("Matt", "Leo", "Maya"):
        assert not re.search(r"\b%s\b" % name, raw)
    for t in tools_of(app)["tools"]:
        assert "background" in t["description"], "%s: a background tool says the result arrives later" % t["name"]


@pytest.mark.parametrize("app", sorted(MODULES))
def test_notes_name_a_precedent_per_tool(app):
    import yaml
    notes = yaml.safe_load((WORLD / "tools" / "apps" / app / "notes.yaml").read_text(encoding="utf-8"))
    assert notes["modelled_on"].strip()
    assert set(notes["tools"]) == {t["name"] for t in tools_of(app)["tools"]}
    if app == "calc":
        assert notes.get("coverage_case", "").strip(), "Calc has more than 8 tools: the case must be made"


@pytest.mark.parametrize("app", sorted(MODULES))
def test_coverage_file_counts_add_up(app):
    f = WORLD / "data" / "apps" / ("coverage_%s.json" % app)
    if not f.exists():
        pytest.skip("coverage not written yet")
    cov = json.loads(f.read_text(encoding="utf-8"))
    s, tasks = cov["summary"], cov["tasks"]
    assert s["tasks"] == len(tasks) == len({t["id"] for t in tasks})
    by = {}
    for t in tasks:
        by[t["judgement"]] = by.get(t["judgement"], 0) + 1
        assert t["judgement"] in ("yes", "partial", "no", "infeasible")
        assert t["reason"].strip() and "\u2014" not in t["reason"]
        if t["judgement"] == "yes":
            assert t.get("oracle") or t.get("oracle_plan"), t["id"]
        for call in t.get("oracle") or []:
            assert call["tool"].startswith(app + "_") or call["tool"] == "focus_window"
    assert s["yes"] == by.get("yes", 0) and s["partial"] == by.get("partial", 0) and s["no"] == by.get("no", 0)
    assert s["solvable_by_oracle"] == s["yes"]
    assert s["live_passed"] == sum(1 for t in tasks if (t.get("live") or {}).get("passed") is True)


# == office_uno helpers
def test_clean_doc_name_strips_window_suffix_and_quotes():
    assert U.clean_doc_name("orders.xlsx - LibreOffice Calc") == "orders.xlsx"
    assert U.clean_doc_name('"report.docx"') == "report.docx"
    assert U.clean_doc_name("deck.pptx - LibreOffice Impress") == "deck.pptx"
    assert U.clean_doc_name(None) == ""


def test_match_documents_tiers():
    entries = [("orders.xlsx", "/home/user/Documents/orders.xlsx"), ("orders_old.xlsx", "/home/user/orders_old.xlsx"),
               ("Untitled 1", "")]
    assert U.match_documents(entries, "orders.xlsx") == [0]
    assert U.match_documents(entries, "/home/user/orders_old.xlsx") == [1]
    assert U.match_documents(entries, "orders") == [0]  # file name without its extension wins over a prefix
    assert U.match_documents(entries, "untitled 1") == [2]
    assert U.match_documents(entries, "ord") == [0, 1]  # a bare prefix matches both: the op says ambiguous
    assert U.match_documents(entries, "budget.xlsx") == []


@pytest.mark.parametrize("v,out", [("#FF0000", 0xFF0000), ("00ff00", 0x00FF00), ("Red", 0xFF0000),
                                   ("dark red 2", 0xC9211E), ("Light Blue 3", 0xB4C7DC), ("Dark-Red-2", 0xC9211E),
                                   ("light grey 1", 0x999999), ("navy", 0x000080), ("Yellow", 0xFFFF00)])
def test_color_arg(v, out):
    assert U.color_arg(v) == out


@pytest.mark.parametrize("v", ["", "reddish", 12, None, "#12345"])
def test_color_arg_refuses(v):
    with pytest.raises(core.OpError) as e:
        U.color_arg(v)
    assert e.value.code == "bad_argument"


def test_arg_helpers():
    assert U.bool_arg({"x": "yes"}, "x") is True and U.bool_arg({}, "x", False) is False
    assert U.num_arg({"x": "12pt"}, "x") == 12.0 and U.num_arg({"x": "1.5cm"}, "x") == 1.5
    assert U.int_arg({"x": 3.0}, "x") == 3
    assert U.list_arg({"x": "Pass, Fail,Held"}, "x") == ["Pass", "Fail", "Held"]
    assert U.list_arg({"x": ["a", " b "]}, "x") == ["a", "b"]
    assert U.enum_arg({"x": "Top Left"}, "x", ["top_left"]) == "top_left"
    for bad in ({"x": "maybe"}, {"x": 7}):
        with pytest.raises(core.OpError):
            U.bool_arg(bad, "x")
    with pytest.raises(core.OpError):
        U.int_arg({"x": 2.5}, "x")
    with pytest.raises(core.OpError):
        U.num_arg({"x": 500}, "x", lo=1, hi=400)


def test_op_error_code_parsing():
    e = U.OpError("not_found: no sheet named 'X'")
    assert (e.code, e.message, e.effect) == ("not_found", "no sheet named 'X'", "none")
    e = U.OpError("something odd happened")
    assert e.code == "app_error"


@pytest.mark.parametrize("doc,save_as,fmt,kind,out", [
    ("/w/a.xlsx", None, None, "calc", ("/w/a.xlsx", "xlsx")),
    ("/w/a.xlsx", None, "csv", "calc", ("/w/a.csv", "csv")),
    ("/w/a.xlsx", "b.ods", None, "calc", ("/w/b.ods", "ods")),
    ("/w/a.xlsx", "/x/b", "pdf", "calc", ("/x/b.pdf", "pdf")),
    ("/w/a.docx", "a.txt", "pdf", "writer", ("/w/a.pdf", "pdf")),
    ("/w/a.pptx", "/home/user/Desktop/pre.pptx", None, "impress", ("/home/user/Desktop/pre.pptx", "pptx")),
])
def test_save_target(doc, save_as, fmt, kind, out):
    assert U.save_target(doc, save_as, fmt, kind) == out


@pytest.mark.parametrize("doc,save_as,fmt,kind", [("", None, None, "calc"), ("/w/a.xlsx", "b.zip", None, "calc"),
                                                  ("/w/a.xlsx", None, "docx", "calc"), ("", "b.docx", None, "writer")])
def test_save_target_refuses(doc, save_as, fmt, kind):
    with pytest.raises(core.OpError) as e:
        U.save_target(doc, save_as, fmt, kind)
    assert e.value.code == "bad_argument"


def test_locate_result_shapes():
    area = [0, 100, 1000, 800]
    r = U.locate_result([100, 200, 80, 20], area, "B3", {"window_shown": True, "front": True})
    assert r["visible"] and r["fully_visible"] and r["visible_rect"] == [100, 200, 80, 20]
    assert r["center"] == [140, 210] and r["aim"] == [140, 205]
    r = U.locate_result([950, 850, 100, 100], area, "Z99", {})
    assert r["visible"] and not r["fully_visible"] and r["visible_rect"] == [950, 850, 50, 50]
    r = U.locate_result([2000, 2000, 10, 10], area, "AZ900", {})
    assert not r["visible"] and r["reason"] == "off_screen"
    r = U.locate_result([100, 200, 80, 20], area, "B3", {"window_shown": False})
    assert not r["visible"] and r["reason"] == "window_hidden"
    r = U.locate_result(None, area, "B3", {})
    assert not r["visible"] and r["reason"] == "off_screen"


# == the document lookup and the healer, on fake UNO objects
class FakeDoc(object):
    def __init__(self, title, service, locked=0, contexts=0):
        self.title, self.service = title, service
        self.locked, self.contexts = locked, contexts

    def supportsService(self, s):
        return s == self.service

    def getTitle(self):
        return self.title

    def getURL(self):
        return ""

    def hasControllersLocked(self):
        return self.locked > 0

    def unlockControllers(self):
        self.locked -= 1

    def getUndoManager(self):
        doc = self

        class UM(object):
            def isInContext(self):
                return doc.contexts > 0

            def leaveUndoContext(self):
                doc.contexts -= 1
        return UM()

    def isActionLocked(self):
        return False


class FakeEnum(object):
    def __init__(self, items):
        self.items = list(items)

    def hasMoreElements(self):
        return bool(self.items)

    def nextElement(self):
        return self.items.pop(0)


def fake_office(docs):
    o = U.Office.__new__(U.Office)

    class Desk(object):
        def getComponents(self):
            class Comps(object):
                def createEnumeration(self):
                    return FakeEnum(docs)
            return Comps()
    o.desktop = Desk()
    return o


CALC_SVC, WRITER_SVC = U.KINDS["calc"][0], U.KINDS["writer"][0]


def test_find_document_by_file_or_window_name():
    a, b = FakeDoc("orders.xlsx", CALC_SVC), FakeDoc("budget.ods", CALC_SVC)
    w = FakeDoc("report.docx", WRITER_SVC)
    o = fake_office([a, b, w])
    assert o.find("calc", "orders.xlsx") is a
    assert o.find("calc", "budget.ods - LibreOffice Calc") is b
    assert o.find("calc", "budget") is b
    assert o.find("writer") is w  # the only text document: the name may be left out
    for name, code in ((None, "ambiguous"), ("report.docx", "not_found"), ("nothing.xlsx", "not_found")):
        with pytest.raises(core.OpError) as e:
            o.find("calc", name)
        assert e.value.code == code
    with pytest.raises(core.OpError) as e:
        o.find("impress", "deck.pptx")
    assert e.value.code == "not_found" and "no presentation is open" in e.value.message


def test_heal_doc_closes_what_a_killed_op_left_open():
    d = FakeDoc("orders.xlsx", CALC_SVC, locked=2, contexts=1)
    rep = U.heal_doc(d, "killed")
    assert rep["unlocked_controllers"] == 2 and rep["left_undo_contexts"] == 1
    assert d.locked == 0 and d.contexts == 0
    assert U.heal_doc(d, "again")["unlocked_controllers"] == 0


def test_dispatcher_reports_unavailable_without_libreoffice(tmp_path, monkeypatch):
    d = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "l"), job_dir=str(tmp_path / "j"))
    C.register(d)
    W.register(d)
    I.register(d)
    U._OFFICE.clear()
    monkeypatch.setattr(U, "uno", None)
    r = json.loads(d.run(json.dumps({"op": "calc.write_range", "args": {
        "document": "orders.xlsx", "sheet": "Sheet1", "top_left": "A1", "tsv": "x"}})))
    assert r["ok"] is False and r["error"]["code"] == "unavailable" and r["effect"] == "none"
    r = json.loads(d.run(json.dumps({"op": "writer.write_text", "args": {"document": "a.docx", "text": "x"}})))
    assert r["error"]["code"] == "bad_argument" and "where" in r["error"]["message"]
    r = json.loads(d.run(json.dumps({"op": "impress.write_text", "args": {
        "document": "a.pptx", "slide": 1, "object": "title", "text": "x", "colour": "red"}})))
    assert r["error"]["code"] == "bad_argument" and "colour" in r["error"]["message"]
    ops = {row["name"] for row in d.table()}
    assert {"calc.locate", "calc.snapshot", "writer.locate", "writer.snapshot", "impress.locate",
            "impress.snapshot"} <= ops


# == calc helpers
@pytest.mark.parametrize("ref,out", [("B2", (None, 1, 1, 1, 1)), ("A1:F13", (None, 0, 0, 5, 12)),
                                     ("$C$3:$A$1", (None, 0, 0, 2, 2)), ("A:F", (None, 0, 0, 5, None)),
                                     ("'My Sheet'!B2:C3", ("My Sheet", 1, 1, 2, 2)), ("Sheet1!AA10", ("Sheet1", 26, 9, 26, 9))])
def test_parse_range(ref, out):
    assert C.parse_range(ref) == out


@pytest.mark.parametrize("ref", ["", "A0:B2x", "A1:B2:C3", "1A", "A1:"])
def test_parse_range_refuses(ref):
    with pytest.raises(core.OpError):
        C.parse_range(ref)


def test_parse_lines_and_a1():
    assert C.parse_lines("C") == ("columns", 2, 2)
    assert C.parse_lines("E:C") == ("columns", 2, 4)
    assert C.parse_lines("5:9") == ("rows", 4, 8)
    with pytest.raises(core.OpError):
        C.parse_lines("C5")
    assert C.idx2col(0) == "A" and C.idx2col(25) == "Z" and C.idx2col(26) == "AA" and C.col2idx("AB") == 27
    assert C.a1_range(0, 0, 2, 4) == "A1:C5" and C.a1_range(1, 1, 1, 1) == "B2"
    assert C.qsheet("Sheet1") == "Sheet1" and C.qsheet("My Sheet") == "'My Sheet'" and C.qsheet("O'K") == "'O''K'"


@pytest.mark.parametrize("text,out", [("", ("empty", None)), ("=SUM(A1:A3)", ("formula", "=SUM(A1:A3)")),
                                      ("'00123", ("text", "00123")), ("12", ("number", 12.0)),
                                      ("1,234.5", ("number", 1234.5)), ("12%", ("percent", 0.12)),
                                      ("-3e2", ("number", -300.0)), ("Total", ("text", "Total")), ("=", ("text", "="))])
def test_entry_kind(text, out):
    assert C.entry_kind(text) == out


def test_tsv_rows():
    assert C.tsv_rows("a\tb\r\nc\td\n") == [["a", "b"], ["c", "d"]]
    assert C.tsv_rows("") == [[""]]
    with pytest.raises(core.OpError):
        C.tsv_rows(None)


def test_chart_blocks():
    assert C.chart_blocks("columns", True, (0, 0, 2, 10)) == [(0, 0, 2, 10)]
    # categories left of a value column, header row: the blocks LibreOffice's own dialog builds
    # categories in the column left of the block, header row: the label cell above them joins (SheetsWorld's rule)
    assert C.chart_blocks("columns", True, (4, 0, 4, 35), cats=(0, 1, 0, 35)) == [(0, 0, 0, 35), (4, 0, 4, 35)]
    # categories that start below the first value row: four blocks, the header cells apart from the values
    assert C.chart_blocks("columns", True, (2, 0, 3, 9), cats=(0, 2, 0, 9)) == [
        (0, 0, 0, 0), (0, 2, 0, 9), (2, 0, 3, 0), (2, 2, 3, 9)]
    with pytest.raises(core.OpError):
        C.chart_blocks("columns", True, (0, 0, 2, 0))  # no value row
    with pytest.raises(core.OpError):
        C.chart_blocks("columns", True, (1, 0, 2, 10), cats=(3, 1, 3, 10))  # categories right of the data


def test_sort_field_and_sheet_names():
    assert C.sort_field(None, 0, 5, 0, "C", True) == 2
    assert C.sort_field(None, 0, 5, 0, "2", True) == 1
    assert C.sort_field(None, 2, 5, 0, "A", True) is None
    C.check_sheet_name(["Sheet1"], "Summary")
    for bad in ("", "a/b", "x" * 32, "'quoted'"):
        with pytest.raises(core.OpError):
            C.check_sheet_name(["Sheet1"], bad)
    with pytest.raises(core.OpError):
        C.check_sheet_name(["Sheet1"], "sheet1")


def test_lo_range_and_index_arg():
    assert C.lo_range_to_a1("$Sheet1.$B$2:$B$13") == "Sheet1!B2:B13"
    assert C.lo_range_to_a1("$'My Data'.$A$1") == "'My Data'!A1"
    assert C.index_arg(2, "series") == 1 and C.index_arg("3", "point") == 2 and C.index_arg("Q3", "point") is None
    with pytest.raises(core.OpError):
        C.index_arg(0, "series")


# == writer helpers
@pytest.mark.parametrize("v,out", [("single", 100), ("double", 200), ("1.5", 150), (1.15, 115), ("150%", 150),
                                   ("one and a half", 150), (None, None)])
def test_line_spacing_arg(v, out):
    assert W.line_spacing_arg(v) == out


def test_line_spacing_refuses():
    for v in ("tight", 9, "20%"):
        with pytest.raises(core.OpError):
            W.line_spacing_arg(v)


@pytest.mark.parametrize("how,s,out", [("upper", "Hello world", "HELLO WORLD"), ("lower", "HeLLo", "hello"),
                                       ("title", "the QUICK brown fox's", "The Quick Brown Fox's"),
                                       ("sentence", "HELLO THERE. how ARE you? fine", "Hello there. How are you? Fine")])
def test_transform_case(how, s, out):
    assert W.transform_case(s, how) == out


def test_writer_where_constants():
    assert W.NEEDS_ANCHOR <= set(W.WHERE)
    assert W.split_lines("a\r\nb\rc") == ["a", "b", "c"]


# == impress helpers
@pytest.mark.parametrize("ref,out", [("title", ("title", None)), ("The Title", ("title", None)),
                                     ("content box", ("body", None)), ("speaker notes", ("notes", None)),
                                     ("image 2", ("image", 2)), ("text box 1", ("text", 1)), ("textbox", ("text", None)),
                                     ("picture", ("image", None)), ("table 1", ("table", 1)), ("all", ("all", None)),
                                     ("Our  results", ("phrase", "Our results")), ("slide number", ("slide number", None))])
def test_parse_object_ref(ref, out):
    assert I.parse_object_ref(ref) == out


def test_parse_object_ref_refuses_empty():
    with pytest.raises(core.OpError):
        I.parse_object_ref("  ")


@pytest.mark.parametrize("v,n,out", [("2", 5, [2]), ("2-4", 5, [2, 3, 4]), ("2,3, 5", 5, [2, 3, 5]), ("all", 3, [1, 2, 3]),
                                     ("last", 4, [4]), ([3, 1], 4, [1, 3]), ("1 to 2", 4, [1, 2]), ("3 and 4", 4, [3, 4])])
def test_parse_slides(v, n, out):
    assert I.parse_slides(v, n) == out


def test_parse_slides_refuses():
    with pytest.raises(core.OpError) as e:
        I.parse_slides("7", 5)
    assert e.value.code == "not_found"
    with pytest.raises(core.OpError):
        I.parse_slides("first", 5)
    with pytest.raises(core.OpError):
        I.parse_slides("", 5)


def test_impress_lines_order_and_placement():
    assert I.parse_lines("1,2") == [0, 1] and I.parse_lines("1-3") == [0, 1, 2] and I.parse_lines(None) is None
    # same row (within 0.5 cm) left to right, then the next row
    items = [(5000, 2100, 1, 1, "b"), (1000, 2000, 1, 1, "a"), (0, 9000, 1, 1, "c")]
    assert I.visual_order(items) == ["a", "b", "c"]
    W_, H_ = 28000, 15750
    assert I.fit_rect(W_, H_, 4000, 2000, "bottom") == ((W_ - 4000) // 2, H_ - 2000, 4000, 2000)
    assert I.fit_rect(W_, H_, 4000, 2000, "top_right") == (W_ - 4000, 0, 4000, 2000)
    x, y, w, h = I.fit_rect(W_, H_, 1000, 1000, "fill_slide")
    assert (w, h) == (W_, W_) and x == 0 and y == (H_ - W_) // 2  # covers the slide, centred, proportions kept
    assert I.fit_rect(W_, H_, 1000, 1000, "fill_slide", keep_ratio=False) == (0, 0, W_, H_)


# == typed dates and locale number formats (calc)
@pytest.mark.parametrize("text,out", [
    ("2024-03-31", ("2024-03-31", 0.0, "YYYY-MM-DD")), ("3/31/2024", ("2024-03-31", 0.0, "MM/DD/YY")),
    ("3/31/24", ("2024-03-31", 0.0, "MM/DD/YY")), ("12/1/95", ("1995-12-01", 0.0, "MM/DD/YY")),
    ("2024-03-31 14:30", ("2024-03-31", (14 * 60 + 30) / 1440.0, "YYYY-MM-DD HH:MM:SS")),
    ("14:30", (None, (14 * 60 + 30) / 1440.0, "HH:MM")), ("07:05:09", (None, (7 * 3600 + 309) / 86400.0, "HH:MM:SS"))])
def test_parse_date_entry(text, out):
    day, frac, code = C.parse_date_entry(text)
    assert (day.isoformat() if day else None, round(frac, 9), code) == (out[0], round(out[1], 9), out[2])
    assert C.entry_kind(text)[0] == "date"


@pytest.mark.parametrize("text", ["2024-02-30", "13/1/2024", "25:00", "3/31", "2024-3", "1.5", "Q3 2024"])
def test_not_a_date(text):
    assert C.parse_date_entry(text) is None


def test_localize_format_code():
    assert C.localize_format_code("0.0", ",", " ") == "0,0"
    assert C.localize_format_code("#,##0.00", ",", ".") == "#.##0,00"
    assert C.localize_format_code('0.0,," M"', ",", ".") == '0,0.." M"'
    assert C.localize_format_code('[$$-409]#,##0.00;"a.b"', ",", ".") == '[$$-409]#.##0,00;"a.b"'
    assert C.localize_format_code("0\\.0", ",", ".") == "0\\.0"
    assert C._LCID_RE.match("[$-419]0.0").groups() == ("419", "0.0") and 0x419 in C.LCID_LOCALES


def test_title_case_keeps_typographic_apostrophes():
    assert W.transform_case("gabriel garcia marquez’s one hundred", "title") == "Gabriel Garcia Marquez’s One Hundred"


# == loop 2: the message bar, a stale window origin, a covered target, errors that list nothing
ROLES = {"PANEL": 40, "FILLER": 17, "LABEL": 37, "STATIC": 86, "MENU_BAR": 35, "MENU": 34, "TOOL_BAR": 63,
         "STATUS_BAR": 61, "TABLE": 65, "SCROLL_PANE": 51, "DOCUMENT_SPREADSHEET": 84, "DOCUMENT_TEXT": 85,
         "DOCUMENT_PRESENTATION": 87, "DOCUMENT": 13, "FRAME": 49}  # stand-in numbers, distinct per role


class Pt(object):
    def __init__(self, x, y):
        self.X, self.Y = x, y


class Sz(object):
    def __init__(self, w, h):
        self.Width, self.Height = w, h


class Node(object):
    """A fake accessible: role name, [x, y, w, h], children, name."""

    def __init__(self, role, rect, kids=(), name=""):
        self.role, self.rect, self.kids, self.name = ROLES[role], rect, list(kids), name

    def getAccessibleContext(self):
        return self

    def getAccessibleRole(self):
        return self.role

    def getAccessibleChildCount(self):
        return len(self.kids)

    def getAccessibleChild(self, i):
        return self.kids[i]

    def getAccessibleName(self):
        return self.name

    def getLocationOnScreen(self):
        return Pt(self.rect[0], self.rect[1])

    def getSize(self):
        return Sz(self.rect[2], self.rect[3])


def gtk3_window(bars, menubar_h=0):
    """The cuw VM's Calc window (LibreOffice 7.3, gtk3) as its accessibility tree showed it, with `bars` bars."""
    stack = [Node("PANEL", [70, 206 + 40 * i, 1791, 40], [Node("FILLER", [70, 206 + 40 * i, 1791, 40],
                                                              [Node("PANEL", [70, 206 + 40 * i, 1791, 40])])])
             for i in range(bars)]
    main = [Node("SCROLL_PANE", [70, 206 + 40 * bars, 1791, 773]), Node("TOOL_BAR", [70, 167, 1791, 39])]
    if bars:
        main.append(Node("PANEL", [70, 206, 1791, 40 * bars], stack))
    return Node("FRAME", [70, 89, 1850, 991], [
        Node("MENU_BAR", [70, 89, 1850, menubar_h]),
        Node("PANEL", [70, 167, 1850, 892], main),
        Node("PANEL", [70, 89, 1850, 78], [Node("TOOL_BAR", [70, 89, 1262, 39])]),
        Node("PANEL", [1861, 167, 59, 892], [Node("PANEL", [1870, 169, 48, 888], [Node("FILLER", [1870, 169, 48, 888])])])])


@pytest.fixture()
def fake_roles(monkeypatch):
    monkeypatch.setattr(U, "_role", lambda name: ROLES[name])


def test_message_bars_found_by_shape_on_gtk3(fake_roles):
    assert U._bar_label_rects(gtk3_window(3), 1850, None) == []  # gtk3 shows no texts
    assert U._bar_stack_rects(gtk3_window(3), 1850) == [[70, 206, 1791, 40], [70, 246, 1791, 40], [70, 286, 1791, 40]]
    assert U._bar_stack_rects(gtk3_window(0), 1850) == []  # no false bar: toolbars, sidebar and fillers are not bars


def test_message_bars_found_by_text(fake_roles):
    bar = Node("PANEL", [0, 100, 1800, 38], [Node("LABEL", [40, 108, 90, 20], name="Sales team"),
                                             Node("LABEL", [140, 108, 300, 20], name="Could you rename it?")])
    root = Node("FRAME", [0, 0, 1850, 991], [Node("PANEL", [0, 60, 1850, 900], [bar])])
    assert U._bar_label_rects(root, 1850, None) == [[0, 100, 1800, 38]]
    assert U._bar_label_rects(root, 1850, "sales team") == [[0, 100, 1800, 38]]
    assert U._bar_label_rects(root, 1850, "Calendar") == []


class FakeWinDoc(object):
    """A document whose window believes it is at (x, y), with the accessibility root given."""

    def __init__(self, x, y, root, title="orders.xlsx"):
        doc = self
        self.Title = title

        class PS(object):
            X, Y, Width, Height = x, y, 1850, 991

        class CW(object):
            def getPosSize(self):
                return PS()

            def getAccessibleContext(self):
                return root

        class Frame(object):
            def getContainerWindow(self):
                return CW()

        class Ctrl(object):
            def getFrame(self):
                return Frame()
        self._ctrl = Ctrl()
        self.doc = doc

    def getCurrentController(self):
        return self._ctrl

    def getURL(self):
        return ""


@pytest.mark.parametrize("believed_y,menubar_h,xo,fix", [
    (64, 0, (70, 64), (0, 25)),     # not yet moved over: stale by the native menu bar
    (89, 0, (70, 64), (0, 0)),      # after the first pointer motion: right
    (64, 22, (70, 64), (0, 0)),     # LibreOffice's own menu bar (a bare X server): nothing to fix
    (64, 0, None, (0, 0)),          # X's geometry unreadable: unchanged
    (300, 0, (70, 64), (0, 0)),     # an unknown difference: unchanged
])
def test_origin_fix(fake_roles, monkeypatch, believed_y, menubar_h, xo, fix):
    monkeypatch.setattr(U, "_x_client_origin", lambda title: xo)
    d = FakeWinDoc(70, believed_y, gtk3_window(0, menubar_h))
    assert U.origin_fix(d, "calc") == fix


def test_shift_reply_moves_every_point():
    r = U.locate_result([100, 200, 80, 20], [0, 0, 1000, 1000], "Sheet1!B3", {})
    s = U.shift_reply(r, 0, 25)
    assert s["rect"] == [100, 225, 80, 20] and s["visible_rect"] == [100, 225, 80, 20]
    assert s["center"] == [140, 235] and s["aim"] == [140, 230] and s["origin_fix"] == [0, 25]
    assert "[100, 225, 80, 20]" in s["summary"]
    assert U.shift_reply(r, 0, 0) is r
    off = U.locate_result(None, None, "B3", {})
    assert U.shift_reply(off, 0, 25)["rect"] is None


def test_cover_check(monkeypatch):
    from computeruseworld.vm.app_ops import os_desktop
    r = U.locate_result([100, 200, 80, 20], [0, 0, 1000, 1000], "Sheet1!B3",
                        {"window_title": "orders.xlsx - LibreOffice Calc"})
    monkeypatch.setattr(os_desktop, "top_window_at", lambda x, y: {"title": "orders.xlsx - LibreOffice Calc"})
    assert U.cover_check(r)["visible"] is True
    monkeypatch.setattr(os_desktop, "top_window_at", lambda x, y: {"title": "Inbox - Mozilla Thunderbird"})
    c = U.cover_check(r)
    assert c["visible"] is False and c["reason"] == "covered" and c["covered_by"] == "Inbox - Mozilla Thunderbird"

    def boom(x, y):
        raise RuntimeError("no wmctrl")
    monkeypatch.setattr(os_desktop, "top_window_at", boom)
    assert U.cover_check(r) is r


def test_errors_name_only_what_was_asked_for():
    """B03 loop 1 finding 1: an error never lists the sheets or the headings it could not match. The one
 exception, the project's "failure context only": a document named that is not open lists the open ones."""
    a, b = FakeDoc("orders.xlsx", CALC_SVC), FakeDoc("budget.ods", CALC_SVC)
    o = fake_office([a, b])
    with pytest.raises(core.OpError) as e:
        o.find("calc", None)
    assert "orders" not in e.value.message and "budget" not in e.value.message
    with pytest.raises(core.OpError) as e:
        o.find("calc", "nothing.xlsx")
    assert e.value.code == "not_found" and "the open spreadsheets are 'orders.xlsx', 'budget.ods'" in e.value.message

    class Sheets(object):
        def hasByName(self, n):
            return False

        def getElementNames(self):
            return ("Sheet1", "Retail Price", "Totals")
    D = C.CalcDoc.__new__(C.CalcDoc)
    D.doc, D.title = type("Doc", (), {"Sheets": Sheets()})(), "orders.xlsx"
    with pytest.raises(core.OpError) as e:
        D.sheet("Shet1")
    assert e.value.code == "not_found" and "Retail" not in e.value.message and "Totals" not in e.value.message
    src = (WORLD / "src" / "vm" / "app_ops" / "office_calc.py").read_text(encoding="utf-8")
    assert "headings: " not in src and "sheets: " not in src and "Warning:" not in src
    assert "use ','" not in src


# == loop 3
@pytest.mark.parametrize("app", sorted(MODULES))
def test_tool_descriptions_are_one_to_five_sentences(app):
    """the style is one to five sentences per description."""
    for t in tools_of(app)["tools"]:
        n = len([x for x in re.split(r"(?<=[.!?])\s+", t["description"].strip()) if x])
        assert 1 <= n <= 5, "%s has %d sentences" % (t["name"], n)


@pytest.mark.parametrize("app", sorted(MODULES))
def test_notes_state_front_for_every_tool(app):
    """loop 2 request: every office tool says whether it brings a window to the front."""
    import yaml
    notes = yaml.safe_load((WORLD / "tools" / "apps" / app / "notes.yaml").read_text(encoding="utf-8"))
    front = notes["front"]
    assert front["plain"].strip()
    assert {k for k in front if k != "plain"} == {t["name"] for t in tools_of(app)["tools"]}
    assert all(front[t["name"]] == "never" for t in tools_of(app)["tools"])


class _FakeSheetDoc(object):
    """CalcDoc.resolve without UNO: the sheet argument and the range, as the real one parses them."""

    def __init__(self):
        self.sheets = {"Sheet1": "S1", "Totals": "S2"}

    def resolve(self, sheet_arg, ref):
        pre, c0, r0, c1, r1 = C.parse_range(ref)
        name = pre or sheet_arg or "Sheet1"
        return name, self.sheets[name], c0, r0, c1, r1


def test_format_range_takes_a_comma_list_on_one_sheet():
    D = _FakeSheetDoc()
    name, sh, boxes = C._format_targets(D, {"sheet": "Sheet1", "range": "A1, C3:D4 ,F9"})
    assert name == "Sheet1" and boxes == [(0, 0, 0, 0), (2, 2, 3, 3), (5, 8, 5, 8)]
    with pytest.raises(core.OpError) as e:
        C._format_targets(D, {"sheet": None, "range": "A1,Totals!B2"})
    assert e.value.code == "bad_argument" and "one sheet" in e.value.message
    with pytest.raises(core.OpError) as e:
        C._format_targets(D, {"sheet": "Sheet1", "range": "A1,,B2"})
    assert e.value.code == "bad_argument"
    with pytest.raises(core.OpError) as e:
        C._format_targets(D, {"sheet": "Sheet1", "range": ",".join("A%d" % i for i in range(1, C.MAX_FORMAT_RANGES + 2))})
    assert e.value.code == "too_large"


def test_write_range_spec_has_transpose():
    assert "transpose" in C.SPECS["write_range"][2] and "values_only" in C.SPECS["write_range"][2]


class _Shape(object):
    def __init__(self, kind, fill="NONE", text=""):
        self.kind, self.fill, self.text = kind, fill, text

    def getShapeType(self):
        return "com.sun.star.drawing." + self.kind

    def getPropertyValue(self, k):
        assert k == "FillStyle"
        return type("E", (), {"value": self.fill})()

    def getString(self):
        return self.text


def test_a_shape_filled_with_a_picture_is_an_image():
    """Loop 3 (7ae48c60): a drawn shape that shows only a picture is what a person calls a picture."""
    assert I.shape_kind(_Shape("PolyPolygonShape", "BITMAP")) == "image"
    assert I.shape_kind(_Shape("CustomShape", "BITMAP", "Sale")) == "shape"
    assert I.shape_kind(_Shape("CustomShape", "SOLID")) == "shape"
    assert I.shape_kind(_Shape("GraphicObjectShape")) == "image"


@pytest.mark.parametrize("app", sorted(MODULES))
def test_multi_apps_statuses_are_split(app):
    """after open_file, no task is left as needs_open_file; the blockers are named."""
    f = WORLD / "data" / "apps" / ("coverage_%s.json" % app)
    cov = json.loads(f.read_text(encoding="utf-8"))
    allowed = {"solvable", "excluded_web", "excluded_family", "needs_new_document", "needs_pdf", "needs_csv_import",
               "not_solvable", "infeasible"}
    for m in cov.get("multi_apps", []):
        assert m["status"] in allowed, (m["id"], m["status"])
        assert m["office_part"] in ("solvable", "not_solvable", "none")
        for call in m.get("oracle") or []:
            assert call["tool"] == "open_file" or call["tool"].split("_")[0] in MODULES
