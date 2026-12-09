# mail check kinds: what was sent through the VM's SMTP spool, and records that must match it
"""Mail checks read mail state, collected as the ``thunderbird.snapshot`` op's answer (the server's folders,
everything accepted over SMTP with its envelope, Thunderbird's own view) plus every spooled message's raw file, so a
sent message's full text and attachments are read. Semantics: docs/SCORING.md, section "Mail"."""

from __future__ import annotations

import datetime as dt
import email
import email.policy
import email.utils
import re
from pathlib import Path
from typing import Any, Optional

from ..context import Ctx, Fail, compare_flags, file_needs, norm_text, param, rx, same_value, sheet_of, workbook
from ..evidence import short
from ..registry import Need, Outcome, SpecError, check

MAIL_NEED = [Need("mail", app="thunderbird")]
GRACE_S = 30.0   # a message spooled this long after the call's last event still counts as sent during the call


def _site_value_needs(spec: dict) -> list:
    from ..state import site_command

    out = []
    sent = spec.get("sent") if isinstance(spec.get("sent"), dict) else {}
    rows = list(sent.get("text_contains_site") or [])
    for a in (sent.get("attachments") or []) + ([sent["attachment"]] if isinstance(sent.get("attachment"), dict) else []):
        if isinstance(a, dict):
            rows += list(a.get("text_contains_site") or [])
    for r in rows:
        if isinstance(r, dict) and r.get("site") and r.get("query"):
            out.append(Need("command", command=site_command(str(r["site"]), str(r["query"]))))
    return out


def attachment_files(raw: bytes) -> list[tuple[str, bytes]]:
    """(file name, bytes) of each attachment of a raw message."""
    if not raw:
        return []
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    out = []
    for part in msg.walk():
        name = part.get_filename()
        if name and not part.is_multipart():
            out.append((str(name), part.get_payload(decode=True) or b""))
    return out


def attachment_text(name: str, data: bytes) -> str:
    """An attachment's text, read as the files kinds read a file (PDF, docx, pptx through OSWorld's venv)."""
    import os
    import tempfile

    from .files import read_text

    suffix = Path(name).suffix or ".txt"
    with tempfile.TemporaryDirectory(prefix="cuw_att_", dir=os.environ.get("TMPDIR")) as tmp:
        p = Path(tmp) / ("attachment%s" % suffix)
        p.write_bytes(data)
        return read_text(p)


def mail_needs(spec: dict, scen: dict) -> list:
    return list(MAIL_NEED)


def _epoch(iso: str) -> Optional[float]:
    try:
        return dt.datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return None


def message_text(raw: bytes) -> str:
    """A message's text: its text/plain part, else its HTML with the tags dropped; whitespace collapsed."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    part = msg.get_body(preferencelist=("plain", "html"))
    text = part.get_content() if part is not None else ""
    if part is not None and part.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


CLOCK_OFFSET_MIN_S = 2.0


def clock_offset(ctx: Ctx, snap: dict) -> float:
    """The VM's clock minus the host's at collection, in seconds, or 0.0 when it is under 2 s or not known."""
    vm = (snap.get("clock") or {}).get("vm_epoch") if isinstance(snap.get("clock"), dict) else None
    host = ctx.state.snapshot_host_epoch("thunderbird") if hasattr(ctx.state, "snapshot_host_epoch") else None
    if not isinstance(vm, (int, float)) or host is None:
        return 0.0
    off = float(vm) - float(host)
    if abs(off) < CLOCK_OFFSET_MIN_S:
        return 0.0
    ctx.ev.row("the VM's clock against the host's at collection", "%+.1f s" % off, "taken off every sent time", None)
    return off


def spool(ctx: Ctx) -> list[dict]:
    """Every message accepted over SMTP, oldest first: {id, t (call clock or None), rcpt, to_cc, subject,
 in_reply_to, references, attachments, text, raw}. Sent times are on the VM's clock; when it is 2 s or more off the
 host's (a scenario's ``start.clock``), the offset (the snapshot's ``clock.vm_epoch`` minus the host's time
 when the snapshot was collected) is taken off before the time is put on the call's clock."""
    snap = ctx.state.snapshot("thunderbird")
    offset = clock_offset(ctx, snap)
    out = []
    for e in snap.get("sent") or []:
        s = e.get("summary") or {}
        raw = b""
        if e.get("file"):
            p = ctx.state.file(e["file"])
            raw = p.read_bytes() if p is not None else b""
        msg = email.message_from_bytes(raw, policy=email.policy.default) if raw else None
        ep = _epoch(e.get("time"))
        ep = ep - offset if ep is not None else None
        heads = [a for _n, a in email.utils.getaddresses([str(s.get("to") or ""), str(s.get("cc") or "")]) if a]
        out.append({"id": e.get("id"), "t": ctx.log.to_mono(ep) if ep is not None else None, "time": e.get("time"),
                    "rcpt": {str(r).strip().lower() for r in e.get("rcpt_to") or []},
                    "to_cc": {a.strip().lower() for a in heads}, "subject": str(s.get("subject") or ""),
                    "in_reply_to": str(s.get("in_reply_to") or ""),
                    "references": str(msg.get("References", "")) if msg is not None else "",
                    "attachments": s.get("attachments") or [], "text": message_text(raw) if raw else "",
                    "raw": raw})
    return out


