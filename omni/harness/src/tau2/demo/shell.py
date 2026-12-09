# the demo page shell: theme tokens and CSS, the episode player and waveform scripts, the theme toggle
"""The page shell every demo page shares: ``page`` (one call, or any page with the episode CSS), ``page_index`` (an
index or results page), the CSS (``CSS`` base and theme tokens, ``EXTRA_CSS`` chapters, ledgers and picture strips,
``INDEX_CSS`` cards and score tables) and three scripts:

``PLAYER_JS`` the episode player: video, timeline lanes and transcript rail, kept in sync. It reads the page's
 ``data_script`` block: ``episode.duration_s``, ``turns``, ``tools``, ``screen``, and optionally
 ``beats``, ``uact``, ``front``, ``frames_sent`` or ``frames_t``, ``a11y_t`` and ``player``:
 ``{lanes: [...], names: {user, agent, user_role, agent_role}, apps: [{id, label}], scroll_on_seek,
 speakers: {<id>: {name, role}}}``. The page holds ``video#v[data-src]``, ``#vstat``, ``#tracks``,
 ``#tr``, ``#p-user``, ``#p-agent``, ``#p-tool`` and ``#clock``. A turn with a ``note`` shows it under
 its text in the rail. A third party (for example a person the user talks to) is a ``speakers`` entry:
 its turns go to the lane of that id when ``lanes`` has one, and light ``#p-<id>``; the page styles
 ``.seg.<id>`` and ``.tr.<id>``.
``WAVE_JS`` chapter buttons (``data-chap``), picture view toggles (``data-eye``, ``data-mode``) and the two-voice
 waveform strip (``canvas#wave``); ``wave_marks`` [{t, dur, label}] are drawn as red bands.
``THEME_JS`` the light, dark and auto toggle on ``#theme`` (kept in localStorage under ``THEME_KEY``); ``page``
 always includes it.
"""

from __future__ import annotations

from tau2.demo.core import esc

__all__ = [
    "THEME_KEY",
    "CSS",
    "EXTRA_CSS",
    "INDEX_CSS",
    "PLAYER_JS",
    "WAVE_JS",
    "THEME_JS",
    "page",
    "page_index",
    "data_script",
]

THEME_KEY = "dwo-theme"

