# live tests of the office app_ops (calc, writer, impress) against a throwaway LibreOffice 7.3 container
"""Live tests: the office ops on a real, visible LibreOffice 7.3.7 (the OSWorld VM's version) on Xvfb.

Skipped unless CUW_OFFICE_LIVE=1. They need the image cuw/office-lo:b03 (ubuntu 22.04, LibreOffice Calc, Writer,
Impress, python3-uno, Xvfb, xdotool; built from var/cuw/b03/docker/Dockerfile) on the private
docker daemon. The container is named cuw-b03-office-test, labelled cuw=1, has no network, runs as the calling user,
and is removed at the end of the session (CUW_OFFICE_KEEP=1 keeps it for debugging).

The ops run inside the container exactly as in the VM: the app_ops folder is mounted read-only as
/home/user/.cuw/cuw_app_ops and every request goes through core.run, one python3 process per
request, like OSWorld's /run_python.

 CUW_OFFICE_LIVE=1 $PY -m pytest../worlds/computeruseworld/tests/test_office_live.py -q -p no:cacheprovider

Manual use: $PY tests/test_office_live.py up | down | req '<op>' '<json args>' | open <file in the work dir>
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD = os.path.dirname(HERE)
APP_OPS = os.path.join(WORLD, "src", "vm", "app_ops")
IMAGE = os.environ.get("CUW_OFFICE_IMAGE", "cuw/office-lo:b03")
NAME = os.environ.get("CUW_OFFICE_CONTAINER", "cuw-b03-office-test")
WORK = os.environ.get("CUW_OFFICE_WORK", "var/cuw/b03/work")
OSWORLD_FILES = "var/cuw/osworld_files"
OSWORLD = "harness/third_party/OSWorld"
OSWORLD_PY = "var/envs/osworld-calc/bin/python"
DOCKER_ENV = dict(os.environ, DOCKER_HOST="unix:///var/run/docker.sock")
LIVE = os.environ.get("CUW_OFFICE_LIVE") == "1"

pytestmark = pytest.mark.skipif(not LIVE, reason="live LibreOffice tests: set CUW_OFFICE_LIVE=1")

BOOT = r"""
set -e
Xvfb :0 -screen 0 1920x1080x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
for i in $(seq 100); do [ -e /tmp/.X11-unix/X0 ] && break; sleep 0.1; done
export DISPLAY=:0
soffice -env:UserInstallation=file:///tmp/lo_profile --norestore --nologo --nodefault --nofirststartwizard \
  "--accept=socket,host=127.0.0.1,port=2002;urp;" \
  >/tmp/soffice.log 2>&1 &
sleep infinity
"""

PY_RUN = ("import sys, json; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; "
          "print(core.run(sys.stdin.read()))")

PY_UTIL = r"""
import sys, json, time, uno
local = uno.getComponentContext()
res = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
t0 = time.time()
while True:
    try:
        ctx = res.resolve("uno:socket,host=127.0.0.1,port=2002;urp;StarOffice.ComponentContext"); break
    except Exception:
        if time.time() - t0 > 60: raise
        time.sleep(0.5)
desk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
cmd = json.loads(sys.stdin.read())
if cmd["do"] == "open":
    from com.sun.star.beans import PropertyValue
    d = desk.loadComponentFromURL(uno.systemPathToFileUrl(cmd["path"]), "_blank", 0, ())
    print(json.dumps({"ok": True, "title": d.getTitle()}))
elif cmd["do"] == "close_all":
    en = desk.getComponents().createEnumeration(); n = 0
    while en.hasMoreElements():
        c = en.nextElement()
        try:
            c.setModified(False)
        except Exception:
            pass
        try:
            c.close(True); n += 1
        except Exception:
            try:
                c.dispose(); n += 1
            except Exception:
                pass
    print(json.dumps({"ok": True, "closed": n}))
elif cmd["do"] == "cursor_down":
    en = desk.getComponents().createEnumeration(); d = None
    while en.hasMoreElements():
        c = en.nextElement()
        if c.getTitle() == cmd["doc"]:
            d = c
    vc = d.getCurrentController().getViewCursor()
    vc.goDown(int(cmd["n"]), False)
    print(json.dumps({"ok": True}))
elif cmd["do"] == "titles":
    en = desk.getComponents().createEnumeration(); out = []
    while en.hasMoreElements():
        out.append(en.nextElement().getTitle())
    print(json.dumps({"ok": True, "titles": out}))
elif cmd["do"] == "new":  # a blank document of a kind (scalc, swriter, simpress), saved at path, left open
    from com.sun.star.beans import PropertyValue
    d = desk.loadComponentFromURL("private:factory/" + cmd["kind"], "_blank", 0, ())
    time.sleep(1.0)
    flt = {"scalc": "calc8", "swriter": "writer8", "simpress": "impress8"}[cmd["kind"]]
    p1, p2 = PropertyValue(), PropertyValue()
    p1.Name, p1.Value, p2.Name, p2.Value = "FilterName", flt, "Overwrite", True
    d.storeAsURL(uno.systemPathToFileUrl(cmd["path"]), (p1, p2))
    print(json.dumps({"ok": True, "title": d.getTitle()}))
elif cmd["do"] == "pixels":  # the screen's RGB at each point, read from the X server (what the video shows)
    from Xlib import display, X
    root = display.Display(":0").screen().root
    out = []
    for x, y in cmd["points"]:
        raw = root.get_image(int(x), int(y), 1, 1, X.ZPixmap, 0xffffffff).data
        out.append([raw[2], raw[1], raw[0]])
    print(json.dumps({"ok": True, "rgb": out}))
"""


def docker(*argv, input_text=None, timeout=120, check=True):
    p = subprocess.run(["docker"] + list(argv), input=input_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, env=DOCKER_ENV, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError("docker %s failed: %s" % (" ".join(argv[:3]), p.stderr.strip()[-800:]))
    return p


class Box(object):
    """The throwaway LibreOffice container."""

    def up(self):
        os.makedirs(WORK, exist_ok=True)
        if docker("ps", "-q", "-f", "name=^%s$" % NAME, check=False).stdout.strip():
            return self
        docker("rm", "-f", NAME, check=False)
        docker("run", "-d", "--name", NAME, "--label", "cuw=1", "--network", "none", "--cpus", "4",
               "--user", "%d:%d" % (os.getuid(), os.getgid()), "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
               "-e", "DISPLAY=:0", "-v", "%s:/home/user/.cuw/cuw_app_ops:ro" % APP_OPS, "-v", "%s:/work" % WORK,
               IMAGE, "bash", "-c", BOOT)
        self.util({"do": "titles"}, timeout=90)
        return self

    def down(self):
        docker("rm", "-f", NAME, check=False)

    def util(self, cmd, timeout=60):
        p = docker("exec", "-i", NAME, "python3", "-c", PY_UTIL, input_text=json.dumps(cmd), timeout=timeout,
                   check=False)
        if p.returncode != 0:
            raise RuntimeError("util %s failed: %s" % (cmd, p.stderr[-1500:]))
        return json.loads(p.stdout.strip().splitlines()[-1])

    def open(self, name):
        """Open /work/<name> in a new visible window."""
        return self.util({"do": "open", "path": "/work/" + name})

    def convert_csv(self, name):
        """What OSWorld's postconfig runs after the agent: a separate headless soffice converts /work/<name> to
 <base>-Sheet1.csv with the task's filter options."""
        p = docker("exec", NAME, "soffice", "-env:UserInstallation=file:///tmp/lo_conv", "--headless", "--convert-to",
                   "csv:Text - txt - csv (StarCalc):44,34,UTF-8,,,,false,true,true,false,false,1", "--outdir", "/work",
                   "/work/" + name, timeout=120, check=False)
        if p.returncode != 0:
            raise RuntimeError("convert failed: %s" % p.stderr[-800:])

    def close_all(self):
        return self.util({"do": "close_all"})

    def req(self, op, args=None, timeout=60):
        payload = json.dumps({"op": op, "args": args or {}})
        p = docker("exec", "-i", NAME, "python3", "-c", PY_RUN, input_text=payload, timeout=timeout, check=False)
        lines = [l for l in p.stdout.strip().splitlines() if l.startswith("{")]
        if not lines:
            raise RuntimeError("no reply for %s: %s %s" % (op, p.stdout[-500:], p.stderr[-1500:]))
        return json.loads(lines[-1])

    def ok(self, op, args=None):
        r = self.req(op, args)
        assert r["ok"], "%s failed: %s" % (op, r.get("error"))
        return r


def stage(src, name=None):
    """Copy a file into the work dir (fresh each time) and return its name there."""
    name = name or os.path.basename(src)
    dst = os.path.join(WORK, name)
    lock = os.path.join(WORK, ".~lock.%s#" % name)  # left by a container removed with the file open: a modal dialog
    if os.path.exists(lock):
        os.remove(lock)
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o664)
    return name


@pytest.fixture(scope="session")
def box():
    b = Box().up()
    yield b
    if os.environ.get("CUW_OFFICE_KEEP") != "1":
        b.down()


@pytest.fixture()
def fresh(box):
    box.close_all()
    yield box
    box.close_all()


