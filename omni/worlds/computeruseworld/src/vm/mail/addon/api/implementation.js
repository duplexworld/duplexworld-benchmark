/* CUW Bridge experiment (privileged half): the 127.0.0.1 command socket and Thunderbird internals */
/* eslint-disable no-var */
"use strict";

/*
 * Plain words: this file runs inside Thunderbird with full rights. It listens on 127.0.0.1 (one JSON line in, one
 * JSON line out per connection), runs the commands that need Thunderbird internals (filters, identity settings,
 * screen rectangles, the state snapshot), and passes the rest to the add-on's background page, which uses
 * Thunderbird's public MailExtension APIs (compose, messages, folders).
 *
 * Every reply is ASCII JSON: {"ok": true, "result": ...} or {"ok": false, "error": {"code", "message"}}.
 */

var { ExtensionCommon } = ChromeUtils.import("resource://gre/modules/ExtensionCommon.jsm");
try {
  Cu.importGlobalProperties(["atob", "btoa"]);
} catch (e) {
  // already global
}

function importAny(names) {
  for (const n of names) {
    try {
      if (n.endsWith(".sys.mjs")) {
        return ChromeUtils.importESModule(n);
      }
      return ChromeUtils.import(n);
    } catch (e) {
      // try the next form
    }
  }
  throw new Error("cannot import " + names.join(" or "));
}

const { MailServices } = importAny(["resource:///modules/MailServices.sys.mjs", "resource:///modules/MailServices.jsm"]);
const { MailUtils } = importAny(["resource:///modules/MailUtils.sys.mjs", "resource:///modules/MailUtils.jsm"]);
const { MsgHdrToMimeMessage } = importAny(["resource:///modules/gloda/MimeMessage.sys.mjs", "resource:///modules/gloda/MimeMessage.jsm"]);
const BRIDGE_VERSION = "cuw-bridge-1.0";
const DEFAULT_PORT = 7790;

class BridgeError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function asciiJson(obj) {
  return JSON.stringify(obj).replace(/[\u007f-￿]/g, (c) => "\\u" + ("0000" + c.charCodeAt(0).toString(16)).slice(-4));
}

/* == socket */
class CommandServer {
  constructor(handler) {
    this.handler = handler;
    this.socket = null;
    this.port = null;
    this.conns = new Set();
    this.errors = [];
  }

  start(port) {
    if (this.socket && this.port === port) {
      return;
    }
    this.stop();
    const ss = Cc["@mozilla.org/network/server-socket;1"].createInstance(Ci.nsIServerSocket);
    ss.init(port, true, -1);
    ss.asyncListen({
      onSocketAccepted: (server, transport) => this.accept(transport),
      onStopListening: () => {},
    });
    this.socket = ss;
    this.port = port;
  }

  stop() {
    if (this.socket) {
      try {
        this.socket.close();
      } catch (e) {
        // already closed
      }
    }
    this.socket = null;
    this.port = null;
  }

  accept(transport) {
    const input = transport.openInputStream(0, 0, 0).QueryInterface(Ci.nsIAsyncInputStream);
    const output = transport.openOutputStream(Ci.nsITransport.OPEN_BLOCKING, 0, 0);
    const sis = Cc["@mozilla.org/scriptableinputstream;1"].createInstance(Ci.nsIScriptableInputStream);
    sis.init(input);
    // Hold every object of a connection until it is answered: a reply can come seconds later (from the
    // background page), and a collected stream wrapper would close the socket before it is written.
    const conn = { transport, input, output, sis };
    this.conns.add(conn);
    let buf = "";
    let done = false;
    const finish = (text) => {
      if (done) {
        return;
      }
      done = true;
      try {
        const out = text + "\n";
        let off = 0;
        while (off < out.length) {
          off += output.write(out.slice(off), out.length - off);
        }
        output.flush();
      } catch (e) {
        this.errors.push(String(e));
      }
      // Close the streams only: the blocking output stream is a pipe that the socket thread drains, and
      //transport.close here would cut the socket before the reply has been copied out.
      try {
        output.close();
      } catch (e) {
        // already closed
      }
      try {
        input.close();
      } catch (e) {
        // already closed
      }
      this.conns.delete(conn);
    };
    const reader = {
      onInputStreamReady: (stream) => {
        let avail = 0;
        try {
          avail = stream.available();
        } catch (e) {
          finish(asciiJson({ ok: false, error: { code: "bad_request", message: "connection closed before a full line" } }));
          return;
        }
        if (avail > 0) {
          buf += sis.read(avail);
        }
        const nl = buf.indexOf("\n");
        if (nl < 0) {
          if (buf.length > 64 * 1024 * 1024) {
            finish(asciiJson({ ok: false, error: { code: "too_large", message: "request too large" } }));
            return;
          }
          input.asyncWait(reader, 0, 0, Services.tm.mainThread);
          return;
        }
        const line = buf.slice(0, nl);
        Promise.resolve()
          .then(() => this.handler(line))
          .then((reply) => finish(reply), (e) => finish(asciiJson({ ok: false, error: { code: "internal", message: String(e) } })));
      },
    };
    input.asyncWait(reader, 0, 0, Services.tm.mainThread);
  }
}

