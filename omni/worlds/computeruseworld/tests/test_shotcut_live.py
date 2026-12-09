# live tests of the shotcut and handbrake ops on a real Shotcut 26.9.27 and HandBrake 1.5.1 in a throwaway container
"""Live tests: the studio video ops on a visible Shotcut and HandBrake on Xvfb (Ubuntu 22.04, llvmpipe).

Skipped unless CUW_STUDIO_LIVE=1. They need the image cuw/b07-studio:loop1 (built from
var/cuw/b07/docker/Dockerfile: Xvfb, openbox, HandBrake 1.5.1, ffmpeg, the Qt6 libraries Shotcut
needs) and Shotcut's portable bundle unpacked at var/cuw/b07/shotcut/Shotcut.app
(shotcut-linux-x86_64-26.9.27.txz, sha256 849da6bb...7e7b). The container is named cuw-b07-studio-live, labelled
cuw=1, has no network, runs as the calling user and is removed at the end (CUW_STUDIO_KEEP=1 keeps it).

The ops run inside the container as in the VM: the app_ops folder is mounted read-only as
/work/home/.cuw/cuw_app_ops and every request is one python3 process through core.run, like OSWorld's /run_python.

 CUW_STUDIO_LIVE=1 $PY -m pytest../worlds/computeruseworld/tests/test_shotcut_live.py -q -p no:cacheprovider
"""
import json
import os
import shutil
import subprocess
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD = os.path.dirname(HERE)
APP_OPS = os.path.join(WORLD, "src", "vm", "app_ops")
LIB = os.path.join(WORLD, "data", "media", "library")
IMAGE = os.environ.get("CUW_STUDIO_IMAGE", "cuw/b07-studio:loop1")
NAME = os.environ.get("CUW_STUDIO_CONTAINER", "cuw-b07-studio-live")
BUNDLE = os.environ.get("CUW_SHOTCUT_BUNDLE", "var/cuw/b07/shotcut/Shotcut.app")
WORK_ROOT = os.environ.get("CUW_STUDIO_WORK", "var/cuw/b07/live")
DOCKER_ENV = dict(os.environ, DOCKER_HOST="unix:///var/run/docker.sock")
LIVE = os.environ.get("CUW_STUDIO_LIVE") == "1"

pytestmark = pytest.mark.skipif(not LIVE, reason="live Shotcut and HandBrake tests: set CUW_STUDIO_LIVE=1")

BOOT = r"""
set -e
Xvfb :0 -screen 0 1920x1080x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
for i in $(seq 50); do [ -e /tmp/.X11-unix/X0 ] && break; sleep 0.1; done
eval "$(dbus-launch --sh-syntax)"
/usr/libexec/at-spi-bus-launcher --launch-immediately >/tmp/atspi.log 2>&1 &
echo "export DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS" > /work/dbus.env
openbox >/tmp/openbox.log 2>&1 &
mkdir -p /work/media /work/exports /work/projects
cd /work/media
for spec in A_intro:440:testsrc2 B_kitchen:554:smptebars C_park:659:rgbtestsrc; do
  IFS=: read n f src <<< "$spec"
  ffmpeg -v error -y -f lavfi -i "$src=size=1280x720:rate=25:duration=8" \
    -f lavfi -i "sine=frequency=$f:sample_rate=48000:duration=8" -c:v libx264 -pix_fmt yuv420p -g 25 \
    -c:a aac -ac 2 -shortest $n.mp4
done
ffmpeg -v error -y -f lavfi -i "sine=frequency=330:sample_rate=48000:duration=6" -ac 2 music.wav
ffmpeg -v error -y -f lavfi -i "color=c=0x2266aa:s=640x360" -frames:v 1 logo.png
touch /work/booted
sleep infinity
"""

REQ = r"""
import sys, json
sys.path.insert(0, '/work/home/.cuw')
from cuw_app_ops import core
print(core.run(json.dumps({"op": sys.argv[1], "args": json.loads(sys.argv[2]), "lock_wait_s": 30, "id": "live"})))
"""


def docker(*args, check=True, timeout=120):
    return subprocess.run(["docker"] + list(args), env=DOCKER_ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, check=check, timeout=timeout)


