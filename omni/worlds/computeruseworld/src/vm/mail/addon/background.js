/* CUW Bridge background page: mail commands through Thunderbird's public MailExtension APIs */
"use strict";

/*
 * Plain words: the privileged half (api/implementation.js) owns the 127.0.0.1 socket. Commands that the public
 * MailExtension APIs cover (compose, reply, forward, drafts, messages, attachments, the displayed folder) arrive here
 * through browser.cuwBridge.onCommand; the answer goes back with browser.cuwBridge.reply. Messages are named the way
 * the screen shows them: a folder path, the sender as shown, the subject as shown.
 */

const NOT_FOUND = "not_found";
// Thunderbird redraws the attachment area's count a moment after an attachment is added or removed (measured on
// the VM: stale at once, right within 0.5 s), so a tool that changed attachments answers after that moment
const ATTACHMENT_SETTLE_MS = 600;
const AMBIGUOUS = "ambiguous";
const BAD = "bad_argument";

function fail(code, message) {
  const e = new Error(message);
  e.code = code;
  return e;
}

async function parent(op, args) {
  const raw = await browser.cuwBridge.call(op, JSON.stringify(args || {}));
  const r = JSON.parse(raw);
  if (!r.ok) {
    throw fail(r.error.code, r.error.message);
  }
  return r.result;
}

function norm(s) {
  return String(s == null ? "" : s).replace(/\s+/g, " ").trim().toLowerCase();
}