/* == the API */
var cuwBridge = class extends ExtensionCommon.ExtensionAPI {
  onShutdown(isAppShutdown) {
    if (this.server) {
      this.server.stop();
    }
  }

  getAPI(context) {
    const api = this;
    if (!api.listeners) {
      api.listeners = new Set();
      api.pending = new Map();
      api.nextId = 1;
      api.trace = [];
    }
    const trace = (what) => {
      api.trace.push(new Date().toISOString().slice(11, 23) + " " + what);
      if (api.trace.length > 40) {
        api.trace.shift();
      }
    };
    const extension = context.extension;
    const parentOps = buildParentOps(extension, api);

    async function forward(op, args, timeoutMs) {
      if (api.listeners.size === 0) {
        throw new BridgeError("unavailable", "the bridge's background page is not listening yet");
      }
      const id = api.nextId++;
      const p = new Promise((resolve, reject) => {
        const timer = setTimeoutish(() => {
          api.pending.delete(id);
          reject(new BridgeError("timeout", "the background page did not answer " + op + " within " + timeoutMs + " ms"));
        }, timeoutMs);
        api.pending.set(id, { resolve, reject, timer });
      });
      trace("forward " + id + " " + op);
      for (const l of api.listeners) {
        l(id, op, JSON.stringify(args || {}));
      }
      return p;
    }

    async function handle(line) {
      let req;
      try {
        req = JSON.parse(line);
      } catch (e) {
        return asciiJson({ ok: false, error: { code: "bad_request", message: "not JSON: " + e } });
      }
      const op = req.op;
      const args = req.args || {};
      const timeoutMs = Math.min(Math.max(Number(req.timeout_ms) || 20000, 100), 120000);
      try {
        let result;
        if (Object.prototype.hasOwnProperty.call(parentOps, op)) {
          result = await parentOps[op](args);
        } else {
          const raw = await forward(op, args, timeoutMs);
          const parsed = JSON.parse(raw);
          if (!parsed.ok) {
            return asciiJson(parsed);
          }
          result = parsed.result;
        }
        trace("done " + op);
        return asciiJson({ ok: true, result });
      } catch (e) {
        trace("error " + op + " " + e);
        const code = e && e.code && typeof e.code === "string" ? e.code : "app_error";
        return asciiJson({ ok: false, error: { code, message: String((e && e.message) || e) } });
      }
    }

    return {
      cuwBridge: {
        async start(port) {
          if (!api.server) {
            api.server = new CommandServer(handle);
          }
          api.server.start(port || Services.prefs.getIntPref("cuw.bridge.port", DEFAULT_PORT));
          return true;
        },
        async reply(id, payload) {
          const p = api.pending.get(id);
          trace("reply " + id + " " + (p ? "pending" : "unknown") + " " + String(payload).length);
          if (!p) {
            return false;
          }
          api.pending.delete(id);
          clearTimeoutish(p.timer);
          p.resolve(payload);
          return true;
        },
        async call(op, args) {
          if (!Object.prototype.hasOwnProperty.call(parentOps, op)) {
            throw new Error("unknown parent op " + op);
          }
          try {
            const result = await parentOps[op](JSON.parse(args || "{}"));
            return JSON.stringify({ ok: true, result });
          } catch (e) {
            const code = e && e.code && typeof e.code === "string" ? e.code : "app_error";
            return JSON.stringify({ ok: false, error: { code, message: String((e && e.message) || e) } });
          }
        },
        onCommand: new ExtensionCommon.EventManager({
          context,
          name: "cuwBridge.onCommand",
          register(fire) {
            const l = (id, op, args) => fire.async(id, op, args);
            api.listeners.add(l);
            return () => api.listeners.delete(l);
          },
        }).api(),
      },
    };
  }
};

function setTimeoutish(fn, ms) {
  const t = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
  t.initWithCallback({ notify: fn }, ms, Ci.nsITimer.TYPE_ONE_SHOT);
  return t;
}

function clearTimeoutish(t) {
  try {
    t.cancel();
  } catch (e) {
    // already fired
  }
}


/* == parent ops */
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
  return new Promise((r) => setTimeoutish(r, ms));
}