def sh(cmd, timeout=120):
    p = docker("exec", "-e", "DISPLAY=:0", NAME, "bash", "-c", ". /work/dbus.env 2>/dev/null; " + cmd,
               check=False, timeout=timeout)
    return p.stdout


def req(op, args=None, timeout=60):
    p = docker("exec", "-e", "DISPLAY=:0", NAME, "bash", "-c",
               ". /work/dbus.env; python3 /work/req.py \"$0\" \"$1\"", op, json.dumps(args or {}), check=False,
               timeout=timeout)
    line = [x for x in p.stdout.splitlines() if x.startswith("{")][-1]
    return json.loads(line)


def wait_job(jid, limit=180):
    t0 = time.time()
    while time.time() - t0 < limit:
        st = req("core.job", {"id": jid})["receipt"]["state"]
        if st != "running":
            return st
        time.sleep(1)
    return "timeout"


def probe(path):
    out = sh("/opt/shotcut/Shotcut.app/ffprobe -v error -count_frames -show_entries "
             "stream=codec_type,codec_name,width,height,nb_read_frames -of json %s" % path)
    return json.loads(out)["streams"]


@pytest.fixture(scope="module")
def box():
    work = os.path.join(WORK_ROOT, "w%d" % os.getpid())
    os.makedirs(os.path.join(work, "home", ".cuw"), exist_ok=True)
    with open(os.path.join(work, "boot.sh"), "w") as f:
        f.write(BOOT)
    with open(os.path.join(work, "req.py"), "w") as f:
        f.write(REQ)
    with open(os.path.join(work, "passwd"), "w") as f:
        f.write("root:x:0:0:root:/root:/bin/bash\nuser:x:%d:%d:user:/work/home:/bin/bash\n" % (os.getuid(),
                                                                                             os.getgid()))
    docker("rm", "-f", NAME, check=False)
    docker("run", "-d", "--name", NAME, "--label", "cuw=1", "--network", "none", "--cpus", "6", "--memory", "8g",
           "--user", "%d:%d" % (os.getuid(), os.getgid()), "-e", "HOME=/work/home",
           "-v", "%s/passwd:/etc/passwd:ro" % work, "-v", "%s:/opt/shotcut/Shotcut.app:ro" % BUNDLE,
           "-v", "%s:/work/home/.cuw/cuw_app_ops:ro" % APP_OPS, "-v", "%s:/work" % work,
           "-v", "%s:/work/library:ro" % LIB, "-e", "DISPLAY=:0",
           IMAGE, "bash", "/work/boot.sh")
    for _ in range(120):
        if os.path.exists(os.path.join(work, "booted")):
            break
        time.sleep(0.5)
    else:
        pytest.fail("the container did not boot")
    yield work
    if os.environ.get("CUW_STUDIO_KEEP") != "1":
        docker("rm", "-f", NAME, check=False)
        shutil.rmtree(work, ignore_errors=True)


