# the office ops on real VM (cuw disk): pro_single_1's start plus Writer, Impress and an OSWorld export
"""Opt in with CUW_OFFICE_VM=1 (boots one pool VM as owner b03 through src/vm/setup/session.py, about 2 minutes, and
removes it at the end). Checks what the throwaway container cannot: GNOME's window manager and gtk3 LibreOffice of the
OSWorld image. The scenario's oracle; errors that list nothing; copy_from and move read back in the snapshot; locate of a
cell, of the message bars (start-up bars, notify.py bar, by title), of cells covered by a terminal; Writer and
Impress ops on windows opened after setup (their stale origin corrected); e135df7c's HTML export against OSWorld's gold.
Loop 3 adds: every office tool run on a document behind another window leaves the window in front where it was (the
"front: never" of the notes); copy_from with transpose and several comma-separated ranges; and the office part of two
OSWorld multi_apps tasks (00fa164e, eb303e01) whose second file is opened through the world tool open_file
(desktop.open_file with the bridge's launch map), scored by the task's own OSWorld checker.
Results and screenshots go to var/cuw/b03/vm_loop3/.

 CUW_OFFICE_VM=1 $PY -m pytest../worlds/computeruseworld/tests/test_office_vm.py -q -p no:cacheprovider -s
"""
import json
import os
import sys
import time

import pytest

W = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = "var/cuw/b03/vm_loop3"
OSW = "harness/third_party/OSWorld"
OSW_PY = "var/envs/osworld-calc/bin/python"
MULTI = "var/cuw/osworld_files/multi_apps"
WORK = "var/cuw/b03/work"
pytestmark = pytest.mark.skipif(os.environ.get("CUW_OFFICE_VM") != "1", reason="real VM test: set CUW_OFFICE_VM=1")
log = []


def rec(name, ok, detail):
    log.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name, json.dumps(detail)[:400], flush=True)


def front(s):
    r = s.client.sh("DISPLAY=:0 xdotool getactivewindow getwindowname")
    return (r.get("output") or "").strip()


def osworld_score(func, result, gold, **opts):
    import subprocess
    code = ("import json,sys,logging; logging.disable(50); from desktop_env.evaluators import metrics; "
            "print(json.dumps({'score': float(getattr(metrics, sys.argv[1])(sys.argv[2], sys.argv[3], "
            "**json.loads(sys.argv[4])))}))")
    p = subprocess.run([OSW_PY, "-s", "-B", "-c", code, func, result, gold, json.dumps(opts)], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, cwd=OSW,
                       env=dict(os.environ, PYTHONNOUSERSITE="1", TMPDIR="var/tmp"))
    lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
    return json.loads(lines[-1])["score"] if lines else p.stderr[-600:]


