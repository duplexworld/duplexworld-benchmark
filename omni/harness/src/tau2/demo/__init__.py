# the demo kit every world's demo builder uses (record readers, media, page shell, inputs and outputs tab)
"""The demo kit: the parts every world's demo page shares. A world's builder keeps only its own words and evidence;
everything here is world-neutral (no world, scenario, sheet, person or setting is named; speaker names are
parameters with the defaults "the user" and "the agent").

Where pages go: a call's page is ``<world>/experiments/scenarios/<scenario>/<settings label>/<call>/page``, next to
its ``record``; world-level pages (index, prompts) go to ``<world>/experiments/world/demo``.

API (``from tau2.demo import...``):

Records (``tau2.demo.record``)
 ``Episode(calc_dir)`` one call record, read once (``ev(kind)``, ``t_of``, ``duration``, ``voiced_runs``,
 ``paths``, ``scenario``, ``settings``, ``settings_label``, ``slug``, ``offline``)
 ``call_paths(calc_dir) -> CallPaths`` world root, scenario, settings label, call, record and page folders of a record
 ``find_calc_dirs(path)`` the ``calc`` folders under a calc folder, record, call or run root
 ``find_call_records(world_root, scenario=None, label=None)`` every call record of a world
 ``settings_from_label(label, names)`` ``{setting: bool}`` from a settings label and the world's setting names
 ``user_turns(ep)``, ``agent_turns(ep)`` transcript turns with played times, and where their words came from
 ``tool_calls(ep, labels=None, summarize=summarize_args)`` the agent's tool calls with outcome and hold
 ``screen_events(ep, dur, labels=None, end_labels=None)`` notifications, pointer, stop and end markers
 ``frame_timeline(ep)``, ``user_frames(ep)``, ``agent_frame_file(ep, cid)``, ``frame_facts(ep)`` screen images
 ``msg_text(m)``, ``setup_as_sent(ep)``, ``io_tools(setup, kinds=None)``, ``models(ep)`` what each side was given
 ``spend_block(ep)``, ``money(sp)``, ``spend_label(sp)`` measured spend
Media (``tau2.demo.media``)
 ``find_ffmpeg(explicit=None)`` an explicit path, else ``$DWO_FFMPEG``, else PATH
 ``build_audio(ep, ff, dur, build, out_dir, turns)``, ``build_video(ep, ff, dur, build, out_dir, mix_wav)``
Page shell (``tau2.demo.shell``)
 ``page(title, desc, body, script="", extra_css="")``, ``page_index(title, desc, body, extra_css="", script="")``,
 ``data_script(json_text)``, ``CSS``, ``EXTRA_CSS``, ``INDEX_CSS``, ``PLAYER_JS``, ``WAVE_JS``, ``THEME_JS``
Inputs and outputs tab (``tau2.demo.io``, imported as a module: ``from tau2.demo import io as demo_io``)
 ``render(io)``, ``wrap(call_html, io)``, ``tabs_html``, ``pre(text, summary, kind=...)``, ``tool_html(tool)``,
 ``io_pair(ep, fx, out_dir,...)``, ``trigger_words``, ``activity_words``, ``coverage_words``, ``CSS``, ``JS``
Timeline (``tau2.demo.timeline``, imported as a module: ``from tau2.demo import timeline``)
 ``CSS``, ``JS``: the timeline's hover and scrub controls and the copyable transcript
Core (``tau2.demo.core``)
 ``jload``, ``jlines``, ``fnum``, ``r3``, ``fmt_t``, ``fmt_t_tenths``, ``esc``, ``short``, ``expand_env``;
 the dash guard ``nodash``, ``clean``, ``visible_dashes``, ``write_checked``;
 exact statistics ``cp_interval``, ``fmt_ci``, ``fisher_two_sided``, ``fmt_p``

Example, one call page::

 import json
 from tau2.demo import (PLAYER_JS, Episode, agent_turns, build_audio, build_video, data_script, find_ffmpeg, page,
 screen_events, tool_calls, user_turns)
 ep = Episode(calc_dir)
 out, ff, dur = ep.paths.page, find_ffmpeg, ep.duration
 (out / ".build").mkdir(parents=True, exist_ok=True)
 turns = sorted(user_turns(ep)[0] + agent_turns(ep)[0], key=lambda t: t["start"])
 audio = build_audio(ep, ff, dur, out / ".build", out, turns)
 video = build_video(ep, ff, dur, out / ".build", out, audio.pop("mix_wav"))
 data = dict(episode=dict(duration_s=dur), turns=turns, tools=tool_calls(ep), screen=screen_events(ep, dur),
 player=dict(names=dict(user="the user", agent="the agent")))
 body = '<video id="v" data-src="episode.mp4" controls></video>...' + data_script(json.dumps(data))
 (out / "index.html").write_text(page("A call", "One call", body, "<script>%s</script>" % PLAYER_JS))
"""

from tau2.demo import io, timeline
from tau2.demo.core import (
    clean,
    cp_interval,
    esc,
    expand_env,
    fisher_two_sided,
    fmt_ci,
    fmt_p,
    fmt_t,
    fmt_t_tenths,
    fnum,
    jlines,
    jload,
    nodash,
    r3,
    short,
    visible_dashes,
    write_checked,
)
from tau2.demo.media import build_audio, build_video, find_ffmpeg
from tau2.demo.record import (
    END_LABELS,
    HOST_TOOLS,
    NOTIFICATION_BOX,
    PERCEPTION_TOOLS,
    SCREEN_LABELS,
    CallPaths,
    Episode,
    agent_frame_file,
    agent_turns,
    call_paths,
    find_calc_dirs,
    find_call_records,
    frame_facts,
    frame_timeline,
    io_tools,
    models,
    money,
    msg_text,
    screen_events,
    settings_from_label,
    setup_as_sent,
    spend_block,
    spend_label,
    summarize_args,
    tool_calls,
    user_frames,
    user_turns,
)
from tau2.demo.shell import (
    CSS,
    EXTRA_CSS,
    INDEX_CSS,
    PLAYER_JS,
    THEME_JS,
    THEME_KEY,
    WAVE_JS,
    data_script,
    page,
    page_index,
)

__all__ = [
    "io",
    "clean",
    "cp_interval",
    "esc",
    "expand_env",
    "fisher_two_sided",
    "fmt_ci",
    "fmt_p",
    "fmt_t",
    "fmt_t_tenths",
    "fnum",
    "jlines",
    "jload",
    "nodash",
    "r3",
    "short",
    "visible_dashes",
    "write_checked",
    "build_audio",
    "build_video",
    "find_ffmpeg",
    "CSS",
    "EXTRA_CSS",
    "INDEX_CSS",
    "PLAYER_JS",
    "THEME_JS",
    "THEME_KEY",
    "WAVE_JS",
    "data_script",
    "page",
    "page_index",
    "END_LABELS",
    "HOST_TOOLS",
    "NOTIFICATION_BOX",
    "PERCEPTION_TOOLS",
    "SCREEN_LABELS",
    "CallPaths",
    "Episode",
    "agent_frame_file",
    "agent_turns",
    "call_paths",
    "find_calc_dirs",
    "find_call_records",
    "frame_facts",
    "frame_timeline",
    "io_tools",
    "models",
    "money",
    "msg_text",
    "screen_events",
    "settings_from_label",
    "setup_as_sent",
    "spend_block",
    "spend_label",
    "summarize_args",
    "tool_calls",
    "user_frames",
    "user_turns",
]