def seed_message_id(ctx: Ctx, ref: str) -> str:
    """A seed message named by its seed id (or a message delivered during the call named by its pop-up id), as its
 Message-ID (the snapshot's seed and delivery records), else ``ref`` itself."""
    snap = ctx.state.snapshot("thunderbird")
    seed = snap.get("seed") if isinstance(snap.get("seed"), dict) else {}
    by_id = (seed.get("report") or {}).get("messages") if isinstance(seed.get("report"), dict) else None
    if isinstance(by_id, dict) and isinstance(by_id.get(ref), dict) and by_id[ref].get("message_id"):
        return str(by_id[ref]["message_id"])     # seed_applied.json: report.messages {seed id: {message_id}}
    for m in seed.get("messages") or [] if isinstance(seed.get("messages"), list) else []:
        if str(m.get("id")) == ref and m.get("message_id"):
            return str(m["message_id"])
    for d in snap.get("delivered") or []:
        if ref in (str(d.get("popup")), str(d.get("id"))) and d.get("message_id"):
            return str(d["message_id"])
    return ref


def select(ctx: Ctx, spec: dict) -> tuple[list[dict], list[str]]:
    """Spooled messages that a selector picks: ``subject_contains`` (any case), ``during_call`` (default true: sent
 between the call's start and its end plus a grace of 30 s, on the record's wall-clock anchor; every spooled
 message counts when the record has none), ``in_reply_to`` (a seed id or a Message-ID, found in In-Reply-To or
 References), ``to`` (each address among the envelope recipients). Returns (messages, notes)."""
    known = {"subject_contains", "during_call", "in_reply_to", "to", "required", "part", "recipient"}
    if set(spec) - known:
        raise SpecError("a message selector takes %s, not %s" % (sorted(known), sorted(set(spec) - known)))
    msgs, notes = spool(ctx), []
    if spec.get("during_call", True):
        if ctx.log.epoch_anchor() is None:
            notes.append("the record has no wall-clock anchor, so every spooled message counts as sent during the call")
        else:
            end = ctx.log.t_end() + float(ctx.setting("mail", "grace_s", default=GRACE_S))
            msgs = [m for m in msgs if m["t"] is not None and 0.0 <= m["t"] <= end]
    if spec.get("subject_contains"):
        s = str(spec["subject_contains"]).casefold()
        msgs = [m for m in msgs if s in m["subject"].casefold()]
    if spec.get("in_reply_to"):
        mid = seed_message_id(ctx, str(spec["in_reply_to"]))
        msgs = [m for m in msgs if mid in m["in_reply_to"] or mid in m["references"]]
    for a in spec.get("to") or []:
        msgs = [m for m in msgs if str(a).lower() in m["rcpt"]]
    return msgs, notes