def loop3(s):
    """Sections 7 to 9."""
    from computeruseworld.apps.registry import open_file_launch
    calc, wdoc, idoc = "BoomerangSales.xlsx", "Sample_Statutory_Declaration.docx", "69_4.pptx"
    # 7. front: a terminal in front; every office tool on a document behind it; the terminal stays in front
    s.client.launch(["gnome-terminal", "--geometry=80x24+200+200"])
    time.sleep(3)
    f0 = front(s)
    calls = [
        ("calc.write_range", {"document": calc, "sheet": "Totals", "top_left": "J1", "tsv": "a\tb\n1\t2"}),
        ("calc.write_range", {"document": calc, "sheet": "Totals", "top_left": "J5", "copy_from": "J1:K2",
                              "transpose": True}),
        ("calc.sort_range", {"document": calc, "sheet": "Totals", "range": "J5:K6", "key_column": "K",
                             "order": "descending", "has_header": False}),
        ("calc.format_range", {"document": calc, "sheet": "Totals", "range": "J1, K2, J5:K6", "bold": True}),
        ("calc.edit_rows_columns", {"document": calc, "sheet": "Totals", "action": "resize", "target": "J",
                                    "size_cm": 3}),
        ("calc.manage_sheet", {"document": calc, "action": "add", "new_name": "Scratch"}),
        ("calc.set_view", {"document": calc, "sheet": "Scratch", "zoom": 90}),
        ("calc.insert_chart", {"document": calc, "sheet": "Totals", "data_range": "J1:K2", "chart_type": "column",
                               "anchor_cell": "M2", "title": "Front check"}),
        ("calc.edit_chart", {"document": calc, "sheet": "Totals", "chart": "Front check", "chart_type": "bar"}),
        ("calc.insert_pivot_table", {"document": calc, "source_sheet": "Sheet1", "source_range": "A1:G36",
                                     "rows": ["Product"], "values": ["Revenue"], "target_sheet": "Pivot2"}),
        ("calc.save", {"document": calc}),
        ("writer.replace_text", {"document": wdoc, "find": "budget review", "replace": "budget check"}),
        ("writer.write_text", {"document": wdoc, "where": "end_of_document", "text": "Front check."}),
        ("writer.format_text", {"document": wdoc, "scope": "matches", "text": "Front check", "italic": True}),
        ("writer.format_paragraph", {"document": wdoc, "scope": "paragraphs", "paragraph": "Front check",
                                     "alignment": "center"}),
        ("writer.insert_table", {"document": wdoc, "where": "end_of_document", "tsv": "x\ty\n1\t2"}),
        ("writer.insert_image", {"document": wdoc, "where": "end_of_document",
                                 "file": "/home/user/.cuw/front.png"}),
        ("writer.set_page", {"document": wdoc, "page_numbers": "footer_center"}),
        ("writer.save", {"document": wdoc}),
        ("impress.write_text", {"document": idoc, "slide": 1, "object": "notes", "text": "Front check"}),
        ("impress.format_text", {"document": idoc, "slides": "1", "object": "title", "bold": True}),
        ("impress.edit_slides", {"document": idoc, "action": "add", "layout": "blank"}),
        ("impress.format_slide", {"document": idoc, "slides": "2", "transition": "fade"}),
        ("impress.insert_object", {"document": idoc, "slide": 2, "kind": "text_box", "text": "Front"}),
        ("impress.arrange_object", {"document": idoc, "slide": 2, "object": "Front", "position": "top"}),
        ("impress.save", {"document": idoc}),
    ]
    from PIL import Image
    Image.new("RGB", (40, 30), (200, 30, 30)).save(OUT + "/front.png")
    s.client.upload(OUT + "/front.png", "/home/user/.cuw/front.png")
    bad = []
    for op, args in calls:
        r = s.op(op, args)
        f = front(s)
        if not r.get("ok") or f != f0:
            bad.append((op, r.get("ok"), (r.get("error") or {}).get("message"), f))
    rec("front: %d office tools on documents behind a terminal, the terminal stays in front (%r)" % (len(calls), f0),
        f0 and not bad, bad)
    open(OUT + "/front.png", "wb").write(s.client.screenshot())
    s.client.sh("DISPLAY=:0 wmctrl -c Terminal || true; pkill -f gnome-terminal-server || true")
    time.sleep(1)
    # 8. transpose and several ranges read back in calc.snapshot (on the VM's gtk3 LibreOffice)
    sn = s.snapshot("calc", {"document": calc}).get("snapshot") or {}
    tot = {c: v.get("d") for sh in sn.get("sheets", []) if sh.get("name") == "Totals" for c, v in sh["cells"].items()}
    fmt = {c: v.get("fmt", {}) for sh in sn.get("sheets", []) if sh.get("name") == "Totals"
           for c, v in sh["cells"].items()}
    rec("transpose J1:K2 to J5:K6 (sorted by K descending), comma ranges bold",
        [tot.get(c) for c in ("J5", "K5", "J6", "K6")] == ["b", "2", "a", "1"] and fmt.get("K2", {}).get("bold"),
        {c: (tot.get(c), fmt.get(c)) for c in ("J1", "K2", "J5", "K5", "J6", "K6")})
    # 9. multi_apps office parts through open_file
    launch = open_file_launch(["calc", "writer", "impress"])
    t1 = MULTI + "/00fa164e-2612-4439-992e-157d019a8436"
    s.client.sh("mkdir -p /home/user/Documents/awesome-desktop")
    s.client.upload(t1 + "/awe_desk_env.docx", "/home/user/Documents/awesome-desktop/awe_desk_env.docx")
    s.client.upload(t1 + "/results.xlsx", "/home/user/Documents/awesome-desktop/expe-results.xlsx")
    s.client.launch(["libreoffice", "/home/user/Documents/awesome-desktop/awe_desk_env.docx"])
    time.sleep(6)
    # the open_file tool as the bridge sends it: the scenario's launch map added (registry.bridge_args)
    r = s.op("desktop.open_file", {"path": "/home/user/Documents/awesome-desktop/expe-results.xlsx", "launch": launch})
    time.sleep(2)
    f = front(s)
    rec("open_file expe-results.xlsx: opens in Calc and comes to the front", r.get("ok") and "expe-results" in f,
        {"reply": r.get("receipt") or r.get("error"), "front": f})
    open(OUT + "/open_file_xlsx.png", "wb").write(s.client.screenshot())
    tsv = ("model\tos\tcalc\timpress\twriter\tvlc\tgimp\tchrome\tthunderbird\tvscode\tmulti\tavg\n"
           "Gpt-4\t0.3333\t0.0000\t0.0910\t0.0476\t0.1507\t0.0625\t0.3636\t0.1333\t0.4545\t0.2143\t0.1557")
    reps = s.run([{"tool": "writer_insert_table", "args": {"document": "awe_desk_env.docx", "where": "after_paragraph",
                                                            "anchor": "5.2 Main Results", "tsv": tsv}},
                  {"tool": "writer_save", "args": {"document": "awe_desk_env.docx"}}])
    out = OUT + "/awe_desk_env.docx"
    open(out, "wb").write(s.capture("/home/user/Documents/awesome-desktop/awe_desk_env.docx"))
    sc = osworld_score("compare_docx_tables", out, t1 + "/awe_desk_env_gt.docx")
    rec("00fa164e office part on the VM (open_file, then writer_insert_table): compare_docx_tables",
        all(x.get("ok") for x in reps) and sc == 1.0, {"score": sc, "replies": [x.get("error") for x in reps]})
    t2 = MULTI + "/eb303e01-261e-4972-8c07-c9b4e7a4922a"
    lec = "lecture1-2021-with-ink.pptx"
    s.client.upload(t2 + "/" + lec, "/home/user/Desktop/" + lec)
    s.client.upload(t2 + "/notes.docx", "/home/user/Desktop/notes.docx")
    s.client.launch(["libreoffice", "/home/user/Desktop/" + lec])
    time.sleep(7)
    r = s.op("desktop.open_file", {"path": "/home/user/Desktop/notes.docx", "launch": launch})
    time.sleep(2)
    f = front(s)
    rec("open_file notes.docx: opens in Writer and comes to the front", r.get("ok") and "notes" in f,
        {"reply": r.get("receipt") or r.get("error"), "front": f})
    para = "Lecture slides DO NOT contain everything that is said in class, but you are still responsible for this content"
    keep = "So, make sure you bring yourself up-to-date if you miss a class"
    calls = [{"tool": "impress_write_text", "args": {"document": lec, "slide": n, "object": "notes", "text": t}}
             for n, t in ((1, "Lecture 1"), (2, para + ".\n" + keep), (3, para + "\n" + keep),
                          (6, "moderate illness, conflicts with other courses, travel, extracurricular obligations, "
                              "job interviews, etc."))]
    reps = s.run(calls + [{"tool": "impress_save", "args": {"document": lec}}])
    out = OUT + "/" + lec
    open(out, "wb").write(s.capture("/home/user/Desktop/" + lec))
    sc = osworld_score("compare_pptx_files", out, t2 + "/lecture1-2021-with-ink_Gold.pptx")
    rec("eb303e01 office part on the VM (open_file notes.docx, then impress_write_text notes): compare_pptx_files",
        all(x.get("ok") for x in reps) and sc == 1.0, {"score": sc, "replies": [x.get("error") for x in reps]})