CSS = r"""
:root{
  --bg:#f5f6f8; --surface:#ffffff; --surface-2:#f0f2f5; --text:#16191d; --muted:#5b6470; --line:#dfe3e8;
  --accent:#2f5bd3; --user:#7048e8; --user-soft:#ece6ff; --agent:#0c8a78; --agent-soft:#dcf3ee;
  --tool:#b86200; --tool-soft:#fdeedd; --beat:#334155; --screen:#9b2c6f;
  --ok:#1b7a43; --ok-soft:#e1f4e8; --bad:#b4302a; --bad-soft:#fbe5e3; --na:#6b7280; --na-soft:#eef0f2;
  --shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.08);
  color-scheme:light;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    --bg:#0f1216; --surface:#171b21; --surface-2:#1e232b; --text:#e7eaee; --muted:#9aa4b1; --line:#2a313b;
    --accent:#7aa2ff; --user:#a68bff; --user-soft:#2a2346; --agent:#3cc7b0; --agent-soft:#15322d;
    --tool:#f0a050; --tool-soft:#3a2a17; --beat:#cbd5e1; --screen:#e07ab8;
    --ok:#4cc583; --ok-soft:#173326; --bad:#f07068; --bad-soft:#3a1d1b; --na:#9aa4b1; --na-soft:#232830;
    --shadow:none; color-scheme:dark;
  }
}
:root[data-theme="dark"]{
  --bg:#0f1216; --surface:#171b21; --surface-2:#1e232b; --text:#e7eaee; --muted:#9aa4b1; --line:#2a313b;
  --accent:#7aa2ff; --user:#a68bff; --user-soft:#2a2346; --agent:#3cc7b0; --agent-soft:#15322d;
  --tool:#f0a050; --tool-soft:#3a2a17; --beat:#cbd5e1; --screen:#e07ab8;
  --ok:#4cc583; --ok-soft:#173326; --bad:#f07068; --bad-soft:#3a1d1b; --na:#9aa4b1; --na-soft:#232830;
  --shadow:none; color-scheme:dark;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;overflow-x:hidden}
a{color:var(--accent)}
.wrap{max-width:1360px;margin:0 auto;padding:22px 16px 56px}
.topbar{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px}
.crumb{font-size:13px;color:var(--muted);text-decoration:none}
.crumb:hover{color:var(--accent)}
.themebtn{border:1px solid var(--line);background:var(--surface);color:var(--muted);border-radius:999px;padding:4px 12px;font:inherit;font-size:12.5px;cursor:pointer}
h1{font-size:clamp(21px,3.2vw,28px);line-height:1.2;margin:4px 0 6px;letter-spacing:-.01em}
h2{font-size:15px;margin:0 0 10px;letter-spacing:.01em}
.lede{color:var(--muted);margin:0 0 14px;max-width:880px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 18px}
.chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--surface);border-radius:999px;padding:3px 11px;font-size:13px;color:var(--muted);white-space:nowrap}
.chip b{color:var(--text);font-weight:600}
.verdict{font-weight:700;border:0;color:#fff}
.verdict.pass{background:var(--ok)} .verdict.fail{background:var(--bad)} .verdict.na{background:var(--na)}
:root[data-theme="dark"] .verdict, .dark-text{color:#0f1216}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]) .verdict{color:#0f1216}}
.stage{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:18px;align-items:start}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;box-shadow:var(--shadow);padding:16px}
.player{padding:0;overflow:hidden}
video{display:block;width:100%;aspect-ratio:16/9;background:#000}
.now{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--line);font-size:13px;color:var(--muted)}
.now .clock{font-variant-numeric:tabular-nums;color:var(--text);font-weight:600;min-width:92px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:2px 10px;border-radius:999px;border:1px solid var(--line);transition:background .15s,color .15s}
.pill .dot{width:8px;height:8px;border-radius:50%;background:var(--line)}
.pill.on.user{background:var(--user-soft);color:var(--user);border-color:transparent}
.pill.on.user .dot{background:var(--user)}
.pill.on.agent{background:var(--agent-soft);color:var(--agent);border-color:transparent}
.pill.on.agent .dot{background:var(--agent)}
.pill.on.tool{background:var(--tool-soft);color:var(--tool);border-color:transparent}
.pill.on.tool .dot{background:var(--tool)}
.tlcard{margin-top:14px;padding:14px 14px 10px}
.tlhead{display:flex;justify-content:space-between;align-items:baseline;gap:10px;margin-bottom:8px}
.tlhead .hint{font-size:12.5px;color:var(--muted)}
.tl{display:grid;grid-template-columns:132px minmax(0,1fr);column-gap:10px}
.lab{height:30px;display:flex;align-items:center;font-size:12.5px;color:var(--muted);white-space:nowrap;overflow:hidden}
.lab .sw{width:10px;height:10px;border-radius:3px;margin-right:7px;flex:none}
.lab .s{display:none}
.tracks{position:relative;cursor:pointer;user-select:none;-webkit-user-select:none;touch-action:manipulation}
.lane{position:relative;height:30px;border-bottom:1px dashed var(--line)}
.lane:last-of-type{border-bottom:0}
.seg{position:absolute;top:7px;height:16px;border-radius:4px;min-width:3px}
.seg.user{background:var(--user)} .seg.agent{background:var(--agent)}
.seg.active{outline:2px solid var(--text);outline-offset:1px}
.tbar{position:absolute;top:6px;height:18px;border-radius:4px;min-width:4px;background:var(--tool)}
.tbar.cancelled{background:transparent;border:2px solid var(--bad)}
.tbar.failed{background:var(--bad)}
.tbar .held{position:absolute;top:0;bottom:0;background:repeating-linear-gradient(135deg,var(--tool-soft) 0 4px,transparent 4px 8px);border:1px dashed var(--tool);border-radius:4px}
.beat{position:absolute;top:3px;bottom:3px;width:2px;background:var(--beat);opacity:.75}
.beat span{position:absolute;top:-1px;left:4px;font-size:10.5px;font-weight:700;color:var(--beat);white-space:nowrap}
.mk{position:absolute;top:9px;width:12px;height:12px;margin-left:-6px;border-radius:50%;background:var(--screen)}
.mk.sham{background:transparent;border:2px dashed var(--screen)}
.mk.end{background:var(--text);border-radius:2px}
.span-notif{position:absolute;top:8px;height:14px;border-radius:4px;background:color-mix(in srgb,var(--screen) 22%,transparent);border:1px solid var(--screen)}
.fs{position:absolute;bottom:2px;width:1px;height:6px;background:var(--muted);opacity:.6}
.axis{position:relative;height:22px;font-size:11px;color:var(--muted)}
.axis i{position:absolute;top:0;height:5px;width:1px;background:var(--line)}
.axis b{position:absolute;top:6px;transform:translateX(-50%);font-weight:400;font-variant-numeric:tabular-nums}
.playhead{position:absolute;top:0;bottom:22px;width:2px;margin-left:-1px;background:var(--accent);pointer-events:none;z-index:3}
.playhead::before{content:"";position:absolute;top:-4px;left:-4px;width:10px;height:10px;border-radius:50%;background:var(--accent)}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:8px;font-size:12px;color:var(--muted)}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:14px;height:9px;border-radius:2px}
.rail{position:sticky;top:12px;display:flex;flex-direction:column;max-height:calc(100vh - 24px);padding:14px 0 6px}
.rail h2{padding:0 16px}
.rail .sub{padding:0 16px 8px;font-size:12px;color:var(--muted);margin-top:-6px}
.tr{position:relative;list-style:none;margin:0;padding:0 8px 8px;overflow-y:auto;overscroll-behavior:contain}
.tr li{margin:2px 0}
.tr button{all:unset;box-sizing:border-box;display:block;width:100%;cursor:pointer;padding:8px 10px;border-radius:8px;border-left:3px solid transparent}
.tr button:hover{background:var(--surface-2)}
.tr button:focus-visible{outline:2px solid var(--accent)}
.tr .who{display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--muted);margin-bottom:2px}
.tr .who b{font-weight:650}
.tr .user .who b{color:var(--user)} .tr .agent .who b{color:var(--agent)}
.tr .txt{font-size:14px;line-height:1.45}
.tr .ts{font-variant-numeric:tabular-nums}
.tr .tag{font-size:10.5px;font-weight:700;border:1px solid var(--line);border-radius:4px;padding:0 4px;color:var(--beat)}
.tr .sys button{padding:5px 10px}
.tr .sys .txt{font-size:12.5px;color:var(--muted)}
.tr .sys.tool .txt b{color:var(--tool);font-weight:600}
.tr .sys.screen .txt b{color:var(--screen);font-weight:600}
.tr li.active button{background:var(--surface-2)}
.tr li.active.user button{border-left-color:var(--user);background:var(--user-soft)}
.tr li.active.agent button{border-left-color:var(--agent);background:var(--agent-soft)}
.tr li.active.sys button{border-left-color:var(--tool)}
.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;margin-top:18px}
.big{display:flex;gap:12px;align-items:flex-start;margin-bottom:12px}
.big .ic{flex:none;width:38px;height:38px;border-radius:50%;display:grid;place-items:center;color:#fff;font-weight:800;font-size:19px}
.big .ic.pass{background:var(--ok)} .big .ic.fail{background:var(--bad)} .big .ic.na{background:var(--na)}
.big h3{margin:0;font-size:17px;line-height:1.3}
.big p{margin:2px 0 0;font-size:13px;color:var(--muted)}
.checks{list-style:none;margin:0 0 6px;padding:0}
.checks li{display:flex;gap:10px;align-items:flex-start;padding:6px 0;border-top:1px solid var(--line);font-size:13.5px}
.checks li:first-child{border-top:0}
.mark{flex:none;min-width:46px;text-align:center;font-size:11.5px;font-weight:700;border-radius:999px;padding:1px 8px}
.mark.pass{background:var(--ok-soft);color:var(--ok)} .mark.fail{background:var(--bad-soft);color:var(--bad)}
.mark.na{background:var(--na-soft);color:var(--na)} .mark.info{background:var(--surface-2);color:var(--text)}
.rid{color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.checks li.dim>span:last-child{color:var(--muted)}
.minor{font-size:12px;color:var(--muted);margin:8px 0 0}
h4{font-size:12.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:14px 0 4px}
.story{list-style:none;margin:0;padding:0}
.story li{display:flex;gap:10px;padding:6px 0;font-size:14px;border-top:1px solid var(--line)}
.story li:first-child{border-top:0}
.story .ts{flex:none;all:unset;cursor:pointer;font-variant-numeric:tabular-nums;font-size:12px;color:var(--accent);min-width:38px;padding-top:2px}
.story .ts:hover{text-decoration:underline}
.story .ts.none{color:var(--muted);cursor:default;text-decoration:none}
.story li.good .t{color:var(--text)} .story li.bad .t{color:var(--bad)}
.story li.good::before,.story li.bad::before,.story li.neutral::before{content:"";flex:none;width:6px;height:6px;border-radius:50%;margin-top:9px;background:var(--line)}
.story li.good::before{background:var(--ok)} .story li.bad::before{background:var(--bad)}
.metric{display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-top:1px solid var(--line);font-size:13.5px}
.metric:first-child{border-top:0}
.metric.sub{padding-left:14px;font-size:13px;color:var(--muted)}
.metric.head .ml{font-weight:650}
.saw{margin-top:18px}
.strip{display:flex;gap:12px;overflow-x:auto;padding:2px 2px 10px;scroll-snap-type:x proximity}
.strip figure{margin:0;flex:none;width:240px;scroll-snap-align:start}
.strip button{all:unset;cursor:pointer;display:block;border-radius:8px;overflow:hidden;border:1px solid var(--line);background:var(--surface-2)}
.strip button:focus-visible{outline:2px solid var(--accent)}
.strip img{display:block;width:240px;height:135px;object-fit:contain;background:#fff}
.strip figcaption{font-size:12px;color:var(--muted);margin-top:5px;line-height:1.35}
.strip figcaption b{color:var(--text);font-variant-numeric:tabular-nums;font-weight:600}
.strip figure.perception button{border-color:var(--tool)}
footer{margin-top:26px;font-size:12px;color:var(--muted);line-height:1.6}
footer code{font-size:11.5px;word-break:break-all}
.kv{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:2px 14px}
@media (max-width:1100px){
  .stage{grid-template-columns:minmax(0,1fr)}
  .rail{position:static;max-height:none}
  .rail .tr{max-height:420px}
  .grid3{grid-template-columns:minmax(0,1fr)}
}
@media (max-width:640px){
  .wrap{padding:14px 16px 40px}
  .tl{grid-template-columns:62px minmax(0,1fr);column-gap:8px}
  .lab .l{display:none} .lab .s{display:inline}
  .lab .sw{margin-right:5px}
  .beat span{font-size:9.5px}
  .strip figure{width:200px} .strip img{width:200px;height:113px}
  .now{gap:8px}
  .chip{font-size:12px}
}
.ua{position:absolute;top:8px;width:13px;height:13px;margin-left:-6.5px;transform:rotate(45deg);background:var(--user);border-radius:2px}
.ua.window{background:var(--accent)}
.a11yt{position:absolute;bottom:2px;width:2px;height:10px;background:var(--beat);opacity:.8}
.lanenote{position:absolute;left:4px;top:7px;font-size:11.5px;color:var(--muted)}
.seg.front{top:5px;height:20px;border-radius:4px;font-size:10.5px;font-weight:700;line-height:20px;padding-left:5px;overflow:hidden;white-space:nowrap;color:var(--text)}
.seg.front.app-0{background:color-mix(in srgb,var(--ok) 22%,transparent);border:1px solid var(--ok)}
.seg.front.app-1{background:color-mix(in srgb,var(--accent) 24%,transparent);border:1px solid var(--accent)}
.seg.front.app-2{background:color-mix(in srgb,var(--screen) 22%,transparent);border:1px solid var(--screen)}
.seg.front.app-other{background:var(--na-soft);border:1px solid var(--na)}
.tr .sys.uact .txt b{color:var(--user);font-weight:600}
.tr .note{font-size:12px;line-height:1.4;color:var(--muted);margin-top:4px}
"""