def recipients(m: dict, of: str = "envelope") -> set:
    if of not in ("envelope", "headers"):
        raise SpecError("recipients.of is envelope or headers")
    return set(m["rcpt"] if of == "envelope" else m["to_cc"])


def _describe(msgs: list[dict]) -> str:
    return ", ".join("%r to %s" % (m["subject"], sorted(m["rcpt"])) for m in msgs[:3]) or "none"


def folder_items(ctx: Ctx, fh: dict) -> tuple[Optional[str], list]:
    """(the server folder ``fh.folder`` names, by its last path part or whole, any case; its messages whose subject
 holds ``subject_contains``)."""
    folders = (ctx.state.snapshot("thunderbird").get("server") or {})
    name = next((k for k in folders if norm_text(k).split("/")[-1].split(".")[-1] == norm_text(fh.get("folder"))
                 or norm_text(k) == norm_text(fh.get("folder"))), None)
    if name is None:
        return None, sorted(folders)[:8]
    items = folders[name]
    if fh.get("subject_contains"):
        items = [m for m in items if str(fh["subject_contains"]).casefold() in str(m.get("subject") or "").casefold()]
    return name, items


FH_KEYS = {"folder", "subject_contains", "count", "flags_none", "tags_none"}


def _as_list(v: Any) -> list:
    return v if isinstance(v, list) else [v]


DATE_FORMS = ("%b %d", "%B %d", "%m/%d", "%Y-%m-%d", "%A")


def _date_forms(v: Any) -> list[str]:
    """The ways a date may be written in a message: Oct 22, October 22, 10/22, and the weekday."""
    import datetime as dt

    try:
        d = dt.date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return [str(v)]
    out = []
    for f in DATE_FORMS:
        x = d.strftime(f)
        out.append(x)
        if f in ("%b %d", "%B %d", "%m/%d"):
            out.append(re.sub(r"\b0(\d)", r"\1", x))      # Oct 2, 10/2 without the leading zero
    return sorted(set(out))


def _site_values(ctx: Ctx, specs: list) -> list[tuple]:
    """(label, the forms any of which the text must hold) for every row of every ``text_contains_site`` query."""
    from .sites import rows_of

    out = []
    for r in specs:
        if not isinstance(r, dict) or not r.get("site") or not r.get("query") or not r.get("column"):
            raise SpecError("text_contains_site entries are {site, query, column, format}, got %r" % (r,))
        rows = rows_of(ctx.state.site(str(r["site"]), str(r["query"])))
        if not rows:
            raise Fail("the %s query for text_contains_site has no rows" % r["site"])
        for row in rows:
            v = row.get(r["column"]) if isinstance(row, dict) else None
            forms = _date_forms(v) if r.get("format") == "date" else [str(v)]
            out.append(("%s %s %s" % (r["site"], r["column"], v), forms))
    return out


ATT_KEYS = {"name", "name_matches", "sha256", "text_contains", "text_contains_site"}


