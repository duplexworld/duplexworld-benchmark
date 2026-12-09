# tests of the run viewer (tau2.demo.viewer): the page renders from a run description, shows the tiles,
# the scenario cut to the call's mode at the top and the other raw texts at the bottom exactly as given, escapes
# everything, shows the scenario's stages and rubrics with or without results, makes the filmstrip's thumbnails, and
# refuses what it cannot draw
import html
import json
import re
import subprocess

import pytest

from tau2.demo import find_ffmpeg
import yaml

from tau2.demo.viewer import SCHEMA, check_run, crop_scenario, make_thumbs, read_thumbs, render_viewer

RAW = "\n# A prompt <as sent>\nKeep   these  spaces.\n\tand a tab & an ampersand\n"
SCEN = """# a scenario: its comments are kept
scenario: 1
title: a cake

user_prompt:
  audio_visual:
    role: a baker                # who the user is
    goal: >-
      Bake the cake you point at.

  voice:
    role: a baker
    goal: >-
      Bake the cake you name.

# how a call is judged
evaluation:
  stages:
    - id: ST1
      name: The cake
      check: {by: ours, reads: [final file], cells_equal: {range: A1:B2, to: answer_key}}
  rubrics:
    - id: R1
      name: The cake the user means
      modes: [audio_visual, voice]
      by_mode:                   # per mode
        audio_visual:
          reached: {text: The user pointed at the cake, user_pointed: cake}
          check: {by: ours, reads: [call log], pointed: cake}
        voice:
          reached: {text: The user named the cake, user_said: [cake]}
          check: {by: ours, reads: [call log], named: cake}
    - id: R2
      name: The pop-up
      modes: [audio_visual]
      reached: {text: The pop-up was shown}
      check: {by: ours, reads: [call log], never: rename}
    - id: R3
      name: The phone's own rubric
      modes: [voice]
      check: {by: ours, reads: [call log]}
calc:
  user:
    tts: {model: eleven_v4}
"""


def _run(**over):
    run = dict(
        schema=SCHEMA, title="Task 1: <the> orders", back="../index.html",
        links=[dict(label="details.html", href="details.html")],
        tiles=[dict(label="World", value="SomeWorld"), dict(label="Agent model", value="model-x", tone="agent", title="Voice A"),
               dict(label="User LLM", value=None, tone="user")],
        scenario=dict(name="scenario.yaml", source="config/scenarios/s1.yaml", text=SCEN, mode="audio_visual", note="Edited since this call"),
        texts=[dict(name="world_policy.md", source="prompts/world_policy.md", text="Be kind.\n", note="Not hashed in this record"),
               dict(name="Agent system prompt", source="setup.json", text=RAW)],
        evaluation_source="config/scenarios/s1.yaml: evaluation",
        video=dict(file="episode.mp4", poster="poster.jpg"),
        thumbs=dict(dir="thumbs", every_s=2.0, n=15, width=384, height=216), duration_s=30.0,
        voices=dict(hz=2, user=[0, 50], agent=[80, 0]),
        turns=[dict(side="user", start=1.0, end=3.0, text="Hi </script><b>there</b>"),
               dict(side="agent", start=4.0, end=6.0, text="Hello.")],
        tools=[dict(side="agent", t=7.0, t_end=8.0, name="bake", args="cake", status="done", held=[7.0, 7.5], vision=False),
               dict(side="agent", t=9.0, t_end=9.4, name="zoom", args="the oven", status="done", held=False, vision=True),
               dict(side="user", t=2.0, t_end=2.0, name="point_at", args="the oven", status="done", held=False)],
        frames=[0.0, 1.0, 2.0, 6.5],
        front=[dict(t=0.0, t_end=30.0, label="Oven app", detail="oven.txt")],
        events=[dict(t=10.0, t_end=12.0, kind="popup", label="Pop-up", detail="Ding"),
                dict(t=1.5, t_end=None, kind="pointer", label="oven_door", detail="The user's pointer moves to oven_door"),
                dict(t=29.0, t_end=None, kind="call", label="Call end", detail="")],
        stages=[dict(id="ST1", name="The cake", after=None, check="A cake exists.", by="By us \u00b7 Reads the final file", result=None)],
        rubrics=[dict(id="R1", name="The timer", reached="The timer rang", check="It waited.",
                      result=dict(**{"pass": False, "reached": True, "applicable": True, "note": "It stopped baking"})),
                 dict(id="R2", name="The pop-up", reached="The pop-up was shown", check="It said so.",
                      result=dict(**{"pass": None, "reached": None, "applicable": False, "note": "Not applicable in voice"}))],
    )
    run.update(over)
    return run