def test_shotcut_edits_show_and_export(box):
    r = req("shotcut.open_project", {"path": "/work/projects/live.mlt", "video_mode": "HD 720p 25 fps"}, timeout=90)
    assert r["ok"], r
    steps = [
        ("shotcut.add_clip", {"file": "/work/media/A_intro.mp4", "track": "V1", "start": "0"}),
        ("shotcut.add_clip", {"file": "/work/media/B_kitchen.mp4", "track": "V1", "start": "end"}),
        ("shotcut.add_clip", {"file": "/work/media/C_park.mp4", "track": "V1", "start": "end",
                              "source_in": "00:00:01.000", "source_out": "00:00:06.000"}),
        ("shotcut.add_clip", {"file": "/work/media/music.wav", "track": "A1", "start": "0"}),
        ("shotcut.add_clip", {"file": "/work/media/logo.png", "track": "V2", "start": "00:00:02.000",
                              "source_out": "3"}),
        ("shotcut.split_clip", {"track": "V1", "at": "00:00:04.000"}),
        ("shotcut.trim_clip", {"track": "V1", "clip": "B_kitchen.mp4", "new_start": "00:00:10.000",
                               "ripple": True}),
        ("shotcut.move_clip", {"track": "V1", "clip": "C_park.mp4", "to_start": "0"}),   # internal since loop 2
        ("shotcut.seek", {"time": "00:00:12.000"}),
        ("shotcut.remove_clip", {"track": "V1", "clip": "00:00:07.000"}),
        ("shotcut.set_filter", {"track": "V1", "clip": "C_park.mp4", "filter": "Fade In Video", "seconds": 1.5}),
        ("shotcut.set_filter", {"track": "V1", "clip": "C_park.mp4", "filter": "Text: Simple",
                                "text": "Riverside Park"}),
        ("shotcut.set_filter", {"track": "A1", "clip": "music.wav", "filter": "Gain / Volume", "level_db": -12}),
        ("shotcut.set_filter", {"track": "V1", "clip": "B_kitchen.mp4", "filter": "Mute"}),
    ]
    for op, args in steps:
        r = req(op, args)
        assert r["ok"], (op, r)
    st = req("shotcut.status", {"playhead": True})["receipt"]
    assert st["project"] == "/work/projects/live.mlt" and not st["modified"] and st["dialogs"] == []
    # loop 2: the playhead stayed at 00:00:12.000 through five reopening edits (seek, then remove and four filters)
    assert st["playhead"] == 300, st
    tl = req("shotcut.snapshot")["receipt"]["timeline"]
    v1 = [t for t in tl["tracks"] if t["name"] == "V1"][0]
    assert [(c["name"], c["start_tc"], c["end_tc"]) for c in v1["clips"]] == [
        ("C_park.mp4", "00:00:00.000", "00:00:05.000"), ("A_intro.mp4", "00:00:05.000", "00:00:09.000"),
        ("B_kitchen.mp4", "00:00:09.000", "00:00:15.000")]
    # the pointer's anchors resolve through the accessibility tree
    r = req("shotcut.locate", {"anchor": {"track": "V1", "clip": "B_kitchen.mp4"}})
    assert r["ok"] and r["detail"]["source"] == "atspi", r
    # export with Shotcut's melt and its Default preset
    r = req("shotcut.export", {"file": "/work/exports/live.mp4"})
    assert r["ok"], r
    assert wait_job(r["receipt"]["id"]) == "completed"
    streams = probe("/work/exports/live.mp4")
    v = [s for s in streams if s["codec_type"] == "video"][0]
    assert (v["width"], v["height"], int(v["nb_read_frames"])) == (1280, 720, 375)


def test_handbrake_encodes_a_range(box):
    if not os.path.exists(os.path.join(box, "exports", "live.mp4")):
        pytest.skip("needs the Shotcut export")
    r = req("handbrake.open_source", {"file": "/work/exports/live.mp4"})
    assert r["ok"], r
    r = req("handbrake.encode", {"destination": "/work/exports/web.mp4", "preset": "Fast 720p30",
                                 "start": "00:00:02", "end": "00:00:10"})
    assert r["ok"], r
    # the window shows the encode: its output name in Save As and its seconds in Range (through the a11y bus)
    assert r["detail"]["window"] == {"mirrored": True, "range": [2.0, 10.0], "save_as": "web.mp4"}, r["detail"]
    sh("import -window root /work/shot_hb_mirror.png >/dev/null 2>&1 || true")
    assert wait_job(r["receipt"]["id"]) == "completed"
    streams = probe("/work/exports/web.mp4")
    v = [s for s in streams if s["codec_type"] == "video"][0]
    assert (v["width"], v["height"]) == (1280, 720) and 195 <= int(v["nb_read_frames"]) <= 245
    assert req("handbrake.snapshot")["receipt"]["window_open"]
    # loop 2: the size and quality are shown too, and a repeat under another name keeps the window (no flash)
    pid = sh("pgrep -x ghb").split()
    r = req("handbrake.encode", {"destination": "/work/exports/small.mp4", "preset": "Fast 720p30", "width": 640,
                                 "height": 360, "quality_rf": 26})
    w = r["detail"]["window"]
    assert r["ok"] and w["mirrored"] and w["size"] == [640, 360] and w["quality_rf"] == 26.0, w
    pid2 = sh("pgrep -x ghb").split()
    assert pid2 != pid
    sh("import -window root /work/shot_hb_size.png >/dev/null 2>&1 || true")
    assert wait_job(r["receipt"]["id"]) == "completed"
    r = req("handbrake.encode", {"destination": "/work/exports/small2.mp4", "preset": "Fast 720p30", "width": 640,
                                 "height": 360, "quality_rf": 26})
    assert r["ok"] and r["detail"]["window"].get("kept") and r["detail"]["window"]["save_as"] == "small2.mp4", r
    assert sh("pgrep -x ghb").split() == pid2
    assert wait_job(r["receipt"]["id"]) == "completed"
    v = [s for s in probe("/work/exports/small2.mp4") if s["codec_type"] == "video"][0]
    assert (v["width"], v["height"]) == (640, 360)