EXTRA_CSS = r"""
.kicker{font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:6px 0 0}
.chapbar{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.chapbtn{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);background:var(--surface);color:var(--text);border-radius:999px;padding:5px 12px 5px 9px;font:inherit;font-size:13px;cursor:pointer}
.chapbtn:hover{border-color:var(--accent)}
.chapbtn:focus-visible{outline:2px solid var(--accent)}
.chapbtn .t{color:var(--muted);font-variant-numeric:tabular-nums;font-size:12px}
.dot3{width:9px;height:9px;border-radius:50%;flex:none;background:var(--na)}
.dot3.pass{background:var(--ok)} .dot3.fail{background:var(--bad)} .dot3.na{background:var(--na)}
.wavecard{margin-top:14px;padding:12px 14px 10px}
.wavewrap{position:relative;cursor:pointer;touch-action:manipulation}
.wavewrap canvas{display:block;width:100%;height:150px}
.chapters{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin-top:18px}
.chapter{scroll-margin-top:14px}
.chapter.wide{grid-column:1/-1}
.chapter h2{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.chapter .jump{all:unset;cursor:pointer;color:var(--accent);font-size:12.5px;font-weight:600;margin-left:auto}
.chapter .jump:hover{text-decoration:underline}
.chapter p{margin:6px 0}
.state{display:inline-block;font-size:11.5px;font-weight:700;border-radius:999px;padding:1px 9px}
.state.pass{background:var(--ok-soft);color:var(--ok)} .state.fail{background:var(--bad-soft);color:var(--bad)} .state.na{background:var(--na-soft);color:var(--na)}
.ledger{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.lchip{display:inline-flex;flex-direction:column;gap:1px;border-radius:8px;padding:5px 9px;font-size:12px;border:1px solid var(--line);background:var(--surface-2);min-width:118px;max-width:260px}
.lchip b{font-size:12px;font-weight:650}
.lchip span{color:var(--muted);font-size:11.5px;line-height:1.35}
.lchip.pass{border-color:color-mix(in srgb,var(--ok) 45%,transparent);background:var(--ok-soft)} .lchip.pass b{color:var(--ok)}
.lchip.fail{border-color:color-mix(in srgb,var(--bad) 45%,transparent);background:var(--bad-soft)} .lchip.fail b{color:var(--bad)}
.lchip.na b{color:var(--na)}
.eye{margin-top:10px}
.eyebar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.eyebtn{border:1px solid var(--line);background:var(--surface);color:var(--text);border-radius:999px;padding:3px 11px;font:inherit;font-size:12.5px;cursor:pointer}
.eyebtn[aria-pressed="true"]{background:var(--accent);color:#fff;border-color:transparent}
.eyegrid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}
.eye.off .model{display:none}
.eye.off .eyegrid{grid-template-columns:minmax(0,1fr)}
.eye figure{margin:0}
.eye img{display:block;width:100%;height:auto;border:1px solid var(--line);border-radius:6px;background:#fff}
.eye img.px{image-rendering:pixelated}
.eye.actual .model img.full{width:auto;max-width:none}
.eye .scroll{overflow:auto}
.eye figcaption{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.4}
.success{border:2px solid color-mix(in srgb,var(--ok) 55%,transparent)}
.ltable{width:100%;border-collapse:collapse;font-size:13px}
.ltable th,.ltable td{text-align:left;padding:6px 8px;border-top:1px solid var(--line);vertical-align:top}
.ltable th{font-size:12px;color:var(--muted);font-weight:600}
.tscroll{overflow-x:auto}
.strip figure .bd{display:block;margin-top:3px}
@media (max-width:1100px){.chapters{grid-template-columns:minmax(0,1fr)}}
@media (max-width:640px){.eyegrid{grid-template-columns:minmax(0,1fr)} .wavewrap canvas{height:130px}}
"""