def run_all():
    sys.path.insert(0, W + "/src/vm/setup")
    import yaml
    from session import VMSession
    os.makedirs(OUT, exist_ok=True)
    sc = yaml.safe_load(open(W + "/config/scenarios/pro_single_1.yaml"))
    with VMSession(slot=None, owner="b03") as s:
        rep = s.reset_scenario("pro_single_1")
        print("slot", s.slot, "setup", rep.get("s"), flush=True)
        ping = s.op("calc.ping", {})
        rec("calc.ping", ping.get("ok"), ping.get("receipt", {}).get("lo_version"))
        doc = "BoomerangSales.xlsx"
        # 1. the scenario's oracle, all stages
        calls = [c for st in sc["stages"] for c in st["oracle"]]
        reps = s.run(calls)
        rec("pro_single_1 oracle (%d calls)" % len(calls), all(r.get("ok") for r in reps),
            [(r["tool"], r.get("ok"), (r.get("receipt") or {}).get("summary") or r.get("error")) for r in reps])
        # 2. errors name only what was asked for
        r = s.op("calc.write_range", {"document": doc, "sheet": "Shet1", "top_left": "A1", "tsv": "x"})
        msg = (r.get("error") or {}).get("message", "")
        rec("wrong sheet error lists nothing", not r.get("ok") and "Retail" not in msg and "Totals" not in msg, msg)
        r = s.op("calc.write_range", {"document": "nope.xlsx", "sheet": "Sheet1", "top_left": "A1", "tsv": "x"})
        msg = (r.get("error") or {}).get("message", "")
        rec("wrong document error lists nothing", not r.get("ok") and "Boomerang" not in msg, msg)
        r = s.op("calc.write_range", {"document": doc, "sheet": "Totals", "top_left": "H1", "tsv": "=1/0"})
        rec("an error result is not reported to the agent", r.get("ok") and "#DIV" not in json.dumps(r.get("receipt")),
            r.get("receipt"))
        # 3. copy_from and move on the VM
        r = s.op("calc.write_range", {"document": doc, "sheet": "Retail Price", "top_left": "K1",
                                      "copy_from": "Sheet1!A1:B5", "values_only": True})
        rec("copy_from values_only", r.get("ok"), r.get("receipt") or r.get("error"))
        r = s.op("calc.edit_rows_columns", {"document": doc, "sheet": "Retail Price", "action": "move", "target": "L",
                                            "before": "K"})
        rec("move a column", r.get("ok"), r.get("receipt") or r.get("error"))
        snap = s.snapshot("calc", {"document": doc}).get("snapshot") or {}
        tot = [sh for sh in snap.get("sheets", []) if sh.get("name") == "Retail Price"]
        cells = tot[0]["cells"] if tot else {}
        rec("copy then move, read back in calc.snapshot",
            cells.get("K1", {}).get("d") == "Web Site" and cells.get("L1", {}).get("d") == "Date Time",
            {k: cells.get(k, {}).get("d") for k in ("K1", "L1", "K2", "L2")})
        # 4. locate: a cell, then the message bar, then a cell under another window
        s.op("calc.set_view", {"document": doc, "sheet": "Sheet1", "go_to": "A1"})
        loc = s.op("calc.locate", {"document": doc, "anchor": {"cell": "B3", "sheet": "Sheet1"}})
        rec("calc.locate B3", (loc.get("receipt") or {}).get("visible"), loc.get("receipt"))
        nb = s.op("calc.locate", {"document": doc, "anchor": {"infobar": True}})
        rec("the two start-up bars (Get involved, Donate) are found", (nb.get("receipt") or {}).get("bars") == 2,
            nb.get("receipt"))
        s.client.upload(W + "/src/vm/notify.py", "/home/user/.cuw/notify.py")
        r = s.client.sh("cd /home/user/.cuw && DISPLAY=:0 python3 notify.py show --backend infobar --doc %s "
                        "--title 'Sales team' --body 'Could you rename the sheet?'" % doc)
        rec("notify.py infobar shown", '"ok": true' in (r.get("output") or ""), r.get("output"))
        time.sleep(1.5)
        ib = s.op("calc.locate", {"document": doc, "anchor": {"infobar": "last"}})
        rec("calc.locate newest bar", (ib.get("receipt") or {}).get("visible"), ib.get("receipt"))
        open(OUT + "/infobar.png", "wb").write(s.client.screenshot())
        ib2 = s.op("calc.locate", {"document": doc, "anchor": {"infobar": "Sales team"}})
        rec("calc.locate infobar by title", (ib2.get("receipt") or {}).get("visible"), ib2.get("receipt"))
        s.client.sh("cd /home/user/.cuw && DISPLAY=:0 python3 notify.py close --backend infobar --doc %s --remove" % doc)
        # covered: a terminal over Calc
        s.client.launch(["gnome-terminal", "--geometry=80x24+600+300"])
        time.sleep(3)
        wl = s.client.sh("DISPLAY=:0 wmctrl -lG")
        print(wl.get("output"), flush=True)
        open(OUT + "/covered.png", "wb").write(s.client.screenshot())
        res = {}
        for cell in ("A1", "B3", "D10", "F15", "H20", "J25", "L12", "N18", "E22"):
            r = s.op("calc.locate", {"document": doc, "anchor": {"cell": cell, "sheet": "Sheet1"}})
            rc = r.get("receipt") or {}
            res[cell] = (rc.get("visible"), rc.get("reason"), rc.get("covered_by"), rc.get("aim"))
        rec("some cells covered by the terminal, others visible",
            any(v[1] == "covered" for v in res.values()) and any(v[0] for v in res.values()), res)
        s.client.sh("DISPLAY=:0 wmctrl -c Terminal || true; pkill -f gnome-terminal-server || true")
        time.sleep(1)
        # 5. Writer and Impress on the VM
        for fn in ("Sample_Statutory_Declaration.docx", "69_4.pptx"):
            s.client.upload(os.path.join(WORK, fn), "/home/user/" + fn)
            s.client.launch(["libreoffice", "/home/user/" + fn])
            time.sleep(6)
        p = s.op("writer.ping", {})
        rec("writer.ping lists documents", p.get("ok"), (p.get("receipt") or {}).get("documents"))
        r = s.op("writer.format_text", {"document": "Sample_Statutory_Declaration.docx", "scope": "document",
                                        "bold": True})
        rec("writer.format_text behind other windows", r.get("ok"), r.get("receipt") or r.get("error"))
        r = s.op("writer.write_text", {"document": "Sample_Statutory_Declaration.docx", "where": "start_of_document",
                                       "text": "Quarterly budget review"})
        rec("writer.write_text behind other windows", r.get("ok"), r.get("receipt") or r.get("error"))
        s.client.activate_window("Sample_Statutory_Declaration.docx - LibreOffice Writer")
        time.sleep(1.5)
        r = s.op("writer.locate", {"document": "Sample_Statutory_Declaration.docx", "anchor": {"text": "budget review"}})
        rec("writer.locate in front (window opened after setup: origin fixed)", (r.get("receipt") or {}).get("visible"), r.get("receipt") or r.get("error"))
        open(OUT + "/writer.png", "wb").write(s.client.screenshot())
        r = s.op("impress.format_slide", {"document": "69_4.pptx", "slides": "1", "background_color": "Light Blue 3"})
        rec("impress.format_slide", r.get("ok"), r.get("receipt") or r.get("error"))
        s.client.activate_window("69_4.pptx - LibreOffice Impress")
        time.sleep(1.5)
        r = s.op("impress.locate", {"document": "69_4.pptx", "anchor": {"slide": 1, "object": "title"}})
        rec("impress.locate title", (r.get("receipt") or {}).get("visible"), r.get("receipt") or r.get("error"))
        open(OUT + "/impress.png", "wb").write(s.client.screenshot())
        r = s.op("impress.save", {"document": "69_4.pptx"})
        rec("impress.save", r.get("ok"), r.get("receipt") or r.get("error"))
        r = s.op("writer.save", {"document": "Sample_Statutory_Declaration.docx", "save_as": "decl.pdf", "format": "pdf"})
        rec("writer.save pdf copy", r.get("ok"), r.get("receipt") or r.get("error"))
        sn = s.snapshot("impress", {"document": "69_4.pptx"}).get("snapshot") or {}
        rec("impress.snapshot", bool(sn.get("slides")), {"slides": len(sn.get("slides", [])),
                                                          "bg1": (sn.get("slides") or [{}])[0].get("background")})
        # 6. e135df7c's Calc part: Save As HTML on the VM, OSWorld's compare_htmls against the gold
        tid = "e135df7c-7687-4ac0-a5f0-76b74438b53e"
        base = "annual-enterprise-survey-2021-financial-year-provisional"
        src = "var/cuw/osworld_files/%s/%s.xlsx" % (tid, base)
        s.client.upload(src, "/home/user/Desktop/%s.xlsx" % base)
        s.client.launch(["libreoffice", "/home/user/Desktop/%s.xlsx" % base])
        time.sleep(7)
        r = s.op("calc.save", {"document": base + ".xlsx", "format": "html"})
        rec("calc.save html on the VM", r.get("ok"), r.get("receipt") or r.get("error"))
        res = OUT + "/%s.html" % base
        open(res, "wb").write(s.capture("/home/user/Desktop/%s.html" % base))
        import subprocess
        code = ("import json,sys,logging; logging.disable(50); from desktop_env.evaluators.metrics import compare_htmls; "
                "print(json.dumps({'score': float(compare_htmls(sys.argv[1], sys.argv[2], ignore_sdnum=True))}))")
        p = subprocess.run(["var/envs/osworld-calc/bin/python", "-s", "-B", "-c", code,
                            res, "var/cuw/osworld_files/%s/%s_gold.html" % (tid, base)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                           cwd="harness/third_party/OSWorld",
                           env=dict(os.environ, PYTHONNOUSERSITE="1", TMPDIR="var/tmp"))
        rec("e135df7c compare_htmls (ignore_sdnum) on the VM's export", '"score": 1.0' in p.stdout,
            p.stdout.strip() or p.stderr[-400:])
        loop3(s)
    json.dump(log, open(OUT + "/results.json", "w"), indent=1, ensure_ascii=False)
    return log


def test_office_ops_on_the_real_vm():
    res = run_all()
    bad = [x for x in res if not x["ok"]]
    assert not bad, json.dumps(bad, ensure_ascii=False)[:3000]