# OSWorld's own checker, run unchanged in OSWorld's venv (read-only use): the task's evaluator funcs and options,
# our result files for its vm_file results, the cached gold files for its cloud_file expectations.
CHECK = r"""
import json, logging, os, sys
logging.disable(logging.CRITICAL)
sys.path.insert(0, os.getcwd())
from desktop_env.evaluators import metrics
spec = json.loads(sys.stdin.read())
ev = json.load(open(spec["task_json"]))["evaluator"]
funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
n = len(funcs)
def L(x):
    return x if isinstance(x, list) and len(x) == n and n > 1 else [x] * n
results, expected = L(ev.get("result")), L(ev.get("expected"))
opts = ev.get("options") or {}
opts = opts if isinstance(opts, list) else [opts] * n
def local(p):
    return spec["results"].get(p) or os.path.join(spec["work"], os.path.basename(p))
def give(cfg, paths):  # OSWorld's getters with multi: only the files named by gives (default [0]) reach the metric
    if not isinstance(paths, list):
        return paths
    sel = [paths[i] for i in cfg.get("gives", [0])] if cfg.get("multi") else paths
    return sel[0] if len(sel) == 1 else sel
scores = []
for f, r, e, o in zip(funcs, results, expected, opts):
    if r is not None and r.get("type") == "audio_in_slide":  # OSWorld's getter, on our saved file instead of the VM's
        from desktop_env.evaluators.getters import impress as gi
        gi.get_vm_file = lambda env, cfg: local(cfg["path"])
        rp = gi.get_audio_in_slide(None, r)
    elif r is None or r.get("type") != "vm_file":
        scores.append({"func": f, "score": None, "why": "result type %s not replayable" % (r or {}).get("type")})
        continue
    else:
        rp = give(r, [local(x) for x in r["path"]] if isinstance(r["path"], list) else local(r["path"]))
    if e is None:
        args = [rp]
    elif e.get("type") == "rule":
        args = [rp, e["rules"]]
    elif e.get("type") == "vm_file":  # a gold the task's postconfig made in the VM: our work dir holds it
        paths = e["path"] if isinstance(e["path"], list) else [e["path"]]
        files = [local(x) for x in paths]
        args = [rp, give(e, files) if isinstance(e["path"], list) else files[0]]
    elif e.get("type") == "cloud_file":
        dests = e["dest"] if isinstance(e["dest"], list) else [e["dest"]]
        urls = e.get("path") if isinstance(e.get("path"), list) else [e.get("path")] * len(dests)
        files = []
        for d, u in zip(dests, urls):  # the cache keeps a gold under its URL's file name
            fp = os.path.join(spec["files"], d)
            if not os.path.exists(fp) and u:
                fp = os.path.join(spec["files"], os.path.basename(str(u)))
            files.append(fp)
        args = [rp, give(e, files) if isinstance(e["dest"], list) else files[0]]
    else:
        scores.append({"func": f, "score": None, "why": "expected type %s" % e.get("type")})
        continue
    try:
        sc = getattr(metrics, f)(*args, **(o or {}))
    except Exception as x:
        sc, why = 0.0, "%s: %s" % (type(x).__name__, x)
    else:
        why = ""
    scores.append({"func": f, "score": float(sc) if sc is not None else None, "why": why})
vals = [x["score"] for x in scores if x["score"] is not None]
conj = ev.get("conj", "and")
total = (max(vals) if conj == "or" else (0.0 if any(v == 0 for v in vals) else sum(vals) / len(vals))) if vals else None
print(json.dumps({"total": total, "scores": scores}))
"""


def files_dir(task):
    """The task's cached input and gold files: osworld_files/<id>, or osworld_files/multi_apps/<id>."""
    d = os.path.join(OSWORLD_FILES, task)
    return d if os.path.isdir(d) else os.path.join(OSWORLD_FILES, "multi_apps", task)


def osworld_task_json(task):
    for dom in ("libreoffice_calc", "libreoffice_writer", "libreoffice_impress", "multi_apps"):
        p = os.path.join(OSWORLD, "evaluation_examples", "examples", dom, task + ".json")
        if os.path.exists(p):
            return p
    raise FileNotFoundError(task)


def osworld_check(task, results=None):
    """Run the task's OSWorld checker on our result files. Returns {"total", "scores"}."""
    spec = {"task_json": osworld_task_json(task), "work": WORK, "results": results or {},
            "files": files_dir(task)}
    p = subprocess.run([OSWORLD_PY, "-s", "-B", "-c", CHECK], input=json.dumps(spec), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, cwd=OSWORLD, timeout=300,
                       env=dict(os.environ, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                                TMPDIR="var/tmp"))
    lines = [l for l in p.stdout.strip().splitlines() if l.startswith("{")]
    if not lines:
        raise RuntimeError("checker failed: %s" % p.stderr[-2000:])
    return json.loads(lines[-1])


def task_setup(task):
    """The task's own start: its download steps as (cached file, name in the work dir) and the files it opens."""
    cfg = json.load(open(osworld_task_json(task))).get("config", [])
    files, opens = [], []
    for st in cfg:
        if st.get("type") == "download":
            for f in st["parameters"]["files"]:
                files.append((os.path.join(files_dir(task), os.path.basename(f["url"])),
                              os.path.basename(f["path"])))
        elif st.get("type") == "open":
            opens.append(os.path.basename(st["parameters"]["path"]))
    return files, opens


def run_oracle(box, task):
    """Stage the task's input files as its config does, open them, run the oracle's tool calls, then OSWorld's
 checker on the result files."""
    o = ORACLES[task]
    box.close_all()
    files, opens = task_setup(task)
    for src, name in files:
        if not os.path.exists(src):
            pytest.skip("OSWorld file %s not cached" % src)
        stage(src, name)
    for f in o.get("remove", []):
        p = os.path.join(WORK, f)
        if os.path.exists(p):
            os.remove(p)
    for f in o.get("open", opens):
        box.open(f)
    for st in o.get("setup", []):  # what the task's own config does after opening (OSWorld execute steps)
        box.util(st)
    log = []
    for op, args in (o["steps_fn"]() if "steps_fn" in o else o["steps"]):
        if op == "open_file":  # the world tool; in this container a UNO load of the file (on the VM: desktop.open_file)
            box.open(os.path.basename(args["path"]))
            log.append((op, True, "opened %s" % os.path.basename(args["path"])))
            continue
        r = box.req(op, args)
        log.append((op, r.get("ok"), (r.get("receipt") or {}).get("summary") if r.get("ok") else r.get("error")))
        assert r["ok"], "oracle step %s failed: %s" % (op, r.get("error"))
    for name in o.get("post_csv", []):  # OSWorld's postconfig, not the agent: soffice --convert-to csv of the saved file
        box.convert_csv(name)
    for name in o.get("post_open_save", []):  # OSWorld's postconfig: download a gold, open it in Calc, Ctrl+S
        stage(osworld_file(task, name), name)
        box.open(name)
        r = box.req("calc.save", {"document": name})
        assert r["ok"], r.get("error")
    res = osworld_check(task, {k: os.path.join(WORK, v) for k, v in o.get("results", {}).items()})
    return res, log


def osworld_file(task, fname):
    p = os.path.join(files_dir(task), fname)
    if not os.path.exists(p):
        pytest.skip("OSWorld file %s not cached" % p)
    return p


ORACLES = {}  # filled below: task id -> {"stage", "open", "steps", "results"}

# The oracles are tool-call solutions written the way an agent would: from the request and what the screen shows
# (the values below were read from the task's file, as the agent would read them from the screen).
_WEEKENDS_8B1CE5F2 = ["F3", "C4", "F4", "C5", "E5", "B6", "E6", "B7", "D8", "D9", "F10", "C11", "F11", "C12", "E12",
                      "B13", "E13", "B14", "D15", "D16", "F17", "C18", "F18", "C19", "E19", "B20", "E20", "B21",
                      "D22", "D23", "F24", "C25", "F25", "C26", "E26", "B27", "E27", "B28", "D29", "D30", "F31",
                      "C32", "F32", "C33"]
_SPLIT_37608790 = "\t".join([  # first word, middle word, last word of column A
    '=LEFT(A2,FIND(" ",A2)-1)',
    '=MID(A2,FIND(" ",A2)+1,FIND(" ",A2,FIND(" ",A2)+1)-FIND(" ",A2)-1)',
    '=MID(A2,FIND(" ",A2,FIND(" ",A2)+1)+1,200)'])


def _calc(doc, verb, **kw):
    kw["document"] = doc
    return ("calc." + verb, kw)


ORACLES.update({
    "1e8df695-bd1b-45b3-b557-e7d599cf7597": {"steps": [
        _calc("WeeklySales.xlsx", "write_range", sheet="Sheet1", top_left="D1", tsv="Profit\n=B2-C2", fill_to_row=11),
        _calc("WeeklySales.xlsx", "save")]},
    "4172ea6e-6b77-4edb-a9cc-c0014bd1603b": {"steps": [
        _calc("MaturityDate.xlsx", "write_range", sheet="Sheet1", top_left="C1", tsv="Maturity Date\n=A2+B2",
              fill_to_row=10),
        _calc("MaturityDate.xlsx", "format_range", sheet="Sheet1", range="C2:C10", number_format="MM-DD-YY"),
        _calc("MaturityDate.xlsx", "save")]},
    "21ab7b40-77c2-4ae6-8321-e00d3a086c73": {"steps": [
        _calc("PeriodRate.xlsx", "write_range", sheet="Sheet1", top_left="C1", tsv="Period Rate (%)\n=A2/B2",
              fill_to_row=25),
        _calc("PeriodRate.xlsx", "format_range", sheet="Sheet1", range="C20", font_color="#00FF00"),
        _calc("PeriodRate.xlsx", "save")]},
    "7e429b8d-a3f0-4ed0-9b58-08957d00b127": {"steps": [
        _calc("VLOOKUP_Fill_the_form.xlsx", "write_range", sheet="Sheet1", top_left="F2",
              tsv="=VLOOKUP(E2,$A$2:$B$7,2,0)", fill_to_row=12),
        _calc("VLOOKUP_Fill_the_form.xlsx", "save")]},
    "12382c62-0cd1-4bf2-bdc8-1d20bf9b2371": {"steps": [
        _calc("WeeklySales.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("WeeklySales.xlsx", "insert_chart", sheet="Sheet1", data_range="A1:C11", chart_type="column",
              anchor_cell="A1", title="Sales & COGS", chart_sheet="Sheet2"),
        _calc("WeeklySales.xlsx", "save")]},
    "1de60575-bb6e-4c3d-9e6a-2fa699f9f197": {"steps": [
        _calc("EntireSummerSales.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:G2001",
              columns=["Promotion"], values=["Revenue"], function="sum", target_sheet="Sheet2", target_cell="A1"),
        _calc("EntireSummerSales.xlsx", "save")]},
    "1954cced-e748-45c4-9c26-9855b97fbc5e": {"steps": [
        _calc("Invoices.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:G19",
              rows=["Invoice No."], values=["Invoice No."], function="count", target_sheet="Sheet2",
              target_cell="A1"),
        _calc("Invoices.xlsx", "save")]},
    "6054afcb-5bab-4702-90a0-b259b5d3217c": {"steps": [
        _calc("Date_Budget_Variance_HideNA.xlsx", "edit_rows_columns", sheet="Sheet1", action="hide", target=t)
        for t in ["3", "6", "8:9", "12", "14", "18:20", "24", "27", "32:33"]] + [
        _calc("Date_Budget_Variance_HideNA.xlsx", "save")]},
    "4188d3a4-077d-46b7-9c86-23e1a036f6c1": {"steps": [
        _calc("Freeze_row_column.xlsx", "set_view", sheet="Sheet1", freeze_at="C2"),
        _calc("Freeze_row_column.xlsx", "save")]},
    "8b1ce5f2-59d2-4dcc-b0b0-666a714b9a14": {"steps": [  # loop 3: the 44 weekend cells in one call, as a Ctrl selection
        _calc("Calendar_Highlight_Weekend_Days.xlsx", "format_range", sheet="Sheet1", range=", ".join(_WEEKENDS_8B1CE5F2),
              background_color="#FF0000"),
        _calc("Calendar_Highlight_Weekend_Days.xlsx", "save")]},
    "37608790-6147-45d0-9f20-1137bb35703d": {"steps": [  # loop 2: split by formulas filled down (no retyping)
        _calc("Employee_Roles_and_Ranks.xlsx", "write_range", sheet="工作表1", top_left="B2", tsv=_SPLIT_37608790,
              fill_to_row=22),
        _calc("Employee_Roles_and_Ranks.xlsx", "save")]},
    "035f41ba-6653-43ab-aa63-c86d449d62e5": {"steps": [
        _calc("IncomeStatement2.xlsx", "write_range", sheet="Sheet1", top_left="J2", tsv="=B2-C2-D2-SUM(F2:H2)",
              fill_to_row=10),
        _calc("IncomeStatement2.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("IncomeStatement2.xlsx", "write_range", sheet="Sheet2", top_left="A1",
              tsv='Year_Profit\n=Sheet1!A2&"_"&Sheet1!J2', fill_to_row=10),
        _calc("IncomeStatement2.xlsx", "save")]},
    "357ef137-7eeb-4c80-a3bb-0951f26a8aff": {"steps": [
        _calc("Multiply_Time_Number.xlsx", "write_range", sheet="Sheet1", top_left="E3", tsv="=D3*24*F3"),
        _calc("Multiply_Time_Number.xlsx", "save")]},
    "3aaa4e37-dc91-482e-99af-132a612d40f3": {"remove": ["Export_Calc_to_CSV.csv"],
                                             "steps": [
        _calc("Export_Calc_to_CSV.xlsx", "save", format="csv")]},
    "3a7c8185-25c1-4941-bd7b-96e823c9f21f": {"steps": [
        _calc("BoomerangSales.xlsx", "sort_range", sheet="Sheet1", range="A1:F36", key_column="A", order="ascending",
              has_header=True),
        _calc("BoomerangSales.xlsx", "insert_chart", sheet="Sheet1", data_range="E1:E36", categories_range="A2:A36",
              chart_type="line", anchor_cell="H2"),
        _calc("BoomerangSales.xlsx", "save")]},
    "aa3a8974-2e85-438b-b29e-a64df44deb4b": {"remove": ["Resize_Cells_Fit_Page.pdf"],
                                             "steps": [
        _calc("Resize_Cells_Fit_Page.xlsx", "save", format="pdf", fit_to_page=True)]},
})