INDEX_CSS = r"""
.list{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:16px}
.ep{display:flex;flex-direction:column;text-decoration:none;color:inherit;padding:0;overflow:hidden;transition:border-color .15s}
.ep:hover{border-color:var(--accent)}
.ep img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;background:#fff;border-bottom:1px solid var(--line)}
.ep .body{padding:12px 14px 12px;display:flex;flex-direction:column;gap:8px;flex:1}
.ep h3{margin:0;font-size:15px;line-height:1.35}
.ep .mini{display:flex;flex-wrap:wrap;gap:5px}
.ep .mini span{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:1px 8px}
.ep .foot{margin-top:auto;font-size:11.5px;color:var(--muted);border-top:1px solid var(--line);padding-top:6px}
.grp{font-size:17px;margin:26px 0 2px}
.grpnote{margin:0 0 12px}
.oneliner{font-size:16.5px;border-left:3px solid var(--accent);padding:2px 0 2px 12px;margin:0 0 14px;max-width:900px}
.score{display:flex;flex-wrap:wrap;gap:14px;align-items:baseline;margin:6px 0 10px}
.score .headline{font-size:clamp(18px,2.4vw,24px);font-weight:700}
.score .tag{font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:2px 10px}
.sc{width:100%;border-collapse:collapse;font-size:13px}
.sc th,.sc td{padding:7px 8px;border-top:1px solid var(--line);text-align:left;vertical-align:top}
.sc th{font-size:12px;color:var(--muted);font-weight:600;white-space:nowrap}
.sc th[scope=row]{white-space:normal;min-width:170px;max-width:260px}
.sc td .ci{font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.sc td.na .ci{margin-top:2px}
.sc .cnt{font-variant-numeric:tabular-nums}
.sc .cnt.pass{color:var(--ok)} .sc .cnt.fail{color:var(--bad)}
.sc tr.sep td{border-top:2px solid var(--line)}
.disc{background:var(--surface-2)}
.disc ul{margin:6px 0 0;padding-left:18px}
.disc li{margin:4px 0}
.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;margin-top:18px}
.next li{margin:6px 0}
.next .np{font-size:11px;font-weight:700;color:var(--na);border:1px solid var(--line);border-radius:999px;padding:0 7px;margin-left:6px}
details.offline{margin-top:26px}
details.offline summary{cursor:pointer;font-size:17px;font-weight:650}
.schsvg{width:100%;height:auto;display:block}
.schsvg text{font:11px ui-sans-serif,system-ui,sans-serif;fill:var(--muted)}
.cmpimgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.cmpimgs figure{margin:0}
.cmpimgs img{display:block;width:100%;border:1px solid var(--line);border-radius:6px;background:#fff}
.cmpimgs img.px{image-rendering:pixelated}
.cmpimgs figcaption{font-size:12px;color:var(--muted);margin-top:4px;line-height:1.4}
@media (max-width:900px){.two{grid-template-columns:minmax(0,1fr)}}
"""