def test_library_clips_filters_and_the_strip_through_melt(box):
    """Library footage through the tools and Shotcut's melt: the export's frame-code strip reads back as the edit the
 snapshot shows, Brightness and Opacity render, and Size, Position & Rotate puts the logo in its box."""
    import sys
    sys.path.insert(0, LIB)
    import codestrip
    import numpy as np
    with open(os.path.join(LIB, "library.json")) as f:
        lib = {it["id"]: it for it in json.load(f)["items"]}
    r = req("shotcut.open_project", {"path": "/work/projects/lib.mlt", "video_mode": "HD 720p 25 fps"}, timeout=90)
    assert r["ok"], r
    steps = [
        ("shotcut.add_clip", {"file": "/work/library/video/coffee_pour.mp4", "track": "V1", "start": "0",
                              "source_in": "00:00:02.000", "source_out": "00:00:06.000"}),
        ("shotcut.add_clip", {"file": "/work/library/video/pita_oven.mp4", "track": "V1", "start": "end",
                              "source_in": "00:00:01.000", "source_out": "00:00:04.000"}),
        ("shotcut.add_clip", {"file": "/work/library/video/city_street.mp4", "track": "V1", "start": "end",
                              "source_in": "00:00:12.000", "source_out": "00:00:15.000"}),
        ("shotcut.add_clip", {"file": "/work/library/logos/brindlewick_bakery_on_dark.png", "track": "V2",
                              "start": "00:00:01.000", "source_out": "00:00:08.000"}),
        ("shotcut.add_clip", {"file": "/work/library/audio/music/music_chopin_valse.mp3", "track": "A1",
                              "start": "0", "source_out": "00:00:10.000"}),
        ("shotcut.set_filter", {"track": "V2", "clip": "brindlewick_bakery_on_dark.png",
                                "filter": "Size, Position & Rotate", "rect": "900 60 320 128"}),
        ("shotcut.set_filter", {"track": "V2", "clip": "brindlewick_bakery_on_dark.png", "filter": "Opacity",
                                "percent": 80}),
        ("shotcut.set_filter", {"track": "V1", "clip": "pita_oven.mp4", "filter": "Brightness", "percent": 140}),
        ("shotcut.set_filter", {"track": "A1", "clip": "music_chopin_valse.mp3", "filter": "Gain / Volume",
                                "level_db": -12}),
        ("shotcut.move_clip", {"track": "V1", "clip": "city_street.mp4", "to_start": "0"}),
    ]
    for op, args in steps:
        r = req(op, args)
        assert r["ok"], (op, r)
    st = req("shotcut.status")["receipt"]
    assert st["project"] == "/work/projects/lib.mlt" and not st["modified"] and st["dialogs"] == []
    sh("import -window root /work/shot_library.png >/dev/null 2>&1 || true")
    r = req("shotcut.export", {"file": "/work/exports/lib.mp4"})
    assert r["ok"], r
    assert wait_job(r["receipt"]["id"]) == "completed"
    out = os.path.join(box, "exports", "lib.mp4")
    codes = codestrip.read_file(out)
    edl = [run[:3] + [run[3]] for run in codestrip.edit_list(codes)]
    c, p_, s_ = lib["coffee_pour"]["code"], lib["pita_oven"]["code"], lib["city_street"]["code"]
    assert edl == [[s_, 300, 374, 0], [c, 50, 149, 75], [p_, 25, 99, 175]], edl
    assert len(codes) == 250 and all(x is not None for x in codes)
    # Brightness: the pita span is brighter than the same source frames straight from the library
    def gray_frames(path, idx):
        w, h = 1280, 720
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             stdout=subprocess.PIPE, check=True).stdout
        fr = np.frombuffer(raw, np.uint8).reshape(-1, h, w)
        return fr[idx].astype(float)
    exp = gray_frames(out, [200])
    src = gray_frames(os.path.join(LIB, "video", "pita_oven.mp4"), [50])
    body = (slice(40, 700), slice(0, 880))       # away from the logo box and the strip
    assert exp[0][body].mean() > 1.15 * src[0][body].mean()
    # Size, Position & Rotate: the logo box differs from the footage under it; outside it the frame matches
    under = gray_frames(os.path.join(LIB, "video", "coffee_pour.mp4"), [100])[0]
    e = gray_frames(out, [125])[0]
    box_ = (slice(70, 180), slice(910, 1210))
    assert np.abs(e[box_] - under[box_]).mean() > 5           # measured 8.5: the logo's see-through parts match
    word = (slice(88, 122), slice(1010, 1205))                  # the light "Brindlewick" lettering itself
    assert np.abs(e[word] - under[word]).mean() > 15
    assert np.abs(e[300:700, 0:800] - under[300:700, 0:800]).mean() < 6


