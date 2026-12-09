# the "Inputs and outputs" tab of a demo page (what the agent and the user simulator were each given)
"""The "Inputs and outputs" tab. A builder reads its own records and fills one plain dict (the ``io`` block); this
module only renders it, so every world's pages say the same things the same way. A field the builder could not find
in the record arrives as None and shows as "not recorded".

The io block:
 world, agent_name, user_name (default "the agent", "the user")
 flows: [{src, src_kind, dst, dst_kind, what, how}] the diagram, one arrow per kind of thing that moves
 agent: {model, setup_note, settings: [[label, value]], system_prompt, prompt_mark, tools: [{name, behavior,
 description, params, kind}]}
 user: {model, settings: [[label, value]], system_prompt, system_prompt_note, prompt_added: [str], directives: [str],
 reminder, last_request: [{role, text}], last_request_note, calls_note, footnote}
 lines: [{t, text, how, generated}] every line the user simulator spoke, and where its words came from
 pair: {t, label, agent_img, agent_cap, user_img, user_cap} or None (``io_pair`` fills it)
 rows: [{t, who, who_label, what, agent, user}] moment by moment: what each side had received by then
 missing: [str] records this call does not have
 a11y: {note, items: [{t, label, text, chars, img, img_cap, open}]} or None the screen as text, as pushed

``render(io)`` gives the tab's HTML; ``wrap(call_html, io)`` the two panels with their tab bar; ``CSS`` and ``JS`` go on
the page. ``pre(text, summary, kind=...)`` is a click-to-expand prompt block, one highlight colour per kind (agent,
user, decide, tools, a11y); ``mark=`` wraps the sections whose heading names it so a reviewer can read just those.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Optional, Sequence

from tau2.demo.core import esc, fmt_t, r3
from tau2.demo.core import fmt_t_tenths as _fmt_t
from tau2.demo.record import Episode, agent_frame_file, user_frames

__all__ = [
    "NOT_RECORDED",
    "PROMPT_KINDS",
    "render",
    "wrap",
    "tabs_html",
    "pre",
    "tool_html",
    "marked_body",
    "a11y_html",
    "CSS",
    "JS",
    "io_pair",
    "trigger_words",
    "activity_words",
    "coverage_words",
]

NOT_RECORDED = "not recorded"


NODE_CLASS = {
    "user": "n-user",
    "agent": "n-agent",
    "screen": "n-screen",
    "app": "n-screen",
    "board": "n-screen",
    "home": "n-screen",
    "tools": "n-tools",
    "harness": "n-harness",
}


def _node(kind: str, label: str) -> str:
    return '<span class="ionode %s">%s</span>' % (
        NODE_CLASS.get(kind, "n-harness"),
        esc(label),
    )


def _kv(rows: list) -> str:
    out = []
    for lab, val in rows:
        out.append(
            "<span>%s</span><span>%s</span>"
            % (esc(lab), esc(val if val not in (None, "") else NOT_RECORDED))
        )
    return '<div class="iokv">%s</div>' % "".join(out)


def _words(s: Optional[str]) -> int:
    return len((s or "").split())


def tool_html(t: dict) -> str:
    params = t.get("params") or []
    if params:
        prow = "".join(
            "<tr><td><code>%s</code>%s</td><td>%s</td><td>%s</td></tr>"
            % (
                esc(p.get("name")),
                ' <span class="req">required</span>' if p.get("required") else "",
                esc(p.get("type") or ""),
                esc(
                    (p.get("description") or "")
                    + (
                        (" One of: " + ", ".join(map(str, p["enum"])))
                        if p.get("enum")
                        else ""
                    )
                ),
            )
            for p in params
        )
        ptab = (
            '<table class="iotab"><tr><th>Input</th><th>Type</th><th>What it means</th></tr>%s</table>'
            % prow
        )
    else:
        ptab = '<p class="minor">No inputs.</p>'
    beh = t.get("behavior")
    beh_txt = {
        "NON_BLOCKING": "runs in the background",
        "BLOCKING": "the agent waits for the reply",
    }.get(str(beh), str(beh) if beh else "")
    return (
        '<details class="iotool"><summary><code>%s</code>%s <span class="minor">%s</span></summary><p>%s</p>%s</details>'
        % (
            esc(t.get("name")),
            (' <span class="tag">%s</span>' % esc(beh_txt)) if beh_txt else "",
            esc(t.get("kind") or ""),
            esc(t.get("description") or NOT_RECORDED),
            ptab,
        )
    )


PROMPT_KINDS = (
    "agent",
    "user",
    "decide",
    "tools",
    "a11y",
)  # one highlight colour per kind of prompt


def marked_body(text: str, mark: str) -> tuple[str, int, int]:
    """The text split at its markdown headings; a section whose heading contains ``mark`` (any case), and every
 sub-section under it, is wrapped as an added section. Returns (html, added sections, all sections)."""
    stack: list[tuple[int, bool]] = []
    blocks: list[list] = []
    n_all = n_add = 0
    for line in text.split("\n"):
        m = re.match(r"^(#{1,6})\s", line)
        state = stack[-1][1] if stack else False
        if m:
            lev = len(m.group(1))
            while stack and stack[-1][0] >= lev:
                stack.pop()
            state = (mark.lower() in line.lower()) or any(x[1] for x in stack)
            stack.append((lev, state))
            n_all += 1
            n_add += 1 if state else 0
        if blocks and blocks[-1][0] == state:
            blocks[-1][1].append(line)
        else:
            blocks.append([state, [line]])
    out = []
    for state, lines in blocks:
        body = "\n".join(lines).strip("\n")
        if not body.strip():
            continue
        if state:
            out.append(
                '<div class="added"><span class="addtag">%s</span><pre>%s</pre></div>'
                % (esc(mark[:1].upper() + mark[1:]), esc(body))
            )
        else:
            out.append('<pre class="copied">%s</pre>' % esc(body))
    return '<div class="iomarked">%s</div>' % "".join(out), n_add, n_all


def pre(
    text: Optional[str],
    summary: str,
    open_: bool = False,
    kind: Optional[str] = None,
    note_html: str = "",
    mark: Optional[str] = None,
    tag_html: str = "",
) -> str:
    """A click-to-expand prompt block. ``kind`` (one of PROMPT_KINDS) adds the class ``k-<kind>``, its highlight
 colour; ``note_html`` goes under the summary (status, review notes); ``tag_html`` sits in the summary line, so it shows
 while the block is closed; ``mark`` marks the sections whose heading names it."""
    cls = "iopre" + ((" k-%s" % kind) if kind else "")
    if not text:
        return '<p class="minor">%s: %s.</p>' % (esc(summary), NOT_RECORDED)
    body = "<pre>%s</pre>" % esc(text)
    if mark:
        marked, n_add, n_all = marked_body(text, mark)
        if n_add:
            body = (
                '<label class="onlyadded"><input type="checkbox"> Show only the %d of %d sections %s</label>%s'
                % (n_add, n_all, esc(mark.lower()), marked)
            )
    return (
        '<details class="%s"%s><summary>%s <span class="minor">(%d words)</span>%s</summary>%s%s</details>'
        % (
            cls,
            " open" if open_ else "",
            esc(summary),
            _words(text),
            tag_html,
            note_html,
            body,
        )
    )


def a11y_html(a11y: Optional[dict], agent_name: str = "the agent") -> str:
    """The screen as text (an accessibility tree read-out) next to the screen at the same moment. Empty when
 the setup pushed no text."""
    if not a11y:
        return ""
    rows = []
    for it in a11y.get("items") or []:
        img = (
            '<figure><img src="%s" alt="The screen at %s" loading="lazy"><figcaption>%s</figcaption></figure>'
            % (esc(it.get("img")), _fmt_t(it.get("t")), esc(it.get("img_cap") or ""))
            if it.get("img")
            else '<figure class="noimg"><p class="minor">%s</p></figure>'
            % esc(it.get("img_cap") or "No screen image for this moment.")
        )
        text = it.get("text")
        txt = (
            (
                '<details class="iopre k-a11y"%s><summary><button class="ts" type="button" data-seek="%.3f">%s</button> %s '
                '<span class="minor">(%s characters)</span></summary><pre>%s</pre></details>'
                % (
                    " open" if it.get("open") else "",
                    max(0.0, (it.get("t") or 0) - 0.2),
                    _fmt_t(it.get("t")),
                    esc(it.get("label") or "Text pushed"),
                    it.get("chars") if it.get("chars") is not None else len(text or ""),
                    esc(text),
                )
            )
            if text
            else (
                '<p class="minor">%s %s: text %s.</p>'
                % (
                    _fmt_t(it.get("t")),
                    esc(it.get("label") or "Text pushed"),
                    NOT_RECORDED,
                )
            )
        )
        rows.append('<div class="a11yrow">%s%s</div>' % (img, txt))
    return (
        '<section class="card"><h2>Screen text: what %s read</h2><p class="minor">%s</p><div class="a11ylist">%s</div></section>'
        % (
            esc(agent_name),
            esc(a11y.get("note") or ""),
            "".join(rows) or '<p class="minor">No text was pushed in this call.</p>',
        )
    )


def render(io: Optional[dict]) -> str:
    """HTML of the tab panel body."""
    if not io:
        return '<section class="card"><h2>Inputs and outputs</h2><p>This page was built before the inputs and outputs record existed. Rebuild it to see this tab.</p></section>'
    a, u = io.get("agent") or {}, io.get("user") or {}
    an, un = io.get("agent_name") or "the agent", io.get("user_name") or "the user"
    # 1. the diagram
    flows = []
    for f in io.get("flows") or []:
        flows.append(
            '<div class="ioflow">%s<div class="ioarrow"><span class="what">%s</span><span class="line" aria-hidden="true"></span>'
            '<span class="how">%s</span></div>%s</div>'
            % (
                _node(f.get("src_kind", ""), f.get("src", "")),
                esc(f.get("what")),
                esc(f.get("how") or NOT_RECORDED),
                _node(f.get("dst_kind", ""), f.get("dst", "")),
            )
        )
    diag = (
        '<section class="card"><h2>Who gets what</h2><p class="minor">Each arrow is one kind of thing that moves during the call, with how '
        "often it moved in this call. Every arrow passes through our harness, which times and records it. Measured from this "
        'call\'s own records.</p><div class="iodiag">%s</div></section>'
        % "".join(flows)
    )
    # 2. what the agent was told
    tools = a.get("tools")
    if tools is None:
        tools_html = '<p class="minor">Tool list: %s.</p>' % NOT_RECORDED
    elif not tools:
        tools_html = '<p class="minor">No tools in this setup.</p>'
    else:
        tools_html = "".join(tool_html(t) for t in tools)
    agent_card = (
        '<section class="card iocol"><h2><span class="iodot n-agent"></span>What %s was told</h2>%s%s'
        '<p class="minor">%s</p>%s<h3>Tools it could call (%s)</h3><p class="minor">Click a tool to see its description and inputs exactly as declared.</p>%s</section>'
        % (
            esc(an),
            _kv([["Model", a.get("model")]] + (a.get("settings") or [])),
            pre(
                a.get("system_prompt"),
                "System prompt, as sent",
                kind="agent",
                mark=a.get("prompt_mark"),
            ),
            esc(a.get("setup_note") or ""),
            "",
            len(tools) if tools is not None else "?",
            tools_html,
        )
    )
    # 3. what the user was told
    added = u.get("prompt_added") or []
    added_html = ""
    if added:
        added_html = (
            '<details class="iopre"><summary>Lines added to the role during the call <span class="minor">(%d)</span></summary><pre>%s</pre></details>'
            % (len(added), esc("\n".join(added)))
        )
    dirs = u.get("directives") or []
    dirs_html = (
        (
            '<details class="iopre"><summary>Notes to self the script gave %s <span class="minor">(%d)</span></summary><pre>%s</pre></details>'
            % (esc(un), len(dirs), esc("\n\n".join(dirs)))
        )
        if dirs
        else ""
    )
    rem = (
        (
            '<details class="iopre"><summary>Reminder appended to every request</summary><pre>%s</pre></details>'
            % esc(u["reminder"])
        )
        if u.get("reminder")
        else ""
    )
    lr = u.get("last_request")
    if lr:
        body = "\n\n".join("[%s]\n%s" % (m.get("role"), m.get("text")) for m in lr)
        lr_html = (
            '<details class="iopre"><summary>%s <span class="minor">(%d messages)</span></summary><pre>%s</pre></details>'
            % (
                esc(
                    u.get("last_request_note")
                    or "The last full request, exactly as sent"
                ),
                len(lr),
                esc(body),
            )
        )
    else:
        lr_html = '<p class="minor">%s</p>' % esc(
            u.get("last_request_note") or ("Full request: " + NOT_RECORDED + ".")
        )
    lines = io.get("lines") or []
    n_gen = sum(1 for x in lines if x.get("generated"))
    lines_html = ""
    if lines:
        lines_html = (
            '<h3>Every line %s spoke</h3><p class="minor">%d lines: %d with words written by the model during the call, %d fixed in the script '
            'beforehand.</p><table class="iotab"><tr><th>Time</th><th>Line</th><th>Where the words came from</th></tr>%s</table>'
            % (
                esc(un),
                len(lines),
                n_gen,
                len(lines) - n_gen,
                "".join(
                    '<tr class="%s"><td>%s</td><td>%s</td><td>%s</td></tr>'
                    % (
                        "gen" if x.get("generated") else "",
                        _fmt_t(x.get("t")),
                        esc(x.get("text")),
                        esc(x.get("how")),
                    )
                    for x in lines
                ),
            )
        )
    user_card = (
        '<section class="card iocol"><h2><span class="iodot n-user"></span>What %s was told</h2>%s<p class="minor">%s</p>%s%s%s%s%s%s'
        '<p class="minor">%s</p></section>'
        % (
            esc(un),
            _kv([["Model", u.get("model")]] + (u.get("settings") or [])),
            esc(u.get("calls_note") or ""),
            pre(
                u.get("system_prompt"),
                u.get("system_prompt_note") or "The user's role, as sent",
                kind="user",
            ),
            added_html,
            dirs_html,
            rem,
            lr_html,
            lines_html,
            esc(u.get("footnote") or ""),
        )
    )
    # 4. side by side picture
    pr = io.get("pair")
    pair_html = ""
    if pr:
        pair_html = (
            '<section class="card"><h2>The same moment, through each pair of eyes</h2><p class="minor">%s</p><div class="iopair">'
            '<figure><img src="%s" alt="What %s received" loading="lazy"><figcaption><b>%s received</b> · %s</figcaption></figure>'
            '<figure><img src="%s" alt="What %s received" loading="lazy"><figcaption><b>%s received</b> · %s</figcaption></figure></div></section>'
            % (
                esc(pr.get("label")),
                esc(pr.get("agent_img")),
                esc(an),
                esc(an),
                esc(pr.get("agent_cap")),
                esc(pr.get("user_img")),
                esc(un),
                esc(un),
                esc(pr.get("user_cap")),
            )
        )
    # 5. moment by moment
    rows = io.get("rows") or []
    trs = []
    for r in rows:
        trs.append(
            '<tr class="w-%s"><td class="t"><button class="ts" type="button" data-seek="%.3f">%s</button></td><td><span class="who">%s</span> %s</td><td>%s</td><td>%s</td></tr>'
            % (
                esc(r.get("who")),
                max(0.0, (r.get("t") or 0) - 0.2),
                _fmt_t(r.get("t")),
                esc(r.get("who_label") or r.get("who")),
                esc(r.get("what")),
                esc(r.get("agent") or ""),
                esc(r.get("user") or ""),
            )
        )
    table = (
        (
            '<section class="card"><h2>Moment by moment</h2><p class="minor">Each row is something that happened. The two right columns say what '
            'each side had received at that moment. Click a time to jump the video there (on the other tab).</p><div class="tscroll">'
            '<table class="iotab iomoments"><tr><th>Time</th><th>What happened</th><th>What %s had</th><th>What %s had</th></tr>%s</table></div></section>'
            % (esc(an), esc(un), "".join(trs))
        )
        if trs
        else ""
    )
    miss = io.get("missing") or []
    miss_html = (
        (
            '<p class="minor">Not in this record, so shown as "%s": %s.</p>'
            % (NOT_RECORDED, esc("; ".join(miss)))
        )
        if miss
        else ""
    )
    a11y = a11y_html(
        io.get("a11y"), an
    )  # optional: the screen as text, for calls that push it
    return '<div class="ioview">%s<div class="io2">%s%s</div>%s%s%s%s</div>' % (
        diag,
        agent_card,
        user_card,
        pair_html,
        a11y,
        table,
        miss_html,
    )


CSS = r"""
.tabs{display:flex;gap:6px;margin:4px 0 16px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.tabs button{all:unset;cursor:pointer;padding:8px 14px;border-radius:8px 8px 0 0;font-weight:600;color:var(--muted);border:1px solid transparent;border-bottom:none;margin-bottom:-1px}
.tabs button[aria-selected="true"]{color:var(--text);background:var(--surface);border-color:var(--line)}
.tabs button:focus-visible{outline:2px solid var(--accent)}
.tabpanel[hidden]{display:none}
.ioview .card{margin-top:16px}
.ioview .card:first-child{margin-top:0}
.ioview h3{font-size:14px;margin:16px 0 4px}
.ioview .minor{color:var(--muted);font-size:13px}
.iodiag{display:flex;flex-direction:column;gap:10px;margin-top:10px}
.ioflow{display:grid;grid-template-columns:minmax(84px,150px) minmax(0,1fr) minmax(84px,150px);align-items:center;gap:10px}
.ionode{display:block;text-align:center;font-weight:600;font-size:13px;padding:8px 6px;border-radius:10px;border:1.5px solid currentColor;background:var(--surface)}
.n-user{color:var(--user)} .n-agent{color:var(--agent)} .n-screen{color:var(--screen)} .n-tools{color:var(--tool)} .n-harness{color:var(--beat)}
.ioarrow{display:flex;flex-direction:column;gap:3px;min-width:0}
.ioarrow .what{font-weight:600;font-size:13.5px}
.ioarrow .how{font-size:12.5px;color:var(--muted)}
.ioarrow .line{position:relative;height:2px;background:var(--muted);margin-right:8px}
.ioarrow .line::after{content:"";position:absolute;right:-8px;top:-5px;border-left:9px solid var(--muted);border-top:6px solid transparent;border-bottom:6px solid transparent}
.io2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin-top:16px}
.io2 .card{margin-top:0}
.iodot{display:inline-block;width:10px;height:10px;border-radius:50%;background:currentColor;margin-right:6px}
.iokv{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 14px;font-size:13.5px;margin:6px 0 10px}
.iokv span:nth-child(odd){color:var(--muted)}
.iopre,.iotool{border:1px solid var(--line);border-radius:8px;padding:6px 10px;margin:6px 0;background:var(--surface-2)}
.iopre summary,.iotool summary{cursor:pointer;font-weight:600;font-size:13.5px}
.iopre pre{white-space:pre-wrap;word-break:break-word;font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;margin:8px 0 2px;max-height:420px;overflow:auto}
.iotool p{margin:6px 0;font-size:13.5px}
.iopre.k-agent,.iopre.k-user,.iopre.k-decide,.iopre.k-tools,.iopre.k-a11y{border-left-width:4px}
.iopre.k-agent{border-left-color:var(--agent);background:color-mix(in srgb,var(--agent) 7%,var(--surface))}
.iopre.k-user{border-left-color:var(--user);background:color-mix(in srgb,var(--user) 7%,var(--surface))}
.iopre.k-decide{border-left-color:var(--accent);background:color-mix(in srgb,var(--accent) 7%,var(--surface))}
.iopre.k-tools{border-left-color:var(--tool);background:color-mix(in srgb,var(--tool) 7%,var(--surface))}
.iopre.k-a11y{border-left-color:var(--beat);background:var(--surface-2)}
.iopre.k-agent>summary{color:var(--agent)} .iopre.k-user>summary{color:var(--user)} .iopre.k-decide>summary{color:var(--accent)}
.iopre.k-tools>summary{color:var(--tool)}
.iopre>summary .minor{color:var(--muted);font-weight:400}
.iomarked pre{margin:6px 0}
.iomarked .added{border:1.5px solid var(--tool);border-radius:6px;background:var(--tool-soft);padding:4px 8px;margin:8px 0;position:relative}
.iomarked .addtag{display:inline-block;font:700 11px/1.4 ui-sans-serif,system-ui,sans-serif;text-transform:uppercase;letter-spacing:.05em;color:var(--tool)}
.iomarked .added pre{max-height:none;margin:2px 0 4px}
.iomarked .copied{color:var(--text);opacity:.85}
.iomarked.only .copied{display:none}
.onlyadded{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted);margin:8px 0 2px;cursor:pointer}
.a11ylist{display:flex;flex-direction:column;gap:12px;margin-top:8px}
.a11yrow{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:12px;align-items:start}
.a11yrow figure{margin:0}
.a11yrow img{width:100%;height:auto;border:1px solid var(--line);border-radius:8px;display:block}
.a11yrow figcaption{font-size:12px;color:var(--muted);margin-top:4px}
.a11yrow figure.noimg{border:1px dashed var(--line);border-radius:8px;padding:10px;min-height:60px}
.a11yrow .iopre{margin:0}
.a11yrow .ts{all:unset;cursor:pointer;color:var(--accent);font-variant-numeric:tabular-nums}
.iotool .tag,.iotab .req{font-size:11px;font-weight:600;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:1px 7px;margin-left:4px;background:var(--surface)}
.iotab{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0}
.iotab th,.iotab td{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}
.iotab th{color:var(--muted);font-weight:600;font-size:12px}
.iotab tr.gen td{background:color-mix(in srgb,var(--user) 9%,transparent)}
.iomoments td.t{white-space:nowrap}
.iomoments .who{font-weight:600;font-size:11.5px;text-transform:uppercase;letter-spacing:.04em;margin-right:4px}
.iomoments tr.w-user .who{color:var(--user)} .iomoments tr.w-agent .who{color:var(--agent)} .iomoments tr.w-tool .who{color:var(--tool)}
.iomoments tr.w-screen .who{color:var(--screen)} .iomoments tr.w-harness .who{color:var(--beat)}
.iomoments .ts{all:unset;cursor:pointer;color:var(--accent);font-variant-numeric:tabular-nums;font-size:12.5px}
.iomoments .ts:hover{text-decoration:underline}
.iopair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.iopair figure{margin:0}
.iopair img{width:100%;height:auto;border:1px solid var(--line);border-radius:8px;display:block}
.iopair figcaption{font-size:12.5px;color:var(--muted);margin-top:4px}
@media (max-width:760px){
  .io2,.iopair,.a11yrow{grid-template-columns:1fr}
  .ioflow{grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-areas:"src dst" "arr arr";gap:6px 10px}
  .ioflow>.ionode:first-child{grid-area:src} .ioflow>.ionode:last-child{grid-area:dst} .ioflow>.ioarrow{grid-area:arr}
  .iodiag{gap:16px}
  .ionode{font-size:12px;padding:6px 4px}
  .iokv{grid-template-columns:1fr}
}
"""

JS = r"""
(function(){
  document.querySelectorAll('.onlyadded input').forEach(cb => cb.addEventListener('change', () => {  // review just the added sections
    const box = cb.closest('details') && cb.closest('details').querySelector('.iomarked'); if (box) box.classList.toggle('only', cb.checked); }));
  const tabs = Array.from(document.querySelectorAll('.tabs [role="tab"]'));
  if (!tabs.length) return;
  function show(id, push){
    tabs.forEach(b => { const on = b.dataset.panel === id; b.setAttribute('aria-selected', on ? 'true' : 'false');
      const p = document.getElementById(b.dataset.panel); if (p) p.hidden = !on; });
    if (push) { try { history.replaceState(null, '', id === 'panel-io' ? '#io' : location.pathname + location.search); } catch (e) {} }
    if (id !== 'panel-io') window.dispatchEvent(new Event('resize'));
  }
  tabs.forEach(b => b.addEventListener('click', () => show(b.dataset.panel, true)));
  if (location.hash === '#io') show('panel-io', false);
  document.querySelectorAll('.ioview [data-seek]').forEach(el => el.addEventListener('click', () => {
    show('panel-call', true);
    const v = document.getElementById('v') || document.querySelector('video');
    if (v && v.scrollIntoView) v.scrollIntoView({block: 'center'});
  }));
})();
"""


def tabs_html(
    call_label: str = "The call", io_label: str = "Inputs and outputs"
) -> str:
    return (
        '<div class="tabs" role="tablist"><button type="button" role="tab" aria-selected="true" data-panel="panel-call">%s</button>'
        '<button type="button" role="tab" aria-selected="false" data-panel="panel-io">%s</button></div>'
        % (esc(call_label), esc(io_label))
    )


def wrap(call_html: str, io: Optional[dict], call_label: str = "The call") -> str:
    """The two panels: the existing episode content and the inputs and outputs tab."""
    return (
        '%s<div class="tabpanel" id="panel-call" role="tabpanel">%s</div><div class="tabpanel" id="panel-io" role="tabpanel" hidden>%s</div>'
        % (tabs_html(call_label), call_html, render(io))
    )


# ------------------------------------------------------------------ words for setup fields
def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def trigger_words(trigger: Optional[str], user: str = "the user") -> str:
    """Why a screen frame was sent (the frame sender's rule ids E1 to E4, or the dense pointing burst)."""
    return {
        "E1": "right after an edit finished",
        "E2": "when the screen changed",
        "E3": "as a heartbeat (nothing else happened)",
        "E4": "a fresh screen right after a close-up",
        "dense": "once a second while %s was pointing" % user,
    }.get(str(trigger), str(trigger))


def activity_words(value: Optional[str], user: str = "the user") -> str:
    """The Live setup's ``activityHandling`` in words."""
    return {
        "START_OF_ACTIVITY_INTERRUPTS": "%s's voice interrupts it: it stops talking as soon as they start"
        % _cap(user),
        "NO_INTERRUPTION": "%s's voice does not interrupt it" % _cap(user),
    }.get(str(value), str(value or "default"))


def coverage_words(value: Optional[str], user: str = "the user") -> str:
    """The Live setup's ``turnCoverage`` in words."""
    return {
        "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO": "%s's speech plus all video sent since the last turn (which frames the model then "
        "keeps is not measured)" % _cap(user),
        "TURN_INCLUDES_ONLY_ACTIVITY": "only the stretch while %s speaks" % user,
        "TURN_INCLUDES_ALL_INPUT": "everything sent since the last turn",
    }.get(str(value), str(value or "default"))


# ------------------------------------------------------------------ one moment seen both ways
MOMENTS = (
    ("notify_first_sent", "the notification"),
    ("pointer_first_sent", "the user's pointer"),
)


def io_pair(
    ep: Episode,
    fx: dict,
    out_dir: Path,
    moments: Sequence[tuple[str, str]] = MOMENTS,
    agent: str = "the agent",
    user: str = "the user simulator",
    masked_note: Optional[str] = None,
) -> Optional[dict]:
    """The first image the agent got at a marked moment (the first of ``moments`` with a first-sent anchor in ``fx``,
 else the middle of the call) next to the first snapshot the user simulator could see after it. Copies both into
 ``out_dir/io`` and returns the ``pair`` of the io block, or None when either image is missing. ``masked_note`` is
 added to the label when the user's snapshots have the notification area painted over."""
    pick = None
    for kind, what in moments:
        fs = fx["first_sent"].get(kind)
        if fs and fs.get("t") is not None:
            pick = (what, fs["t"], fs.get("cid"))
            break
    if pick is None:
        if not fx["passive"]:
            return None
        mid = fx["passive"][len(fx["passive"]) // 2]
        pick = ("the middle of the call", mid["t"], mid["cid"])
    what, t, cid = pick
    if cid is None:
        cid = next((p["cid"] for p in fx["passive"] if p["t"] >= t - 0.01), None)
    af = agent_frame_file(ep, cid)
    uframes = user_frames(ep)
    hit = next(((tu, f) for tu, f in uframes if tu >= t - 0.05), None)
    if af is None or hit is None:
        return None
    tu, uf = hit
    d = out_dir / "io"
    d.mkdir(exist_ok=True)
    shutil.copyfile(af, d / "agent.jpg")
    shutil.copyfile(uf, d / "user.jpg")
    sent = next((p for p in fx["passive"] if p["cid"] == cid), {}) or {}
    uw = ep.cfg.get("user_feed") or {}
    masked = (uw.get("mask") or {}).get("constant_from_t0")
    label = (
        "At %s %s got its first screen image showing %s. Next to it, the first snapshot %s could see after that."
        % (fmt_t(t), agent, what, user)
    )
    if masked and masked_note:
        label += " " + masked_note
    return dict(
        t=r3(t),
        label=label,
        agent_img="io/agent.jpg",
        agent_cap="%s, %s px, %s detail"
        % (fmt_t(t), sent.get("long_side") or "?", sent.get("res") or "?"),
        user_img="io/user.jpg",
        user_cap="%s, %s px snapshot" % (fmt_t(tu), uw.get("long_side") or "?"),
    )