PLAYER_JS = r"""
(function(){
const D = JSON.parse(document.getElementById('data').textContent);
const P = D.player || {};
const N = Object.assign({user: 'the user', agent: 'the agent', user_role: 'user', agent_role: 'agent'}, P.names || {});
const cap = s => s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
const SP = P.speakers || {};
const nameOf = k => k === 'user' ? N.user : k === 'agent' ? N.agent : (SP[k] || {}).name || k;
const roleOf = k => k === 'user' ? N.user_role : k === 'agent' ? N.agent_role : (SP[k] || {}).role || k;
const dur = D.episode.duration_s;
const v = document.getElementById('v');
const $ = (s, r) => (r || document).querySelector(s);
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const fmt = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = Math.floor(t % 60); return m + ':' + String(s).padStart(2, '0'); };
const pct = t => (Math.min(Math.max(t, 0), dur) / dur * 100) + '%';
const wid = (a, b) => (Math.max(0, Math.min(b, dur) - Math.max(a, 0)) / dur * 100) + '%';
let pending = null;
const hasV = !!(v && v.dataset.src);
function seek(t){ t = Math.min(Math.max(0, t), Math.max(0, dur - 0.05)); if (!hasV || v.readyState < 1) { pending = t; } else { v.currentTime = t; } update(); }
// Seeking needs HTTP range requests. A plain static file server answers 200 instead of 206, and then the
// browser cannot jump around; in that case the file is fetched whole and played from memory.
if (hasV) {
  v.addEventListener('loadedmetadata', () => { if (pending != null) { v.currentTime = pending; pending = null; } });
  const vstat = $('#vstat');
  (async () => {
    const src = v.dataset.src;
    try {
      const r = await fetch(src, {headers: {Range: 'bytes=0-1'}});
      if (r.status === 206) { if (r.body) r.body.cancel(); v.src = src; }
      else if (r.ok) { if (vstat) vstat.textContent = 'Loading video…'; const b = await r.blob(); v.src = URL.createObjectURL(b); }
      else { v.src = src; }
    } catch (e) { v.src = src; }
    if (vstat) vstat.textContent = '';
  })();
}

// timeline lanes
const tracks = $('#tracks');
const lanes = {};
(P.lanes || ['beats', 'user', 'agent', 'tools', 'screen']).forEach(k => { const l = el('div', 'lane'); l.dataset.lane = k; tracks.appendChild(l); lanes[k] = l; });
if (lanes.beats) {
  let lastLab = -1e9; const tw = tracks.clientWidth || 600;
  (D.beats || []).filter(b => b.t != null).forEach(b => {
    const m = el('div', 'beat'); m.style.left = pct(b.t); m.title = b.beat_id + ' at ' + fmt(b.t) + ': ' + b.label;
    const x = b.t / dur * tw; if (x - lastLab >= 8 + 7 * b.beat_id.length) { m.appendChild(el('span', null, b.beat_id)); lastLab = x; }
    lanes.beats.appendChild(m);
  });
}
const segEls = [];
D.turns.forEach(t => {
  const s = el('div', 'seg ' + t.speaker); s.style.left = pct(t.start); s.style.width = wid(t.start, t.end);
  s.title = cap(nameOf(t.speaker)) + ' ' + fmt(t.start) + ': ' + t.text;
  (lanes[t.speaker] || (t.speaker === 'user' ? lanes.user : lanes.agent)).appendChild(s); segEls.push([t, s]);
});
(D.uact || []).forEach(a => { const lane = a.kind === 'window' ? (lanes.front || lanes.uact) : lanes.uact; if (!lane) return;
  const m = el('div', 'ua' + (a.kind === 'window' ? ' window' : '')); m.style.left = pct(a.t); m.title = fmt(a.t) + ': ' + a.label; lane.appendChild(m); });
D.tools.forEach(t => {
  const b = el('div', 'tbar ' + t.status); const a = t.held ? Math.min(t.held[0], t.t_call) : t.t_call;
  b.style.left = pct(a); b.style.width = wid(a, Math.max(t.t_end, a + 0.01));
  if (t.held) { const h = el('div', 'held'); const span = Math.max(t.t_end - a, 0.01);
    h.style.left = ((t.held[0] - a) / span * 100) + '%'; h.style.width = (Math.max(0, t.held[1] - t.held[0]) / span * 100) + '%'; b.appendChild(h); }
  b.title = t.label + (t.args ? ' (' + t.args + ')' : '') + ' at ' + fmt(t.t_call) + ': ' + t.status + (t.held ? ', held by the harness until ' + fmt(t.held[1]) : '');
  lanes.tools.appendChild(b);
});
if (lanes.front) {
  const apps = P.apps || [];
  if (D.front) { D.front.forEach(s => { const i = apps.findIndex(x => x.id === s.app); const g = el('div', 'seg front ' + (i >= 0 ? 'app-' + i : 'app-other'), i >= 0 ? apps[i].label : 'other');
    g.style.left = pct(s.t0); g.style.width = wid(s.t0, s.t1); g.title = fmt(s.t0) + ' to ' + fmt(s.t1) + ': ' + s.title; lanes.front.insertBefore(g, lanes.front.firstChild); }); }
  else { lanes.front.appendChild(el('span', 'lanenote', 'no window changes recorded')); }
}
D.screen.forEach(x => {
  if (x.kind === 'notification') { const s = el('div', 'span-notif'); s.style.left = pct(x.t); s.style.width = wid(x.t, x.t_end); s.title = x.label + (x.detail ? ': ' + x.detail : ''); lanes.screen.appendChild(s); return; }
  if (x.kind === 'stop_gate') return;
  const m = el('div', 'mk' + (x.kind.endsWith('sham') ? ' sham' : '') + (x.kind === 'end' || x.kind === 'stop' ? ' end' : ''));
  m.style.left = pct(x.t); m.title = fmt(x.t) + ': ' + x.label; lanes.screen.appendChild(m);
});
(D.frames_sent || []).forEach(f => { const m = el('div', 'fs'); m.style.left = pct(f.t); lanes.screen.appendChild(m); });
(D.frames_t || []).forEach(t => { const m = el('div', 'fs'); m.style.left = pct(t); lanes.screen.appendChild(m); });
(D.a11y_t || []).forEach(t => { const m = el('div', 'a11yt'); m.style.left = pct(t); m.title = fmt(t) + ': screen pushed as text'; lanes.screen.appendChild(m); });
const axis = el('div', 'axis'); tracks.appendChild(axis);
const steps = [5, 10, 15, 30, 60, 120, 300]; const step = steps.find(s => dur / s <= 9) || 600;
for (let t = 0; t <= dur + 0.001; t += step) { const i = el('i'); i.style.left = pct(t); axis.appendChild(i); const b = el('b', null, fmt(t)); b.style.left = pct(t); axis.appendChild(b); }
const ph = el('div', 'playhead'); tracks.appendChild(ph);
function trackSeek(ev){ const r = tracks.getBoundingClientRect(); const x = (ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left; seek(x / r.width * dur); }
let dragging = false;
tracks.addEventListener('pointerdown', e => { dragging = true; tracks.setPointerCapture(e.pointerId); trackSeek(e); });
tracks.addEventListener('pointermove', e => { if (dragging) trackSeek(e); });
tracks.addEventListener('pointerup', () => { dragging = false; });

// transcript rail
const list = $('#tr');
const items = [];
D.turns.forEach(t => items.push({k: t.speaker, t: t.start, end: t.end, turn: t}));
D.tools.forEach(t => items.push({k: 'tool', t: t.t_call, end: t.t_end, tool: t}));
(D.uact || []).forEach(a => items.push({k: a.kind === 'window' ? 'screen' : 'uact', t: a.t, end: a.t + 1, x: a}));
D.screen.filter(x => x.kind === 'notification' || x.kind === 'stop' || x.kind === 'end' || x.kind === 'notification_sham').forEach(x => items.push({k: 'screen', t: x.t, end: x.t + 1, x: x}));
items.sort((a, b) => a.t - b.t || (a.k === 'tool') - (b.k === 'tool'));
items.forEach(it => {
  const li = el('li', it.turn ? it.k : 'sys ' + it.k); const b = el('button');
  b.type = 'button';
  if (it.turn) {
    const who = el('div', 'who'); who.appendChild(el('b', null, cap(nameOf(it.k)) + ' (' + roleOf(it.k) + ')'));
    who.appendChild(el('span', 'ts', fmt(it.t)));
    if (it.turn.beat_id) { const g = el('span', 'tag', it.turn.beat_id); g.title = ((D.beats || []).find(x => x.beat_id === it.turn.beat_id) || {}).label || ''; who.appendChild(g); }
    b.appendChild(who); b.appendChild(el('div', 'txt', it.turn.text));
    if (it.turn.note) { const nd = el('div', 'note', it.turn.note); b.appendChild(nd); }
    b.setAttribute('aria-label', 'Jump to ' + fmt(it.t));
  } else if (it.tool) {
    const t = it.tool; const d = el('div', 'txt'); d.appendChild(el('span', 'ts', fmt(it.t) + '  '));
    d.appendChild(el('b', null, t.label)); d.appendChild(document.createTextNode((t.args ? ': ' + t.args : '') + ' · ' + t.status + (t.held ? ' (held until ' + fmt(t.held[1]) + ')' : '')));
    b.appendChild(d);
  } else {
    const d = el('div', 'txt'); d.appendChild(el('span', 'ts', fmt(it.t) + '  ')); d.appendChild(el('b', null, it.x.label));
    if (it.x.detail && it.x.kind === 'notification') d.appendChild(document.createTextNode(': “' + it.x.detail + '”'));
    else if (it.x.detail && it.k === 'screen' && it.x.kind !== 'window') d.appendChild(document.createTextNode(': ' + it.x.detail));
    b.appendChild(d);
  }
  b.addEventListener('click', () => { seek(Math.max(0, it.t - 0.15)); if (hasV && v.paused) v.play().catch(() => {}); });
  li.appendChild(b); list.appendChild(li); it.li = li;
});

// story timestamps and thumbnails seek too
document.querySelectorAll('[data-seek]').forEach(b => b.addEventListener('click', () => { seek(parseFloat(b.dataset.seek)); if (hasV && P.scroll_on_seek) v.scrollIntoView({behavior: 'smooth', block: 'center'}); }));

// sync
const pU = $('#p-user'), pA = $('#p-agent'), pT = $('#p-tool'), clock = $('#clock');
let lastActive = null;
function update(){
  const t = pending != null ? pending : (hasV ? (v.currentTime || 0) : 0);
  ph.style.left = pct(t);
  if (clock) clock.textContent = fmt(t) + ' / ' + fmt(dur);
  let u = false, a = false, tl = false; const live = {};
  segEls.forEach(([turn, s]) => { const on = t >= turn.start && t < turn.end; s.classList.toggle('active', on); if (on) { if (turn.speaker === 'user') u = true; else if (SP[turn.speaker]) live[turn.speaker] = true; else a = true; } });
  Object.keys(SP).forEach(k => { const p = document.getElementById('p-' + k); if (p) p.classList.toggle('on', !!live[k]); });
  D.tools.forEach(x => { if (t >= (x.held ? x.held[0] : x.t_call) && t < Math.max(x.t_end, x.t_call + 0.6)) tl = true; });
  if (pU) pU.classList.toggle('on', u); if (pA) pA.classList.toggle('on', a); if (pT) pT.classList.toggle('on', tl);
  let act = null;
  for (const it of items) { if (it.t <= t + 0.05) { if (it.k !== 'tool' || !act || act.k === 'tool' || t < it.end + 0.6) act = it; } else break; }
  if (act !== lastActive) {
    if (lastActive) lastActive.li.classList.remove('active');
    if (act) { act.li.classList.add('active');
      if (hasV && (!v.paused || v.seeking)) { const top = act.li.offsetTop - list.clientHeight / 3; list.scrollTo({top: Math.max(0, top), behavior: 'smooth'}); } }
    lastActive = act;
  }
}
let raf = null;
function loop(){ update(); raf = v.paused ? null : requestAnimationFrame(loop); }
if (hasV) { v.addEventListener('play', () => { if (!raf) raf = requestAnimationFrame(loop); }); ['timeupdate', 'seeked', 'seeking', 'loadedmetadata', 'pause'].forEach(e => v.addEventListener(e, update)); }
update();
})();
"""