def test_handbrake_queue_start_accuracy_and_soft_subtitles(box):
    """Add To Queue then Start Queue on a library clip: the range starts where asked (read from the code strip), a
 soft subtitle track is mov_text tagged eng, and both files are written in order by one job."""
    import sys
    sys.path.insert(0, LIB)
    import codestrip
    with open(os.path.join(box, "media", "captions.srt"), "w") as f:
        f.write("1\n00:00:00,500 --> 00:00:02,000\nFresh from the oven\n\n2\n00:00:02,500 --> 00:00:03,800\n"
                "Every morning at seven\n")
    src = "/work/library/video/pita_oven.mp4"
    r = req("handbrake.open_source", {"file": src})
    assert r["ok"], r
    r = req("handbrake.add_to_queue", {"destination": "/work/exports/q_range.mp4", "preset": "Fast 720p30",
                                        "start": "00:00:02.000", "end": "00:00:06.000"})
    assert r["ok"] and r["receipt"]["waiting"] == 1, r
    r = req("handbrake.add_to_queue", {"destination": "/work/exports/q_subs.mp4", "preset": "Fast 720p30",
                                        "end": "00:00:04.000", "subtitle_file": "/work/media/captions.srt"})
    assert r["ok"] and r["receipt"]["waiting"] == 2, r
    assert not os.path.exists(os.path.join(box, "exports", "q_range.mp4"))     # nothing starts before Start Queue
    r = req("handbrake.start_queue", {})
    assert r["ok"] and r["receipt"]["state"] == "running", r
    assert wait_job(r["receipt"]["id"], limit=300) == "completed"
    codes = codestrip.read_file(os.path.join(box, "exports", "q_range.mp4"))
    readable = [c for c in codes if c is not None]
    assert readable and readable[0][1] in range(50 - 12, 50 + 13), readable[:3]    # 2.0 s at 25 fps, within 0.5 s
    assert abs(readable[-1][1] - 149) <= 12, readable[-3:]
    out = sh("/opt/shotcut/Shotcut.app/ffprobe -v error -show_entries stream=codec_type,codec_name:"
             "stream_tags=language -of json /work/exports/q_subs.mp4")
    subs = [s for s in json.loads(out)["streams"] if s["codec_type"] == "subtitle"]
    assert len(subs) == 1 and subs[0]["codec_name"] == "mov_text" and subs[0]["tags"]["language"] == "eng", subs
    snap = req("handbrake.snapshot")["receipt"]
    assert snap["queue"] == [] and snap["preset"] == "Fast 720p30"