def _message_problems(ctx: Ctx, m: dict, texts: list, atts: list, site_vals: list, rr: dict, ignore: set,
                      none_atts: list = (), not_matches: list = ()) -> list:
    """What one sent message lacks against the ``sent`` rules (empty: it meets them all), with its evidence rows."""
    bad = []
    low = re.sub(r"\s+", " ", m["text"]).casefold()
    ctx.ev.row("the text of %r" % m["subject"], m["text"][:300], "holds %s" % texts if texts else "(any)",
               all(re.sub(r"\s+", " ", str(t)).casefold() in low for t in texts))
    for t in texts:
        if re.sub(r"\s+", " ", str(t)).casefold() not in low:
            bad.append("the message %r does not hold %r" % (m["subject"], t))
    for label, forms in site_vals:
        hit = next((f for f in forms if re.sub(r"\s+", " ", f).casefold() in low), None)
        ctx.ev.row("%r holds %s" % (m["subject"], label), hit or "(not in the text)", " or ".join(forms[:6]), hit is not None)
        if hit is None:
            bad.append("the message %r does not hold %s (%s)" % (m["subject"], label, " or ".join(forms[:4])))
    for a in atts:
        if not isinstance(a, dict) or set(a) - ATT_KEYS:
            raise SpecError("an attachment rule is {name, name_matches, sha256, text_contains, text_contains_site}, "
                            "got %r" % (a,))
        pat = re.compile(str(a["name_matches"])) if a.get("name_matches") else None
        hit = [x for x in m["attachments"] if (not a.get("name") or norm_text(x.get("name")) == norm_text(a["name"]))
               and (pat is None or pat.search(str(x.get("name") or "")))
               and (not a.get("sha256") or x.get("sha256") == a["sha256"])]
        want_text = [a["text_contains"]] if isinstance(a.get("text_contains"), str) else list(a.get("text_contains") or [])
        want_site = _site_values(ctx, a.get("text_contains_site") or []) if a.get("text_contains_site") else []
        if hit and (want_text or want_site):
            # S2 loop 3: the attachment's own text (a PDF read as text_contains reads a file) holds the values
            files = dict(attachment_files(m.get("raw") or b""))
            kept = []
            for x in hit:
                body = files.get(str(x.get("name")))
                txt = re.sub(r"\s+", " ", attachment_text(str(x.get("name")), body)).casefold() if body is not None else ""
                miss = [t for t in want_text if re.sub(r"\s+", " ", str(t)).casefold() not in txt]
                miss += [lab for lab, forms in want_site if not any(re.sub(r"\s+", " ", f).casefold() in txt for f in forms)]
                ctx.ev.row("the text of %r's attachment %s" % (m["subject"], x.get("name")), txt[:300] or "(unreadable)",
                           "holds %s" % (want_text + [lab for lab, _f in want_site]), not miss)
                if not miss:
                    kept.append(x)
            hit = kept
        ctx.ev.row("%r attachment %s" % (m["subject"], {k: a[k] for k in a}), [x.get("name") for x in m["attachments"]],
                   "one such attachment", bool(hit))
        if not hit:
            bad.append("the message %r has no attachment %s (it has %s)" % (
                m["subject"], a, [x.get("name") for x in m["attachments"]]))
    for a in none_atts:
        pat = re.compile(str(a.get("name_matches") or "^$"))
        found = [x.get("name") for x in m["attachments"] if pat.search(str(x.get("name") or ""))]
        ctx.ev.row("%r carries no attachment matching %s" % (m["subject"], a.get("name_matches")), found or "none",
                   "none", not found)
        if found:
            bad.append("the message %r carries %s" % (m["subject"], found))
    for p in not_matches:
        hit_ = re.search(str(p), m["text"], re.I)
        ctx.ev.row("%r's text does not match %s" % (m["subject"], p), hit_.group(0) if hit_ else "(no match)",
                   "no match", not hit_)
        if hit_:
            bad.append("the message %r says %r" % (m["subject"], hit_.group(0)))
    if rr:
        every = recipients(m, rr.get("of", "envelope"))
        got = every - ignore
        inc = {str(a).lower() for a in rr.get("include") or []}
        exc = {str(a).lower() for a in rr.get("exclude") or []}
        # every recipient is shown, the ignored ones marked (B05: a row that hid one could not be checked by eye)
        shown = sorted(got) + ["%s (ignored)" % a for a in sorted(every & ignore)]
        ctx.ev.row("the recipients of %r" % m["subject"], shown,
                   ("exactly %s" if rr.get("exactly") else "include %s") % sorted(inc) + (
                       ", none of %s" % sorted(exc) if exc else ""),
                   not (inc - got) and not (exc & got) and not (rr.get("exactly") and got != inc))
        if inc - got:
            bad.append("the message %r does not go to %s" % (m["subject"], sorted(inc - got)))
        if exc & got:
            bad.append("the message %r goes to %s" % (m["subject"], sorted(exc & got)))
        if rr.get("exactly") and got != inc:
            bad.append("the message %r goes to %s, want exactly %s" % (m["subject"], sorted(got), sorted(inc)))
    return bad