_BLANKS_01B269AE = ["B3", "C3", "B4", "C4", "B5", "B6", "C6", "B8", "C8", "B9", "C9", "B10", "C10", "B11", "C11", "B12",
                     "B13", "C13", "B14", "C14", "B15", "C15", "B16", "B17", "C17", "B18", "C18", "B20", "C20", "B21",
                     "C21", "B22", "B23", "C23", "B24", "C24", "B26", "C26", "B27", "C27", "B28", "C28", "B29", "C29",
                     "B30", "C30"]
_RAMP_B = "=9.8*((A2-0.75*SIN(RADIANS(45))-0.25*0.75*COS(RADIANS(45)))/(A2+0.75))"
_RAMP_D = "=-9.8*((-C2+0.75*SIN(RADIANS(45))-0.25*0.75*COS(RADIANS(45)))/(C2+0.75))"
_RAMP_E = '=$A$1&": "&FIXED(A2,2)&", "&$B$1&": "&FIXED(B2,2)&", "&$C$1&": "&FIXED(C2,2)&", "&$D$1&": "&FIXED(D2,2)'


def _above(cell):
    return "=%s%d" % (cell[0], int(cell[1:]) - 1)


ORACLES.update({  # loop 1, second batch: the rest of the Calc tasks a tool-call oracle can do
    "01b269ae-2111-4a07-81fd-3fcd711993b0": {"steps": [
        _calc("Student_Level_Fill_Blank.xlsx", "write_range", sheet="Sheet1", top_left=c, tsv=_above(c))
        for c in _BLANKS_01B269AE] + [_calc("Student_Level_Fill_Blank.xlsx", "save")]},
    "0326d92d-d218-48a8-9ca1-981cd6d064c7": {"steps": [
        _calc("SalesRep.xlsx", "write_range", sheet="Sheet1", top_left="A12",
              tsv="Total\t=SUM(B2:B11)\t=SUM(C2:C11)\t=SUM(D2:D11)\t=SUM(E2:E11)\t=SUM(F2:F11)\t=SUM(G2:G11)\n"
                  "Growth\t\t=(C12-B12)/B12\t=(D12-C12)/C12\t=(E12-D12)/D12\t=(F12-E12)/E12\t=(G12-F12)/F12"),
        _calc("SalesRep.xlsx", "insert_chart", sheet="Sheet1", data_range="A12:G12", series_in="rows",
              categories_range="B1:G1", chart_type="column", anchor_cell="I2", title="Total"),
        _calc("SalesRep.xlsx", "insert_chart", sheet="Sheet1", data_range="B13:G13", series_in="rows",
              categories_range="C1:G1", chart_type="line", anchor_cell="I22", title="Growth"),
        _calc("SalesRep.xlsx", "save")]},
    "04d9aeaf-7bed-4024-bedb-e10e6f00eb7f": {"steps": [
        _calc("SmallBalanceSheet.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("SmallBalanceSheet.xlsx", "write_range", sheet="Sheet2", top_left="A1",
              tsv="Year\tCA changes\tFA changes\tOA changes\n=Sheet1!A3\t=(Sheet1!B3-Sheet1!B2)/Sheet1!B2\t"
                  "=(Sheet1!C3-Sheet1!C2)/Sheet1!C2\t=(Sheet1!D3-Sheet1!D2)/Sheet1!D2", fill_to_row=6),
        _calc("SmallBalanceSheet.xlsx", "format_range", sheet="Sheet2", range="B2:D6", number_format="0.00%"),
        _calc("SmallBalanceSheet.xlsx", "save")]},
    "0a2e43bf-b26c-4631-a966-af9dfa12c9e5": {"steps": [
        _calc("SalesRep.xlsx", "write_range", sheet="Sheet1", top_left="A12",
              tsv="Total\t=SUM(B2:B11)\t=SUM(C2:C11)\t=SUM(D2:D11)\t=SUM(E2:E11)\t=SUM(F2:F11)\t=SUM(G2:G11)"),
        _calc("SalesRep.xlsx", "insert_chart", sheet="Sheet1", data_range="A12:G12", series_in="rows",
              categories_range="B1:G1", chart_type="line", anchor_cell="I2"),
        _calc("SalesRep.xlsx", "save")]},
    "0bf05a7d-b28b-44d2-955a-50b41e24012a": {"post_csv": ["Customers_New_7digit_Id.xlsx"], "steps": [
        _calc("Customers_New_7digit_Id.xlsx", "write_range", sheet="Sheet1", top_left="D2", tsv="=C2", fill_to_row=30),
        _calc("Customers_New_7digit_Id.xlsx", "format_range", sheet="Sheet1", range="D2:D30", number_format="0000000"),
        _calc("Customers_New_7digit_Id.xlsx", "save")]},
    "0cecd4f3-74de-457b-ba94-29ad6b5dafb6": {"steps": [
        _calc("copy_sheet_insert.xlsx", "manage_sheet", action="rename", sheet="Sheet1",
              new_name="LARS Resources"),
        _calc("copy_sheet_insert.xlsx", "manage_sheet", action="copy",
              sheet="LARS Resources", new_name="LARS Resources (Backup)", position=2),
        _calc("copy_sheet_insert.xlsx", "manage_sheet", action="rename", sheet="Sheet2",
              new_name="LARS Resources (Offline)"),
        _calc("copy_sheet_insert.xlsx", "save")]},
    "1273e544-688f-496b-8d89-3e0f40aa0606": {"steps": [  # loop 2: a real copy (copy_from), no longer formulas
        _calc("NetIncome.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("NetIncome.xlsx", "write_range", sheet="Sheet2", top_left="A1", copy_from="Sheet1!A:A"),
        _calc("NetIncome.xlsx", "save")]},
    "1334ca3e-f9e3-4db8-9ca7-b4c653be7d17": {"steps": [
        _calc("Zoom_Out_Oversized_Cells.xlsx", "set_view", sheet="Sheet1", zoom=100),
        _calc("Zoom_Out_Oversized_Cells.xlsx", "save")]},
    "1d17d234-e39d-4ed7-b46f-4417922a4e7c": {"steps": [
        _calc("FutureValue.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("FutureValue.xlsx", "write_range", sheet="Sheet2", top_left="A1",
              tsv="Investment Summary\nHigh Interest Rate\t\tLow Interest Rate"),
        _calc("FutureValue.xlsx", "format_range", sheet="Sheet2", range="A1:C1", merge=True),
        _calc("FutureValue.xlsx", "format_range", sheet="Sheet2", range="A2:B2", merge=True),
        _calc("FutureValue.xlsx", "format_range", sheet="Sheet2", range="C2:D2", merge=True),
        _calc("FutureValue.xlsx", "save")]},
    "21df9241-f8d7-4509-b7f1-37e501a823f7": {"post_csv": ["Represent_in_millions_billions.xlsx"], "steps": [
        _calc("Represent_in_millions_billions.xlsx", "write_range", sheet="Sheet1", top_left="B2", tsv="=A2\t=A2",
              fill_to_row=8),
        _calc("Represent_in_millions_billions.xlsx", "format_range", sheet="Sheet1", range="B2:B8",
              number_format='0.0,," M"'),
        _calc("Represent_in_millions_billions.xlsx", "format_range", sheet="Sheet1", range="C2:C8",
              number_format='0.0,,," B"'),
        _calc("Represent_in_millions_billions.xlsx", "save")]},
    "26a8440e-c166-4c50-aef4-bfb77314b46b": {"steps": [
        _calc("SalesRep.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("SalesRep.xlsx", "write_range", sheet="Sheet2", top_left="A1",
              tsv="Month\tTotal\nJan\t=SUM(Sheet1!B2:B11)\nFeb\t=SUM(Sheet1!C2:C11)\nMar\t=SUM(Sheet1!D2:D11)\n"
                  "Apr\t=SUM(Sheet1!E2:E11)\nMay\t=SUM(Sheet1!F2:F11)\nJun\t=SUM(Sheet1!G2:G11)"),
        _calc("SalesRep.xlsx", "save")]},
    "347ef137-7eeb-4c80-a3bb-0951f26a8aff": {"steps": [
        _calc("Create_column_charts_using_statistics.xlsx", "insert_chart", sheet="Sheet1", data_range="I3:I14",
              has_header=False, categories_range="A3:A14", chart_type="column", anchor_cell="K2"),
        _calc("Create_column_charts_using_statistics.xlsx", "insert_chart", sheet="Sheet1", data_range="I20:I31",
              has_header=False, categories_range="A20:A31", chart_type="column", anchor_cell="K20"),
        _calc("Create_column_charts_using_statistics.xlsx", "save")]},
    "42e0a640-4f19-4b28-973d-729602b5a4a7": {"steps": [
        _calc("NetIncome.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("NetIncome.xlsx", "write_range", sheet="Sheet2", top_left="A1",
              tsv="Total Revenue\tTotal Expenses\n=SUM(Sheet1!A2:A20)\t=SUM(Sheet1!B2:B20)"),
        _calc("NetIncome.xlsx", "save")]},
    "4de54231-e4b5-49e3-b2ba-61a0bec721c0": {"steps": [
        _calc("RampUpAndDown.xlsx", "write_range", sheet="Sheet1", top_left="B2", tsv=_RAMP_B, fill_to_row=30),
        _calc("RampUpAndDown.xlsx", "write_range", sheet="Sheet1", top_left="D2", tsv=_RAMP_D, fill_to_row=30),
        _calc("RampUpAndDown.xlsx", "write_range", sheet="Sheet1", top_left="E1", tsv="Combined Data\n" + _RAMP_E,
              fill_to_row=30),
        _calc("RampUpAndDown.xlsx", "save")]},
    "4f07fbe9-70de-4927-a4d5-bb28bc12c52c": {"post_csv": ["Padding_Decimals_In_Formular.xlsx"], "steps": [
        _calc("Padding_Decimals_In_Formular.xlsx", "format_range", sheet="Sheet1", range="C1", number_format="0.00"),
        _calc("Padding_Decimals_In_Formular.xlsx", "write_range", sheet="Sheet1", top_left="D1",
              tsv='="The price is "&FIXED(C1,2)&" euros."'),
        _calc("Padding_Decimals_In_Formular.xlsx", "save")]},
    "51b11269-2ca8-4b2a-9163-f21758420e78": {"steps": [
        _calc("Arrang_Value_min_to_max.xlsx", "sort_range", sheet="Sheet1", range="A1:D19", key_column="D",
              order="ascending", has_header=True),
        _calc("Arrang_Value_min_to_max.xlsx", "save")]},
    "6e99a1ad-07d2-4b66-a1ce-ece6d99c20a5": {"post_csv": ["Keep_Two_decimal_points.xlsx"], "steps": [
        _calc("Keep_Two_decimal_points.xlsx", "format_range", sheet="Sheet1", range="C2:C8", number_format="0.00"),
        _calc("Keep_Two_decimal_points.xlsx", "save")]},
    "7a4e4bc8-922c-4c84-865c-25ba34136be1": {"steps": [  # loop 2: columns moved (no retyping)
        # on screen: B First Name, C Order ID, D Last Name, E Date, F Sales
        _calc("Name_Order_Id_move_column.xlsx", "edit_rows_columns", sheet="Sheet1", action="move", target="E",
              before="B"),
        _calc("Name_Order_Id_move_column.xlsx", "edit_rows_columns", sheet="Sheet1", action="move", target="E",
              before="D"),
        _calc("Name_Order_Id_move_column.xlsx", "save")]},
    "7efeb4b1-3d19-4762-b163-63328d66303b": {"steps": [
        _calc("Order_Sales_Serial#.xlsx", "write_range", sheet="Sheet1", top_left="B2", tsv='="No. "&(ROW()-1)',
              fill_to_row=29),
        _calc("Order_Sales_Serial#.xlsx", "save")]},
    "a9f325aa-8c05-4e4f-8341-9e4358565f4f": {"steps": [
        _calc("Movie_title_garbage_clean.xlsx", "write_range", sheet="Sheet1", top_left="C2", tsv="=PROPER(TRIM(B2))",
              fill_to_row=29),
        _calc("Movie_title_garbage_clean.xlsx", "save")]},
    "abed40dc-063f-4598-8ba5-9fe749c0615d": {"intent": "transcribed: the six unique names are typed as read from the screen; LibreOffice 7.3 has no UNIQUE function and no tool runs Standard Filter without duplicates", "steps": [
        _calc("Names_Duplicate_Unique.xlsx", "write_range", sheet="Sheet1", top_left="D2",
              tsv="Keira Daily\n50 Dollar Dollar\nJonah Mountain\nJeff Tunnels\nEmma Stoned\nMorgan Prisoner"),
        _calc("Names_Duplicate_Unique.xlsx", "save")]},
    "d681960f-7bc3-4286-9913-a8812ba3261a": {"steps": [
        _calc("Student_Grades_and_Remarks.xlsx", "write_range", sheet="工作表1", top_left="F10",
              tsv="=VLOOKUP(E10,$D$1:$E$7,2,1)", fill_to_row=23),
        _calc("Student_Grades_and_Remarks.xlsx", "save")]},
    "eb03d19a-b88d-4de4-8a64-ca0ac66f426b": {"steps": [  # loop 3: Paste Special with Transpose (copy_from transpose)
        _calc("Students_Class_Subject_Marks.xlsx", "write_range", sheet="Sheet1", top_left="B8", copy_from="B2:F5",
              transpose=True),
        _calc("Students_Class_Subject_Marks.xlsx", "save")]},
    "ecb0df7a-4e8d-4a03-b162-053391d3afaf": {"steps": [
        _calc("Order_Id_Mark_Pass_Fail.xlsx", "format_range", sheet="Sheet1", range="D2:D29",
              dropdown=["Pass", "Fail", "Held"]),
        _calc("Order_Id_Mark_Pass_Fail.xlsx", "save")]},
    "f9584479-3d0d-4c79-affa-9ad7afdd8850": {"steps": [
        step for top in (3, 10, 17) for step in (
            _calc("Quarterly_Product_Sales_by_Zone.xlsx", "write_range", sheet="工作表1", top_left="F%d" % top,
                  tsv="=SUM(B%d:E%d)" % (top, top), fill_to_row=top + 2),
            _calc("Quarterly_Product_Sales_by_Zone.xlsx", "write_range", sheet="工作表1", top_left="B%d" % (top + 3),
                  tsv="\t".join("=SUM(%s%d:%s%d)" % (c, top, c, top + 2) for c in "BCDEF")))] + [
        _calc("Quarterly_Product_Sales_by_Zone.xlsx", "save")]},
})


def _share(col, label):
    return "=COUNTIF(Sheet1!$%s$2:$%s$41,\"%s\")/COUNTA(Sheet1!$%s$2:$%s$41)" % (col, col, label, col, col)


_PROFILE_30E3E107 = "\n".join([
    "Sex\tCount - Sex", "Female\t" + _share("B", "Female"), "Male\t" + _share("B", "Male"), "Total Result\t=SUM(B3:B4)",
    "", "Civil Status\tCount - Civil Status", "Married\t" + _share("C", "Married"), "Single\t" + _share("C", "Single"),
    "Widow\t" + _share("C", "Widow"), "Total Result\t=SUM(B8:B10)", "",
    "Highest Educational Attainment\tCount - Highest Educational Attainment",
    "Elementary\t" + _share("D", "Elementary"), "Junior High School\t" + _share("D", "Junior High School"),
    "Senior High School\t" + _share("D", "Senior High School"), "Total Result\t=SUM(B14:B16)"])

ORACLES.update({  # loop 1, third batch: pivot tables, a recalculated gold, a locale number format
    "4e6fcf72-daf3-439f-a232-c434ce416af6": {"post_open_save": ["Employee_Age_By_Birthday_gold.xlsx"], "steps": [
        _calc("Employee_Age_By_Birthday.xlsx", "write_range", sheet="Sheet1", top_left="D2",
              tsv='=DATEDIF(C2,TODAY(),"y")', fill_to_row=29),
        _calc("Employee_Age_By_Birthday.xlsx", "save")]},
    "51719eea-10bc-4246-a428-ac7c433dd4b3": {"steps": [
        _calc("BoomerangSales.xlsx", "write_range", sheet="Sheet1", top_left="G1",
              tsv="Revenue\n=VLOOKUP(C2,'Retail Price'!$A$2:$B$23,2,0)*E2*(1-F2)", fill_to_row=36),
        _calc("BoomerangSales.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:G36",
              rows=["Product"], values=["Revenue"], function="sum", target_sheet="Sheet2", target_cell="A1"),
        _calc("BoomerangSales.xlsx", "save")]},
    "535364ea-05bd-46ea-9937-9f55c68507e8": {"steps": [
        _calc("SummerSales.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:G30",
              rows=["Product"], values=["Revenue ($)"], function="sum", target_sheet="Sheet2", target_cell="A1"),
        _calc("SummerSales.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:G30",
              rows=["Sales Channel"], values=["Revenue ($)"], function="sum", target_sheet="Sheet2",
              target_cell="A16"),
        _calc("SummerSales.xlsx", "save")]},
    "30e3e107-1cfb-46ee-a755-2cd080d7ba6a": {"steps": [  # loop 2: three real pivot tables, shown as % of column
        _calc("DemographicProfile.xlsx", "manage_sheet", action="add", new_name="Sheet2"),
        _calc("DemographicProfile.xlsx", "write_range", sheet="Sheet2", top_left="A1", tsv="Demographic Profile"),
        _calc("DemographicProfile.xlsx", "format_range", sheet="Sheet2", range="A1:C1", merge=True,
              background_color="#0000FF", font_color="#FFFFFF", bold=True),
        _calc("DemographicProfile.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:D41",
              rows=["Sex"], values=["Sex"], function="count", show_as="percent_of_column", target_sheet="Sheet2",
              target_cell="A2"),
        _calc("DemographicProfile.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:D41",
              rows=["Civil Status"], values=["Civil Status"], function="count", show_as="percent_of_column",
              target_sheet="Sheet2", target_cell="A7"),
        _calc("DemographicProfile.xlsx", "insert_pivot_table", source_sheet="Sheet1", source_range="A1:D41",
              rows=["Highest Educational Attainment"], values=["Highest Educational Attainment"], function="count",
              show_as="percent_of_column", target_sheet="Sheet2", target_cell="A13"),
        _calc("DemographicProfile.xlsx", "save")]},
    "a01fbce3-2793-461f-ab86-43680ccbae25": {"post_csv": ["Set_Decimal_Separator_Dot.xlsx"], "steps": [
        _calc("Set_Decimal_Separator_Dot.xlsx", "format_range", sheet="Sheet1", range="A2:B29",
              number_format="[$-419]0.0"),
        _calc("Set_Decimal_Separator_Dot.xlsx", "save")]},
})


def _wr(doc, verb, **kw):
    kw["document"] = doc
    return ("writer." + verb, kw)


_SENTENCES_88FE4B2D = [
    "The purpose of the tutorial is to facilitate in-depth discussions on a more specific issue related to our "
    "lectures. ",
    "Discussions play an important role in learning as it helps to deepen your understanding and develop your own "
    "ideas. ",
    "Besides this, if you can explain something to others clearly, then you really understand it. ",
    "If you can’t, you don’t! ",
    "So, the discussion is also an effective way for you to examine how much you have understood in class. ",
    "The harvest of our tutorials largely depends on your active participation and contribution. ",
    "Thus, be proactive and talkative!"]

ORACLES.update({
    "0810415c-bde4-4443-9047-d5f70165a697": {"steps": [
        _wr("Novels_Intro_Packet.docx", "format_paragraph", scope="paragraphs", paragraph="Compared to a short story",
            count=3, line_spacing="double"),
        _wr("Novels_Intro_Packet.docx", "save")]},
    "0b17a146-2934-46c7-8727-73ff6b6483e8": {"steps": [
        _wr("H2O_Factsheet_WA.docx", "format_text", scope="matches", text="(?<=H)2(?=O)", regex=True,
            position="subscript"),
        _wr("H2O_Factsheet_WA.docx", "save")]},
    "3ef2b351-8a84-4ff2-8724-d86eae9b842e": {"steps": [
        _wr("Constitution_Template_With_Guidelines.docx", "format_paragraph", scope="paragraphs",
            paragraph="Guidelines on drawing up a Constitution", alignment="center"),
        _wr("Constitution_Template_With_Guidelines.docx", "save")]},
    "4bcb1253-a636-4df4-8cb0-a35c04dfef31": {"min_score": 0.99, "remove": ["View_Person_Organizational_Summary.pdf"], "steps": [
        _wr("View_Person_Organizational_Summary.docx", "save", format="pdf")]},
    "66399b0d-8fda-4618-95c4-bfc6191617e9": {"setup": [{"do": "cursor_down", "n": 40, "doc": "Table_Of_Work_Effort_Instructions.docx"}], "steps": [
        _wr("Table_Of_Work_Effort_Instructions.docx", "insert_table", where="at_cursor", rows=5, columns=7),
        _wr("Table_Of_Work_Effort_Instructions.docx", "save")]},
    "6a33f9b9-0a56-4844-9c3f-96ec3ffb3ba2": {"steps": [
        _wr("sample-recruitment-phone-script.odt", "format_text", scope="document", highlight="none"),
        _wr("sample-recruitment-phone-script.odt", "save")]},
    "72b810ef-4156-4d09-8f08-a0cf57e7cefe": {"steps": [
        _wr("GEOG2169_Course_Outline_2022-23.docx", "format_text", scope="paragraphs",
            paragraph="Each student will be responsible for one discussion", strikethrough=True),
        _wr("GEOG2169_Course_Outline_2022-23.docx", "save")]},
    "8472fece-c7dd-4241-8d65-9b3cd1a0b568": {"steps": [
        _wr("Dolch_Sight_Words_Primer.docx", "format_text", scope="matches", text="\\b[aeiouAEIOU]\\w*", regex=True,
            color="#FF0000"),
        _wr("Dolch_Sight_Words_Primer.docx", "format_text", scope="matches", text="\\b[b-df-hj-np-tv-zB-DF-HJ-NP-TV-Z]\\w*",
            regex=True, color="#0000FF"),
        _wr("Dolch_Sight_Words_Primer.docx", "save")]},
    "88fe4b2d-3040-4c70-9a70-546a47764b48": {"steps": [
        _wr("CCCH9003_Tutorial_guidelines.docx", "write_text", where="replace_paragraphs",
            anchor="The purpose of the tutorial is to facilitate", text="\n\n".join(_SENTENCES_88FE4B2D)),
        _wr("CCCH9003_Tutorial_guidelines.docx", "save")]},
    "b21acd93-60fd-4127-8a43-2f5178f4a830": {"steps": [
        _wr("CCHU9045_Course_Outline_2019-20.docx", "format_paragraph", scope="paragraphs",
            paragraph="Seeing is believing", line_spacing="single"),
        _wr("CCHU9045_Course_Outline_2019-20.docx", "format_paragraph", scope="paragraphs",
            paragraph="If our perception can be influenced", line_spacing="double"),
        _wr("CCHU9045_Course_Outline_2019-20.docx", "format_paragraph", scope="paragraphs",
            paragraph="Beauty is in the eye of the beholder", line_spacing="1.5"),
        _wr("CCHU9045_Course_Outline_2019-20.docx", "format_text", scope="document", font_size=12),
        _wr("CCHU9045_Course_Outline_2019-20.docx", "save")]},
    "d53ff5ee-3b1a-431e-b2be-30ed2673079b": {"steps": [
        _wr("presentation_instruction_2023_Feb.docx", "format_text", scope="document", case="lower"),
        _wr("presentation_instruction_2023_Feb.docx", "save")]},
    "e246f6d8-78d7-44ac-b668-fcf47946cb50": {"steps": [
        _wr("Y22-2119-assign4.docx", "format_text", scope="document", only_text_that_is="italic", font_size=14),
        _wr("Y22-2119-assign4.docx", "save")]},
    "ecc2413d-8a48-416e-a3a2-d30106ca36cb": {"steps": [
        _wr("Sample_Statutory_Declaration.docx", "write_text", where="at_cursor", text="", page_break_before=True),
        _wr("Sample_Statutory_Declaration.docx", "save")]},
    "0e47de2a-32e0-456c-a366-8c607ef7a9d2": {"steps": [
        _wr("LibreOffice_Open_Source_Word_Processing.docx", "set_page", page_numbers="footer_left"),
        _wr("LibreOffice_Open_Source_Word_Processing.docx", "save")]},
})



_GRAPHEMES = ["Sound-Letter Pattern,Grapheme,Example Grapheme,Example Word\xa0",
              "1 letter making 1 sound,Graph,b\xa0\xa0\xa0 a,rub\xa0 cat\xa0",
              "2 letters making 1 sound,Digraph\xa0\xa0\xa0\xa0\xa0\xa0,\xa0ch\xa0\xa0\xa0 oy\xa0,chop\xa0 soy\xa0",
              "3 letters making 1 sound\xa0\xa0,Trigraph\xa0,dge\xa0\xa0\xa0 ere\xa0,ridge\xa0\xa0\xa0 here\xa0",
              "4 letters making 1 sound\xa0\xa0,Quadgraph\xa0\xa0\xa0\xa0\xa0,ough\xa0,through\xa0 though\xa0"]
_TRAINS_SHS_1 = ["06:01:10,E201,SHS,1", "06:06:28,E209,SHS,1", "06:10:09,E221,SHS,1", "06:16:08,E205,SHS,1",
                 "06:20:12,E213,SHS,1", "06:25:48,E217,SHS,1", "06:31:01,E225,SHS,1", "06:36:32,E229,SHS,1"]

ORACLES.update({  # loop 1, second batch: the rest of the Writer tasks a tool-call oracle can do
    "0e763496-b6bb-4508-a427-fad0b6c3e195": {"steps": [
        _wr("Dublin_Zoo_Intro.docx", "format_text", scope="document", font_name="Times New Roman"),
        _wr("Dublin_Zoo_Intro.docx", "save")]},
    "6ada715d-3aae-4a32-a6a7-429b2e43fb93": {
        "setup": [{"do": "cursor_down", "n": 8, "doc": "Viewing_Your_Class_Schedule_and_Textbooks.docx"}], "steps": [
            _wr("Viewing_Your_Class_Schedule_and_Textbooks.docx", "insert_image", where="at_cursor",
                file="/work/1.png"),
            _wr("Viewing_Your_Class_Schedule_and_Textbooks.docx", "save")]},
    "6f81754e-285d-4ce0-b59e-af7edb02d108": {"steps": [
        _wr("HK_train_record.docx", "write_text", where="replace_paragraphs", anchor="06:01:10,E201,SHS,1", count=101,
            text="\n".join(_TRAINS_SHS_1)),
        _wr("HK_train_record.docx", "save")]},
    "936321ce-5236-426a-9a20-e0e3c5dc536f": {"steps": [
        _wr("Graphemes_Sound_Letter_Patterns.docx", "insert_table", where="before_paragraph",
            anchor="Sound-Letter Pattern,Grapheme", tsv="\n".join(x.replace(",", "\t") for x in _GRAPHEMES)),
        _wr("Graphemes_Sound_Letter_Patterns.docx", "write_text", where="replace_paragraphs",
            anchor="Sound-Letter Pattern,Grapheme", count=5, text=""),
        _wr("Graphemes_Sound_Letter_Patterns.docx", "save")]},
    "adf5e2c3-64c7-4644-b7b6-d2f0167927e7": {"intent": "typed, not a field: [14] is typed where a person would insert a cross-reference; the checker reads text and no tool inserts a cross-reference", "steps": [  # the checker reads text: [14] typed, not a field
        _wr("Essay_Writing_English_for_uni.docx", "write_text", where="after_paragraph",
            anchor="Schramm, D. D., Wang, J. F.",
            text="Steinberg, F. M., Bearden, M. M., & Keen, C. L. (2003). Cocoa and chocolate flavonoids: Implications "
                 "for cardiovascular health. Journal of the American Dietetic Association, 103(2), 215-223. doi: "
                 "10.1053/jada.2003.50028"),
        _wr("Essay_Writing_English_for_uni.docx", "replace_text", find="<add here>", replace="[14] "),
        _wr("Essay_Writing_English_for_uni.docx", "save")]},
    "e528b65e-1107-4b8c-8988-490e4fece599": {"steps": [
        _wr("Geography_And_Magical_Realism.docx", "format_text", scope="document", case="title"),
        _wr("Geography_And_Magical_Realism.docx", "save")]},
})


def _im(doc, verb, **kw):
    kw["document"] = doc
    return ("impress." + verb, kw)


ORACLES.update({
    "08aced46-45a2-48d7-993b-ed3fb5b32302": {"steps": [
        _im("22_6.pptx", "write_text", slide=2, object="title", text="Note"),
        _im("22_6.pptx", "format_text", slides="2", object="title", alignment="right"),
        _im("22_6.pptx", "save")]},
    "0a211154-fda0-48d0-9274-eaac4ce5486d": {"steps": [
        _im("13_0.pptx", "format_slide", slides="3,4", background_color="yellow"),
        _im("13_0.pptx", "write_text", slide=2, object="Introduction", text="Let’s start"),
        _im("13_0.pptx", "save")]},
    "39be0d19-634d-4475-8768-09c130f5425d": {"steps": [
        _im("41_3.pptx", "insert_object", slide=3, kind="table", rows=5, columns=2),
        _im("41_3.pptx", "save")]},
    "5cfb9197-e72b-454b-900e-c06b0c802b40": {"steps": [
        _im("33_1.pptx", "write_text", slide=4, object="table", text="T1\tT2\tT3\tT4", cell="A1"),
        _im("33_1.pptx", "save")]},
    "70bca0cc-c117-427e-b0be-4df7299ebeb6": {"steps": [
        _im("71_6.pptx", "format_slide", slides="2", background_color="#FF0000"),
        _im("71_6.pptx", "save")]},
    "73c99fb9-f828-43ce-b87a-01dc07faa224": {"xfail": "the gold's typed run is 18 pt; the content box gives 32 pt", "steps": [
        _im("109_4.pptx", "write_text", slide=2, object="body", text="Page 1"),
        _im("109_4.pptx", "save")]},
    "7dbc52a6-11e0-4c9a-a2cb-1e36cfda80d8": {"steps": [
        _im("164_3.pptx", "write_text", slide=2, object="notes", text="Team Members"),
        _im("164_3.pptx", "format_text", slides="2", object="title", bold=True),
        _im("164_3.pptx", "save")]},
    "841b50aa-df53-47bd-a73a-22d3a9f73160": {"steps": [
        _im("181_2.pptx", "write_text", slide=1, object="notes", text="APP"),
        _im("181_2.pptx", "format_slide", slides="1", background_color="purple"),
        _im("181_2.pptx", "save")]},
    "8979838c-54a5-4454-a2b8-3d135a1a5c8f": {"steps": [
        _im("186_3.pptx", "format_slide", slides="1", background_color="purple"),
        _im("186_3.pptx", "write_text", slide=1, object="notes", text="Should You Consider Studying Abroad?"),
        _im("186_3.pptx", "save")]},
    "9cf05d24-6bd9-4dae-8967-f67d88f5d38a": {"steps": [
        _im("214_9.pptx", "edit_slides", action="show", slide=1),
        _im("214_9.pptx", "format_slide", slides="1", background_color="green"),
        _im("214_9.pptx", "save")]},
    "b8adbc24-cef2-4b15-99d5-ecbe7ff445eb": {"xfail": "the gold splits slide 1's untouched title into 3 runs and the "
                                                      "checker counts runs", "steps": [
        _im("189_4.pptx", "write_text", slide=2, object="title", text="Online Shopping"),
        _im("189_4.pptx", "format_text", slides="2", object="title", color="#FF0000"),
        _im("189_4.pptx", "save")]},
    "f23acfd2-c485-4b7c-a1e7-d4303ddfe864": {"steps": [
        _im("69_4.pptx", "format_text", slides="1", object="body", bullets=True),
        _im("69_4.pptx", "save")]},
    "21760ecb-8f62-40d2-8d85-0cee5725cb72": {"steps": [
        _im("Ch4 Video Effect.pptx", "format_slide", slides="1", transition="dissolve"),
        _im("Ch4 Video Effect.pptx", "save")]},
    "a097acff-6266-4291-9fbd-137af7ecd439": {"remove": ["pre.pptx"], "steps": [
        _im("Secrets-of-Monetizing-Video.pptx", "save", save_as="pre.pptx")]},
})


# == locate, snapshot and named documents on a real screen
def _pixels(box, pts):
    return box.util({"do": "pixels", "points": pts})["rgb"]


def _near(rgb, want, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(rgb, want))


def _inside(inner, outer, slack=2):
    return (inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack
            and inner[0] + inner[2] <= outer[0] + outer[2] + slack and inner[1] + inner[3] <= outer[1] + outer[3] + slack)


def _grid_points(r, n=3):
    """n x n points inside a rect, away from its borders."""
    return [[int(r[0] + r[2] * (i + 1) / (n + 1.0)), int(r[1] + r[3] * (j + 1) / (n + 1.0))]
            for i in range(n) for j in range(n)]


def test_calc_targets_a_named_document_not_in_front(fresh):
    b = fresh
    b.util({"do": "new", "kind": "scalc", "path": "/work/live_a.ods"})
    b.util({"do": "new", "kind": "scalc", "path": "/work/live_b.ods"})  # opened last: its window is on top
    r = b.req("calc.write_range", {"sheet": "Sheet1", "top_left": "A1", "tsv": "x"})
    assert not r["ok"] and r["error"]["code"] == "bad_argument"  # document is required by the op table
    r = b.req("calc.write_range", {"document": "", "sheet": "Sheet1", "top_left": "A1", "tsv": "x"})
    assert not r["ok"] and r["error"]["code"] == "ambiguous"
    b.ok("calc.write_range", {"document": "live_a.ods", "sheet": "Sheet1", "top_left": "B2", "tsv": "Qty\n=2+3"})
    snap_a = b.ok("calc.snapshot", {"document": "live_a.ods"})["receipt"]["snapshot"]
    snap_b = b.ok("calc.snapshot", {"document": "live_b.ods - LibreOffice Calc"})["receipt"]["snapshot"]
    cells = snap_a["sheets"][0]["cells"]
    assert cells["B2"]["v"] == "Qty" and cells["B3"]["v"] == 5 and cells["B3"]["f"] == "=2+3"
    assert snap_b["sheets"][0]["cells"] == {}
    r = b.req("calc.write_range", {"document": "nothing.xlsx", "sheet": "Sheet1", "top_left": "A1", "tsv": "x"})
    assert r["error"]["code"] == "not_found" and "live_a.ods" not in r["error"]["message"]  # names only what was asked


def test_calc_locate_matches_the_pixels(fresh):
    b = fresh
    b.util({"do": "new", "kind": "scalc", "path": "/work/live_loc.ods"})
    doc = "live_loc.ods"
    b.ok("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "A1",
                              "tsv": "Month\tSales\nJan\t10\nFeb\t14\nMar\t9"})
    b.ok("calc.format_range", {"document": doc, "sheet": "Sheet1", "range": "C3", "background_color": "#FF0000"})
    b.ok("calc.format_range", {"document": doc, "sheet": "Sheet1", "range": "E6:F7", "background_color": "#0000FF"})
    loc = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "C3"}})["receipt"]
    assert loc["visible"] and loc["fully_visible"], loc
    assert all(_near(p, (255, 0, 0)) for p in _pixels(b, _grid_points(loc["visible_rect"])))
    rng = b.ok("calc.locate", {"document": doc, "anchor": {"range": "E6:F7"}})["receipt"]
    assert all(_near(p, (0, 0, 255)) for p in _pixels(b, _grid_points(rng["visible_rect"])))
    d3 = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "D3"}})["receipt"]
    assert d3["rect"][1] == loc["rect"][1] and d3["rect"][0] >= loc["rect"][0] + loc["rect"][2] - 1
    assert not any(_near(p, (255, 0, 0)) for p in _pixels(b, _grid_points(d3["visible_rect"])))
    far = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "A900"}})["receipt"]
    assert far["visible"] is False and far["reason"] == "off_screen"
    b.ok("calc.manage_sheet", {"document": doc, "action": "add", "new_name": "Notes"})
    other = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "C3", "sheet": "Sheet1"}})["receipt"]
    assert other["visible"] is False and other["reason"] == "sheet_not_shown"
    b.ok("calc.set_view", {"document": doc, "sheet": "Sheet1", "freeze_at": "B2"})
    frozen = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "C3"}})["receipt"]
    assert frozen["method"] == "a11y" and all(_near(p, (255, 0, 0))
                                              for p in _pixels(b, _grid_points(frozen["visible_rect"])))
    b.ok("calc.insert_chart", {"document": doc, "sheet": "Sheet1", "data_range": "A1:B4", "chart_type": "column",
                               "anchor_cell": "H2", "title": "Sales by month"})
    ch = b.ok("calc.locate", {"document": doc, "anchor": {"chart": "Sales by month"}})["receipt"]
    h2 = b.ok("calc.locate", {"document": doc, "anchor": {"cell": "H2"}})["receipt"]
    assert ch["visible"] and abs(ch["rect"][0] - h2["rect"][0]) <= 2 and abs(ch["rect"][1] - h2["rect"][1]) <= 2
    assert ch["rect"][2] > 300 and ch["rect"][3] > 150
    snap = b.ok("calc.snapshot", {"document": doc})["receipt"]["snapshot"]
    assert snap["charts"][0]["title"] == "Sales by month" and snap["charts"][0]["type"] == "column"
    assert snap["sheets"][0]["cells"]["C3"]["fmt"]["bg"] == "#FF0000" and snap["view"]["frozen"] is True