function b64encode(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

function b64decode(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

/** The WebExtension folder path of a folder URI (as ext-mail.js folderURIToPath computes it). */
function folderPath(server, uri) {
  const rootURI = server.rootFolder.URI;
  if (rootURI == uri) {
    return "/";
  }
  if (server.type == "imap") {
    return uri.substring(rootURI.length);
  }
  const path = Services.io.newURI(uri).filePath;
  return path.split("/").map(decodeURIComponent).join("/");
}

const SPECIAL = [
  ["Inbox", Ci.nsMsgFolderFlags.Inbox],
  ["Drafts", Ci.nsMsgFolderFlags.Drafts],
  ["Sent", Ci.nsMsgFolderFlags.SentMail],
  ["Trash", Ci.nsMsgFolderFlags.Trash],
  ["Junk", Ci.nsMsgFolderFlags.Junk],
  ["Archive", Ci.nsMsgFolderFlags.Archive],
  ["Templates", Ci.nsMsgFolderFlags.Templates],
  ["Outbox", Ci.nsMsgFolderFlags.Queue],
];

/** Every folder of every account: {folder, account, server, accountName, display} with display "Inbox/Suppliers". */
function allFolders() {
  const out = [];
  for (const account of MailServices.accounts.accounts) {
    const server = account.incomingServer;
    if (!server) {
      continue;
    }
    const walk = (folder, prefix) => {
      for (const sub of folder.subFolders) {
        const disp = prefix ? prefix + "/" + sub.prettyName : sub.prettyName;
        out.push({ folder: sub, account, server, accountName: server.prettyName, display: disp });
        walk(sub, disp);
      }
    };
    walk(server.rootFolder, "");
  }
  return out;
}

function defaultAccountKey() {
  const d = MailServices.accounts.defaultAccount;
  return d ? d.key : null;
}

/** A folder named as the folder pane shows it: "Inbox", "Inbox/Suppliers", "Local Folders/Bills", "<account>/Sent". */
function resolveFolder(ref, allowAccount) {
  const text = String(ref == null ? "" : ref).replace(/\s+/g, " ").trim().replace(/^\/+|\/+$/g, "");
  if (!text) {
    throw new BridgeError("bad_argument", "name a folder as shown in the folder pane");
  }
  const parts = text.split("/").map((p) => p.trim());
  let accounts = MailServices.accounts.accounts.filter((a) => a.incomingServer);
  const acct = accounts.find((a) => norm(a.incomingServer.prettyName) === norm(parts[0]));
  let rest = parts;
  if (acct) {
    rest = parts.slice(1);
    accounts = [acct];
    if (!rest.length) {
      if (!allowAccount) {
        throw new BridgeError("bad_argument", text + " is an account; name one of its folders");
      }
      const server = acct.incomingServer;
      return { folder: server.rootFolder, account: acct, server, accountName: server.prettyName, display: server.prettyName, isAccount: true };
    }
  }
  const want = norm(rest.join("/"));
  const keys = new Set(accounts.map((a) => a.key));
  const all = allFolders().filter((f) => keys.has(f.account.key));
  let hits = all.filter((f) => norm(f.display) === want);
  if (!hits.length && rest.length === 1) {
    hits = all.filter((f) => norm(f.folder.prettyName) === want);
  }
  if (hits.length > 1) {
    const def = hits.filter((f) => f.account.key === defaultAccountKey());
    if (def.length === 1) {
      hits = def;
    }
  }
  if (!hits.length) {
    throw new BridgeError("not_found", "no folder named " + text);
  }
  if (hits.length > 1) {
    throw new BridgeError("ambiguous", "more than one folder is named " + text + "; add the account or the parent folder");
  }
  return hits[0];
}

function folderRef(f) {
  return {
    uri: f.folder.URI,
    accountId: f.account.key,
    accountName: f.accountName,
    path: folderPath(f.server, f.folder.URI),
    display: f.isAccount ? f.accountName : f.accountName + "/" + f.display,
    isAccount: !!f.isAccount,
  };
}

function mainWindow() {
  const w = Services.wm.getMostRecentWindow("mail:3pane");
  if (!w) {
    throw new BridgeError("unavailable", "the Thunderbird main window is not open");
  }
  return w;
}

function about3Pane(win) {
  const tabmail = win.document.getElementById("tabmail");
  const about = tabmail && tabmail.currentAbout3Pane;
  if (!about) {
    throw new BridgeError("not_found", "the mail tab is not in front");
  }
  return about;
}

/** A DOM element's rectangle in screen pixels: [x0, y0, x1, y1]. */
function screenRect(el) {
  const w = el.ownerGlobal;
  const r = el.getBoundingClientRect();
  const dpr = w.devicePixelRatio || 1;
  const x0 = (w.mozInnerScreenX + r.left) * dpr;
  const y0 = (w.mozInnerScreenY + r.top) * dpr;
  return [Math.round(x0), Math.round(y0), Math.round(x0 + r.width * dpr), Math.round(y0 + r.height * dpr)];
}

function intersects(a, b) {
  return a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
}

function composeWindows() {
  const out = [];
  for (const w of Services.wm.getEnumerator("msgcompose")) {
    out.push(w);
  }
  return out;
}

function composeSubject(w) {
  const el = w.document.getElementById("msgSubject");
  return el ? el.value : "";
}

function findHdr(folder, messageId) {
  const id = String(messageId || "").replace(/^<|>$/g, "");
  try {
    const db = folder.msgDatabase;
    return db ? db.getMsgHdrForMessageID(id) : null;
  } catch (e) {
    return null;
  }
}

function shownSubject(h) {
  return (h.flags & Ci.nsMsgMessageFlags.HasRe ? "Re: " : "") + h.mime2DecodedSubject;
}

function dayOf(ms) {
  const t = new Date(ms);
  const p = (n) => String(n).padStart(2, "0");
  return t.getFullYear() + "-" + p(t.getMonth() + 1) + "-" + p(t.getDate());
}

/** Bring an IMAP folder's summary up to date (a folder never opened has no headers yet); local folders pass. */
function syncFolder(folder, timeoutMs) {
  if (!(folder.server && folder.server.type === "imap")) {
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => {
      if (!settled) {
        settled = true;
        resolve(v);
      }
    };
    const timer = setTimeoutish(() => done(false), timeoutMs || 6000);
    try {
      folder.updateFolderWithListener(null, {
        OnStartRunningUrl() {},
        OnStopRunningUrl() {
          clearTimeoutish(timer);
          done(true);
        },
      });
    } catch (e) {
      clearTimeoutish(timer);
      done(false);
    }
  });
}

function folderHdrs(folder) {
  const out = [];
  let en;
  try {
    en = folder.messages;
  } catch (e) {
    return out;
  }
  while (en.hasMoreElements()) {
    const h = en.getNext().QueryInterface(Ci.nsIMsgDBHdr);
    if (h.flags & Ci.nsMsgMessageFlags.Expunged) {
      continue;
    }
    out.push(h);
  }
  return out;
}

/** Match messages the way a person names them on screen: tiers from exact to partial, the first tier that hits. */
function matchSubject(hdrs, subject) {
  const raw = norm(subject);
  const bare = normSubject(subject);
  const tiers = [
    (h) => norm(shownSubject(h)) === raw,
    (h) => normSubject(shownSubject(h)) === bare,
    (h) => raw && norm(shownSubject(h)).includes(raw),
    (h) => bare && normSubject(shownSubject(h)).includes(bare),
  ];
  for (const t of tiers) {
    const hit = hdrs.filter(t);
    if (hit.length) {
      return hit;
    }
  }
  return [];
}

/* sel: {folder, from?, subject?, received? (YYYY-MM-DD), which?: only|newest|oldest|all} */
async function findHdrs(sel) {
  if (!sel || !sel.folder) {
    throw new BridgeError("bad_argument", "name the folder the message is in, as shown in the folder pane");
  }
  const which = sel.which || "only";
  if (!["only", "newest", "oldest", "all"].includes(which)) {
    throw new BridgeError("bad_argument", "which is only, newest, oldest or all");
  }
  if (!sel.from && !sel.subject && !sel.received && which === "only") {
    throw new BridgeError("bad_argument", "name the message by its sender or subject as shown, or say which: all, newest or oldest");
  }
  const f = resolveFolder(sel.folder, false);
  await syncFolder(f.folder);
  let hits = folderHdrs(f.folder);
  if (sel.from) {
    const want = norm(sel.from);
    hits = hits.filter((h) => norm(h.mime2DecodedAuthor).includes(want));
  }
  if (sel.subject) {
    hits = matchSubject(hits, sel.subject);
  }
  if (sel.received) {
    hits = hits.filter((h) => dayOf(h.date / 1000) === sel.received);
  }
  hits.sort((a, b) => a.date - b.date || a.messageKey - b.messageKey);
  const where = f.accountName + "/" + f.display;
  if (!hits.length) {
    throw new BridgeError("not_found", "no message in " + where + " matches what was named");
  }
  if (which === "only" && hits.length > 1) {
    throw new BridgeError("ambiguous", "more than one message in " + where + " matches; name the subject or sender more fully, or say which: newest or oldest");
  }
  if (which === "newest") {
    hits = [hits[hits.length - 1]];
  } else if (which === "oldest") {
    hits = [hits[0]];
  }
  return { f, hits };
}

const ATTRIB = {
  subject: Ci.nsMsgSearchAttrib.Subject,
  from: Ci.nsMsgSearchAttrib.Sender,
  to: Ci.nsMsgSearchAttrib.To,
  cc: Ci.nsMsgSearchAttrib.CC,
  to_or_cc: Ci.nsMsgSearchAttrib.ToOrCC,
  any_address: Ci.nsMsgSearchAttrib.AllAddresses,
  body: Ci.nsMsgSearchAttrib.Body,
};
const OPS_SEARCH = {
  contains: Ci.nsMsgSearchOp.Contains,
  does_not_contain: Ci.nsMsgSearchOp.DoesntContain,
  is: Ci.nsMsgSearchOp.Is,
  is_not: Ci.nsMsgSearchOp.Isnt,
  begins_with: Ci.nsMsgSearchOp.BeginsWith,
  ends_with: Ci.nsMsgSearchOp.EndsWith,
};
const WHEN = {
  new_mail: Ci.nsMsgFilterType.InboxRule,
  manual: Ci.nsMsgFilterType.Manual,
  after_sending: Ci.nsMsgFilterType.PostOutgoing,
  archiving: Ci.nsMsgFilterType.Archive,
  periodic: Ci.nsMsgFilterType.Periodic,
};
const PRIORITY = { highest: Ci.nsMsgPriority.highest, high: Ci.nsMsgPriority.high, normal: Ci.nsMsgPriority.normal, low: Ci.nsMsgPriority.low, lowest: Ci.nsMsgPriority.lowest };
const ACTION_NAMES = {};
ACTION_NAMES[Ci.nsMsgFilterAction.MoveToFolder] = "Move to folder";
ACTION_NAMES[Ci.nsMsgFilterAction.CopyToFolder] = "Copy to folder";
ACTION_NAMES[Ci.nsMsgFilterAction.ChangePriority] = "Change priority";
ACTION_NAMES[Ci.nsMsgFilterAction.Delete] = "Delete";
ACTION_NAMES[Ci.nsMsgFilterAction.MarkRead] = "Mark read";
ACTION_NAMES[Ci.nsMsgFilterAction.MarkUnread] = "Mark unread";
ACTION_NAMES[Ci.nsMsgFilterAction.KillThread] = "Ignore thread";
ACTION_NAMES[Ci.nsMsgFilterAction.WatchThread] = "Watch thread";
ACTION_NAMES[Ci.nsMsgFilterAction.MarkFlagged] = "Mark flagged";
ACTION_NAMES[Ci.nsMsgFilterAction.Reply] = "Reply";
ACTION_NAMES[Ci.nsMsgFilterAction.Forward] = "Forward";
ACTION_NAMES[Ci.nsMsgFilterAction.StopExecution] = "Stop execution";
ACTION_NAMES[Ci.nsMsgFilterAction.JunkScore] = "JunkScore";
ACTION_NAMES[Ci.nsMsgFilterAction.AddTag] = "AddTag";

function tagKeyForLabel(label, create) {
  const want = norm(label);
  for (const t of MailServices.tags.getAllTags()) {
    if (norm(t.tag) === want || norm(t.key) === want) {
      return t.key;
    }
  }
  if (!create) {
    throw new BridgeError("not_found", "there is no tag named " + label);
  }
  const key = "cuw_" + want.replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
  MailServices.tags.addTagForKey(key, String(label).trim(), "#3366cc", "");
  return key;
}

function serializeFilter(f) {
  const terms = [];
  for (const t of f.searchTerms) {
    if (t.matchAll) {
      terms.push("ALL");
    } else {
      terms.push((t.booleanAnd ? "AND" : "OR") + " (" + t.termAsString + ")");
    }
  }
  const actions = [];
  for (const a of f.sortedActionList) {
    const item = { action: ACTION_NAMES[a.type] || String(a.type), value: null };
    if (a.type == Ci.nsMsgFilterAction.MoveToFolder || a.type == Ci.nsMsgFilterAction.CopyToFolder) {
      item.value = a.targetFolderUri;
    } else if (a.type == Ci.nsMsgFilterAction.Forward || a.type == Ci.nsMsgFilterAction.Reply || a.type == Ci.nsMsgFilterAction.AddTag) {
      item.value = a.strValue;
    } else if (a.type == Ci.nsMsgFilterAction.ChangePriority) {
      item.value = String(a.priority);
    } else if (a.type == Ci.nsMsgFilterAction.JunkScore) {
      item.value = String(a.junkScore);
    }
    actions.push(item);
  }
  return { name: f.filterName, enabled: f.enabled, type: f.filterType, condition: terms.join(" "), actions };
}

function identityState(i) {
  return {
    key: i.key,
    email: i.email,
    name: i.fullName,
    organization: i.organization,
    reply_to: i.replyTo,
    signature: i.htmlSigText,
    signature_html: i.htmlSigFormat,
    attach_signature: i.attachSignature,
    auto_quote: i.autoQuote,
    reply_on_top: i.replyOnTop,
    compose_html: i.composeHtml,
  };
}

function folderMessages(folder, limit) {
  const out = [];
  let en;
  try {
    en = folder.messages;
  } catch (e) {
    return out;
  }
  const tagLabel = new Map(MailServices.tags.getAllTags().map((t) => [t.key, t.tag]));
  while (en.hasMoreElements() && out.length < limit) {
    const h = en.getNext().QueryInterface(Ci.nsIMsgDBHdr);
    const kw = (h.getStringProperty("keywords") || "").split(/\s+/).filter(Boolean);
    out.push({
      message_id: h.messageId,
      from: h.mime2DecodedAuthor,
      to: h.mime2DecodedRecipients,
      cc: h.ccList,
      subject: shownSubject(h),
      date: new Date(h.date / 1000).toISOString(),
      read: h.isRead,
      flagged: h.isFlagged,
      replied: !!(h.flags & Ci.nsMsgMessageFlags.Replied),
      forwarded: !!(h.flags & Ci.nsMsgMessageFlags.Forwarded),
      has_attachment: !!(h.flags & Ci.nsMsgMessageFlags.Attachment),
      tags: kw.map((k) => tagLabel.get(k) || k),
    });
  }
  return out;
}

function buildParentOps(extension, api) {
  return {
    ping(args) {
      return {
        bridge: BRIDGE_VERSION,
        app: Services.appinfo.name,
        version: Services.appinfo.version,
        accounts: MailServices.accounts.accounts.length,
        listeners: api.listeners.size,
        offline: Services.io.offline,
        compose_windows: composeWindows().length,
        pending: api.pending.size,
        open_connections: api.server ? api.server.conns.size : 0,
        write_errors: api.server ? api.server.errors.slice(-5) : [],
        trace: args.trace ? api.trace.slice() : undefined,
      };
    },

    resolve_folder(args) {
      return folderRef(resolveFolder(args.folder, !!args.allow_account));
    },

    folders(args) {
      return allFolders().map((f) => folderRef(f));
    },

    async find_messages(args) {
      const { f, hits } = await findHdrs(args);
      return {
        folder: folderRef(f),
        messages: hits.map((h) => ({ message_id: h.messageId, date: new Date(h.date / 1000).toISOString(), subject: shownSubject(h), flagged: h.isFlagged, read: h.isRead })),
      };
    },

    /*
     * args: {folder, message_id}: the attachments as the message's attachment list shows them. The public
     * messages.listAttachments of Thunderbird 115 returns only first-level parts, so an attachment inside
     * multipart/alternative (as Amazon's invoices nest it) is missing there; this walks every part the way the
     * reading pane does, with a forwarded message counted as one attachment.
     */
    async list_attachments(args) {
      const f = resolveFolder(args.folder, false);
      const hdr = findHdr(f.folder, args.message_id);
      if (!hdr) {
        throw new BridgeError("not_found", "Thunderbird does not have that message");
      }
      const mime = await new Promise((resolve, reject) => {
        const timer = setTimeoutish(() => reject(new BridgeError("timeout", "the message did not load within 20 s")), 20000);
        try {
          MsgHdrToMimeMessage(hdr, null, (h, m) => {
            clearTimeoutish(timer);
            resolve(m);
          }, true, { examineEncryptedParts: true });
        } catch (e) {
          clearTimeoutish(timer);
          reject(e);
        }
      });
      if (!mime) {
        return [];
      }
      return mime.allUserAttachments
        .filter((a) => a.partName && a.name)
        .map((a) => ({ name: a.name, partName: a.partName, contentType: a.contentType, size: a.size, external: !!a.isExternal }));
    },

    /*
     * args: {folders: [name...], trash: bool}: bring these IMAP folders up to date with the server. Thunderbird
     * queues an IMAP move or delete as an offline operation and plays it back the next time the folder is updated,
     * so without this a moved message can stay on the server's side until someone opens the folder again.
     */
    trash_folder(args) {
      const acct = MailServices.accounts.defaultAccount;
      const trash = acct && acct.incomingServer.rootFolder.getFolderWithFlags(Ci.nsMsgFolderFlags.Trash);
      if (!trash) {
        throw new BridgeError("not_found", "the main account has no Trash folder");
      }
      const f = allFolders().find((x) => x.folder.URI === trash.URI);
      return folderRef(f);
    },

    async sync_folders(args) {
      const seen = new Set();
      const out = [];
      const todo = [];
      for (const name of args.folders || []) {
        todo.push(resolveFolder(name, false).folder);
      }
      if (args.trash) {
        const acct = MailServices.accounts.defaultAccount;
        const trash = acct && acct.incomingServer.rootFolder.getFolderWithFlags(Ci.nsMsgFolderFlags.Trash);
        if (trash) {
          todo.push(trash);
        }
      }
      for (const folder of todo) {
        if (seen.has(folder.URI)) {
          continue;
        }
        seen.add(folder.URI);
        out.push({ folder: folder.prettyName, synced: await syncFolder(folder, 8000) });
      }
      return out;
    },

    async read_file(args) {
      const path = String(args.path || "");
      if (!path.startsWith("/")) {
        throw new BridgeError("bad_argument", "a file path is absolute");
      }
      if (!(await IOUtils.exists(path))) {
        throw new BridgeError("not_found", "no file " + path);
      }
      const bytes = await IOUtils.read(path);
      if (bytes.length > 25 * 1024 * 1024) {
        throw new BridgeError("too_large", "files above 25 MB cannot be attached");
      }
      let type = "application/octet-stream";
      try {
        const ext = path.includes(".") ? path.split(".").pop() : "";
        type = Cc["@mozilla.org/mime;1"].getService(Ci.nsIMIMEService).getTypeFromExtension(ext);
      } catch (e) {
        // unknown extension
      }
      return { name: PathUtils.filename(path), type, b64: b64encode(bytes) };
    },

    async write_file(args) {
      const dir = String(args.dir || "");
      const name = String(args.name || "");
      if (!dir.startsWith("/") || !name || name.includes("/")) {
        throw new BridgeError("bad_argument", "save into an absolute folder path, under a plain file name");
      }
      await IOUtils.makeDirectory(dir, { createAncestors: true, ignoreExisting: true });
      const path = PathUtils.join(dir, name);
      const replaced = await IOUtils.exists(path);
      await IOUtils.write(path, b64decode(args.b64 || ""));
      return { path, replaced };
    },

    async create_folder(args) {
      const parent = resolveFolder(args.parent, true);
      const name = String(args.name || "").trim();
      if (!name || /[\/\\]/.test(name)) {
        throw new BridgeError("bad_argument", "a folder name has no slashes");
      }
      const exists = parent.folder.subFolders.find((f) => norm(f.prettyName) === norm(name));
      if (exists) {
        throw new BridgeError("app_error", "a folder named " + name + " already exists there");
      }
      parent.folder.createSubfolder(name, null);
      for (let i = 0; i < 100; i++) {
        const made = parent.folder.subFolders.find((f) => f.prettyName === name || norm(f.prettyName) === norm(name));
        if (made) {
          const disp = parent.isAccount ? made.prettyName : parent.display + "/" + made.prettyName;
          return { display: parent.accountName + "/" + disp, uri: made.URI };
        }
        await sleep(100);
      }
      throw new BridgeError("timeout", "the folder did not appear within 10 s");
    },

    /* args: {account?, name, match: all|any|every_message, conditions, actions, when, enabled, run_now_on?} */
    async create_filter(args) {
      let account = MailServices.accounts.defaultAccount;
      if (args.account) {
        const f = resolveFolder(args.account, true);
        if (!f.isAccount) {
          throw new BridgeError("bad_argument", "account names an account as shown in the folder pane");
        }
        account = f.account;
      }
      const server = account.incomingServer;
      const list = server.getEditableFilterList(null);
      const name = String(args.name || "").trim();
      if (!name) {
        throw new BridgeError("bad_argument", "a filter needs a name");
      }
      for (let i = 0; i < list.filterCount; i++) {
        if (norm(list.getFilterAt(i).filterName) === norm(name)) {
          throw new BridgeError("app_error", "a filter named " + name + " already exists");
        }
      }
      const filter = list.createFilter(name);
      filter.enabled = args.enabled !== false;
      let type = 0;
      for (const w of args.when && args.when.length ? args.when : ["new_mail", "manual"]) {
        if (!(w in WHEN)) {
          throw new BridgeError("bad_argument", "when is new_mail, manual, after_sending, archiving or periodic");
        }
        type |= WHEN[w];
      }
      filter.filterType = type;
      const match = args.match || "all";
      if (match === "every_message") {
        const term = filter.createTerm();
        term.matchAll = true;
        term.booleanAnd = true;
        filter.appendTerm(term);
      } else {
        if (!args.conditions || !args.conditions.length) {
          throw new BridgeError("bad_argument", "give at least one condition, or match every_message");
        }
        for (const c of args.conditions) {
          if (!(c.field in ATTRIB)) {
            throw new BridgeError("bad_argument", "condition field is one of " + Object.keys(ATTRIB).join(", "));
          }
          if (!(c.op in OPS_SEARCH)) {
            throw new BridgeError("bad_argument", "condition op is one of " + Object.keys(OPS_SEARCH).join(", "));
          }
          const term = filter.createTerm();
          term.attrib = ATTRIB[c.field];
          term.op = OPS_SEARCH[c.op];
          const value = term.value;
          value.attrib = term.attrib;
          value.str = String(c.value == null ? "" : c.value);
          term.value = value;
          term.booleanAnd = match !== "any";
          filter.appendTerm(term);
        }
      }
      if (!args.actions || !args.actions.length) {
        throw new BridgeError("bad_argument", "give at least one action");
      }
      for (const a of args.actions) {
        const action = filter.createAction();
        switch (a.action) {
          case "move_to_folder":
          case "copy_to_folder": {
            const dest = resolveFolder(a.value, false);
            action.type = a.action === "move_to_folder" ? Ci.nsMsgFilterAction.MoveToFolder : Ci.nsMsgFilterAction.CopyToFolder;
            action.targetFolderUri = dest.folder.URI;
            break;
          }
          case "forward":
            if (!/^[^@\s]+@[^@\s]+$/.test(String(a.value || "").trim())) {
              throw new BridgeError("bad_argument", "forward needs an email address");
            }
            action.type = Ci.nsMsgFilterAction.Forward;
            action.strValue = String(a.value).trim();
            break;
          case "add_tag":
            action.type = Ci.nsMsgFilterAction.AddTag;
            action.strValue = tagKeyForLabel(a.value, true);
            break;
          case "set_priority":
            if (!(a.value in PRIORITY)) {
              throw new BridgeError("bad_argument", "priority is highest, high, normal, low or lowest");
            }
            action.type = Ci.nsMsgFilterAction.ChangePriority;
            action.priority = PRIORITY[a.value];
            break;
          case "mark_read":
            action.type = Ci.nsMsgFilterAction.MarkRead;
            break;
          case "mark_unread":
            action.type = Ci.nsMsgFilterAction.MarkUnread;
            break;
          case "star":
            action.type = Ci.nsMsgFilterAction.MarkFlagged;
            break;
          case "delete":
            action.type = Ci.nsMsgFilterAction.Delete;
            break;
          case "stop":
            action.type = Ci.nsMsgFilterAction.StopExecution;
            break;
          default:
            throw new BridgeError("bad_argument", "unknown filter action " + a.action);
        }
        filter.appendAction(action);
      }
      list.insertFilterAt(list.filterCount, filter);
      list.saveToDefaultFile();
      let ran = false;
      if (args.run_now_on) {
        const target = resolveFolder(args.run_now_on, false);
        if (!(filter.filterType & Ci.nsMsgFilterType.Manual)) {
          throw new BridgeError("bad_argument", "a filter runs on a folder now only when manual is among its when");
        }
        const tmp = MailServices.filters.getTempFilterList(target.folder);
        tmp.insertFilterAt(0, filter);
        MailServices.filters.applyFiltersToFolders(tmp, [target.folder], null);
        ran = true;
        // the filter's moves are queued like any IMAP move: play them back so the server matches the screen
        await sleep(1500);
        await syncFolder(target.folder, 8000);
        for (const act of filter.sortedActionList) {
          if (act.type == Ci.nsMsgFilterAction.MoveToFolder || act.type == Ci.nsMsgFilterAction.CopyToFolder) {
            const dest = MailUtils.getExistingFolder(act.targetFolderUri);
            if (dest) {
              await syncFolder(dest, 8000);
            }
          }
        }
      }
      return { name, account: server.prettyName, index: list.filterCount - 1, ran, filter: serializeFilter(filter) };
    },

    /* args: {identity?, name?, email?, organization?, reply_to?, signature?, signature_html?, quote_original?, reply_position?} */
    set_identity(args) {
      let identity = null;
      if (args.identity) {
        const want = norm(args.identity);
        identity = MailServices.accounts.allIdentities.find((i) => norm(i.email) === want || norm(i.identityName) === want);
        if (!identity) {
          throw new BridgeError("not_found", "no identity " + args.identity);
        }
      } else {
        const acct = MailServices.accounts.defaultAccount;
        identity = acct && acct.defaultIdentity;
        if (!identity) {
          throw new BridgeError("not_found", "there is no default identity");
        }
      }
      const changed = [];
      if (args.name != null) {
        identity.fullName = String(args.name);
        changed.push("name");
      }
      if (args.email != null) {
        identity.email = String(args.email);
        changed.push("email");
      }
      if (args.organization != null) {
        identity.organization = String(args.organization);
        changed.push("organization");
      }
      if (args.reply_to != null) {
        identity.replyTo = String(args.reply_to);
        changed.push("reply_to");
      }
      if (args.signature != null) {
        identity.htmlSigText = String(args.signature);
        identity.htmlSigFormat = !!args.signature_html;
        identity.attachSignature = false;
        changed.push("signature");
      }
      if (args.quote_original != null) {
        identity.autoQuote = !!args.quote_original;
        changed.push("quote_original");
      }
      if (args.reply_position != null) {
        if (!["above", "below"].includes(args.reply_position)) {
          throw new BridgeError("bad_argument", "reply_position is above or below");
        }
        identity.replyOnTop = args.reply_position === "above" ? 1 : 0;
        changed.push("reply_position");
      }
      Services.prefs.savePrefFile(null);
      return { identity: identity.key, email: identity.email, changed };
    },

    /* where a reply starts for an identity (Thunderbird's "start my reply above/below the quote") */
    reply_position(args) {
      let identity = null;
      if (args.email) {
        identity = MailServices.accounts.allIdentities.find((i) => norm(i.email) === norm(args.email));
      }
      if (!identity) {
        const acct = MailServices.accounts.defaultAccount;
        identity = acct && acct.defaultIdentity;
      }
      return { position: identity && identity.replyOnTop === 0 ? "below" : "above" };
    },

    open_saved_draft(args) {
      const want = normSubject(args.subject);
      const hits = [];
      for (const f of allFolders()) {
        if (!(f.folder.flags & Ci.nsMsgFolderFlags.Drafts)) {
          continue;
        }
        let en;
        try {
          en = f.folder.messages;
        } catch (e) {
          continue;
        }
        while (en.hasMoreElements()) {
          const h = en.getNext().QueryInterface(Ci.nsIMsgDBHdr);
          const s = normSubject(h.mime2DecodedSubject);
          if (s === want || (want && s.includes(want))) {
            hits.push({ f, h });
          }
        }
      }
      if (!hits.length) {
        throw new BridgeError("not_found", "no open or saved draft has that subject");
      }
      if (hits.length > 1) {
        throw new BridgeError("ambiguous", "more than one saved draft has that subject");
      }
      const { f, h } = hits[0];
      const identity = f.server && MailServices.accounts.getFirstIdentityForServer(f.server);
      MailServices.compose.OpenComposeWindow(null, h, f.folder.getUriForMsg(h), Ci.nsIMsgCompType.Draft, Ci.nsIMsgCompFormat.Default, identity, null, null);
      return { subject: h.mime2DecodedSubject };
    },

    /* close compose windows without saving: every one (setup resets), or the one whose subject is args.subject
       (a draft that edit_draft reopened and then could not change: it closes as it was) */
    discard_compose(args) {
      let n = 0;
      const want = args && args.subject != null ? normSubject(args.subject) : null;
      for (const w of composeWindows()) {
        if (want !== null && normSubject(composeSubject(w)) !== want) {
          continue;
        }
        try {
          w.gContentChanged = false;
          if (w.gMsgCompose) {
            w.gMsgCompose.bodyModified = false;
          }
          w.close();
          n++;
        } catch (e) {
          // a window that is already closing
        }
      }
      return { closed: n };
    },

    /* args: {folder?} check for new mail now (an injected message shows without waiting for IDLE) */
    refresh(args) {
      let folder;
      if (args.folder) {
        folder = resolveFolder(args.folder, false).folder;
      } else {
        const acct = MailServices.accounts.defaultAccount;
        folder = acct.incomingServer.rootFolder.getFolderWithFlags(Ci.nsMsgFolderFlags.Inbox);
      }
      const win = Services.wm.getMostRecentWindow("mail:3pane");
      const msgWindow = win && win.msgWindow ? win.msgWindow : null;
      if (folder.flags & Ci.nsMsgFolderFlags.Inbox) {
        // The biff path, as IMAP IDLE takes it: new mail found this way raises Thunderbird's new-mail alert.
        folder.server.performBiff(msgWindow);
      } else {
        folder.updateFolder(msgWindow);
      }
      return { folder: folder.prettyName };
    },

    /* the new-mail alert: off while a fresh profile syncs its seeded mail, on for mail that arrives later */
    set_alerts(args) {
      Services.prefs.setBoolPref("mail.biff.show_alert", !!args.on);
      return { alerts: Services.prefs.getBoolPref("mail.biff.show_alert") };
    },

    /* how many messages Thunderbird lists in each server folder (to know when the first sync is done) */
    async folder_counts(args) {
      const out = {};
      for (const f of allFolders()) {
        if (f.server.type !== "imap") {
          continue;
        }
        if (args.sync) {
          await syncFolder(f.folder, 4000);
        }
        try {
          out[f.display] = f.folder.getTotalMessages(false);
        } catch (e) {
          out[f.display] = null;
        }
      }
      return out;
    },

    /* args: {message_id, folder?} whether Thunderbird has a message (by Message-ID) and where */
    has_message(args) {
      const folders = args.folder ? [resolveFolder(args.folder, false)] : allFolders();
      for (const f of folders) {
        const h = findHdr(f.folder, args.message_id);
        if (h) {
          return { found: true, folder: f.accountName + "/" + f.display, read: h.isRead, flagged: h.isFlagged };
        }
      }
      return { found: false };
    },

    /*
     * args: {anchor}: folder | message (with message_id) | compose (+ field) | window | message_pane |
     * message_count. With
     * anchor.reveal, a folder or message that is not on screen is first brought into view the way a person would
     * before pointing at it: the mail tab to the front, the message's folder shown, the row scrolled into view.
     */
    async locate(args) {
      const a = args.anchor || {};
      const win = mainWindow();
      if (a.reveal && (a.folder != null || a.message_id != null)) {
        const tabmail = win.document.getElementById("tabmail");
        if (tabmail && !tabmail.currentAbout3Pane) {
          const i = tabmail.tabInfo.findIndex((t) => t.mode && t.mode.name === "mail3PaneTab");
          if (i >= 0) {
            tabmail.switchToTab(i);
            await sleep(300);
          }
        }
      }
      const active = Services.focus.activeWindow;
      // An element counts as visible only when its window is the one in front: another app's window or a
      // message window over Thunderbird hides it from the screen.
      const front = (w) => active === w;
      const result = (rect, inView, w, extra) => {
        const r = Object.assign({ rect, visible: !!(inView && front(w)), front: front(w) }, extra || {});
        if (inView && !front(w)) {
          r.reason = "window_not_in_front";
        }
        return r;
      };
      if (a.window === "main") {
        return result(screenRect(win.document.documentElement), true, win);
      }
      if (a.compose != null) {
        const want = normSubject(a.compose);
        const hits = composeWindows().filter((w) => normSubject(composeSubject(w)) === want || (want && normSubject(composeSubject(w)).includes(want)));
        if (!hits.length) {
          throw new BridgeError("not_found", "no open message window has that subject");
        }
        if (hits.length > 1) {
          throw new BridgeError("ambiguous", "more than one open message window has that subject");
        }
        const w = hits[0];
        const ids = { to: "addressRowTo", cc: "addressRowCc", bcc: "addressRowBcc", subject: "msgSubject", body: "messageEditor", attachments: "attachmentArea", send: "button-send", from: "msgIdentity" };
        const el = a.field ? w.document.getElementById(ids[a.field] || "") : w.document.documentElement;
        if (!el) {
          throw new BridgeError("not_found", "the message window shows no " + a.field + " field");
        }
        let rect = screenRect(el);
        if (a.field === "attachments") {
          // the <details> box has no box of its own: take its bar and the attachment list together
          const parts = [el.querySelector("summary"), w.document.getElementById("attachmentBucket")]
            .filter(Boolean).map(screenRect).filter((r) => r[2] > r[0] && r[3] > r[1]);
          if (parts.length) {
            rect = [Math.min(...parts.map((r) => r[0])), Math.min(...parts.map((r) => r[1])),
              Math.max(...parts.map((r) => r[2])), Math.max(...parts.map((r) => r[3]))];
          }
        }
        return result(rect, rect[2] > rect[0] && rect[3] > rect[1], w);
      }
      const pane = about3Pane(win);
      if (a.message_pane) {
        const el = pane.document.getElementById("messageBrowser") || pane.document.getElementById("messagePane");
        if (!el) {
          throw new BridgeError("not_found", "the reading pane is not shown");
        }
        const rect = screenRect(el);
        return result(rect, rect[2] > rect[0] && rect[3] > rect[1], win);
      }
      if (a.message_count) {
        // the message list's header count ("8 Messages", or "1 Selected" while messages are selected): it changes
        // the moment an email pop-up arrives, so the user's mask can hide it with the row
        const box = pane.document.getElementById("threadPaneFolderCountContainer");
        const shown = [...pane.document.querySelectorAll("#threadPaneFolderCountContainer .thread-pane-count-info")]
          .filter((el) => !el.hidden).map(screenRect).filter((r) => r[2] > r[0] && r[3] > r[1]);
        if (!box || !shown.length) {
          return { rect: null, visible: false, reason: "no_count_shown" };
        }
        const rect = [Math.min(...shown.map((r) => r[0])), Math.min(...shown.map((r) => r[1])),
          Math.max(...shown.map((r) => r[2])), Math.max(...shown.map((r) => r[3]))];
        return result(rect, true, win);
      }
      if (a.folder != null && a.message_id == null) {
        const f = resolveFolder(a.folder, true);
        const rows = [...pane.document.querySelectorAll("#folderTree li")].filter((li) => li.uri === f.folder.URI);
        const tree = pane.document.getElementById("folderTree");
        if (a.reveal && rows.length) {
          rows[0].scrollIntoView({ block: "nearest" });
          await sleep(150);
        }
        for (const li of rows) {
          const row = li.querySelector(".container") || li;
          const rect = screenRect(row);
          if (rect[2] > rect[0] && rect[3] > rect[1]) {
            return result(rect, intersects(rect, screenRect(tree)), win);
          }
        }
        throw new BridgeError("not_found", "that folder is not shown in the folder pane");
      }
      if (a.message_id != null) {
        const f = resolveFolder(a.folder, false);
        const hdr = findHdr(f.folder, a.message_id);
        if (!hdr) {
          throw new BridgeError("not_found", "Thunderbird does not have that message");
        }
        if ((!pane.gFolder || pane.gFolder.URI !== f.folder.URI) && a.reveal) {
          pane.displayFolder(f.folder.URI);
          for (let i = 0; i < 20 && (!pane.gFolder || pane.gFolder.URI !== f.folder.URI || !pane.gDBView); i++) {
            await sleep(100);
          }
        }
        if (!pane.gFolder || pane.gFolder.URI !== f.folder.URI) {
          return { rect: null, visible: false, reason: "folder_not_displayed" };
        }
        const view = pane.gDBView;
        const index = view ? view.findIndexOfMsgHdr(hdr, true) : -1;
        if (index < 0) {
          return { rect: null, visible: false, reason: "not_in_list" };
        }
        const tree = pane.document.getElementById("threadTree");
        if (a.reveal) {
          tree.scrollToIndex(index, true);
          await sleep(150);
        }
        const row = tree.getRowAtIndex ? tree.getRowAtIndex(index) : null;
        if (!row) {
          return { rect: null, visible: false, reason: "scrolled_out" };
        }
        const rect = screenRect(row);
        return result(rect, intersects(rect, screenRect(tree)), win);
      }
      throw new BridgeError("bad_argument", "anchor is {folder}, {folder, message_id}, {compose, field?}, {window: main}, {message_pane: true} or {message_count: true}");
    },

    /* the client's state for the checker (never the agent) */
    state(args) {
      const limit = Math.min(Number(args.max_messages_per_folder) || 500, 5000);
      const accounts = [];
      for (const account of MailServices.accounts.accounts) {
        const server = account.incomingServer;
        if (!server) {
          continue;
        }
        const folders = [];
        for (const f of allFolders().filter((x) => x.account.key === account.key)) {
          const special = SPECIAL.filter(([n, flag]) => f.folder.flags & flag).map(([n]) => n);
          let total = null;
          let unread = null;
          try {
            total = f.folder.getTotalMessages(false);
            unread = f.folder.getNumUnread(false);
          } catch (e) {
            // a folder without a summary yet
          }
          folders.push({ display: f.display, uri: f.folder.URI, path: folderPath(server, f.folder.URI), special, total, unread, messages: args.messages === false ? null : folderMessages(f.folder, limit) });
        }
        let filters = [];
        try {
          const list = server.getFilterList(null);
          for (let i = 0; i < list.filterCount; i++) {
            filters.push(serializeFilter(list.getFilterAt(i)));
          }
        } catch (e) {
          filters = null;
        }
        accounts.push({
          key: account.key,
          name: server.prettyName,
          type: server.type,
          host: server.hostName,
          default: account.key === defaultAccountKey(),
          identities: account.identities.map(identityState),
          folders,
          filters,
        });
      }
      const tags = MailServices.tags.getAllTags().map((t) => ({ key: t.key, label: t.tag, color: t.color }));
      const prefs = {};
      for (const k of ["extensions.activeThemeID", "mail.server.default.applyIncomingFilters", "mailnews.default_sort_type", "mail.pane_config.dynamic"]) {
        try {
          const t = Services.prefs.getPrefType(k);
          prefs[k] = t === Services.prefs.PREF_BOOL ? Services.prefs.getBoolPref(k) : t === Services.prefs.PREF_INT ? Services.prefs.getIntPref(k) : t === Services.prefs.PREF_STRING ? Services.prefs.getStringPref(k) : null;
        } catch (e) {
          prefs[k] = null;
        }
      }
      return { accounts, tags, prefs, compose_window_count: composeWindows().length, offline: Services.io.offline };
    },
  };
}