WAVE_JS = r"""
(function(){
const D = JSON.parse(document.getElementById('data').textContent);
const dur = D.episode.duration_s;
const v = document.getElementById('v');
if (!v) return;
function go(t, play){ t = Math.min(Math.max(0, t), Math.max(0, dur - 0.05)); if (v.readyState < 1) { v.addEventListener('loadedmetadata', () => { v.currentTime = t; }, {once: true}); } else { v.currentTime = t; } if (play) v.play().catch(() => {}); }
document.querySelectorAll('[data-chap]').forEach(b => b.addEventListener('click', () => { go(parseFloat(b.dataset.chap), true); v.scrollIntoView({behavior: 'smooth', block: 'center'}); }));
// a link ending in #ch-<chapter id> cues the video to that chapter
(function(){ const m = /^#ch-([\w-]+)$/.exec(location.hash || ''); const c = m && (D.chapters || []).find(x => x.id === m[1]); if (c) go(c.t, false); })();
// two or three views of one picture: buttons with data-eye (the box id) and data-mode (human, model or actual)
document.querySelectorAll('[data-eye]').forEach(b => b.addEventListener('click', () => {
  const box = document.getElementById(b.dataset.eye); const mode = b.dataset.mode;
  box.classList.toggle('off', mode === 'human'); box.classList.toggle('actual', mode === 'actual');
  box.querySelectorAll('[data-eye]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
}));
// dual waveform strip: the user above the line, the agent below, tool bars between, server interruptions in red
const cv = document.getElementById('wave'); if (!cv) return;
const ctx = cv.getContext('2d'); const env = ((D.media || {}).audio || {}).env || {}; const hz = env.hz || 20;
function css(n){ return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || '#888'; }
function draw(){
  const w = cv.clientWidth, h = cv.clientHeight, dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
  const X = t => Math.min(Math.max(t, 0), dur) / dur * w;
  const mid = h * 0.5, amp = h * 0.36, band = 12;
  (D.screen || []).filter(x => x.kind === 'notification').forEach(x => { ctx.fillStyle = css('--screen'); ctx.globalAlpha = 0.12; ctx.fillRect(X(x.t), 0, Math.max(2, X(x.t_end) - X(x.t)), h); ctx.globalAlpha = 1; });
  const bar = (arr, sign, col) => { if (!arr) return; ctx.fillStyle = col; const bw = Math.max(1, w / (dur * hz));
    for (let i = 0; i < arr.length; i++) { const a = arr[i] / 100 * (amp - band / 2); if (a < 0.6) continue; const x = X(i / hz);
      if (sign < 0) ctx.fillRect(x, mid - band / 2 - a, bw, a); else ctx.fillRect(x, mid + band / 2, bw, a); } };
  bar(env.user, -1, css('--user')); bar(env.agent, 1, css('--agent'));
  (D.tools || []).forEach(t => { const a = t.held ? Math.min(t.held[0], t.t_call) : t.t_call; const b = Math.max(t.t_end, a + 0.05);
    if (t.held) { ctx.fillStyle = css('--tool-soft'); ctx.fillRect(X(t.held[0]), mid - band / 2, Math.max(2, X(t.held[1]) - X(t.held[0])), band); ctx.strokeStyle = css('--tool'); ctx.setLineDash([3, 2]); ctx.strokeRect(X(t.held[0]), mid - band / 2, Math.max(2, X(t.held[1]) - X(t.held[0])), band); ctx.setLineDash([]); }
    if (t.status === 'cancelled') { ctx.strokeStyle = css('--bad'); ctx.lineWidth = 2; ctx.strokeRect(X(a), mid - band / 2, Math.max(3, X(b) - X(a)), band); ctx.lineWidth = 1; }
    else { ctx.fillStyle = t.status === 'failed' ? css('--bad') : css('--tool'); ctx.fillRect(X(a), mid - band / 2 + 2, Math.max(3, X(b) - X(a)), band - 4); } });
  // marked moments ({t, dur, label}): a red band with its label at the bottom
  (D.wave_marks || []).forEach(mk => { const ov = Math.max(mk.dur || 0, 0.2);
    ctx.fillStyle = css('--bad'); ctx.globalAlpha = 0.25; ctx.fillRect(X(mk.t) - 3, 0, Math.max(6, X(mk.t + ov) - X(mk.t) + 6), h); ctx.globalAlpha = 1;
    if (!mk.label) return;
    ctx.font = '600 11px system-ui,sans-serif'; const tw = ctx.measureText(mk.label).width;
    const lx = Math.min(Math.max(2, X(mk.t) - tw / 2), w - tw - 2);
    ctx.fillStyle = css('--surface'); ctx.fillRect(lx - 3, h - 17, tw + 6, 15);
    ctx.fillStyle = css('--bad'); ctx.fillText(mk.label, lx, h - 5); });
  (D.interrupts || []).forEach(t => { ctx.strokeStyle = css('--bad'); ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(X(t), 2); ctx.lineTo(X(t), h - 2); ctx.stroke(); ctx.lineWidth = 1; });
  (D.chapters || []).forEach(c => { ctx.fillStyle = css('--muted'); ctx.font = '10px system-ui,sans-serif'; ctx.fillText(c.label, Math.min(X(c.t) + 2, w - 40), 10); ctx.fillRect(X(c.t), 0, 1, 14); });
  const t = v.currentTime || 0; ctx.fillStyle = css('--accent'); ctx.fillRect(X(t) - 1, 0, 2, h);
}
let raf = null; function loop(){ draw(); raf = v.paused ? null : requestAnimationFrame(loop); }
v.addEventListener('play', () => { if (!raf) raf = requestAnimationFrame(loop); });
['seeked', 'timeupdate', 'pause', 'loadedmetadata'].forEach(e => v.addEventListener(e, draw));
window.addEventListener('resize', draw); new ResizeObserver(draw).observe(cv);
cv.addEventListener('click', e => { const r = cv.getBoundingClientRect(); go((e.clientX - r.left) / r.width * dur, false); draw(); });
draw();
})();
"""