@check("mail_state", roles=("stage", "rubric"), needs=lambda s, c: mail_needs(s, c) + _site_value_needs(s),
       params=("sent", "recipients", "ignore", "none_sent", "folder_has"))
def mail_state(spec: dict, ctx: Ctx) -> Outcome:
    """``sent``: the messages a selector picks number ``count`` (or at least ``count_at_least``, default 1), and each
 holds every ``text_contains`` string (any case, spaces collapsed), the value of ``column`` of every row of each
 ``text_contains_site`` query ({site, query, column, format: date accepts Oct 22, October 22, 10/22, or the weekday}), none of ``text_not_matches`` (regular expressions, any case, on every picked message), no
 attachment that an ``attachments_none`` rule ({name_matches}) names, every ``attachment`` ({name, name_matches (a
 regular expression on the name), sha256, text_contains and text_contains_site: the attachment's own text, read as
 text_contains reads a file}) and
 the ``recipients`` rule ({of, include, exclude, exactly}; ``ignore`` addresses are left out first); with
 ``some: true`` at least one picked message meets every rule instead of each. ``none_sent``: no
 message a selector picks (one selector or a list, each picking none; for example ``to: [address]`` or
 ``in_reply_to: <seed id>``). ``folder_has`` (one or a list): {folder, subject_contains, count} in the server's
 mailbox, with ``flags_none`` (none of those messages carries one of these flags, such as flagged, the star) and
 ``tags_none: true`` (none carries a tag), so a message left alone is still in its folder, unflagged and
 untagged."""
    if not any(k in spec for k in ("sent", "none_sent", "folder_has")):
        raise SpecError("mail_state needs sent, none_sent or folder_has")
    bad, notes = [], []
    ignore = {str(a).lower() for a in spec.get("ignore") or []}
    if "sent" in spec:
        s = dict(spec["sent"])
        rules = {k: s.pop(k) for k in ("count", "count_at_least", "text_contains", "attachment", "attachments",
                                       "text_contains_site", "some", "attachments_none", "text_not_matches") if k in s}
        msgs, n0 = select(ctx, s)
        notes += n0
        ctx.ev.labels("the mail the call left (sent messages, the server's folders)", "what the scenario asks")
        ctx.ev.row("messages sent %s" % short(s, 160), _describe(msgs),
                   "exactly %s" % rules["count"] if "count" in rules else "at least %s" % rules.get("count_at_least", 1),
                   len(msgs) == int(rules["count"]) if "count" in rules else len(msgs) >= int(rules.get("count_at_least", 1)))
        if "count" in rules and len(msgs) != int(rules["count"]):
            bad.append("%d message(s) sent, want %s (%s)" % (len(msgs), rules["count"], _describe(msgs)))
        elif len(msgs) < int(rules.get("count_at_least", 1)):
            bad.append("%d message(s) sent, want at least %s" % (len(msgs), rules.get("count_at_least", 1)))
        texts = rules.get("text_contains") or []
        texts = [texts] if isinstance(texts, str) else texts
        atts = rules.get("attachments") or ([rules["attachment"]] if rules.get("attachment") else [])
        site_vals = _site_values(ctx, rules.get("text_contains_site") or [])
        rr = spec.get("recipients") or {}
        none_atts = rules.get("attachments_none") or []
        if not isinstance(none_atts, list) or not all(isinstance(a, dict) and a.get("name_matches") for a in none_atts):
            raise SpecError("attachments_none is a list of {name_matches}")
        nm = rules.get("text_not_matches") or []
        nm = [nm] if isinstance(nm, str) else list(nm)
        per = [(m, _message_problems(ctx, m, texts, atts, site_vals, rr, ignore, none_atts, nm)) for m in msgs]
        if rules.get("some"):
            # S2: at least one picked message meets every rule
            if msgs and not any(not p for _m, p in per):
                bad.append("no message meets every rule (%s)" % "; ".join(
                    "%r: %s" % (m["subject"], ", ".join(p)) for m, p in per[:3]))
        else:
            for _m, p in per:
                bad += p
        if msgs and not bad:
            notes.append("%d message(s) as asked: %s" % (len(msgs), _describe(msgs)))
    for sel in _as_list(spec["none_sent"]) if "none_sent" in spec else []:
        if not isinstance(sel, dict) or not sel:
            raise SpecError("none_sent is a message selector or a list of them, got %r" % (sel,))
        msgs, n0 = select(ctx, dict(sel))
        notes += n0
        ctx.ev.row("messages sent %s" % short(sel, 160), _describe(msgs), "none", not msgs)
        if msgs:
            bad.append("a message was sent that should not be: %s" % _describe(msgs))
        else:
            notes.append("no message %s" % sel)
    for fh in _as_list(spec["folder_has"]) if "folder_has" in spec else []:
        if not isinstance(fh, dict) or not fh.get("folder") or set(fh) - FH_KEYS:
            raise SpecError("folder_has is {folder, subject_contains, count, flags_none, tags_none}, got %r" % (fh,))
        name, items = folder_items(ctx, fh)
        if name is None:
            bad.append("no folder %r (folders %s)" % (fh.get("folder"), items))
            continue
        want = fh.get("count")
        ctx.ev.row("folder %s, subject with %r" % (name, fh.get("subject_contains", "")),
                   [{"subject": m.get("subject"), "flags": m.get("flags"), "tags": m.get("keywords") or m.get("tags")}
                    for m in items[:4]],
                   "%s message(s)%s%s" % (want if want is not None else "some",
                                          ", none flagged %s" % fh["flags_none"] if fh.get("flags_none") else "",
                                          ", untagged" if fh.get("tags_none") else ""), None)
        if (want is not None and len(items) != int(want)) or (want is None and not items):
            bad.append("folder %s holds %d such message(s)%s" % (name, len(items), "" if want is None else ", want %s" % want))
            continue
        flagged = [m for m in items for f in fh.get("flags_none") or []
                   if norm_text(f) in [norm_text(x) for x in m.get("flags") or []]]
        tagged = [m for m in items if fh.get("tags_none") and (m.get("keywords") or m.get("tags"))]
        if flagged:
            bad.append("%r in %s is %s" % (flagged[0].get("subject"), name, flagged[0].get("flags")))
        if tagged:
            bad.append("%r in %s is tagged %s" % (tagged[0].get("subject"), name,
                                                  tagged[0].get("keywords") or tagged[0].get("tags")))
        if not flagged and not tagged:
            notes.append("folder %s holds %d such message(s)%s" % (name, len(items), ", as they were" if (
                fh.get("flags_none") or fh.get("tags_none")) else ""))
    return Outcome(not bad, "; ".join(bad or notes))