def _data(page):
    return json.loads(re.search(r'<script id="run" type="application/json">(.*?)</script>', page, re.S).group(1))


def test_the_page_carries_the_tiles_the_raw_texts_the_run_and_the_evaluation():
    page = render_viewer(_run())
    assert "<title>Task 1: &lt;the&gt; orders</title>" in page
    # tile labels are written in sentence case and shown in capitals; a value in words is set in the text face, an id
    # or a model name in monospace, exactly as given
    assert '<span class="k">World</span><span class="v w">SomeWorld</span>' in page
    assert '<div class="tile agent" title="Voice A"><span class="k">Agent model</span><span class="v">model-x</span>' in page
    assert '<span class="k">User LLM</span><span class="v w">Not recorded</span>' in page
    assert ".tile .k{" in page and "text-transform:uppercase" in page
    # the raw texts are collapsed blocks named as given, holding the text exactly (the newline after <pre> is eaten
    # by the HTML parser, so the text's own first line survives); a file name keeps its case, in monospace
    assert '<details class="txt"><summary><span class="nm">Agent system prompt</span>' in page
    assert '<summary><span class="nm file">world_policy.md</span>' in page
    assert '<pre class="raw">\n' + html.escape(RAW) + "</pre>" in page
    assert "Not hashed in this record" in page and "4 lines" in page
    # the scenario is the one raw text open at the top, cut to the call's mode and named so
    assert page.count('<details class="txt" open>') == 1
    assert '<span class="nm file wide">scenario.yaml (audio-visual)</span>' in page and "Edited since this call" in page
    # no hand-made scenario columns any more, and the sides are always the user and the agent
    for gone in ("What the user knows", "Distractors", "Who the user is", "Gemini"):
        assert gone not in page
    assert '<div class="who">The user</div>' in page and '<div class="who">The agent</div>' in page
    data = _data(page)
    assert data["turns"][0]["text"] == "Hi </script><b>there</b>"   # the data block holds the text exactly
    assert "</script><b>" not in page.split('id="run"', 1)[1].split("</script>", 1)[0]  # and cannot close its own tag
    assert data["frames"] == [0.0, 1.0, 2.0, 6.5] and data["thumbs"]["n"] == 15 and data["front"][0]["label"] == "Oven app"
    assert data["tools"][1]["vision"] is True and data["tools"][0]["held"] == [7.0, 7.5]
    assert [x["kind"] for x in data["events"]] == ["popup", "pointer", "call"]
    for label in ("Video", "Timeline", "Transcript", "Stages", "Rubrics", "Results"):
        assert '<div class="lbl">%s' % label in page
    assert "<small>config/scenarios/s1.yaml: evaluation</small>" in page
    assert '<td class="res none">Not scored</td>' in page                 # ST1 has no result
    assert '<div class="by">By us \u00b7 Reads the final file</div>' in page
    assert '<span class="verdict fail">No</span>' in page and "It stopped baking" in page
    assert '<span class="verdict na">Not applicable</span>' in page      # R2 does not count in this call's mode
    assert 'href="details.html"' in page and 'src="episode.mp4"' in page and "&larr; All calls" in page


def test_the_page_says_its_own_words_in_sentence_case():
    page = render_viewer(_run())
    for old in ("not scored", ">fit<", "follow the video", "all calls", "rubrics passed", "no tool calls yet"):
        assert old not in page
    for new in ("Not scored", ">Fit<", "Follow the video", "No tool calls yet", "Play span", "Zoom to span", "Frames sent", "Pop-ups"):
        assert new in page