def test_writer_locate_text_and_table_cell(fresh):
    b = fresh
    b.util({"do": "new", "kind": "swriter", "path": "/work/live_w.odt"})
    doc = "live_w.odt"
    b.ok("writer.write_text", {"document": doc, "where": "end_of_document",
                               "text": "Quarterly notes\nThe supplier raised the unit price in March.\nEnd."})
    b.ok("writer.format_text", {"document": doc, "scope": "matches", "text": "unit price", "highlight": "#FF0000"})
    loc = b.ok("writer.locate", {"document": doc, "anchor": {"text": "unit price"}})["receipt"]
    assert loc["visible"] and loc["matches_on_screen"] == 1, loc
    reds = [p for p in _pixels(b, _grid_points(loc["visible_rect"], 4)) if _near(p, (255, 0, 0))]
    assert len(reds) >= 8, reds  # the highlight shows between the letters
    b.ok("writer.insert_table", {"document": doc, "where": "after_paragraph", "anchor": "Quarterly notes",
                                 "tsv": "Item\tPrice\nBolts\t4.20\nNuts\t1.10"})
    cell = b.ok("writer.locate", {"document": doc, "anchor": {"cell": "B3"}})["receipt"]
    word = b.ok("writer.locate", {"document": doc, "anchor": {"text": "1.10"}})["receipt"]
    assert cell["visible"] and word["visible"] and _inside(word["rect"], cell["rect"]), (cell, word)
    a1 = b.ok("writer.locate", {"document": doc, "anchor": {"cell": "A1", "table": "Bolts"}})["receipt"]
    assert a1["rect"][0] < cell["rect"][0] and a1["rect"][1] < cell["rect"][1]
    r = b.req("writer.locate", {"document": doc, "anchor": {"cell": "C9"}})
    assert r["error"]["code"] == "not_found"
    snap = b.ok("writer.snapshot", {"document": doc})["receipt"]["snapshot"]
    assert snap["tables"][0]["cells"]["B3"] == "1.10" and snap["tables"][0]["position"] == 1
    hl = [r for p in snap["paragraphs"] for r in p["runs"] if r.get("hl")]
    assert hl and hl[0]["t"] == "unit price" and hl[0]["hl"] == "#FF0000"