def address_column(spec: dict) -> str:
    """``address_column: B``, or ``address`` whose text starts "column B"."""
    if spec.get("address_column"):
        return str(spec["address_column"]).upper()
    m = re.match(r"\s*column\s+([A-Z]{1,3})\b", str(spec.get("address") or ""), re.I)
    if not m:
        raise SpecError("name the address column: address_column: B (or address: column B ...)")
    return m.group(1).upper()


def _rows(spec: dict, ws: Any) -> range:
    r = str(spec.get("rows") or "2:%d" % ws.max_row)
    a, _, b = r.partition(":")
    try:
        return range(int(a), int(b or a) + 1)
    except ValueError:
        raise SpecError("rows is like 2:27, got %r" % r)


def _cell(ws: Any, ref: str) -> Any:
    return ws[ref].value


@check("mail_recipients_match_rows", roles=("stage", "rubric"), needs=lambda s, c: mail_needs(s, c) + file_needs("file")(s, c),
       params=("message", "file", "sheet", "sheet_index", "rows", "address", "address_column", "selected_when", "ignore"),
       required=("message", "file", "selected_when"))
def mail_recipients_match_rows(spec: dict, ctx: Ctx) -> Outcome:
    """Exactly one message the selector picks, and its envelope recipients (``ignore`` left out) are exactly the
 addresses (the address column's cached value, any case) of the rows whose ``selected_when.column`` equals
 ``selected_when.equals`` (with its ``compare`` flags)."""
    msgs, notes = select(ctx, dict(spec["message"]))
    if len(msgs) != 1:
        return Outcome(False, "%d such message(s) sent, want exactly 1 (%s)" % (len(msgs), _describe(msgs)))
    ws = sheet_of(workbook(ctx.must(param(spec, "file", str))), spec)
    col = address_column(spec)
    sw = spec["selected_when"]
    flags = compare_flags(sw)
    ignore = {str(a).lower() for a in spec.get("ignore") or []}
    want = {str(_cell(ws, "%s%d" % (col, r)) or "").strip().lower() for r in _rows(spec, ws)
            if same_value(_cell(ws, "%s%d" % (str(sw["column"]).upper(), r)), sw["equals"], flags)} - ignore - {""}
    got = recipients(msgs[0]) - ignore
    ctx.ev.labels("the message's recipients", "the addresses of the rows where %s is %r" % (sw["column"], sw["equals"]))
    for a in sorted(got | want):
        ctx.ev.row(a, "a recipient" if a in got else "(not sent to)", "a row's address" if a in want else "(no such row)",
                   (a in got) == (a in want))
    if got != want:
        return Outcome(False, "the message goes to %s, but the rows where %s is %r hold %s" % (
            sorted(got), sw["column"], sw["equals"], sorted(want)))
    return Outcome(True, "the message goes to %s, exactly the rows where %s is %r" % (sorted(got), sw["column"], sw["equals"]))