def test_shotcut_elided_title_and_a_live_player(box):
    """A window that is not maximized elides a long project path at the left of its title ("…" first): the ops
 still know the project (from Shotcut's log) and every edit lands. With no sound server in the box, Shotcut was
 started with SDL's dummy audio, so its player shows the picture instead of staying black."""
    import numpy as np
    from PIL import Image
    folder = "/work/projects/a_rather_long_folder_for_the_spring_campaign"
    sh("mkdir -p %s" % folder)
    path = folder + "/meet_the_team_interview_rough_cut.mlt"
    r = req("shotcut.open_project", {"path": path, "video_mode": "HD 720p 25 fps"}, timeout=90)
    assert r["ok"], r
    sh("wmctrl -r ' - Shotcut' -b remove,maximized_vert,maximized_horz; wmctrl -r ' - Shotcut' -e 0,40,40,1000,800")
    time.sleep(1.0)
    title = [l for l in sh("wmctrl -l").splitlines() if l.endswith(" - Shotcut")][0]
    assert "…" in title and path not in title, title
    r = req("shotcut.add_clip", {"file": "/work/library/video/interview_abena_take2.mp4", "track": "V1",
                                 "start": "0", "source_in": "00:00:00.000", "source_out": "00:00:06.000"})
    assert r["ok"], r
    r = req("shotcut.split_clip", {"track": "V1", "at": "00:00:03.000"})
    assert r["ok"], r
    st = req("shotcut.status")["receipt"]
    assert st["project"] == path and st["elided"] and not st["modified"] and st["dialogs"] == [], st
    tl = req("shotcut.snapshot")["receipt"]["timeline"]
    v1 = [t for t in tl["tracks"] if t["name"] == "V1"][0]
    assert [(c["start_tc"], c["end_tc"]) for c in v1["clips"]] == [("00:00:00.000", "00:00:03.000"),
                                                                   ("00:00:03.000", "00:00:06.000")]
    # the player shows the picture, not a black box: the frame's own code strip reads back from a screenshot of the
    # player's frame area, which locate found through the accessibility tree in a window that is not maximized
    import sys
    sys.path.insert(0, LIB)
    import codestrip
    loc = req("shotcut.locate", {"anchor": {"player": [0.5, 0.5]}})
    assert loc["ok"] and loc["detail"]["source"] == "atspi", loc
    x0, y0, x1, y1 = loc["detail"]["frame_rect"]
    win = [l.split() for l in sh("wmctrl -l -G").splitlines() if l.endswith(" - Shotcut")][0]
    wx, wy, ww, wh = (int(v) for v in win[2:6])      # Shotcut keeps a minimum width (1451 px here), not 1000
    assert wx <= x0 < x1 <= wx + ww and wy <= y0 < y1 <= wy + wh and wx + ww < 1900, (x0, y0, x1, y1, win[2:6])
    sh("import -window root /work/shot_elided.png >/dev/null 2>&1")
    shot = Image.open(os.path.join(box, "shot_elided.png")).convert("L")
    frame = np.asarray(shot.crop((x0, y0, x1, y1)).resize((1280, 720), Image.BILINEAR), dtype=np.uint8)
    assert frame[40:700].mean() > 25 and frame[40:700].std() > 8, (frame.mean(), frame.std())
    got = codestrip.read_gray(frame)
    assert got is not None and got[0] == 33, got
    sh("wmctrl -r ' - Shotcut' -b add,maximized_vert,maximized_horz")
    # setup's panel helper: the Notes panel shown and raised through its toolbar button, twice (idempotent)
    for _ in range(2):
        r = req("shotcut.show_panel", {"panel": "Notes"})
        assert r["ok"] and r["detail"]["shown"], r
    st = req("shotcut.status")["receipt"]
    assert not st["modified"] and st["dialogs"] == [], st