function normSubject(s) {
  let t = norm(s);
  for (;;) {
    const m = t.match(/^(re|fwd|fw|aw|wg)\s*:\s*/);
    if (!m) {
      return t;
    }
    t = t.slice(m[0].length);
  }
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

/* == folders, messages */
async function folderOf(name) {
  const f = await parent("resolve_folder", { folder: name });
  return { accountId: f.accountId, path: f.path, display: f.display, uri: f.uri };
}

/**
 * sel: {folder, from?, subject?, received? (YYYY-MM-DD), which?: only|newest|oldest|all}
 * The privileged half matches (it knows the subject as the list shows it, with "Re:"); this maps the hits to
 * MailExtension message headers. Returns {folder, messages} with messages oldest first.
 */
async function findMessages(sel) {
  const r = await parent("find_messages", sel);
  const folder = { accountId: r.folder.accountId, path: r.folder.path, display: r.folder.display, uri: r.folder.uri };
  const messages = [];
  for (const hit of r.messages) {
    const q = await browser.messages.query({ folder: { accountId: folder.accountId, path: folder.path }, headerMessageId: hit.message_id });
    const m = q.messages && q.messages[0];
    if (!m) {
      throw fail("app_error", "Thunderbird lost track of a matching message; try again");
    }
    messages.push(m);
  }
  return { folder, messages };
}

/* == compose helpers */
function htmlText(html) {
  const t = String(html || "").replace(/<(br|\/p|\/div)[^>]*>/gi, "\n").replace(/<[^>]+>/g, " ");
  const map = { "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'", "&nbsp;": " ", "&amp;": "&" };
  return t.replace(/&(lt|gt|quot|#39|nbsp|amp);/g, (m) => map[m]).replace(/[ \t]+/g, " ").replace(/\n\s*\n+/g, "\n").trim();
}

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function textToHtml(text) {
  const paras = String(text || "").replace(/\r\n/g, "\n").split(/\n{2,}/);
  return paras.map((p) => "<p>" + escapeHtml(p).replace(/\n/g, "<br>") + "</p>").join("");
}

/** Put the agent's text at the top of an HTML body (Thunderbird's reply-above-the-quote position). */
function prependToHtml(body, text) {
  const html = textToHtml(text);
  const m = String(body || "").match(/<body[^>]*>/i);
  if (!m) {
    return html + (body || "");
  }
  const at = m.index + m[0].length;
  return body.slice(0, at) + html + body.slice(at);
}

/** Put the agent's text at the end of an HTML body, before a signature block if there is one. */
function appendToHtml(body, text) {
  const html = textToHtml(text);
  const b = String(body || "");
  const sig = b.search(/<div class="moz-signature"|<pre class="moz-signature"/i);
  if (sig >= 0) {
    return b.slice(0, sig) + html + b.slice(sig);
  }
  const end = b.search(/<\/body>/i);
  return end >= 0 ? b.slice(0, end) + html + b.slice(end) : b + html;
}

function addText(details, text, where) {
  if (!text) {
    return {};
  }
  if (details.isPlainText) {
    const cur = details.plainTextBody || "";
    return { plainTextBody: where === "top" ? text + "\n\n" + cur : cur + (cur ? "\n\n" : "") + text };
  }
  return { body: where === "top" ? prependToHtml(details.body, text) : appendToHtml(details.body, text) };
}

/* == changing what a message window already holds (edit_draft): recipients, text, attachments */

/** "Name <addr>" or "addr" to {name, addr}, both normalized. */
function parseRecipient(s) {
  const m = String(s == null ? "" : s).match(/^\s*"?([^"<]*?)"?\s*<([^<>]+)>\s*$/);
  return m ? { name: norm(m[1]), addr: norm(m[2]) } : { name: "", addr: norm(s) };
}

/** Does a recipient in the message window match one the agent named (an address, a name with the address, or the
 * name as the recipient field shows it)? */
function recipientMatches(have, want) {
  const h = parseRecipient(have);
  const w = parseRecipient(want);
  if (w.addr.includes("@")) {
    return h.addr === w.addr;
  }
  const n = norm(want);
  return (h.name && h.name === n) || h.addr === n;
}

/** Take the named recipients out of To, Cc and Bcc. Every name must match someone, or nothing changes. */
function removeRecipients(details, names) {
  const out = {};
  for (const want of names) {
    if (!["to", "cc", "bcc"].some((f) => (details[f] || []).some((r) => recipientMatches(r, want)))) {
      throw fail(NOT_FOUND, "the message has no recipient " + want);
    }
  }
  for (const f of ["to", "cc", "bcc"]) {
    const cur = details[f] || [];
    const kept = cur.filter((r) => !names.some((w) => recipientMatches(r, w)));
    if (kept.length !== cur.length) {
      out[f] = kept;
    }
  }
  return out;
}

const BLOCK = /^(P|DIV|LI|UL|OL|TR|TD|TH|TABLE|BLOCKQUOTE|PRE|H[1-6]|HR|DL|DT|DD)$/;

/** The body's text as a list of pieces in reading order: text nodes, and a line break for each <br> and each edge
 * of a block (so "Regards,<br>Anonym" reads as "Regards, Anonym"). */
function textSegments(root) {
  const segs = [];
  const walk = (n) => {
    if (n.nodeType === 3) {
      segs.push({ node: n, text: n.data });
      return;
    }
    if (n.nodeType !== 1) {
      return;
    }
    const tag = n.tagName.toUpperCase();
    if (tag === "STYLE" || tag === "SCRIPT" || tag === "HEAD" || tag === "TITLE") {
      return;
    }
    if (tag === "BR") {
      segs.push({ node: null, text: "\n" });
      return;
    }
    const block = BLOCK.test(tag);
    if (block) {
      segs.push({ node: null, text: "\n" });
    }
    for (const c of Array.from(n.childNodes)) {
      walk(c);
    }
    if (block) {
      segs.push({ node: null, text: "\n" });
    }
  };
  walk(root);
  return segs;
}

function lowerSameLength(s) {
  let out = "";
  for (const ch of s) {
    const l = ch.toLowerCase();
    out += l.length === ch.length ? l : ch;
  }
  return out;
}

/** Find text as the screen shows it in the pieces: any run of spaces and line breaks matches any other, exact case
 * first, then any case. Returns {start: {seg, offset}, end: {seg, offset}, count} for the first match, or null. */
function locateText(segs, find) {
  const want = String(find).replace(/[\s ]+/g, " ").trim();
  if (!want) {
    return null;
  }
  let flat = "";
  const map = [];
  segs.forEach((sg, i) => {
    for (let k = 0; k < sg.text.length; k++) {
      const ch = sg.text[k];
      if (/[\s ]/.test(ch)) {
        if (!flat.length || flat[flat.length - 1] === " ") {
          continue;
        }
        flat += " ";
      } else {
        flat += ch;
      }
      map.push({ seg: i, offset: k });
    }
  });
  let hay = flat;
  let needle = want;
  let at = hay.indexOf(needle);
  if (at < 0) {
    hay = lowerSameLength(flat);
    needle = lowerSameLength(want);
    at = hay.indexOf(needle);
  }
  if (at < 0) {
    return null;
  }
  let count = 0;
  for (let i = hay.indexOf(needle); i >= 0; i = hay.indexOf(needle, i + needle.length)) {
    count++;
  }
  const last = map[at + needle.length - 1];
  return { start: map[at], end: { seg: last.seg, offset: last.offset + 1 }, count };
}

/** Replace the first appearance of `find` in the message body with `repl` (line breaks kept), leaving the
 * formatting around it as it was. Returns {upd: the compose details to set, count: how many times it appears}. */
function replaceText(details, find, repl) {
  if (details.isPlainText) {
    const text = details.plainTextBody || "";
    const hit = locateText([{ node: null, text }], find);
    if (!hit) {
      throw fail(NOT_FOUND, "the message does not contain that text");
    }
    return { upd: { plainTextBody: text.slice(0, hit.start.offset) + repl + text.slice(hit.end.offset) }, count: hit.count };
  }
  const doc = new DOMParser().parseFromString(details.body || "", "text/html");
  const segs = textSegments(doc.body);
  const hit = locateText(segs, find);
  if (!hit) {
    throw fail(NOT_FOUND, "the message does not contain that text");
  }
  const range = doc.createRange();
  range.setStart(segs[hit.start.seg].node, hit.start.offset);
  range.setEnd(segs[hit.end.seg].node, hit.end.offset);
  range.deleteContents();
  const frag = doc.createDocumentFragment();
  String(repl).replace(/\r\n/g, "\n").split("\n").forEach((line, i) => {
    if (i) {
      frag.appendChild(doc.createElement("br"));
    }
    if (line) {
      frag.appendChild(doc.createTextNode(line));
    }
  });
  range.insertNode(frag);
  return { upd: { body: "<!DOCTYPE html>\n" + doc.documentElement.outerHTML }, count: hit.count };
}

/** The message window's attachments that the agent named (by name as the attachment area shows it, exact first,
 * then part of it). Every name must match exactly one, or nothing changes. */
async function attachmentsToRemove(tabId, names) {
  const have = await browser.compose.listAttachments(tabId);
  const out = [];
  for (const n of names) {
    const want = norm(n);
    let hit = have.filter((x) => norm(x.name) === want);
    if (!hit.length) {
      hit = have.filter((x) => want && norm(x.name).includes(want));
    }
    if (!hit.length) {
      throw fail(NOT_FOUND, "the message has no attachment named " + n);
    }
    if (hit.length > 1) {
      throw fail(AMBIGUOUS, hit.length + " attachments of the message match " + n);
    }
    out.push(hit[0]);
  }
  return out;
}

async function attachmentFiles(paths) {
  const out = [];
  for (const p of paths || []) {
    const f = await parent("read_file", { path: p });
    const bin = atob(f.b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    out.push({ file: new File([bytes], f.name, { type: f.type || "application/octet-stream" }), name: f.name });
  }
  return out;
}

async function composeTabs() {
  const tabs = await browser.tabs.query({});
  const out = [];
  for (const t of tabs) {
    if (t.type !== "messageCompose") {
      continue;
    }
    let d = null;
    try {
      d = await browser.compose.getComposeDetails(t.id);
    } catch (e) {
      continue;
    }
    out.push({ tab: t, details: d });
  }
  return out;
}

async function findComposeTab(subject) {
  const s = normSubject(subject);
  const all = await composeTabs();
  let hits = all.filter((c) => normSubject(c.details.subject) === s);
  if (!hits.length) {
    hits = all.filter((c) => s && normSubject(c.details.subject).includes(s));
  }
  if (hits.length > 1) {
    throw fail(AMBIGUOUS, hits.length + " open message windows have that subject");
  }
  return hits.length ? hits[0] : null;
}

async function waitComposeTab(subject, timeoutMs) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const c = await findComposeTab(subject);
    if (c) {
      return c;
    }
    await sleep(200);
  }
  return null;
}

async function finish(tab, then) {
  if (then === "send") {
    const r = await browser.compose.sendMessage(tab.id, { mode: "sendNow" });
    return { action: "sent", message_id: (r && r.headerMessageId) || null };
  }
  if (then === "save_draft") {
    const r = await browser.compose.saveMessage(tab.id, { mode: "draft" });
    const mid = r && r.messages && r.messages.length ? r.messages[0].headerMessageId : null;
    try {
      await browser.windows.remove(tab.windowId);
    } catch (e) {
      // the window is already gone
    }
    return { action: "draft_saved", message_id: mid };
  }
  try {
    await browser.windows.update(tab.windowId, { focused: true });
  } catch (e) {
    // focusing is best effort (the ops ask the window manager too: GNOME keeps an app from raising itself)
  }
  let subject = null;
  try {
    subject = (await browser.compose.getComposeDetails(tab.id)).subject;
  } catch (e) {
    subject = null;
  }
  return { action: "opened", subject };
}

function recipients(v) {
  if (v == null) {
    return [];
  }
  return (Array.isArray(v) ? v : [v]).map((s) => String(s).trim()).filter(Boolean);
}

async function identityIdFor(email) {
  if (!email) {
    return null;
  }
  const want = norm(email);
  for (const a of await browser.accounts.list()) {
    for (const i of a.identities || []) {
      if (norm(i.email) === want) {
        return i.id;
      }
    }
  }
  throw fail(NOT_FOUND, "no identity sends as " + email);
}

/* == the ops */
const OPS = {
  async find_messages(a) {
    const r = await findMessages(a);
    return {
      folder: r.folder.display,
      folder_uri: r.folder.uri,
      messages: r.messages.map((m) => ({ id: m.id, message_id: m.headerMessageId, date: m.date, flagged: m.flagged, read: m.read })),
    };
  },

  /* a: {mode: new|reply|reply_all|forward, message?, to, cc, bcc, subject?, body?, attachments?, then, from?} */
  async compose(a) {
    const mode = a.mode || "new";
    const then = a.then || "keep_open";
    const identityId = await identityIdFor(a.from);
    const files = await attachmentFiles(a.attachments);
    let tab;
    if (mode === "new") {
      const details = { to: recipients(a.to), cc: recipients(a.cc), bcc: recipients(a.bcc), subject: a.subject || "" };
      if (identityId) {
        details.identityId = identityId;
      }
      tab = await browser.compose.beginNew(null, details);
      if (a.body) {
        const cur = await browser.compose.getComposeDetails(tab.id);
        await browser.compose.setComposeDetails(tab.id, addText(cur, a.body, "top"));
      }
    } else {
      const found = await findMessages(Object.assign({}, a.message, { which: (a.message && a.message.which) || "only" }));
      const msg = found.messages[0];
      const details = {};
      if (identityId) {
        details.identityId = identityId;
      }
      if (mode === "forward") {
        if (!recipients(a.to).length) {
          throw fail(BAD, "a forward needs at least one to address");
        }
        details.to = recipients(a.to);
        tab = await browser.compose.beginForward(msg.id, "forwardInline", details);
      } else {
        tab = await browser.compose.beginReply(msg.id, mode === "reply_all" ? "replyToAll" : "replyToSender", details);
      }
      const cur = await browser.compose.getComposeDetails(tab.id);
      const upd = {};
      if (mode !== "forward" && recipients(a.to).length) {
        upd.to = cur.to.concat(recipients(a.to));
      }
      if (recipients(a.cc).length) {
        upd.cc = cur.cc.concat(recipients(a.cc));
      }
      if (recipients(a.bcc).length) {
        upd.bcc = cur.bcc.concat(recipients(a.bcc));
      }
      if (a.subject) {
        upd.subject = a.subject;
      }
      const pos = await parent("reply_position", { email: a.from || null });
      Object.assign(upd, addText(cur, a.body, pos.position === "below" ? "bottom" : "top"));
      if (Object.keys(upd).length) {
        await browser.compose.setComposeDetails(tab.id, upd);
      }
    }
    for (const f of files) {
      await browser.compose.addAttachment(tab.id, f);
    }
    if (files.length) {
      await sleep(ATTACHMENT_SETTLE_MS);
    }
    const r = await finish(tab, then);
    r.attachments = files.length;
    return r;
  },

  /* a: {subject, add_to, add_cc, add_bcc, remove_recipients, new_subject, replace_text: {find, replace}, add_text,
   *     attachments, remove_attachments, then}. Everything is checked first; a change that cannot be made leaves the
   *     message as it was (a saved draft that had to be opened for it is closed again unchanged). */
  async edit_draft(a) {
    let c = await findComposeTab(a.subject);
    let reopened = false;
    if (!c) {
      const opened = await parent("open_saved_draft", { subject: a.subject });
      c = await waitComposeTab(opened.subject, 10000);
      if (!c) {
        throw fail("app_error", "the saved draft did not open");
      }
      reopened = true;
    }
    const tab = c.tab;
    const cur = c.details;
    const upd = {};
    let files = [];
    let dropped = [];
    let matches = null;
    try {
      const removing = recipients(a.remove_recipients);
      const base = removing.length ? Object.assign({}, cur, removeRecipients(cur, removing)) : cur;
      for (const f of ["to", "cc", "bcc"]) {
        const add = recipients(a["add_" + f]);
        if (add.length || base[f] !== cur[f]) {
          upd[f] = (base[f] || []).concat(add);
        }
      }
      if (a.new_subject) {
        upd.subject = a.new_subject;
      }
      let body = cur;
      if (a.replace_text) {
        const r = replaceText(cur, a.replace_text.find, a.replace_text.replace || "");
        matches = r.count;
        Object.assign(upd, r.upd);
        body = Object.assign({}, cur, r.upd);
      }
      Object.assign(upd, addText(body, a.add_text, "bottom"));
      dropped = await attachmentsToRemove(tab.id, a.remove_attachments || []);
      files = await attachmentFiles(a.attachments);
    } catch (e) {
      if (reopened) {
        try {
          await parent("discard_compose", { subject: cur.subject });
        } catch (e2) {
          // the window may already be gone
        }
      }
      throw e;
    }
    if (Object.keys(upd).length) {
      await browser.compose.setComposeDetails(tab.id, upd);
    }
    // new files first, then the ones taken off: the attachment area is never empty in between, so Thunderbird's
    // "found an attachment keyword" reminder does not come up for a swap
    for (const f of files) {
      await browser.compose.addAttachment(tab.id, f);
    }
    for (const att of dropped) {
      await browser.compose.removeAttachment(tab.id, att.id);
    }
    if (files.length || dropped.length) {
      await sleep(ATTACHMENT_SETTLE_MS);
    }
    const r = await finish(tab, a.then || "keep_open");
    r.attachments = files.length;
    r.removed_attachments = dropped.length;
    r.reopened = reopened;
    if (matches !== null) {
      r.text_matches = matches;
    }
    return r;
  },

  /* a: {folder, message?: {from, subject, which, received}, how: list|tab|window, attachment?} */
  async show(a) {
    const folder = await folderOf(a.folder);
    const [mailTab] = await browser.mailTabs.query({ active: true, currentWindow: true }).catch(() => []);
    let tab = mailTab;
    if (!tab) {
      const all = await browser.mailTabs.query({});
      tab = all[0];
    }
    if (!tab) {
      throw fail("unavailable", "no mail tab is open");
    }
    await browser.tabs.update(tab.id, { active: true });
    await browser.mailTabs.update(tab.id, { displayedFolder: { accountId: folder.accountId, path: folder.path } });
    try {
      await browser.windows.update(tab.windowId, { focused: true });
    } catch (e) {
      // best effort
    }
    if (!a.message) {
      return { shown: "folder", folder: folder.display };
    }
    const found = await findMessages(Object.assign({ folder: a.folder }, a.message));
    const msg = found.messages[0];
    const how = a.how || "list";
    if (a.attachment) {
      const att = await pickAttachment(found.folder, msg, a.attachment);
      if (!VIEWABLE.test(att.contentType || "") && !VIEWABLE_NAME.test(att.name || "")) {
        throw fail(BAD, "Thunderbird shows only PDF files, images and text files in a tab; " + att.name + " is " + (att.contentType || "another type"));
      }
      await browser.mailTabs.setSelectedMessages(tab.id, [msg.id]);
      const before = new Set((await browser.tabs.query({})).map((t) => t.id));
      await browser.messages.openAttachment(msg.id, att.partName, tab.id);
      let opened = null;
      for (let i = 0; i < 40 && !opened; i++) {
        await sleep(250);
        opened = (await browser.tabs.query({})).find((t) => !before.has(t.id)) || null;
      }
      if (opened) {
        await browser.tabs.update(opened.id, { active: true });
      }
      return { shown: "attachment", folder: folder.display, message_id: msg.headerMessageId, attachment: att.name, tab: opened ? opened.type : null };
    }
    if (how === "list") {
      await browser.mailTabs.setSelectedMessages(tab.id, [msg.id]);
    } else {
      if (how === "window") {
        // A message window opened for the message the reading pane already shows paints no body (measured on
        // cuw, Thunderbird 115: header only, blank below, however long one waits; a tab is fine). Clearing the
        // pane's selection first gives a window that renders, as it does for any other message.
        try {
          const sel = await browser.mailTabs.getSelectedMessages(tab.id);
          if ((sel.messages || []).some((m) => m.id === msg.id)) {
            await browser.mailTabs.setSelectedMessages(tab.id, []);
            await sleep(300);
          }
        } catch (e) {
          // best effort: the window still opens
        }
      }
      await browser.messageDisplay.open({ messageId: msg.id, location: how === "window" ? "window" : "tab" });
    }
    return { shown: "message", folder: folder.display, how, message_id: msg.headerMessageId };
  },

  /* a: {messages: selector, flag?, read?, add_tags?, remove_tags?, move_to?, copy_to?, delete?} */
  async update_messages(a) {
    const found = await findMessages(a.messages);
    const ids = found.messages.map((m) => m.id);
    const done = [];
    const props = {};
    if (typeof a.flag === "boolean") {
      props.flagged = a.flag;
    }
    if (typeof a.read === "boolean") {
      props.read = a.read;
    }
    let tagKeys = null;
    if ((a.add_tags && a.add_tags.length) || (a.remove_tags && a.remove_tags.length)) {
      tagKeys = await tagKeysFor(a.add_tags || [], a.remove_tags || []);
    }
    for (const m of found.messages) {
      const p = Object.assign({}, props);
      if (tagKeys) {
        const cur = new Set(m.tags || []);
        tagKeys.add.forEach((k) => cur.add(k));
        tagKeys.remove.forEach((k) => cur.delete(k));
        p.tags = [...cur];
      }
      if (Object.keys(p).length) {
        await browser.messages.update(m.id, p);
      }
    }
    if (Object.keys(props).length || tagKeys) {
      done.push("updated");
    }
    if (a.copy_to) {
      const dest = await folderOf(a.copy_to);
      await browser.messages.copy(ids, { accountId: dest.accountId, path: dest.path });
      done.push("copied");
    }
    let dest = null;
    if (a.copy_to) {
      dest = await folderOf(a.copy_to);
    }
    if (a.move_to) {
      dest = await folderOf(a.move_to);
      await browser.messages.move(ids, { accountId: dest.accountId, path: dest.path });
      done.push("moved");
    } else if (a.delete) {
      await browser.messages.delete(ids, false);
      done.push("deleted");
      dest = await parent("trash_folder", {});
    }
    if (dest) {
      // play Thunderbird's queued IMAP moves back now, so the server holds what the screen shows
      await parent("sync_folders", { folders: [found.folder.display, dest.display] });
    }
    const ref = (f) => (f ? { display: f.display, path: f.path, imap: String(f.uri || "").startsWith("imap:") } : null);
    return {
      source: ref(found.folder),
      dest: ref(dest), count: ids.length, done, message_ids: found.messages.map((m) => m.headerMessageId), created_tags: tagKeys ? tagKeys.created : [] };
  },

  /* a: {message: selector, names?: [..], to_dir, save_as?} (names matched as pickAttachment does) */
  async save_attachments(a) {
    const found = await findMessages(a.message);
    const msg = found.messages[0];
    let chosen = [];
    if (a.names && a.names.length) {
      for (const n of a.names) {
        chosen.push(await pickAttachment(found.folder, msg, n));
      }
    } else {
      chosen = await attachmentsOf(found.folder, msg);
      if (!chosen.length) {
        throw fail(NOT_FOUND, "that message has no attachments");
      }
    }
    if (a.save_as && chosen.length !== 1) {
      throw fail(BAD, "save_as names one file; choose exactly one attachment");
    }
    const saved = [];
    for (const att of chosen) {
      const file = await browser.messages.getAttachmentFile(msg.id, att.partName);
      const buf = new Uint8Array(await file.arrayBuffer());
      let bin = "";
      for (let i = 0; i < buf.length; i += 0x8000) {
        bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
      }
      const name = a.save_as || att.name;
      const r = await parent("write_file", { dir: a.to_dir, name, b64: btoa(bin) });
      saved.push(r.path);
    }
    return { count: saved.length, paths: saved };
  },

  /* the client's view for the checker: compose windows, the displayed folder, selected messages */
  async ui_state(a) {
    const comps = [];
    for (const c of await composeTabs()) {
      let atts = [];
      try {
        atts = (await browser.compose.listAttachments(c.tab.id)).map((x) => x.name);
      } catch (e) {
        atts = [];
      }
      const d = c.details;
      comps.push({
        subject: d.subject,
        to: d.to,
        cc: d.cc,
        bcc: d.bcc,
        from: d.from || null,
        identity: d.identityId || null,
        attachments: atts,
        plain_text: d.isPlainText,
        body_text: d.isPlainText ? d.plainTextBody : htmlText(d.body),
      });
    }
    let displayed = null;
    try {
      const tabs = await browser.mailTabs.query({});
      const t = tabs.find((x) => x.active) || tabs[0];
      if (t) {
        const sel = await browser.mailTabs.getSelectedMessages(t.id);
        displayed = {
          folder: t.displayedFolder ? { accountId: t.displayedFolder.accountId, path: t.displayedFolder.path } : null,
          selected: (sel.messages || []).map((m) => m.headerMessageId),
        };
      }
    } catch (e) {
      displayed = null;
    }
    return { compose_windows: comps, mail_tab: displayed };
  },

  async tags(a) {
    return (await browser.messages.listTags()).map((t) => ({ key: t.key, label: t.tag, color: t.color }));
  },
};

const VIEWABLE = /^(application\/pdf|image\/|text\/plain)/i;
const VIEWABLE_NAME = /\.(pdf|png|jpe?g|gif|webp|txt)$/i;

/** The attachments of a message as its attachment list shows them (nested parts included, see the parent op). */
async function attachmentsOf(folder, msg) {
  return parent("list_attachments", { folder: folder.display, message_id: msg.headerMessageId });
}

/** One attachment of a message, by its name as shown under the message (exact first, then part of it). */
async function pickAttachment(folder, msg, name) {
  const atts = await attachmentsOf(folder, msg);
  if (!atts.length) {
    throw fail(NOT_FOUND, "that message has no attachments");
  }
  const want = norm(name);
  let hit = atts.filter((x) => norm(x.name) === want);
  if (!hit.length) {
    hit = atts.filter((x) => norm(x.name).includes(want));
  }
  if (!hit.length) {
    throw fail(NOT_FOUND, "the message has no attachment named " + name);
  }
  if (hit.length > 1) {
    throw fail(AMBIGUOUS, hit.length + " attachments match " + name);
  }
  return hit[0];
}

async function tagKeysFor(addLabels, removeLabels) {
  const tags = await browser.messages.listTags();
  const byLabel = new Map(tags.map((t) => [norm(t.tag), t.key]));
  const byKey = new Map(tags.map((t) => [norm(t.key), t.key]));
  const created = [];
  const resolve = async (label, create) => {
    const n = norm(label);
    if (byLabel.has(n)) {
      return byLabel.get(n);
    }
    if (byKey.has(n)) {
      return byKey.get(n);
    }
    if (!create) {
      throw fail(NOT_FOUND, "there is no tag named " + label);
    }
    const key = "cuw_" + n.replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    await browser.messages.createTag(key, String(label).trim(), "#3366cc");
    byLabel.set(n, key);
    created.push(String(label).trim());
    return key;
  };
  const add = [];
  for (const l of addLabels) {
    add.push(await resolve(l, true));
  }
  const remove = [];
  for (const l of removeLabels) {
    remove.push(await resolve(l, false));
  }
  return { add, remove, created };
}

browser.cuwBridge.onCommand.addListener(async (id, op, argsJson) => {
  let out;
  try {
    const fn = OPS[op];
    if (!fn) {
      throw fail("unknown_op", "unknown bridge op " + op);
    }
    const result = await fn(JSON.parse(argsJson || "{}"));
    out = { ok: true, result: result === undefined ? null : result };
  } catch (e) {
    out = { ok: false, error: { code: e.code || "app_error", message: String((e && e.message) || e) } };
  }
  await browser.cuwBridge.reply(id, JSON.stringify(out));
});

browser.cuwBridge.start(0);