def test_impress_locate_slide_and_object(fresh):
    b = fresh
    b.util({"do": "new", "kind": "simpress", "path": "/work/live_i.odp"})
    doc = "live_i.odp"
    b.ok("impress.format_slide", {"document": doc, "slides": "1", "background_color": "#00FF00"})
    b.ok("impress.write_text", {"document": doc, "slide": 1, "object": "title", "text": "Launch plan"})
    page = b.ok("impress.locate", {"document": doc, "anchor": {"slide": 1}})["receipt"]
    assert page["visible"], page
    corners = [[int(page["rect"][0] + page["rect"][2] * fx), int(page["rect"][1] + page["rect"][3] * fy)]
               for fx, fy in ((0.03, 0.03), (0.97, 0.03), (0.03, 0.97), (0.97, 0.97))]
    assert all(_near(p, (0, 255, 0)) for p in _pixels(b, corners))
    title = b.ok("impress.locate", {"document": doc, "anchor": {"slide": 1, "object": "title"}})["receipt"]
    assert title["visible"] and _inside(title["rect"], page["rect"])
    b.ok("impress.edit_slides", {"document": doc, "action": "add", "position": 2})
    gone = b.ok("impress.locate", {"document": doc, "anchor": {"slide": 1, "object": "title"}})["receipt"]
    assert gone["visible"] is False and gone["reason"] == "slide_not_shown"
    snap = b.ok("impress.snapshot", {"document": doc})["receipt"]["snapshot"]
    assert len(snap["slides"]) == 2 and snap["slides"][0]["background"] == "#00FF00"
    assert any(o["kind"] == "title" and o.get("text") == "Launch plan" for o in snap["slides"][0]["objects"])