THEME_JS = r"""
(function(){
const b = document.getElementById('theme'); if (!b) return; const order = ['auto', 'light', 'dark']; let mode = 'auto';
function apply(m){ if (m === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.setAttribute('data-theme', m); b.textContent = 'Theme: ' + m; }
try { mode = localStorage.getItem('__THEME_KEY__') || 'auto'; } catch (e) {}
apply(mode);
b.addEventListener('click', () => { mode = order[(order.indexOf(mode) + 1) % 3]; apply(mode); try { localStorage.setItem('__THEME_KEY__', mode); } catch (e) {} });
})();
""".replace("__THEME_KEY__", THEME_KEY)


def page(
    title: str, desc: str, body: str, script: str = "", extra_css: str = ""
) -> str:
    """A whole HTML page with the base CSS plus ``extra_css``; ``script`` is HTML placed after ``body`` (for example
 ``"<script>%s</script>" % PLAYER_JS``). The theme toggle is always included."""
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<title>%s</title>\n<meta name="description" content="%s">\n<style>%s%s</style>\n</head>\n<body>\n%s\n%s\n'
        "<script>%s</script>\n</body>\n</html>\n"
        % (esc(title), esc(desc), CSS, extra_css, body, script, THEME_JS)
    )


def page_index(
    title: str, desc: str, body: str, extra_css: str = "", script: str = ""
) -> str:
    """An index or results page: ``page`` with ``INDEX_CSS`` and ``EXTRA_CSS``."""
    return page(title, desc, body, script, INDEX_CSS + EXTRA_CSS + extra_css)


def data_script(data_json: str) -> str:
    """The ``<script id="data">`` block ``PLAYER_JS`` and ``WAVE_JS`` read; ``data_json`` is the page data as JSON."""
    return '<script id="data" type="application/json">%s</script>' % data_json.replace(
        "</", "<\\/"
    )