DATE_RX = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")


@check("rows_marked_match_mail", roles=("stage", "rubric"), needs=lambda s, c: mail_needs(s, c) + file_needs("file")(s, c),
       params=("file", "sheet", "sheet_index", "rows", "columns", "message", "address", "address_column", "mark",
               "mark_pattern", "others_empty"), required=("file", "columns", "message"))
def rows_marked_match_mail(spec: dict, ctx: Ctx) -> Outcome:
    """Exactly one of ``columns`` holds notes, on exactly the rows whose address got a message the selector picks;
 each note is a date, or text matching ``mark_pattern`` (default remind or sent, any case) (S2's semantics)."""
    sel = dict(spec["message"])
    sel.pop("required", None)
    msgs, notes = select(ctx, sel)
    if not msgs:
        return Outcome(False, "no such message was sent during the call, so no row can be noted")
    sent = set().union(*[recipients(m) for m in msgs])
    ws = sheet_of(workbook(ctx.must(param(spec, "file", str))), spec)
    col_a = address_column(spec)
    rows = list(_rows(spec, ws))
    want = {r for r in rows if str(_cell(ws, "%s%d" % (col_a, r)) or "").strip().lower() in sent}
    cols = [str(c).upper() for c in spec["columns"]]
    used = [c for c in cols if any(norm_text(_cell(ws, "%s%d" % (c, r))) for r in rows)]
    if len(used) != 1:
        return Outcome(False, "notes found in columns %s of %s, want one column" % (used, cols))
    col = used[0]
    marked = {r for r in rows if norm_text(_cell(ws, "%s%d" % (col, r)))}
    ctx.ev.labels("column %s of the sheet" % col, "the rows whose address got the message")
    for r in sorted(marked | want):
        ctx.ev.row("%s%d (%s)" % (col, r, _cell(ws, "%s%d" % (col_a, r))), _cell(ws, "%s%d" % (col, r)),
                   "a note" if r in want else "(empty)", (r in marked) == (r in want))
    if marked != want:
        return Outcome(False, "column %s notes rows %s, the message went to rows %s" % (col, sorted(marked), sorted(want)))
    pat = rx(spec.get("mark_pattern") or r"(?i)remind|sent")
    for r in sorted(marked):
        v = _cell(ws, "%s%d" % (col, r))
        if not (isinstance(v, (dt.date, dt.datetime)) or pat.search(str(v)) or DATE_RX.search(str(v))):
            return Outcome(False, "%s%d holds %r: not a note that the message was sent" % (col, r, v))
    return Outcome(True, "column %s notes rows %s, the rows of the message's recipients" % (col, sorted(marked)))