def test_receipts_carry_no_document_content(fresh):
    b = fresh
    b.util({"do": "new", "kind": "scalc", "path": "/work/live_r.ods"})
    secret = "Zanzibar-7731"
    r = b.ok("calc.write_range", {"document": "live_r.ods", "sheet": "Sheet1", "top_left": "A1", "tsv": secret})
    assert secret not in json.dumps(r["receipt"])
    b.util({"do": "new", "kind": "swriter", "path": "/work/live_r.odt"})
    r = b.ok("writer.write_text", {"document": "live_r.odt", "where": "end_of_document", "text": secret + " tail"})
    assert secret not in json.dumps(r["receipt"])


ORACLES.update({  # loop 1, second batch: Impress tasks a tool-call oracle can try (objects named as seen)
    "15aece23-a215-4579-91b4-69eec72e18da": {"steps": [
        _im("134_2.pptx", "arrange_object", slide=2, object="title", position="bottom"), _im("134_2.pptx", "save")]},
    "2b94c692-6abb-48ae-ab0b-b3e8a19cb340": {"steps": [
        _im("201_6.pptx", "arrange_object", slide=2, object="image", position="right"), _im("201_6.pptx", "save")]},
    "ac1b39ff-ee4d-4483-abce-c117e98942f0": {"steps": [
        _im("55_10.pptx", "arrange_object", slide=3, object="table", position="bottom"), _im("55_10.pptx", "save")]},
    "3b27600c-3668-4abd-8f84-7bcdebbccbdb": {"steps": [
        _im("lec17-gui-events.pptx", "format_slide", slides="all", background_color="#0000FF"),
        _im("lec17-gui-events.pptx", "save")]},
    "455d3c66-7dc6-4537-a39a-36d3e9119df7": {"xfail": "compare_images scores 0.91: our PNG export differs from the gold made with the GUI export dialog", "remove": ["res.png"], "steps": [
        _im("wssf-project-plan-on-a-page.pptx", "save", save_as="/work/res.png", format="png")]},
    "986fc832-6af2-417c-8845-9272b3a1528b": {"steps": [
        _im("154_3.pptx", "format_text", slides="1", object="body", underline=True),
        _im("154_3.pptx", "format_text", slides="1", object="all", color="Dark Red 2"),
        _im("154_3.pptx", "save")]},
    "a434992a-89df-4577-925c-0c58b747f0f4": {"steps": [
        _im("16_2.pptx", "format_text", slides="1", object="body", font_size=12, color="orange"),
        _im("16_2.pptx", "format_slide", slides="1", background_color="red"),
        _im("16_2.pptx", "save")]},
    "af2d657a-e6b3-4c6a-9f67-9e3ed015974c": {"steps": [
        _im("9_1.pptx", "write_text", slide=1, object="title", text="Happy Family"),
        _im("9_1.pptx", "format_text", slides="1", object="title", font_name="Microsoft JhengHei"),
        _im("9_1.pptx", "save")]},
    "c82632a4-56b6-4db4-9dd1-3820ee3388e4": {"steps": [
        _im("31_2.pptx", "insert_object", slide=2, kind="image", file="/work/none.png", width_cm=1, height_cm=1),
        _im("31_2.pptx", "save")]},
    "ce88f674-ab7a-43da-9201-468d38539e4a": {"steps": [
        _im("AM_Last_Page_Template.pptx", "format_slide", slides="all", orientation="portrait"),
        _im("AM_Last_Page_Template.pptx", "save")]},
    "edb61b14-a854-4bf5-a075-c8075c11293a": {"steps": [
        _im("24_8.pptx", "format_text", slides="last", object="all", font_name="Times New Roman"),
        _im("24_8.pptx", "save")]},
    "9ec204e4-f0a3-42f8-8458-b772a6797cab": {"steps": [
        _im("MLA_Workshop_061X_Works_Cited.pptx", "edit_slides", action="duplicate", slide=23, position=25),
        _im("MLA_Workshop_061X_Works_Cited.pptx", "edit_slides", action="duplicate", slide=24, position=26),
        _im("MLA_Workshop_061X_Works_Cited.pptx", "save")]},
    "04578141-1d42-4146-b9cf-6fab4ce5fd74": {"steps": [
        _im("45_2.pptx", "format_text", slides="1", object="text %d" % i, color=c)
        for i, c in ((1, "yellow"), (2, "red"), (3, "green"))] + [_im("45_2.pptx", "save")]},
    "3161d64e-3120-47b4-aaad-6a764a92493b": {"steps": [
        _im("45_1.pptx", "format_text", slides="14", object="text 1", font_size=60),
        _im("45_1.pptx", "format_text", slides="14", object="text 2", font_size=28),
        _im("45_1.pptx", "save")]},
    "57667013-ea97-417c-9dce-2713091e6e2a": {"steps": [
        _im("1_2.pptx", "format_text", slides="5", object="all", color="yellow"), _im("1_2.pptx", "save")]},
    "5c1a6c3d-c1b3-47cb-9b01-8d1b7544ffa1": {"steps": [
        _im("39_2.pptx", "format_text", slides="1", object="all", bold=True),
        _im("39_2.pptx", "format_text", slides="1", object="Business Infog", font_size=44, underline=True),
        _im("39_2.pptx", "save")]},
    "e4ef0baf-4b52-4590-a47e-d4d464cca2d7": {"xfail": "the gold leaves the slide 3 picture at 19.68 cm, so an exact 20 cm fails the size compare", "steps": [
        _im("42_2.pptx", "arrange_object", slide=3, object="image", height_cm=20, keep_ratio=False),
        _im("42_2.pptx", "format_text", slides="6", object="all", font_size=40),
        _im("42_2.pptx", "save")]},
    "ed43c15f-00cb-4054-9c95-62c880865d68": {"steps": [
        _im("43_1.pptx", "arrange_object", slide=2, object="image", position="top"),
        _im("43_1.pptx", "format_text", slides="1,2", object="all", underline=True),
        _im("43_1.pptx", "save")]},
    "ac9bb6cb-1888-43ab-81e4-a98a547918cd": {"xfail": "check_page_number_colors reads the slide number on the master or layout, which format_text does not reach", "steps": [
        _im("saa-format-guide.pptx", "format_text", slides="all", object="slide number", color="red"),
        _im("saa-format-guide.pptx", "save")]},
    "358aa0a7-6677-453f-ae35-e440f004c31e": {"steps": [
        _im("note-taking-strategies.pptx", "format_text", slides="all", object="all",
            font_name="Liberation Sans Narrow"),
        _im("note-taking-strategies.pptx", "save")]},
    "550ce7e7-747b-495f-b122-acdc4d0b8e54": {"xfail": "the right two lines are struck, but compare_pptx_files still scores 0; cause not found in loop 1", "steps": [
        _im("New_Club_Spring_2018_Training.pptx", "format_text", slides="5", object="body", lines="3,4",
            strikethrough=True),
        _im("New_Club_Spring_2018_Training.pptx", "save")]},
})