def test_the_results_panel_counts_stages_and_only_the_rubrics_that_apply():
    page = render_viewer(_run())
    panel = page.split('<aside class="res" id="res">', 1)[1].split("</aside>", 1)[0]
    assert '<div class="rhead ns"><b>Not scored</b><small>No checker result yet</small></div>' in panel
    assert 'Rubrics <b>0 / 1</b>' in panel                                # R2 is not applicable, so it is not counted
    assert '<span class="rs">Not applicable</span></span><span class="rm">n/a</span>' in panel
    scored = _run(stages=[dict(id="ST1", name="The cake", check="A cake.", result=dict(**{"pass": True}))])
    panel = render_viewer(scored).split('<aside class="res" id="res">', 1)[1]
    assert '<div class="rhead ok"><b>Pass</b><small>Stages 1 / 1</small></div>' in panel
    assert '<span class="rid">S1</span>' in panel


def test_a_run_without_screen_data_still_renders():
    page = render_viewer(_run(thumbs=None, frames=None, front=None, events=None, voices=None, tiles=None, texts=None))
    data = _data(page)
    assert data["thumbs"] is None and data["frames"] is None
    assert '<div class="tiles">' not in page and '<div class="texts">' not in page


def test_a_scenario_without_stages_or_rubrics_says_so():
    page = render_viewer(_run(stages=[], rubrics=[]))
    assert page.count("This scenario defines none yet.") == 2


@pytest.mark.parametrize("over, error", [
    (dict(schema="dwo-viewer-1"), "schema"),
    (dict(turns=[dict(side="bot", start=0, end=1, text="x")]), "side must be user or agent"),
    (dict(tools=[dict(side="robot", t=0, name="x")]), "side must be user or agent"),
    (dict(tiles=[dict(value="x")]), "tile needs a label"),
    (dict(texts=[dict(name="x.md")]), "a text needs a name and its text"),
])
def test_bad_descriptions_are_refused(over, error):
    with pytest.raises(ValueError, match=error):
        check_run(_run(**over))


def test_no_dashes_reach_the_page():
    with pytest.raises(ValueError, match="em or en dash"):
        render_viewer(_run(title="A \u2014 B"))
    with pytest.raises(ValueError, match="em or en dash"):
        render_viewer(_run(texts=[dict(name="x.md", text="a \u2013 b")]))
    with pytest.raises(ValueError, match="double hyphen"):
        render_viewer(_run(tiles=[dict(label="end reason", value="a -- b")]))
    # a raw text is shown as it was sent: a markdown rule there is not punctuation of the page's own
    assert "\n---\n" in render_viewer(_run(texts=[dict(name="x.md", text="a\n---\nb")]))


def test_thumbnails_are_made_every_two_seconds_and_read_back(tmp_path):
    ff = find_ffmpeg()
    if not ff:
        pytest.skip("no ffmpeg")
    video = tmp_path / "v.mp4"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=5",
                    "-pix_fmt", "yuv420p", str(video)], check=True)
    page = tmp_path / "page"
    (page / "thumbs").mkdir(parents=True)
    (page / "thumbs" / "stale.jpg").write_bytes(b"x")   # an earlier set is replaced
    got = make_thumbs(ff, video, page / "thumbs", every_s=2.0, width=96)
    assert got == dict(dir="thumbs", every_s=2.0, n=3, width=96, height=54)
    assert sorted(f.name for f in (page / "thumbs").iterdir()) == ["0000.jpg", "0001.jpg", "0002.jpg", "thumbs.json"]
    assert read_thumbs(page) == got and read_thumbs(tmp_path) is None and read_thumbs(None) is None


def test_the_scenario_is_cut_to_the_calls_mode_as_written():
    av = crop_scenario(SCEN, "audio_visual")
    doc = yaml.safe_load(av)
    assert list(doc["user_prompt"]) == ["audio_visual"]
    r1, r2 = doc["evaluation"]["rubrics"]                      # R3 is scored only in voice: cut whole
    assert list(r1["by_mode"]) == ["audio_visual"] and r1["by_mode"]["audio_visual"]["check"]["pointed"] == "cake"
    assert r2["id"] == "R2" and doc["calc"] == {"user": {"tts": {"model": "eleven_v4"}}} and doc["title"] == "a cake"
    # the rest is the file as written, its comments kept; a comment marks each cut, at the indent of what it replaces
    for kept in ("# a scenario: its comments are kept", "    role: a baker                # who the user is", "# how a call is judged",
                 "      by_mode:                   # per mode", "      check: {by: ours, reads: [final file], cells_equal: {range: A1:B2, to: answer_key}}"):
        assert kept + "\n" in av
    assert "  # voice: not shown, this call is audio-visual\n" in av and "Bake the cake you name" not in av
    assert "        # voice: not shown, this call is audio-visual\n" in av and "named: cake" not in av
    assert "    # R3: not shown, scored only in voice calls and this call is audio-visual\n" in av and "phone's own" not in av
    voice = yaml.safe_load(crop_scenario(SCEN, "voice"))
    assert list(voice["user_prompt"]) == ["voice"]
    assert [r["id"] for r in voice["evaluation"]["rubrics"]] == ["R1", "R3"]   # R2 is audio-visual only
    assert list(voice["evaluation"]["rubrics"][0]["by_mode"]) == ["voice"]
    assert "    # R2: not shown, scored only in audio-visual calls and this call is voice\n" in crop_scenario(SCEN, "voice")
    # no mode, or text that is not such a scenario, comes back as it is
    for text, mode in ((SCEN, None), ("title: a cake\n", "voice"), ("a: [unclosed\n", "voice"), ("- just\n- a list\n", "voice")):
        assert crop_scenario(text, mode) == text


