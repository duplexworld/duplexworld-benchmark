# spreadsheet check kinds on synthetic workbooks and on pro_single_1's own golds
"""cells_equal, rows_equal_by_key, sheet_columns_equal, cell_format, chart (OSWorld's load_charts through the driver),
chart_covers_cell, and the sheet forms of state_restored and target_used. Each kind is shown passing on a right
file and failing on a wrong one."""

from __future__ import annotations

import shutil

import openpyxl
import pytest
from scoring_kit import WORLD, Rec, ctx, run, xlsx

from computeruseworld.scoring.checks.sheets import format_shows

FIXTURE = __import__("pathlib").Path(__file__).resolve().parent / "fixtures" / "boomerang_sales"   # a sales sheet and its gold states
GOLDS = FIXTURE / "gold"
START = FIXTURE / "inputs" / "BoomerangSales.xlsx"
VM = "/home/user/BoomerangSales.xlsx"
SCEN = {"id": "pro_single_1", "start": {"files": [{"src": "inputs/BoomerangSales.xlsx", "dst": VM}]}}


def _put(r: Rec, path, vm=VM):
    r.state.put_file(vm, path.read_bytes())


def _sorted_with_revenue(tmp_path, nudge=0.0, header_col="G", extra=None):
    """ST3's right answer: 3a7c8185's gold (orders by date) with each order's Revenue from 51719eea's gold."""
    rev = {}
    g8 = openpyxl.load_workbook(GOLDS / "8_BoomerangSales_gt1.xlsx", data_only=True)["Sheet1"]
    h = next(c.column for c in g8[1] if c.value == "Revenue")
    for row in g8.iter_rows(min_row=2, values_only=True):
        rev[row[0]] = row[h - 1]
    wb = openpyxl.load_workbook(GOLDS / "6_BoomerangSales_gt1.xlsx", data_only=True)  # values: openpyxl drops caches
    ws = wb["Sheet1"]
    ws["%s1" % header_col] = "Revenue"
    for r in range(2, ws.max_row + 1):
        ws["%s%d" % (header_col, r)] = rev[ws["A%d" % r].value] + (nudge if r == 5 else 0.0)
    for cell, v in (extra or {}).items():
        ws[cell] = v
    p = tmp_path / "final.xlsx"
    wb.save(p)
    return p


ST1 = {"file": VM, "sheet": "Sheet1", "header": "Revenue", "header_cell": "G1", "key_column": "A",
       "to": {"path": "gold/8_BoomerangSales_gt1.xlsx", "sheet": "Sheet1", "header": "Revenue"}, "tolerance": 0.005}






def test_cells_equal_listed_cells_and_the_rest_against_the_start(tmp_path):
    world_file = WORLD / "tests" / "scoring_data" / "tuition.xlsx"
    scen = {"id": "_b12_tuition", "start": {"files": [{"src": "tests/scoring_data/tuition.xlsx", "dst": "/home/user/t.xlsx"}]}}
    wb = openpyxl.load_workbook(world_file)
    ws = wb.worksheets[0]
    ws["C10"], ws["C15"] = "yes ", "Yes"
    good = tmp_path / "good.xlsx"
    wb.save(good)
    spec = {"file": "/home/user/t.xlsx", "sheet_index": 0, "cells": {"C10": "Yes", "C15": "Yes"},
            "compare": "text, trimmed, case-insensitive",
            "rest_equals": {"file": "tests/scoring_data/tuition.xlsx", "range": "A1:C27", "values": "displayed", "except": ["C23"]}}
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/t.xlsx", good.read_bytes())
    o = run("cells_equal", spec, ctx(r, scen))
    assert o.passed is True, o.note                                   # the formulas in B match as formulas
    ws["C23"] = "No"
    ws["C4"] = "No"
    bad = tmp_path / "bad.xlsx"
    wb.save(bad)
    r.state.put_file("/home/user/t.xlsx", bad.read_bytes())
    o = run("cells_equal", spec, ctx(r, scen))
    assert o.passed is False and "C4" in o.note and "C23" not in o.note
    o = run("cells_equal", dict(spec, compare="text"), ctx(r, scen))  # "yes " is not "Yes" without the flags
    assert o.passed is False and "C10" in o.note
    with pytest.raises(Exception):
        from computeruseworld.scoring.context import compare_flags
        compare_flags({"compare": "fuzzy"})


@pytest.mark.parametrize("code,ok", [
    ("[$$-409]#,##0.00", True), ('"$"#,##0.00', True), ("\\$#,##0.00;[RED]-\\$#,##0.00", True),
    ("$#,##0.00_);($#,##0.00)", True), ("[$US$-409]#,##0.00", True),
    ("[$HK$-C04]#,##0.00", False), ("A$#,##0.00", False), ("#,##0.00", False), ("$#,##0.0", False),
    ("$#,##0", False), ("General", False)])
def test_usd_two_decimals(code, ok):
    assert format_shows(code, currency="USD", decimals=2) is ok


def test_cell_format_on_a_column_by_its_header(tmp_path):
    r = Rec(tmp_path / "r")
    rows = [["Order", "Revenue"], [1, 10.5], [2, 3.25]]
    p = xlsx(tmp_path / "f.xlsx", rows, formats={"B2": "[$$-409]#,##0.00", "B3": "[$$-409]#,##0.00"})
    r.state.put_file(VM, p.read_bytes())
    spec = {"file": VM, "header": "Revenue", "currency": "USD", "decimals": 2}
    assert run("cell_format", spec, ctx(r, SCEN)).passed is True
    p = xlsx(tmp_path / "g.xlsx", rows, formats={"B2": "[$$-409]#,##0.00", "B3": "0.00"})
    r.state.put_file(VM, p.read_bytes())
    o = run("cell_format", spec, ctx(r, SCEN))
    assert o.passed is False and "B3" in o.note


def _with_chart(tmp_path, col="E", name="c.xlsx"):
    """The start file with a line chart of one column over I2:P20 (a two-cell anchor, as LibreOffice saves one)."""
    from openpyxl.chart import LineChart, Reference
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor

    shutil.copy(START, tmp_path / name)
    wb = openpyxl.load_workbook(tmp_path / name)
    ws = wb["Sheet1"]
    ch = LineChart()
    c = openpyxl.utils.column_index_from_string(col)
    ch.add_data(Reference(ws, min_col=c, min_row=1, max_row=36), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=36))
    ch.anchor = TwoCellAnchor(_from=AnchorMarker(col=8, row=1), to=AnchorMarker(col=15, row=19))
    ws.add_chart(ch)
    wb.save(tmp_path / name)
    return tmp_path / name








@pytest.mark.skipif(not __import__("pathlib").Path(__file__).resolve().parents[3].joinpath("var/envs/osworld-calc/bin/python").exists(), reason="needs the osworld-calc environment (SETUP.md section 3)")
def test_chart_through_osworlds_load_charts(tmp_path):
    r = Rec(tmp_path / "r")
    _put(r, GOLDS / "6_BoomerangSales_gt1.xlsx")
    spec = {"file": VM, "sheet": "Sheet1", "values": "Sheet1!$E$2:$E$36", "categories": "Sheet1!$A$2:$A$36",
            "type": "lineChart"}
    o = run("chart", spec, ctx(r, SCEN))
    assert o.passed is True, o.note
    o = run("chart", dict(spec, type="barChart"), ctx(r, SCEN))
    assert o.passed is False and "lineChart" in o.note
    o = run("chart", dict(spec, values="Sheet1!$F$2:$F$36"), ctx(r, SCEN))
    assert o.passed is False and "no chart" in o.note