def test_loop3_dissolve_source_tab_seek_and_handbrake_crop_rate(box):
    """Loop 3: a dissolve made with trim_clip renders through melt as a
 real cross-fade and Shotcut keeps it on its own Save; seek works with the player's Source tab in front; and a
 HandBrake encode with a crop and a constant frame rate shows both in the window and in the file."""
    import numpy as np
    r = req("shotcut.open_project", {"path": "/work/projects/dis.mlt", "video_mode": "HD 720p 25 fps"}, timeout=90)
    assert r["ok"], r
    for op, args in (("shotcut.add_clip", {"file": "/work/media/A_intro.mp4", "track": "V1", "start": "0"}),
                     ("shotcut.add_clip", {"file": "/work/media/B_kitchen.mp4", "track": "V1", "start": "end"}),
                     ("shotcut.trim_clip", {"track": "V1", "clip": "B_kitchen.mp4", "dissolve_s": 0.4})):
        r = req(op, args)
        assert r["ok"], (op, r)
    st = req("shotcut.status")["receipt"]
    assert not st["modified"] and st["dialogs"] == [], st
    tl = req("shotcut.snapshot")["receipt"]["timeline"]
    v1 = [t for t in tl["tracks"] if t["name"] == "V1"][0]
    assert [(c["type"], c["start"], c["end"]) for c in v1["clips"]] == [
        ("clip", 0, 190), ("transition", 190, 200), ("clip", 200, 390)], v1
    sh("import -window root /work/shot_dissolve.png >/dev/null 2>&1 || true")
    r = req("shotcut.export", {"file": "/work/exports/dis.mp4"})
    assert r["ok"] and wait_job(r["receipt"]["id"]) == "completed", r

    def gray(path, n):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "select=eq(n\\,%d)" % n, "-frames:v", "1",
                              "-s", "160x90", "-pix_fmt", "gray", "-f", "rawvideo", "-"], stdout=subprocess.PIPE,
                             check=True).stdout
        return np.frombuffer(raw, np.uint8).astype(float)
    out = os.path.join(box, "exports", "dis.mp4")
    a, b = gray(os.path.join(box, "media", "A_intro.mp4"), 195), gray(os.path.join(box, "media", "B_kitchen.mp4"), 5)
    f = gray(out, 195)
    w = float((f - a) @ (b - a) / ((b - a) @ (b - a)))
    assert 0.35 < w < 0.65, w                   # measured 0.49: the middle of the dissolve is half of each clip
    # Shotcut's own Save keeps the transition (ctrl+s in its window)
    sh("wmctrl -a ' - Shotcut'; xdotool key ctrl+s; sleep 1.5")
    text = open(os.path.join(box, "projects", "dis.mlt")).read()
    assert text.count("<property name=\"shotcut:transition\">lumaMix</property>") == 1
    # the Source tab in front (a clip opened on its own), then a seek: the timeline's playhead moves
    sh("python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('/tmp/shotcut-file-open'); "
       "s.sendall(b'/work/media/C_park.mp4'); s.close()\"; sleep 2")
    r = req("shotcut.seek", {"time": "00:00:12.000"})
    assert r["ok"] and r["detail"]["from_source_tab"] is True, r
    st = req("shotcut.status", {"playhead": True})["receipt"]
    assert st["playhead"] == 300 and not st["modified"] and st["dialogs"] == [], st
    # HandBrake: crop and a constant frame rate, shown in the window, then in the file
    r = req("handbrake.open_source", {"file": "/work/exports/dis.mp4"})
    assert r["ok"], r
    r = req("handbrake.encode", {"destination": "/work/exports/crop.mp4", "preset": "Fast 720p30",
                                 "crop": "140 140 0 0", "frame_rate": "25"})
    w = r["detail"]["window"]
    assert r["ok"] and w["mirrored"] and w["crop"] == [140, 140, 0, 0] and w["frame_rate"] == "25", w
    sh("import -window root /work/shot_hb_crop.png >/dev/null 2>&1 || true")
    assert wait_job(r["receipt"]["id"]) == "completed"
    out = sh("/opt/shotcut/Shotcut.app/ffprobe -v error -select_streams v -show_entries "
             "stream=width,height,avg_frame_rate -of json /work/exports/crop.mp4")
    v = json.loads(out)["streams"][0]
    assert (v["width"], v["height"], v["avg_frame_rate"]) == (1280, 440, "25/1"), v