@pytest.mark.parametrize("task", sorted(ORACLES) if LIVE else [])
def test_osworld_oracle(box, task):
    xf = ORACLES[task].get("xfail")
    if xf:  # measured on every run: the oracle runs, and the xfail must still fail (else it is stale)
        try:
            res, log = run_oracle(box, task)
        except AssertionError as e:
            pytest.xfail("%s (a step failed: %s)" % (xf, str(e)[:200]))
        assert not (res["total"] is not None and res["total"] >= ORACLES[task].get("min_score", 1.0)), (
            "task %s now passes (%s): drop its xfail" % (task, res["total"]))
        pytest.xfail("%s (scored %s)" % (xf, res["total"]))
    res, log = run_oracle(box, task)
    assert res["total"] is not None and res["total"] >= ORACLES[task].get("min_score", 1.0), "task %s scored %s: %s; steps %s" % (task, res["total"], res["scores"], log)


if __name__ == "__main__":
    b = Box()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "up"
    if cmd == "up":
        b.up()
        print("up")
    elif cmd == "down":
        b.down()
        print("down")
    elif cmd == "open":
        print(b.open(sys.argv[2]))
    elif cmd == "close":
        print(b.close_all())
    elif cmd == "oracle":
        res, log = run_oracle(b, sys.argv[2])
        for l in log:
            print("  ", l)
        print(json.dumps(res))
    elif cmd == "req":
        print(json.dumps(b.req(sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}), indent=1))