def test_the_scenario_is_at_the_top_and_the_other_prompts_at_the_bottom():
    page = render_viewer(_run())
    order = [page.index(x) for x in ('<div class="tiles">', 'id="scenario"', 'id="video"', 'id="timeline"', 'id="transcript"',
                                     'id="stages"', 'id="rubrics"', 'id="prompts"', "<footer>")]
    assert order == sorted(order)
    header = page.split("<header>", 1)[1].split("</header>", 1)[0]
    assert 'id="scenario"' in header and "world_policy.md" not in header and "Agent system prompt" not in header
    scen = page.split('id="scenario"', 1)[1].split("</details>", 1)[0]
    assert "Bake the cake you point at." in scen and "Bake the cake you name." not in scen   # cut to audio-visual
    assert ".scen pre.raw{height:46vh" in page                    # a fixed-height box that scrolls
    prompts = page.split('id="prompts"', 1)[1].split("</section>", 1)[0]
    assert '<div class="lbl">Prompts and tools' in prompts and prompts.count('<details class="txt">') == 2   # collapsed
    voice = render_viewer(_run(scenario=dict(name="scenario.yaml", text=SCEN, mode="voice")))
    assert "scenario.yaml (voice)" in voice and "Bake the cake you name." in voice and "Bake the cake you point at." not in voice
    bare = render_viewer(_run(scenario=None, texts=None))
    assert 'id="scenario"' not in bare and 'id="prompts"' not in bare


def test_a_note_says_not_reached_once_and_a_long_note_folds():
    rub = [dict(id="R1", name="The timer", reached="The timer rang", check="It waited.",
                result={"pass": False, "reached": False, "applicable": True, "note": "Not reached: the timer never rang"})]
    page = render_viewer(_run(rubrics=rub))
    assert '<span class="nr">Not reached</span><div class="note">The timer never rang</div>' in page
    long_note = "chart absent (charts read: " + ", ".join("Sheet1!$C$%d:$G$%d" % (i, i) for i in range(2, 40)) + ")"
    page = render_viewer(_run(stages=[dict(id="ST1", name="The chart", check="A chart.", result={"pass": False, "note": long_note})]))
    assert '<div class="note long"><div class="nt">%s</div><button class="more" type="button"' % html.escape(long_note) in page


def test_the_back_link_has_its_fallbacks():
    page = render_viewer(_run(back="../../world/index.html", back_alt=["../index.html"]))
    assert '<a class="back" id="back" href="../../world/index.html" data-alt="../index.html">' in page
    assert 'data-alt' not in render_viewer(_run()).split("<h1>", 1)[0]


def test_a_harness_failure_rubric_is_shown_and_left_out_of_the_count():
    rubrics = [dict(id="R1", name="the spot", reached="the user pointed", check="It placed the chart.",
                    result={"pass": None, "valid": False, "reached": False, "harness_failure": True,
                            "note": "Harness failure, not scored: the user never pointed, though the user asked for the chart"}),
               dict(id="R2", name="the pop-up", reached="shown", check="No rename.", result={"pass": True, "reached": True, "note": ""})]
    page = render_viewer(_run(rubrics=rubrics))
    assert "Harness failure, not scored" in page and "the user never pointed" in page
    assert "1 / 1" in page  # only R2 counts