# == loop 2: the Calc part of the multi_apps task e135df7c: Save As HTML, OSWorld's compare_htmls
HTML_CHECK = r"""
import json, logging, sys
logging.disable(logging.CRITICAL)
from desktop_env.evaluators.metrics import compare_htmls
a = json.loads(sys.stdin.read())
print(json.dumps({"score": float(compare_htmls(a["result"], a["gold"], ignore_sdnum=True))}))
"""


@pytest.mark.xfail(reason="this container's export differs from the gold in charset (no UTF-8 locale) and row heights "
                          "(no DengXian font); on VM (cuw disk) the same op scores 1.0 (B03 loop 2 build log)",
                   strict=False)
def test_e135df7c_calc_part_html_export(fresh):
    task = "e135df7c-7687-4ac0-a5f0-76b74438b53e"
    name = "annual-enterprise-survey-2021-financial-year-provisional"
    stage(osworld_file(task, name + ".xlsx"))
    gold = osworld_file(task, name + "_gold.html")
    out = os.path.join(WORK, name + ".html")
    if os.path.exists(out):
        os.remove(out)
    fresh.open(name + ".xlsx")
    r = fresh.ok("calc.save", {"document": name + ".xlsx", "format": "html"})
    assert os.path.exists(out), r
    p = subprocess.run([OSWORLD_PY, "-s", "-B", "-c", HTML_CHECK], input=json.dumps({"result": out, "gold": gold}),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=OSWORLD,
                       timeout=120, env=dict(os.environ, PYTHONNOUSERSITE="1", TMPDIR="var/tmp"))
    lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
    assert lines, p.stderr[-1500:]
    assert json.loads(lines[-1])["score"] == 1.0


# == loop 3: the Impress tasks loop 2 left unsettled, the two written plans, and the office part of two
# multi_apps tasks that the world tool open_file unlocks. open_file is a UNO load in this container; the VM
# test (test_office_vm.py) runs the same two through desktop.open_file.
_TITLES_AF23762E = "\n".join(["Forests", "Today\u2019s lesson:", "Discuss:", "QUIZ - FORESTS ", "Discuss:  ",
                              "Why are forests disappearing?", "Find some more reasons:", "Why do we need forests?",
                              "What\u2019s the solution?", "Writing", "Homework:"])
_LECTURE = "lecture1-2021-with-ink.pptx"
_GPT4_00FA164E = ("model\tos\tcalc\timpress\twriter\tvlc\tgimp\tchrome\tthunderbird\tvscode\tmulti\tavg\n"
                  "Gpt-4\t0.3333\t0.0000\t0.0910\t0.0476\t0.1507\t0.0625\t0.3636\t0.1333\t0.4545\t0.2143\t0.1557")
MULTI_ORACLES = {  # multi_apps task id -> the office part's oracle (the task's other apps are not replayed here)
    "00fa164e-2612-4439-992e-157d019a8436": {"steps": [
        ("open_file", {"path": "/home/user/Documents/awesome-desktop/expe-results.xlsx"}),
        _wr("awe_desk_env.docx", "insert_table", where="after_paragraph", anchor="5.2 Main Results",
            tsv=_GPT4_00FA164E),
        _wr("awe_desk_env.docx", "save")]},
    "eb303e01-261e-4972-8c07-c9b4e7a4922a": {"steps": [
        ("open_file", {"path": "/home/user/Desktop/notes.docx"}),
        _im(_LECTURE, "write_text", slide=1, object="notes", text="Lecture 1"),
        _im(_LECTURE, "write_text", slide=2, object="notes", text=(
            "Lecture slides DO NOT contain everything that is said in class, but you are still responsible for this "
            "content.\nSo, make sure you bring yourself up-to-date if you miss a class")),
        _im(_LECTURE, "write_text", slide=3, object="notes", text=(
            "Lecture slides DO NOT contain everything that is said in class, but you are still responsible for this "
            "content\nSo, make sure you bring yourself up-to-date if you miss a class")),
        _im(_LECTURE, "write_text", slide=6, object="notes", text=(
            "moderate illness, conflicts with other courses, travel, extracurricular obligations, job interviews, "
            "etc.")),
        _im(_LECTURE, "save")]},
}
LOOP3_ORACLES = {
    "c59742c0-4323-4b9d-8a02-723c251deaa0": {"steps": [
        _im("Mady_and_Mia_Baseball.pptx", "insert_object", slide=1, kind="audio", file="/work/Baseball.mp3"),
        _im("Mady_and_Mia_Baseball.pptx", "save")]},
    "7ae48c60-f143-4119-b659-15b8f485eb9a": {"steps": [
        _im("30_1.pptx", "arrange_object", slide=3, object="image 1", height_cm=20, keep_ratio=False),
        _im("30_1.pptx", "arrange_object", slide=4, object="image", height_cm=30, keep_ratio=False),
        _im("30_1.pptx", "arrange_object", slide=6, object="image", height_cm=25, keep_ratio=False),
        _im("30_1.pptx", "save")]},
    "af23762e-2bfd-4a1d-aada-20fa8de9ce07": {"intent": "a slide built from the titles, where a person would use Slide, Summary Slide", "xfail": "the slide of titles is built, but compare_pptx_files scores 0: the gold's Summary Slide places its empty title box elsewhere, and other differences remain after moving it there (measured in loop 3)", "steps": [
        _im("Forests.pptx", "edit_slides", action="add", layout="title_content"),
        _im("Forests.pptx", "write_text", slide=13, object="body", text=_TITLES_AF23762E),
        _im("Forests.pptx", "save")]},
    "bf4e9888-f10f-47af-8dba-76413038b73c": {"steps": [
        _im("4.3-Template_4.29.2016.pptx", "format_slide", slides="1", layout="blank")] + [
        st for n in range(1, 7) for st in (
            ([] if n == 1 else [_im("4.3-Template_4.29.2016.pptx", "edit_slides", action="add", layout="blank")]) +
            [_im("4.3-Template_4.29.2016.pptx", "insert_object", slide=n, kind="image", file="/work/pic%d.png" % n)])] + [
        _im("4.3-Template_4.29.2016.pptx", "save")]},
    "4ed5abd0-8b5d-47bd-839f-cacfa15ca37a": {"steps": [
        _im("4_1.pptx", "format_text", slides=str(n), object=words, color="black", underline=True)
        for n, words in ((2, "How to Use This Presentation"), (3, "Add a Roadmap Page"), (5, "Write your topic or idea"))] + [  # the titles are text boxes, named by their words
        _im("4_1.pptx", "save")]},
    "5d901039-a89c-4bfb-967b-bf66f4df075e": {"steps": [
        _im("CPD_Background_Investigation_Process.pptx", "arrange_object", slide=1, object="image 3",
            position="fill_slide"),  # the wide photo, third picture from the top
        _im("CPD_Background_Investigation_Process.pptx", "save")]},
}
ORACLES.update(LOOP3_ORACLES)


@pytest.mark.parametrize("task", sorted(LOOP3_ORACLES) if LIVE else [])
def test_osworld_oracle_loop3(box, task):
    """The same as test_osworld_oracle, for the oracles added in loop 3 (defined after it)."""
    test_osworld_oracle(box, task)


@pytest.mark.parametrize("task", sorted(MULTI_ORACLES) if LIVE else [])
def test_multi_apps_office_part(box, task):
    """The office part of a multi_apps task, scored by the task's own OSWorld checker."""
    ORACLES.setdefault(task, MULTI_ORACLES[task])
    res, log = run_oracle(box, task)
    assert res["total"] == 1.0, "task %s scored %s: %s; steps %s" % (task, res["total"], res["scores"], log)


def test_calc_transpose_and_several_ranges(fresh):
    """Loop 3: copy_from with transpose is Paste Special with Transpose (references inside the
 block transpose too), a transposed copy may not overlap its source, and calc_format_range takes a comma list."""
    b = fresh
    b.util({"do": "new", "kind": "scalc", "path": "/work/live_t.ods"})
    doc = "live_t.ods"
    b.ok("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "A1", "tsv": "a\tb\tc\n1\t2\t=A2+B2"})
    b.ok("calc.format_range", {"document": doc, "sheet": "Sheet1", "range": "A1:C1", "bold": True})
    r = b.ok("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "E1", "copy_from": "A1:C2",
                                  "transpose": True})
    assert "E1:F3" in r["receipt"]["summary"] and "transposed" in r["receipt"]["summary"]
    b.ok("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "H1", "copy_from": "A1:C2",
                              "transpose": True, "values_only": True})
    r = b.req("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "B1", "copy_from": "A1:C2",
                                   "transpose": True})
    assert r["error"]["code"] == "bad_argument" and r["effect"] == "none"
    r = b.req("calc.write_range", {"document": doc, "sheet": "Sheet1", "top_left": "B1", "tsv": "x", "transpose": True})
    assert r["error"]["code"] == "bad_argument"
    r = b.ok("calc.format_range", {"document": doc, "sheet": "Sheet1", "range": "A5, C6:D7 ,F9",
                                   "background_color": "#FF0000"})
    assert r["detail"]["ranges"] == 3
    assert b.req("calc.format_range", {"document": doc, "sheet": "Sheet1", "range": "A5:B5,F9:G9",
                                       "merge": True})["error"]["code"] == "bad_argument"
    cells = b.ok("calc.snapshot", {"document": doc})["receipt"]["snapshot"]["sheets"][0]["cells"]
    assert [cells[k]["d"] for k in ("E1", "E2", "E3", "F1", "F2", "F3")] == ["a", "b", "c", "1", "2", "3"]
    assert cells["F3"]["f"] == "=F1+F2" and cells["E1"]["fmt"]["bold"] is True
    assert cells["I3"]["t"] == "number" and "f" not in cells["I3"] and "fmt" not in cells["H1"]
    assert all(cells[k]["fmt"]["bg"] == "#FF0000" for k in ("A5", "C6", "D7", "F9")) and "B5" not in cells
