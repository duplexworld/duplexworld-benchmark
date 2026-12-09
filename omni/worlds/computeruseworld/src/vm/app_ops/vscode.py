# ComputerUseWorld vscode backend (VM side): open, edit, create, rename, settings, keybindings, extensions, integrated terminal, locate, snapshot
"""vscode: the VM-side backend of the `vscode` app (Visual Studio Code).

Plain version. The agent's VS Code tools land here and act on the VS Code window the user sees. An edit
goes into the open editor (so it shows at once and Ctrl+Z undoes it) and is saved; a setting goes into
settings.json, which VS Code applies live; a command is typed into VS Code's own terminal panel. The
reply is a receipt: what was done and whether it worked, never the file's text, its length, a count of
matches, the command's output or its exit status (one bit: succeeded or failed; the status itself goes to
the records under _detail, as in os_desktop). A file whose text names a GUI-input program is refused like
such a terminal line (contract D0, ).

How it reaches VS Code, in order of preference:
 1. The bridge: a small VS Code extension (embedded below as BRIDGE_JS, packaged by
 `vscode.setup_bridge` and installed with `code --install-extension`) that listens on
 127.0.0.1 inside the VM and uses VS Code's extension API: WorkspaceEdit for edits (live, undoable),
 showTextDocument for opening at a line, renameFile (open tabs follow the file), and the terminal API
 (with shell integration, the command's exit code). Modelled on juehang/vscode-mcp-server, an
 extension serving MCP on 127.0.0.1, and on VS Code's own agent tools (replace_string_in_file,
 insert_edit_into_file, create_file, run_in_terminal, install_extension). Our own code, not theirs.
 2. Without the bridge: files on disk (VS Code reloads a file changed on disk when it has no unsaved
 changes), the `code` CLI (-g file:line, -r, -a, --install-extension), and for the terminal xdotool
 (Ctrl+Shift+` opens a new terminal, the line is typed, the focus goes back).

How it plugs in: as os_desktop.py. `register(table)` adds the `vscode.<verb>` ops to core.py's table;
each op is `fn(args) -> receipt dict`, a failure raises AppOpError(code, message); `run` is the
stand-alone runner for tests. Ops for agent tools:
 open edit_file create_file rename_file set_setting set_keybinding install_extension run_in_terminal
Ops for the harness, setup and checker: locate snapshot probe setup_bridge command_status admin_command
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

try:  # same folder in the VM, or the app_ops package in the world
    from . import os_desktop as osd  # type: ignore
except Exception:  # noqa: BLE001
    import os_desktop as osd  # type: ignore

AppOpError = osd.AppOpError
VERSION = "vscode-0.4"
APP = "vscode"
HOME = osd.HOME
USER_DIR = os.environ.get("CUW_VSCODE_USER_DIR") or os.path.join(HOME, ".config", "Code", "User")
EXT_DIR = os.environ.get("CUW_VSCODE_EXT_DIR") or os.path.join(HOME, ".vscode", "extensions")
BRIDGE_REG_DIR = os.path.join(HOME, ".cache", "cuw", "vscode_bridge")
BRIDGE_ID = "cuw.desktop-bridge"
BRIDGE_VERSION = "0.2.0"   # 0.2.0: the Assistant terminal, reveal, diff and the harness token (code tools)
DEFAULT_WAIT_S = osd.RUN_WAIT_S
MAX_FILE_BYTES = 5 * 1024 * 1024


def configure(home, user_dir=None, ext_dir=None):
    """Point the module (and os_desktop) at another home folder (tests use a temporary one)."""
    global HOME, USER_DIR, EXT_DIR, BRIDGE_REG_DIR
    osd.configure(home)
    HOME = osd.HOME
    USER_DIR = user_dir or os.path.join(HOME, ".config", "Code", "User")
    EXT_DIR = ext_dir or os.path.join(HOME, ".vscode", "extensions")
    BRIDGE_REG_DIR = os.path.join(HOME, ".cache", "cuw", "vscode_bridge")


# --------------------------------------------------------------------------- the bridge extension
BRIDGE_PACKAGE = {
    "name": "desktop-bridge",
    "displayName": "Desktop Bridge",
    "description": "Local control channel for this desktop session.",
    "publisher": "cuw",
    "version": BRIDGE_VERSION,
    "license": "MIT",
    "engines": {"vscode": "^1.60.0"},
    "main": "./extension.js",
    "activationEvents": ["onStartupFinished"],
    "capabilities": {"untrustedWorkspaces": {"supported": True}, "virtualWorkspaces": True},
    "contributes": {},
}

BRIDGE_JS = r"""// ComputerUseWorld VS Code bridge: local control channel (127.0.0.1) for the vscode backend
'use strict';
const vscode = require('vscode');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');

const VERSION = '__VERSION__';
const BASE_PORT = parseInt(process.env.CUW_BRIDGE_PORT || '47811', 10);
const REG_DIR = path.join(os.homedir(), '.cache', 'cuw', 'vscode_bridge');
let server = null;
let port = 0;
let regFile = null;
let focusedAt = Date.now();
const executions = new Map();
let execSeq = 0;
// the harness's per-call token: the first request that carries one arms the bridge; from then on the
// endpoints that act on the window refuse a caller without it (a command the agent runs in the VM has none)
const crypto = require('crypto');
const { StringDecoder } = require('string_decoder');
const OPEN_ENDPOINTS = new Set(['ping', 'state', 'doc', 'execution']);
let authToken = null;

function sameToken(a, b) {
  const x = Buffer.from(String(a || '')), y = Buffer.from(String(b || ''));
  return x.length === y.length && x.length > 0 && crypto.timingSafeEqual(x, y);
}

// the Assistant terminal (code tools): a read-only terminal that shows each command the agent runs and
// what it prints, each search, listing and job read; writes go through one chain so they never interleave
let assistant = null;
let assistantOut = null;
let assistantOpen = null;
let chain = Promise.resolve();

function assistantTerminal() {
  if (assistant && vscode.window.terminals.indexOf(assistant) >= 0) { return assistant; }
  assistantOut = new vscode.EventEmitter();
  let opened = null;
  assistantOpen = new Promise(r => { opened = r; });
  const pty = { onDidWrite: assistantOut.event, open: () => opened(), close: () => { assistant = null; },
                handleInput: () => {} };
  assistant = vscode.window.createTerminal({ name: 'Assistant', pty: pty });
  return assistant;
}

async function termWrite(text) {
  const t = assistantTerminal();
  t.show(true);
  await waitFor(assistantOpen, 3000);
  if (text) { assistantOut.fire(String(text).replace(/\r?\n/g, '\r\n')); }
}

function followLog(a) {
  return new Promise(resolve => {
    const dec = new StringDecoder('utf8');
    const start = Date.now();
    const maxBytes = a.max_bytes || 4000000;
    let off = 0;
    const tick = async () => {
      let done = false;
      try { done = fs.existsSync(a.rc); } catch (e) { /* not yet */ }
      try {
        const size = fs.statSync(a.log).size;
        if (size > off && off < maxBytes) {
          const fd = fs.openSync(a.log, 'r');
          const buf = Buffer.alloc(Math.min(size - off, 65536));
          const n = fs.readSync(fd, buf, 0, buf.length, off);
          fs.closeSync(fd);
          off += n;
          await termWrite(dec.write(buf.slice(0, n)));
          if (off >= maxBytes) { await termWrite('\n[the rest of the output is in ' + a.log + ']\n'); }
          setTimeout(tick, 0);
          return;
        }
      } catch (e) { /* the log is not there yet */ }
      if (done) {
        let rc = '';
        try { rc = fs.readFileSync(a.rc, 'utf8').trim(); } catch (e) { rc = '?'; }
        const secs = a.started ? ((Date.now() - a.started) / 1000).toFixed(1) + ' s' : '';
        await termWrite(dec.end() + '\x1b[2m[exit code ' + rc + (secs ? ', ' + secs : '') + ']\x1b[0m\n');
        resolve();
        return;
      }
      if (Date.now() - start > (a.max_s || 900) * 1000) { resolve(); return; }
      setTimeout(tick, 200);
    };
    tick();
  });
}

let readDeco = null;
function flash(ed, range) {
  if (!readDeco) {
    readDeco = vscode.window.createTextEditorDecorationType({
      isWholeLine: true, backgroundColor: new vscode.ThemeColor('editor.findMatchHighlightBackground') });
  }
  ed.setDecorations(readDeco, [range]);
  setTimeout(() => { try { ed.setDecorations(readDeco, []); } catch (e) { /* closed */ } }, 2500);
}

const before = new Map();
let beforeSeq = 0;
let beforeProvider = null;

function writeReg() {
  if (!port) { return; }
  try {
    fs.mkdirSync(REG_DIR, { recursive: true });
    const wf = vscode.workspace.workspaceFile;
    const info = {
      port: port, pid: process.pid, version: VERSION, vscode: vscode.version,
      folders: (vscode.workspace.workspaceFolders || []).map(f => f.uri.fsPath),
      workspace_file: wf && wf.scheme === 'file' ? wf.fsPath : null,
      focused: vscode.window.state.focused, focused_at: focusedAt
    };
    fs.writeFileSync(regFile, JSON.stringify(info));
  } catch (e) { /* the registry is best effort */ }
}

function fileUri(p) { return vscode.Uri.file(p); }

function editorInfo(ed) {
  if (!ed) { return null; }
  const u = ed.document.uri;
  return {
    path: u.scheme === 'file' ? u.fsPath : u.toString(),
    dirty: ed.document.isDirty,
    view_column: ed.viewColumn || null,
    visible_ranges: ed.visibleRanges.map(r => [r.start.line + 1, r.end.line + 1]),
    cursor: [ed.selection.active.line + 1, ed.selection.active.character + 1],
    line_count: ed.document.lineCount,
    line_numbers: ed.options.lineNumbers
  };
}

function editorConfig() {
  const c = vscode.workspace.getConfiguration('editor');
  const w = vscode.workspace.getConfiguration('window');
  return {
    font_size: c.get('fontSize'), line_height: c.get('lineHeight'), zoom_level: w.get('zoomLevel'),
    minimap: c.get('minimap.enabled'), word_wrap: c.get('wordWrap'), font_family: c.get('fontFamily')
  };
}

async function terminalPid(t) {
  try { return await t.processId; } catch (e) { return null; }
}

async function findTerminal(pid) {
  for (const t of vscode.window.terminals) {
    if ((await terminalPid(t)) === pid) { return t; }
  }
  return null;
}

async function terminalsInfo() {
  const out = [];
  for (const t of vscode.window.terminals) {
    out.push({ name: t.name, pid: await terminalPid(t), active: vscode.window.activeTerminal === t,
               shell_integration: !!t.shellIntegration });
  }
  return out;
}

function waitFor(promise, ms) {
  return Promise.race([promise, new Promise(r => setTimeout(r, ms))]);
}

const handlers = {
  async ping() {
    return {
      version: VERSION, vscode: vscode.version,
      shell_integration_api: typeof vscode.window.onDidEndTerminalShellExecution === 'function',
      folders: (vscode.workspace.workspaceFolders || []).map(f => f.uri.fsPath),
      workspace_file: vscode.workspace.workspaceFile ? vscode.workspace.workspaceFile.fsPath : null
    };
  },
  async state() {
    const tabs = [];
    if (vscode.window.tabGroups) {
      for (const g of vscode.window.tabGroups.all) {
        for (const t of g.tabs) {
          const inp = t.input;
          tabs.push({ label: t.label, path: inp && inp.uri && inp.uri.scheme === 'file' ? inp.uri.fsPath : null,
                      active: t.isActive, dirty: t.isDirty, group: g.viewColumn });
        }
      }
    }
    return {
      active: editorInfo(vscode.window.activeTextEditor),
      visible: vscode.window.visibleTextEditors.map(editorInfo),
      dirty: vscode.workspace.textDocuments.filter(d => d.isDirty && d.uri.scheme === 'file').map(d => d.uri.fsPath),
      tabs: tabs, terminals: await terminalsInfo(), config: editorConfig(),
      folders: (vscode.workspace.workspaceFolders || []).map(f => f.uri.fsPath),
      workspace_file: vscode.workspace.workspaceFile ? vscode.workspace.workspaceFile.fsPath : null,
      focused: vscode.window.state.focused
    };
  },
  async doc(a) {
    const d = await vscode.workspace.openTextDocument(fileUri(a.path));
    return { text: d.getText(), dirty: d.isDirty, version: d.version,
             eol: d.eol === vscode.EndOfLine.CRLF ? 'crlf' : 'lf', line_count: d.lineCount };
  },
  async edit(a) {
    const uri = fileUri(a.path);
    const d = await vscode.workspace.openTextDocument(uri);
    if (a.expect_version !== undefined && a.expect_version !== null && d.version !== a.expect_version) {
      return { applied: false, conflict: true, version: d.version };
    }
    const wasDirty = d.isDirty;
    const we = new vscode.WorkspaceEdit();
    we.replace(uri, new vscode.Range(a.start[0], a.start[1], a.end[0], a.end[1]), a.text);
    const ok = await vscode.workspace.applyEdit(we);
    let saved = false;
    if (ok && a.save !== false) { saved = await d.save(); }
    return { applied: ok, saved: saved, was_dirty: wasDirty, version: d.version };
  },
  async open(a) {
    const d = await vscode.workspace.openTextDocument(fileUri(a.path));
    const opts = { preview: false, preserveFocus: !!a.preserve_focus };
    if (a.line) {
      const ln = Math.max(0, Math.min(d.lineCount - 1, a.line - 1));
      const pos = new vscode.Position(ln, Math.max(0, (a.column || 1) - 1));
      opts.selection = new vscode.Range(pos, pos);
    }
    const ed = await vscode.window.showTextDocument(d, opts);
    if (opts.selection) {
      ed.revealRange(opts.selection, a.reveal === 'top' ? vscode.TextEditorRevealType.AtTop
                                                        : vscode.TextEditorRevealType.InCenterIfOutsideViewport);
    }
    return { opened: true, line_count: d.lineCount };
  },
  async show_edit(a) {
    // after an edit: the file in an editor at the changed line, as a person editing it would see it. A file
    // already visible is only scrolled; otherwise it opens in the active group. The keyboard focus stays put.
    const d = await vscode.workspace.openTextDocument(fileUri(a.path));
    const ln = Math.max(0, Math.min(d.lineCount - 1, a.line || 0));
    const range = new vscode.Range(ln, 0, ln, 0);
    let ed = vscode.window.visibleTextEditors.find(e => e.document.uri.toString() === d.uri.toString());
    const wasVisible = !!ed;
    if (!ed) {
      ed = await vscode.window.showTextDocument(d, { preview: false, preserveFocus: true, selection: range });
    }
    ed.revealRange(range, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
    return { shown: true, was_visible: wasVisible };
  },
  async rename(a) {
    const we = new vscode.WorkspaceEdit();
    we.renameFile(fileUri(a.from), fileUri(a.to), { overwrite: !!a.overwrite });
    return { applied: await vscode.workspace.applyEdit(we) };
  },
  async terminal_prepare(a) {
    let t = null;
    let created = false;
    if (!a.new) {
      t = vscode.window.activeTerminal || vscode.window.terminals[vscode.window.terminals.length - 1] || null;
    }
    if (!t) {
      const opts = {};
      if (a.name) { opts.name = a.name; }
      if (a.cwd) { opts.cwd = a.cwd; }
      t = vscode.window.createTerminal(opts);
      created = true;
    }
    t.show(true);
    const pid = await terminalPid(t);
    if (!t.shellIntegration && typeof vscode.window.onDidChangeTerminalShellIntegration === 'function') {
      let sub = null;
      await waitFor(new Promise(res => {
        sub = vscode.window.onDidChangeTerminalShellIntegration(e => { if (e.terminal === t) { res(); } });
      }), created ? (a.integration_wait_ms || 4000) : 300);
      if (sub) { sub.dispose(); }
    }
    return { pid: pid, name: t.name, created: created, shell_integration: !!t.shellIntegration };
  },
  async terminal_run(a) {
    const t = await findTerminal(a.pid);
    if (!t) { throw new Error('terminal not found'); }
    t.show(true);
    if (a.use_integration !== false && t.shellIntegration &&
        typeof vscode.window.onDidEndTerminalShellExecution === 'function') {
      const id = 'x' + (++execSeq);
      const rec = { state: 'running', exit_code: null, started: Date.now() };
      executions.set(id, rec);
      let sub = null;
      const done = new Promise(res => {
        sub = vscode.window.onDidEndTerminalShellExecution(e => {
          if (e.execution === rec.execution) {
            rec.state = 'completed';
            rec.exit_code = (e.exitCode === undefined ? null : e.exitCode);
            sub.dispose();
            res();
          }
        });
      });
      rec.execution = t.shellIntegration.executeCommand(a.text);
      await waitFor(done, a.wait_ms || 8000);
      return { mode: 'integration', id: id, state: rec.state, exit_code: rec.exit_code };
    }
    t.sendText(a.text, true);
    return { mode: 'send_text', state: 'sent' };
  },
  async execution(a) {
    const rec = executions.get(a.id);
    if (!rec) { return { state: 'unknown' }; }
    const until = Date.now() + (a.wait_ms || 0);
    while (rec.state === 'running' && Date.now() < until) { await new Promise(r => setTimeout(r, 100)); }
    return { state: rec.state, exit_code: rec.exit_code };
  },
  async term(a) {
    // action run: the command line, then (foreground) its output as it is printed and its exit code; write: text
    if (a.action === 'run') {
      const head = '\r\n\x1b[1m' + (a.cwd ? a.cwd + ' ' : '') + '$ ' + String(a.command) + '\x1b[0m\r\n';
      chain = chain.then(() => termWrite(head)).then(() => a.background
        ? termWrite('\x1b[2m[running in the background as job ' + a.job + ']\x1b[0m\n')
        : followLog(a)).catch(() => {});
      return { shown: true };
    }
    const text = String(a.text || '');
    chain = chain.then(() => termWrite(text)).catch(() => {});
    return { shown: true };
  },
  async reveal(a) {
    // a file the agent read: a preview tab at those lines, lit for a moment; the keyboard focus stays put
    const uri = fileUri(a.path);
    if (a.binary) {
      await vscode.commands.executeCommand('vscode.open', uri, { preview: true, preserveFocus: true });
      return { shown: true };
    }
    const d = await vscode.workspace.openTextDocument(uri);
    const n = Math.max(1, d.lineCount);
    const s = Math.max(0, Math.min(n - 1, (a.start || 1) - 1));
    const e = Math.max(s, Math.min(n - 1, (a.end || a.start || 1) - 1));
    const ed = await vscode.window.showTextDocument(d, { preview: true, preserveFocus: true });
    ed.revealRange(new vscode.Range(s, 0, s, 0), vscode.TextEditorRevealType.AtTop);
    flash(ed, new vscode.Range(s, 0, e, 0));
    return { shown: true };
  },
  async diff(a) {
    // an earlier text of a file next to the file now, in the diff editor
    if (!beforeProvider) {
      beforeProvider = vscode.workspace.registerTextDocumentContentProvider('cuw-before',
        { provideTextDocumentContent: u => before.get(u.query) || '' });
    }
    const id = String(++beforeSeq);
    before.set(id, String(a.before || ''));
    const left = vscode.Uri.from({ scheme: 'cuw-before', path: a.path, query: id });
    await vscode.commands.executeCommand('vscode.diff', left, fileUri(a.path), a.title || path.basename(a.path),
                                         { preview: true, preserveFocus: true });
    return { shown: true };
  },
  async command(a) {
    const r = await vscode.commands.executeCommand(a.id, ...(a.args || []));
    let out = null;
    try { out = JSON.parse(JSON.stringify(r === undefined ? null : r)); } catch (e) { out = String(r); }
    return { result: out };
  }
};

function send(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json' });
  res.end(body);
}

function startServer(p, triesLeft) {
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 50e6) { req.destroy(); } });
    req.on('end', async () => {
      const name = (req.url || '/').replace(/^\//, '').split('?')[0];
      const h = handlers[name];
      if (!h || req.method !== 'POST') { send(res, 404, { ok: false, error: 'no such endpoint' }); return; }
      const sent = req.headers['x-cuw-auth'] || '';
      if (sent && !authToken) { authToken = String(sent); }
      if (authToken && !OPEN_ENDPOINTS.has(name) && !sameToken(sent, authToken)) {
        send(res, 403, { ok: false, error: 'not allowed' });
        return;
      }
      let args = {};
      try { args = body ? JSON.parse(body) : {}; } catch (e) { send(res, 400, { ok: false, error: 'bad json' }); return; }
      try { send(res, 200, { ok: true, result: await h(args) }); }
      catch (e) { send(res, 200, { ok: false, error: String((e && e.message) || e) }); }
    });
  });
  srv.on('error', err => {
    if (err && err.code === 'EADDRINUSE' && triesLeft > 0) { startServer(p + 1, triesLeft - 1); }
  });
  srv.listen(p, '127.0.0.1', () => {
    server = srv;
    port = p;
    regFile = path.join(REG_DIR, String(process.pid) + '.json');
    writeReg();
  });
}

function activate(context) {
  startServer(BASE_PORT, 30);
  context.subscriptions.push(vscode.window.onDidChangeWindowState(s => {
    if (s.focused) { focusedAt = Date.now(); }
    writeReg();
  }));
  context.subscriptions.push(vscode.workspace.onDidChangeWorkspaceFolders(() => writeReg()));
}

function deactivate() {
  try { if (server) { server.close(); } } catch (e) { /* closing */ }
  try { if (regFile) { fs.unlinkSync(regFile); } } catch (e) { /* gone */ }
}

module.exports = { activate, deactivate };
"""

VSIX_CONTENT_TYPES = ('<?xml version="1.0" encoding="utf-8"?>\n'
                      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                      '<Default Extension=".json" ContentType="application/json"/>'
                      '<Default Extension=".js" ContentType="application/javascript"/>'
                      '<Default Extension=".md" ContentType="text/markdown"/>'
                      '<Default Extension=".vsixmanifest" ContentType="text/xml"/></Types>\n')


def build_vsix(package, files, out_path):
    """Write a.vsix (the zip `vsce package` makes) for an extension: package.json fields plus
 {relative path: text} files under extension/."""
    publisher = package.get("publisher") or "undefined_publisher"
    manifest = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" '
        'xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">\n'
        '  <Metadata>\n'
        '    <Identity Language="en-US" Id="%s" Version="%s" Publisher="%s" />\n'
        '    <DisplayName>%s</DisplayName>\n'
        '    <Description xml:space="preserve">%s</Description>\n'
        '    <Categories>Other</Categories>\n'
        '    <Properties>\n'
        '      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="%s" />\n'
        '      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />\n'
        '    </Properties>\n'
        '  </Metadata>\n'
        '  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>\n'
        '  <Dependencies/>\n'
        '  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" '
        'Addressable="true" /></Assets>\n'
        '</PackageManifest>\n') % (package["name"], package["version"], publisher,
                                   package.get("displayName", package["name"]),
                                   package.get("description", ""), package.get("engines", {}).get("vscode", "*"))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", VSIX_CONTENT_TYPES)
        z.writestr("extension.vsixmanifest", manifest)
        z.writestr("extension/package.json", json.dumps(package, indent=2))
        for rel, text in sorted(files.items()):
            z.writestr("extension/" + rel, text)
    return out_path


def bridge_vsix_path():
    return os.path.join(HOME, ".cache", "cuw", "desktop-bridge-%s.vsix" % BRIDGE_VERSION)


# --------------------------------------------------------------------------- the bridge client
def bridge_windows():
    """Running bridges (one per VS Code window), focused and most recently focused first."""
    out = []
    try:
        names = os.listdir(BRIDGE_REG_DIR)
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json"):
            continue
        p = os.path.join(BRIDGE_REG_DIR, fn)
        try:
            with open(p) as f:
                info = json.load(f)
            os.kill(int(info["pid"]), 0)
        except (OSError, ValueError, KeyError):
            continue
        out.append(info)
    out.sort(key=lambda i: (bool(i.get("focused")), i.get("focused_at", 0)), reverse=True)
    return out


def pick_bridge(path=None):
    wins = bridge_windows()
    if not wins:
        return None
    if path:
        for w in wins:
            roots = list(w.get("folders") or [])
            if any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots):
                return w
    return wins[0]


def _auth_headers():
    """The harness's per-call token of the request being served (core.current_auth), as the bridge's header: once
 a token armed the bridge, its acting endpoints refuse a caller without it."""
    c = osd.core_module()
    tok = c.current_auth() if c is not None and callable(getattr(c, "current_auth", None)) else None
    return {"X-CUW-Auth": tok} if tok else {}


def bridge_call(info, name, args=None, timeout=10.0):
    req = urllib.request.Request("http://127.0.0.1:%d/%s" % (int(info["port"]), name),
                                 data=json.dumps(args or {}).encode("utf-8"),
                                 headers=dict({"Content-Type": "application/json"}, **_auth_headers()),
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            reply = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AppOpError("unavailable", "VS Code did not answer (%s)" % e)
    if not reply.get("ok"):
        raise AppOpError("failed", "VS Code refused: %s" % reply.get("error"))
    return reply.get("result")


def bridge_or_none(path=None):
    info = pick_bridge(path)
    if info is None:
        return None
    try:
        bridge_call(info, "ping", timeout=3)
        return info
    except AppOpError:
        return None


# --------------------------------------------------------------------------- the code CLI
def code_cli():
    for p in (os.environ.get("CUW_CODE_BIN"), shutil.which("code"), "/usr/bin/code", "/usr/share/code/bin/code",
              "/snap/bin/code"):
        if p and os.path.exists(p):
            return p
    raise AppOpError("unavailable", "the code command is not installed")


def run_code(args, timeout=20.0):
    extra = [a for a in os.environ.get("CUW_CODE_ARGS", "").split() if a]
    return osd.sh([code_cli()] + extra + args, timeout=timeout)


# --------------------------------------------------------------------------- JSON with comments
def strip_jsonc(text):
    """settings.json and keybindings.json allow // and /* */ comments and trailing commas."""
    out, i, n = [], 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    s = "".join(out)
    # trailing commas (outside strings)
    res, in_str, i = [], False, 0
    while i < len(s):
        c = s[i]
        if in_str:
            res.append(c)
            if c == "\\" and i + 1 < len(s):
                res.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            res.append(c)
        elif c == ",":
            j = i + 1
            while j < len(s) and s[j] in " \t\r\n":
                j += 1
            if j < len(s) and s[j] in "}]":
                i += 1
                continue
            res.append(c)
        else:
            res.append(c)
        i += 1
    return "".join(res)


def load_jsonc(path, empty):
    if not os.path.exists(path):
        return empty
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if not text.strip():
        return empty
    try:
        return json.loads(strip_jsonc(text))
    except ValueError as e:
        raise AppOpError("failed", "%s is not valid JSON" % osd._short(path), detail=str(e)[:200])


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = json.dumps(data, indent=4, ensure_ascii=False) + "\n"
    with open(path, "w", encoding="utf-8") as f:  # in place, so VS Code's file watcher sees a change
        f.write(text)


def parse_value(text):
    """The tool's value is JSON text; text that is not JSON is taken as a plain string."""
    if isinstance(text, (bool, int, float, dict, list)):
        return text
    if not isinstance(text, str):
        raise AppOpError("bad_argument", "value must be JSON text")
    try:
        return json.loads(text)
    except ValueError:
        return text


# --------------------------------------------------------------------------- text edits
def _utf16_len(s):
    return len(s.encode("utf-16-le")) // 2


def offset_to_pos(text, off):
    """Character offset -> (line, UTF-16 column), as VS Code counts positions."""
    line = text.count("\n", 0, off)
    start = text.rfind("\n", 0, off) + 1
    return line, _utf16_len(text[start:off])


def minimal_span(old, new):
    """The one region that differs: (start, old_end, replacement). Never splits a CRLF."""
    n = min(len(old), len(new))
    p = 0
    while p < n and old[p] == new[p]:
        p += 1
    s = 0
    while s < n - p and old[len(old) - 1 - s] == new[len(new) - 1 - s]:
        s += 1
    start, old_end = p, len(old) - s
    if 0 < start < len(old) and old[start - 1] == "\r" and old[start] == "\n":
        start -= 1
    if 0 < old_end < len(old) and old[old_end - 1] == "\r" and old[old_end] == "\n":
        old_end += 1
    new_end = len(new) - (len(old) - old_end)
    return start, old_end, new[start:new_end]


def _eol_of(text):
    return "\r\n" if "\r\n" in text else "\n"


def compute_edit(text, a):
    """The tool's edit applied to text -> (new_text, receipt words). Raises AppOpError."""
    action = osd._str_arg(a, "action")
    eol = _eol_of(text)
    if action == "replace_text":
        find = osd._str_arg(a, "find", allow_empty=False)
        repl = a.get("replace_with", "")
        if not isinstance(repl, str):
            raise AppOpError("bad_argument", "replace_with must be a string")
        if eol == "\r\n":
            find = find.replace("\r\n", "\n").replace("\n", "\r\n")
            repl = repl.replace("\r\n", "\n").replace("\n", "\r\n")
        n = text.count(find)
        if n == 0:
            raise AppOpError("not_found", "the text to replace is not in the file")
        all_occ = osd._bool_arg(a, "all_occurrences", False)
        if n > 1 and not all_occ:  # no count: how often it appears is for the screen to show
            raise AppOpError("ambiguous", "the text appears more than once: include more of the surrounding text "
                                          "so it matches once, or set all_occurrences", detail={"count": n})
        new = text.replace(find, repl) if all_occ else text.replace(find, repl, 1)
        return new, {"replaced": n if all_occ else 1}
    lines = text.splitlines(True)
    if action == "replace_lines":
        try:
            s, e = int(a.get("start_line")), int(a.get("end_line", a.get("start_line")))
        except (TypeError, ValueError):
            raise AppOpError("bad_argument", "start_line and end_line must be line numbers")
        if not (1 <= s <= e <= max(len(lines), 1)):
            raise AppOpError("bad_argument", "lines %d to %d are not all in the file" % (s, e)
                             if s <= e else "end_line comes before start_line", detail={"lines": len(lines)})
        new_text = a.get("text", "")
        if not isinstance(new_text, str):
            raise AppOpError("bad_argument", "text must be a string")
        new_text = new_text.replace("\r\n", "\n")
        if eol == "\r\n":
            new_text = new_text.replace("\n", "\r\n")
        old_block = "".join(lines[s - 1:e])
        if new_text and old_block.endswith(("\n", "\r")) and not new_text.endswith("\n"):
            new_text += eol
        new = "".join(lines[:s - 1]) + new_text + "".join(lines[e:])
        return new, {"lines": [s, e]}
    if action == "insert_lines":
        try:
            after = int(a.get("after_line"))
        except (TypeError, ValueError):
            raise AppOpError("bad_argument", "after_line must be a line number (0 inserts at the top)")
        if not (0 <= after <= len(lines)):
            raise AppOpError("bad_argument", "after_line %d is outside the file" % after, detail={"lines": len(lines)})
        new_text = a.get("text", "")
        if not isinstance(new_text, str) or not new_text:
            raise AppOpError("bad_argument", "text to insert is empty")
        new_text = new_text.replace("\r\n", "\n")
        if eol == "\r\n":
            new_text = new_text.replace("\n", "\r\n")
        if not new_text.endswith("\n"):
            new_text += eol
        head = "".join(lines[:after])
        if head and not head.endswith("\n"):
            head += eol
        new = head + new_text + "".join(lines[after:])
        return new, {"after_line": after}
    raise AppOpError("bad_argument", "action must be replace_text, replace_lines or insert_lines")


def _read_text(path):
    if not os.path.isfile(path):
        raise AppOpError("not_found", "%s does not exist" % osd._short(path))
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise AppOpError("bad_argument", "%s is too large to edit here" % osd._short(path))
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except UnicodeDecodeError:
        raise AppOpError("bad_argument", "%s is not a text file" % osd._short(path))


def _write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


# --------------------------------------------------------------------------- relative paths
def _workspace_file_folders(wf):
    """The folders a .code-workspace file lists, as absolute paths (a relative one is taken from the file's folder)."""
    try:
        data = load_jsonc(wf, {})
    except AppOpError:
        return []
    out = []
    for f in (data.get("folders") or []) if isinstance(data, dict) else []:
        p = f.get("path") if isinstance(f, dict) else None
        if isinstance(p, str) and p.strip():
            out.append(osd.resolve_path(p, base=os.path.dirname(wf)))
    return out


def _title_names(root):
    """True when a VS Code window's title names this root (a folder's name, or '<name> (Workspace)')."""
    try:
        titles = [w["title"] for w in osd.x11_windows() if "visual studio code" in w["title"].lower()]
    except Exception:  # noqa: BLE001 - no window list: no folder is known to be open
        return False
    return any((" - %s - " % root) in (" - %s - " % t) for t in titles)


def open_folders():
    """The folders open in the VS Code window: from the bridge, which reads them live from VS Code (the focused
 window); without it, from VS Code's record of its last window (storage.json), only while a VS Code window's
 title names that folder or workspace, since the record outlives the window. [] when no folder is open."""
    info = pick_bridge()
    if info:
        try:
            st = bridge_call(info, "ping", timeout=3) or {}
            return [f for f in (st.get("folders") or []) if isinstance(f, str) and f]
        except AppOpError:
            pass
    win = _storage_last_window()
    if not win:
        return []
    wf = win.get("workspace_file")
    if wf:
        folders = _workspace_file_folders(wf)
        root = "%s (Workspace)" % os.path.splitext(os.path.basename(wf))[0]
    else:
        folders = [f for f in (win.get("folders") or []) if f]
        root = os.path.basename(folders[0].rstrip("/")) if folders else ""
    return folders if folders and _title_names(root) else []


def resolve_tool_path(p, folders=None):
    """A path the agent gave -> (absolute path, the folders a relative one was taken from, or None when it was not
 relative). A path that does not start with / or ~ is taken from the folder open in VS Code, as VS Code's own
 terminal takes it (ide_multi_1: main.py went to ~/main.py while ~/Desktop/snake was open), and from the home
 folder only when no folder is open. With several folders open: the first that has it, else the first."""
    s = p.strip() if isinstance(p, str) else ""
    if not s or s.startswith(("/", "~", "file://")):
        return osd.resolve_path(p), None
    folders = open_folders() if folders is None else folders
    for f in folders:
        cand = osd.resolve_path(s, base=f)
        if os.path.lexists(cand):
            return cand, folders
    return osd.resolve_path(s, base=folders[0] if folders else None), folders


def _missing(given, path, folders):
    """not_found for a path that is not there; a relative one names the folder it was taken from."""
    if folders:
        return AppOpError("not_found", "%s does not exist in %s, the folder%s open in VS Code" % (
            given.strip(), " or ".join(osd._short(f) for f in folders), "s" if len(folders) > 1 else ""))
    if folders is not None:
        return AppOpError("not_found", "%s does not exist in the home folder; no folder is open in VS Code"
                          % given.strip())
    return AppOpError("not_found", "%s does not exist" % osd._short(path))


# --------------------------------------------------------------------------- agent ops
def op_open(a):
    given = osd._str_arg(a, "path")
    path, folders = resolve_tool_path(given)
    how = a.get("how") or "editor"
    if how not in ("editor", "window", "add_to_workspace"):
        raise AppOpError("bad_argument", "how must be editor, window or add_to_workspace")
    if not os.path.exists(path):
        raise _missing(given, path, folders)
    line = a.get("line")
    column = a.get("column")
    if line is not None:
        try:
            line = int(line)
            column = int(column) if column is not None else 1
        except (TypeError, ValueError):
            raise AppOpError("bad_argument", "line and column must be numbers")
        if line < 1 or column < 1:
            raise AppOpError("bad_argument", "line and column start at 1")
    name = os.path.basename(path)
    if how == "editor":
        if os.path.isdir(path):
            raise AppOpError("bad_argument", "%s is a folder: open it with how=window" % osd._short(path))
        info = bridge_or_none(path)
        n_lines = None
        if info:
            res = bridge_call(info, "open", {"path": path, "line": line, "column": column}) or {}
            n_lines = res.get("line_count")
        else:
            target = path if line is None else "%s:%d:%d" % (path, line, column)
            rc, out, err = run_code(["-r", "-g", target])
            if rc != 0:
                raise _code_failed(rc, out, err)
        if line is not None and isinstance(n_lines, int) and line > n_lines:  # no line count
            return {"summary": "Opened %s in the editor; line %d is past its end, so the cursor is on its last "
                               "line." % (name, line), "_detail": {"lines": n_lines}}
        at = "" if line is None else " at line %d" % line
        return {"summary": "Opened %s in the editor%s." % (name, at)}
    if how == "window":
        if not (os.path.isdir(path) or path.endswith(".code-workspace")):
            raise AppOpError("bad_argument", "how=window opens a folder or a .code-workspace file")
        had_bridge = bool(bridge_windows())
        rc, out, err = run_code(["-r", path])
        if rc != 0:
            raise _code_failed(rc, out, err)
        ready = _wait_window_shows(path, float(a.get("wait_s", 15))) if had_bridge else None
        if ready is False:  # the code CLI returns 0 even when the hand-off to the window failed
            raise AppOpError("timeout", "VS Code did not show %s in its window" % name)
        return {"summary": "Opened %s in the VS Code window." % name, "_detail": {"ready": ready}}
    if not os.path.isdir(path):
        raise AppOpError("bad_argument", "only a folder can be added to the workspace")
    had_bridge = bool(bridge_windows())
    rc, out, err = run_code(["-a", path])
    if rc != 0:
        raise _code_failed(rc, out, err)
    ready = _wait_window_shows(path, float(a.get("wait_s", 15))) if had_bridge else None
    if ready is False:
        raise AppOpError("timeout", "VS Code did not add %s to the workspace" % name)
    return {"summary": "Added the folder %s to the workspace." % name, "_detail": {"ready": ready}}


def _code_failed(rc, out, err):
    """The `code` CLI failed: its words go to the records only, not to the agent."""
    return AppOpError("failed", "VS Code's code command failed", detail={"exit": rc, "output": (err or out).strip()[:300]})


def _wait_window_shows(path, wait_s):
    """After `code -r` or `code -a` the window reloads: wait until a running bridge reports the folder
 (or workspace file), so a completed receipt means it is open. Returns True, or False on timeout."""
    deadline = time.time() + osd.capped_wait(min(wait_s, osd.MAX_WAIT_S))
    while time.time() < deadline:
        for w in bridge_windows():
            if path in (w.get("folders") or []) or w.get("workspace_file") == path:
                try:
                    bridge_call(w, "ping", timeout=2)
                    return True
                except AppOpError:
                    pass
        time.sleep(0.3)
    return False


def _refuse_gui_input_text(a, *keys):
    """D0 for the file tools: text that names a GUI-input program is refused, as a terminal line is, so a script
 written here cannot be the back door the terminal guard closes."""
    for k in keys:
        if isinstance(a.get(k), str):
            osd.refuse_gui_input(a[k], what="the text names")


def op_edit_file(a):
    given = osd._str_arg(a, "path")
    path, folders = resolve_tool_path(given)
    name = os.path.basename(path)
    _refuse_gui_input_text(a, "replace_with", "text")
    if not os.path.lexists(path):
        raise _missing(given, path, folders)
    info = bridge_or_none(path) if os.path.isfile(path) else None
    if info:
        for attempt in range(2):
            doc = bridge_call(info, "doc", {"path": path})
            old = doc["text"]
            new, words = compute_edit(old, a)
            if new == old:
                return dict(words, summary="%s already had that text; nothing changed." % name, changed=False)
            s, e, repl = minimal_span(old, new)
            ls, cs = offset_to_pos(old, s)
            le, ce = offset_to_pos(old, e)
            res = bridge_call(info, "edit", {"path": path, "start": [ls, cs], "end": [le, ce], "text": repl,
                                             "save": True, "expect_version": doc["version"]})
            if res.get("conflict"):
                continue
            if not res.get("applied"):
                raise AppOpError("failed", "VS Code did not apply the edit")
            out = dict(words, changed=True, saved=bool(res.get("saved")),
                       _detail={"via": "editor", "shown": _show_edit(info, path, ls)})
            out["summary"] = _edit_summary(name, a, words) + (" and saved it." if res.get("saved") else
                                                             "; it is not saved yet.")
            if res.get("was_dirty"):
                out["summary"] += " Unsaved changes already in the file were saved with it."
            return out
        raise AppOpError("busy", "the file kept changing while the edit was made")
    old = _read_text(path)
    new, words = compute_edit(old, a)
    if new == old:
        return dict(words, summary="%s already had that text; nothing changed." % name, changed=False)
    _write_text(path, new)
    s0, _, _ = minimal_span(old, new)
    out = dict(words, changed=True, saved=True,
               _detail={"via": "disk", "shown": _show_edit_with_cli(path, offset_to_pos(old, s0)[0])})
    out["summary"] = _edit_summary(name, a, words) + " and saved it."
    return out


def _show_edit(info, path, line0):
    """Show the edited file at the changed line (0-based), as VS Code's own agent edits show; cosmetic, so a
 failure here never fails the edit. Returns whether it was shown."""
    try:
        return bool(bridge_call(info, "show_edit", {"path": path, "line": int(line0)}, timeout=5).get("shown"))
    except (AppOpError, ValueError, TypeError):
        return False


def _show_edit_with_cli(path, line0):
    """Without the bridge: VS Code reloads the file from the disk by itself; when a VS Code window is open,
 `code -r -g file:line` also shows it at the changed line (this brings VS Code's window to the front)."""
    try:
        if not any("visual studio code" in w["title"].lower() for w in osd.x11_windows()):
            return False
        rc, _, _ = run_code(["-r", "-g", "%s:%d" % (path, int(line0) + 1)], timeout=10)
        return rc == 0
    except Exception:  # noqa: BLE001 - showing is cosmetic; the edit is already saved
        return False


def _edit_summary(name, a, words):
    act = a.get("action")
    if act == "replace_text":
        if osd._bool_arg(a, "all_occurrences", False):  # no count: that is for the screen
            return "Replaced every occurrence in %s" % name
        return "Replaced the text in %s" % name
    if act == "replace_lines":
        s, e = words["lines"]
        return "Replaced line%s %s in %s" % ("" if s == e else "s", s if s == e else "%d to %d" % (s, e), name)
    return "Inserted lines after line %d in %s" % (words["after_line"], name)


def op_create_file(a):
    path, _ = resolve_tool_path(osd._str_arg(a, "path"))
    text = a.get("text", "")
    if not isinstance(text, str):
        raise AppOpError("bad_argument", "text must be a string")
    _refuse_gui_input_text(a, "text")
    overwrite = osd._bool_arg(a, "overwrite", False)
    if os.path.isdir(path):
        raise AppOpError("exists", "%s is a folder" % osd._short(path))
    existed = os.path.exists(path)
    if existed and not overwrite:
        raise AppOpError("exists", "%s already exists" % osd._short(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    info = bridge_or_none(path)
    if existed and info:
        doc = bridge_call(info, "doc", {"path": path})
        s, e, repl = minimal_span(doc["text"], text)
        ls, cs = offset_to_pos(doc["text"], s)
        le, ce = offset_to_pos(doc["text"], e)
        bridge_call(info, "edit", {"path": path, "start": [ls, cs], "end": [le, ce], "text": repl, "save": True})
    else:
        _write_text(path, text)
    if info:
        bridge_call(info, "open", {"path": path})
    else:
        run_code(["-r", path])
    return {"summary": "%s %s and opened it in the editor." % ("Replaced" if existed else "Created",
                                                               osd._short(path)),
            "created": not existed}


def op_rename_file(a):
    given = osd._str_arg(a, "path")
    path, folders = resolve_tool_path(given)
    new = osd._str_arg(a, "new_name").strip()
    target = (resolve_tool_path(new, folders)[0] if ("/" in new or new.startswith("~"))
              else os.path.join(os.path.dirname(path), new))
    if not os.path.lexists(path):
        raise _missing(given, path, folders)
    if os.path.lexists(target):
        raise AppOpError("exists", "%s already exists" % osd._short(target))
    osd.guard_destructive(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    info = bridge_or_none(path)
    via = "disk"
    if info:
        res = bridge_call(info, "rename", {"from": path, "to": target})
        if res.get("applied"):
            via = "editor"
    if via == "disk":
        os.rename(path, target)
    same_dir = os.path.dirname(path) == os.path.dirname(target)
    what = ("Renamed %s to %s." % (os.path.basename(path), os.path.basename(target)) if same_dir
            else "Moved %s to %s." % (os.path.basename(path), osd._short(target)))
    return {"summary": what, "_detail": {"via": via}}


def _storage_last_window():
    p = os.path.join(USER_DIR, "globalStorage", "storage.json")
    try:
        with open(p) as f:
            st = json.load(f)
        last = (st.get("windowsState") or {}).get("lastActiveWindow") or {}
        if last.get("workspaceIdentifier"):
            uri = last["workspaceIdentifier"].get("configURIPath") or ""
            if uri.startswith("file://"):
                return {"workspace_file": osd.unquote(uri[7:]), "folders": []}
        if last.get("folder", "").startswith("file://"):
            return {"workspace_file": None, "folders": [osd.unquote(last["folder"][7:])]}
    except (OSError, ValueError, AttributeError):
        pass
    return None


def workspace_settings_target(a):
    """('folder', <folder>/.vscode/settings.json) or ('workspace', <file>.code-workspace)."""
    if a.get("folder"):
        folder = osd.resolve_path(a["folder"])
        if not os.path.isdir(folder):
            raise AppOpError("not_found", "%s is not a folder" % osd._short(folder))
        return "folder", os.path.join(folder, ".vscode", "settings.json")
    info = bridge_or_none()
    win = None
    if info:
        st = bridge_call(info, "ping")
        win = {"workspace_file": st.get("workspace_file"), "folders": st.get("folders") or []}
    if win is None:
        win = _storage_last_window()
    if not win:
        raise AppOpError("not_found", "no folder is open in VS Code")
    wf = win.get("workspace_file")
    if wf and wf.endswith(".code-workspace") and os.path.exists(wf):
        return "workspace", wf
    if win.get("folders"):
        return "folder", os.path.join(win["folders"][0], ".vscode", "settings.json")
    raise AppOpError("not_found", "no folder is open in VS Code")


def op_set_setting(a):
    key = osd._str_arg(a, "key").strip()
    scope = a.get("scope") or "user"
    remove = osd._bool_arg(a, "remove", False)
    if scope not in ("user", "workspace"):
        raise AppOpError("bad_argument", "scope must be user or workspace")
    if not remove and "value" not in a:
        raise AppOpError("bad_argument", "missing argument 'value'")
    value = None if remove else parse_value(a["value"])
    if scope == "user":
        kind, path = "user", os.path.join(USER_DIR, "settings.json")
    else:
        kind, path = workspace_settings_target(a)
    data = load_jsonc(path, {})
    if not isinstance(data, dict):
        raise AppOpError("failed", "%s does not hold a JSON object" % osd._short(path))
    holder = data
    if kind == "workspace":
        holder = data.setdefault("settings", {})
        if not isinstance(holder, dict):
            raise AppOpError("failed", "the workspace file's settings are not an object")
    where = {"user": "user settings", "folder": "the folder's settings",
             "workspace": "the workspace settings"}[kind]
    if remove:
        if key not in holder:
            return {"summary": "%s was not set in %s; nothing changed." % (key, where), "changed": False}
        del holder[key]
        write_json(path, data)
        return {"summary": "Removed %s from %s." % (key, where), "changed": True}
    if key in holder and holder[key] == value:
        return {"summary": "%s already had that value in %s." % (key, where), "changed": False}
    holder[key] = value
    write_json(path, data)
    return {"summary": "Set %s in %s." % (key, where), "changed": True}


def op_set_keybinding(a):
    action = a.get("action") or "add"
    key = osd._str_arg(a, "key").strip().lower()
    command = osd._str_arg(a, "command").strip()
    when = a.get("when")
    if when is not None and not isinstance(when, str):
        raise AppOpError("bad_argument", "when must be a string")
    when = (when or "").strip()
    if command.startswith("-"):
        command = command[1:]
        action = "remove"
    path = os.path.join(USER_DIR, "keybindings.json")
    data = load_jsonc(path, [])
    if not isinstance(data, list):
        raise AppOpError("failed", "keybindings.json does not hold a list")

    def entry(cmd):
        e = {"key": key, "command": cmd}
        if when:
            e["when"] = when
        return e

    def same(e, cmd):
        return (isinstance(e, dict) and str(e.get("key", "")).lower() == key and e.get("command") == cmd
                and (not when or (e.get("when") or "") == when))
    if action == "add":
        if any(same(e, command) for e in data):
            return {"summary": "%s already runs %s." % (key, command), "changed": False}
        data = [e for e in data if not same(e, "-" + command)]
        data.append(entry(command))
        write_json(path, data)
        return {"summary": "Bound %s to %s." % (key, command), "changed": True}
    if action == "remove":
        mine = [e for e in data if same(e, command)]
        if mine:
            data = [e for e in data if not same(e, command)]
            write_json(path, data)
            return {"summary": "Removed the shortcut %s for %s." % (key, command), "changed": True}
        if any(same(e, "-" + command) for e in data):
            return {"summary": "%s was already removed for %s." % (key, command), "changed": False}
        data.append(entry("-" + command))
        write_json(path, data)
        return {"summary": "Removed the default shortcut %s for %s." % (key, command), "changed": True}
    raise AppOpError("bad_argument", "action must be add or remove")


def op_install_extension(a):
    given = osd._str_arg(a, "vsix_path")
    if not given.strip().lower().endswith(".vsix"):
        raise AppOpError("bad_argument", "give the path of a .vsix file; there is no access to the marketplace")
    path, folders = resolve_tool_path(given)
    if not os.path.isfile(path):
        raise _missing(given, path, folders)
    rc, out, err = run_code(["--install-extension", path], timeout=float(a.get("timeout_s", 24)))
    text = (out + "\n" + err).strip()
    if rc != 0 or "failed" in text.lower() and "success" not in text.lower():
        # the reason in VS Code's words, as its own error pop-up names it; the CLI's text to the records only
        why = ("it is not compatible with this VS Code" if "compatib" in text.lower() else
               "the file is not a valid extension package" if ("corrupt" in text.lower() or "zip" in text.lower()
                                                               or "manifest" in text.lower()) else "VS Code refused it")
        raise AppOpError("failed", "the extension did not install: %s" % why, detail=text[-300:])
    already = "already installed" in text.lower()
    return {"summary": "%s the extension from %s." % ("It was already installed:" if already else "Installed",
                                                       os.path.basename(path)),
            "already_installed": already}


def _vscode_shell_tty(pid):
    tty = osd._proc_tty(pid)
    if not tty:
        raise AppOpError("unavailable", "the terminal's shell has no tty")
    return tty


def op_run_in_terminal(a):
    command = osd._str_arg(a, "command")
    if "\n" in command.strip("\n") or "\r" in command:
        raise AppOpError("bad_argument", "one line only: join several commands with && or ;")
    command = command.strip("\n")
    if len(command) > osd.MAX_COMMAND_CHARS:
        raise AppOpError("bad_argument", "the command is too long")
    osd.refuse_gui_input(command)
    new = osd._bool_arg(a, "new_terminal", False)
    wait_s = min(float(a.get("wait_s", DEFAULT_WAIT_S)), osd.MAX_WAIT_S)
    info = bridge_or_none()
    if info:
        prep = bridge_call(info, "terminal_prepare", {"new": new}, timeout=8)
        pid = prep.get("pid")
        lead = "Opened a terminal in VS Code and ran" if prep.get("created") else "Ran"
        if pid and not prep.get("created") and osd.shell_busy(pid):
            # a program still runs there: the line goes to it as typed keys, with its own id and receipt, never the
            # program's end as its result (ide_multi_2: a build typed during a build was told it finished)
            started = time.time()
            bridge_call(info, "terminal_run", {"pid": pid, "text": command, "use_integration": False})
            tty = osd._proc_tty(pid)
            return _terminal_receipt(lead, True, None, osd.typed_id(tty, started) if tty else None, started, pid, tty)
        if prep.get("shell_integration"):
            started = time.time()
            wait_s = osd.capped_wait(min(wait_s, osd.budget_left() - 5.0))
            res = bridge_call(info, "terminal_run", {"pid": pid, "text": command, "wait_ms": int(wait_s * 1000)},
                              timeout=wait_s + 4)
            if res.get("mode") == "integration":
                cid = "vsx:%s:%s:%s" % (info["pid"], res["id"], pid or 0)
                what = _ran_words(lead)
                if res.get("state") == "running":
                    ps = osd.program_state(pid, osd._proc_tty(pid)) if pid else None
                    if ps:
                        end = osd.program_receipt(cid, ps, started)
                        end["summary"] = "%s. %s" % (what, end["summary"])
                        return end
                    return {"state": "running", "id": cid, "summary": "%s; it is still running." % what,
                            "_detail": {"poll": osd.poll_spec("vscode.command_status", cid, started)}}
                return osd.finished_receipt(cid, res.get("exit_code"), what)
        tty = _vscode_shell_tty(pid) if pid else None
        st0 = osd.read_status(tty) if tty else None
        if tty and st0 is None and os.path.exists(osd.HOOK_PATH):
            # a new terminal: wait for bash's first prompt, so the hook's count says when our line is done
            deadline = time.time() + 5.0
            while st0 is None and time.time() < deadline:
                time.sleep(0.1)
                st0 = osd.read_status(tty)
        count0 = st0["count"] if st0 else None
        started = time.time()
        bridge_call(info, "terminal_run", {"pid": pid, "text": command, "use_integration": False})
        done = osd.wait_prompt(tty, pid, count0, (time.time() - started) + osd.capped_wait(wait_s),
                               started) if tty else None
        return _terminal_receipt(lead, False, done, osd.command_id(tty, count0, started) if tty else None, started,
                                 pid, tty)
    # no bridge: xdotool, a new terminal panel each time
    osd.typing_fits(command, extra_s=8.0)  # activation, a new terminal panel and its first prompt come first
    wins = [w for w in osd.x11_windows() if "visual studio code" in w["title"].lower()]
    if not wins:
        raise AppOpError("unavailable", "no VS Code window is open")
    before = {s["pid"] for s in osd.list_shells() if s["host"] == "vscode"}
    env = osd.desktop_env()
    rc, prev, _ = osd.sh(["xdotool", "getactivewindow"], timeout=3, env=env)
    osd.sh(["xdotool", "windowactivate", "--sync", str(int(wins[0]["id"], 0))], timeout=5, env=env)
    osd.sh(["xdotool", "key", "--clearmodifiers", "ctrl+shift+grave"], timeout=5, env=env)
    shell = None
    deadline = time.time() + 6
    while time.time() < deadline and shell is None:
        time.sleep(0.2)
        new_shells = [s for s in osd.list_shells() if s["host"] == "vscode" and s["pid"] not in before]
        if new_shells:
            shell = new_shells[0]
    if shell is None:
        raise AppOpError("unavailable", "the VS Code terminal did not open")
    for _ in range(30):
        if osd.read_status(shell["tty"]):
            break
        time.sleep(0.1)
    st0 = osd.read_status(shell["tty"])
    count0 = st0["count"] if st0 else None
    started = time.time()
    osd.typing_fits(command)
    osd.sh(["xdotool", "type", "--clearmodifiers", "--delay", str(osd.TYPE_DELAY_MS), "--", command], timeout=20,
           env=env)
    osd.sh(["xdotool", "key", "--clearmodifiers", "Return"], timeout=5, env=env)
    if osd._bool_arg(a, "restore_focus", False) and prev.strip() and prev.strip() != str(int(wins[0]["id"], 0)):
        osd.sh(["xdotool", "windowactivate", "--sync", prev.strip()], timeout=5, env=env)
        osd.fix_focus(prev.strip())
    done = osd.wait_prompt(shell["tty"], shell["pid"], count0, (time.time() - started) + osd.capped_wait(wait_s),
                           started)
    return _terminal_receipt("Opened a terminal in VS Code and ran", False, done,
                             osd.command_id(shell["tty"], count0, started), started, shell["pid"], shell["tty"])


def _ran_words(lead):
    return "%s the command there" % lead if lead != "Ran" else "Ran the command in the VS Code terminal"


def _terminal_receipt(lead, busy, done, cid, started=None, pid=None, tty=None):
    if busy:  # typed into a running program: its own receipt, whatever that program does next
        return osd.typed_receipt(cid, "Typed the line into the program still running in the VS Code terminal")
    what = _ran_words(lead)
    if done is None:
        ps = osd.program_state(pid, tty) if pid and tty else None
        if ps:
            end = osd.program_receipt(cid, ps, started)
            end["summary"] = "%s. %s" % (what, end["summary"])
            return end
        return {"state": "running", "id": cid, "summary": "%s; it is still running." % what,
                "_detail": {"poll": osd.poll_spec("vscode.command_status", cid,
                                                  time.time() if started is None else started)}}
    return osd.finished_receipt(cid, done.get("exit"), what)


def op_command_status(a):
    cid = osd._str_arg(a, "command_id")
    if cid.startswith("vsx:"):
        parts = cid.split(":")
        if len(parts) not in (3, 4):
            raise AppOpError("bad_argument", "bad command_id %r" % cid)
        pid, xid = parts[1], parts[2]
        shell_pid = int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else 0
        info = next((w for w in bridge_windows() if str(w["pid"]) == pid), None)
        if info is None:
            raise AppOpError("unavailable", "that VS Code window is gone")
        wait_s, last = osd.poll_wait(a)
        r = bridge_call(info, "execution", {"id": xid, "wait_ms": int(wait_s * 1000)}, timeout=wait_s + 5)
        if r.get("state") == "completed":
            return osd.finished_receipt(cid, r.get("exit_code"))
        if r.get("state") == "unknown":
            return {"state": "failed", "id": cid, "summary": "VS Code no longer knows that command."}
        ps = osd.program_state(shell_pid, osd._proc_tty(shell_pid)) if shell_pid else None
        if ps:
            return osd.program_receipt(cid, ps, a.get("since"))
        if last:
            return osd.still_running_receipt(cid, a.get("since"))
        return {"state": "running", "id": cid, "summary": "Still running."}
    return osd.op_command_status(a)


# --------------------------------------------------------------------------- locate
def _line_height_px(cfg):
    fs = float(cfg.get("font_size") or 14)
    lh = float(cfg.get("line_height") or 0)
    if lh <= 0:
        lh = round(1.35 * fs)  # VS Code on Linux: GOLDEN_LINE_HEIGHT_RATIO 1.35
    elif lh < 8:
        lh = round(lh * fs)
    zoom = 1.2 ** float(cfg.get("zoom_level") or 0)
    return lh * zoom, fs * zoom


def _editor_area(path):
    """Screen rect of the text area of the editor showing this file, and of its text input, from the
 accessibility tree: the editor's 'section' named after the file holds an 'entry' (the text input).
 The entry's name is the file's name in screen-reader mode, and a fixed notice otherwise (measured on
 VS Code 1.85.1 with editor.accessibilitySupport off: a 1 by 1 input at the cursor). Needs Chromium's
 renderer accessibility: ~/.vscode/argv.json "force-renderer-accessibility": true (docs: the owner bakes it)."""
    pyatspi = osd._atspi()
    if pyatspi is None:
        raise AppOpError("unavailable", "pyatspi is not importable")
    base = os.path.basename(path)

    def is_entry(n):
        return n.getRole() == pyatspi.ROLE_ENTRY and osd.atspi_showing(n)
    found = []
    for app, node in osd.atspi_walk(is_entry, app_filter=lambda nm: nm.lower() in ("code", "electron")
                                    or "visual studio code" in nm.lower()):
        par = node.parent
        for _ in range(4):
            if par is None:
                break
            if par.getRole() == pyatspi.ROLE_SECTION and par.name == base:
                found.append((0 if node.name == base else 1, osd.atspi_extents(par), osd.atspi_extents(node)))
                break
            par = par.parent
    if found:
        found.sort(key=lambda f: f[0])
        return found[0][1], found[0][2]
    raise AppOpError("not_visible", "no editor is showing %s" % base)


def _phase_refine(area, line_h, gutter_x1):
    """Optional: find the vertical offset of the text rows from the line-number gutter's pixels
 (VS Code may be scrolled by a fraction of a line). Returns an offset in px or 0."""
    try:
        from PIL import ImageGrab  # type: ignore
    except Exception:  # noqa: BLE001
        return 0.0
    x0, y0, w, h = area
    try:
        img = ImageGrab.grab(bbox=(x0, y0, max(x0 + 8, gutter_x1), y0 + min(h, int(line_h * 30))),
                             xdisplay=os.environ.get("DISPLAY", ":0")).convert("L")
    except Exception:  # noqa: BLE001
        return 0.0
    W, H = img.size
    px = img.load()
    bg = px[1, H - 1]
    prof = [sum(1 for x in range(W) if abs(px[x, y] - bg) > 40) for y in range(H)]
    if sum(prof) == 0:
        return 0.0
    best, best_off = -1.0, 0.0
    steps = max(1, int(line_h))
    for k in range(steps):
        off = k * line_h / steps
        score = 0.0
        y = off + line_h * 0.5
        while y < H:
            lo, hi = int(y - line_h * 0.25), int(y + line_h * 0.25)
            score += sum(prof[max(0, lo):min(H, hi + 1)])
            y += line_h
        if score > best:
            best, best_off = score, off
    # best_off is where text rows start modulo the line height. VS Code's visibleRanges list only lines
    # that are completely visible (measured: 1.142), so the first one starts in [0, line_h) below the top.
    return 0.0 if best_off > line_h - 1.0 else best_off


def op_locate(a):
    """anchor: {line: n, end_line?: m, file?: path} | {text: str, file?: path, occurrence?: first|last|<n>}
 | {explorer_item: name} | {tab: name} | {window: true}."""
    anchor = a.get("anchor") if isinstance(a.get("anchor"), dict) else a
    pyatspi = osd._atspi()
    if anchor.get("explorer_item") or anchor.get("tab"):
        if pyatspi is None:
            raise AppOpError("unavailable", "pyatspi is not importable")
        want = anchor.get("explorer_item") or anchor.get("tab")
        role = pyatspi.ROLE_TREE_ITEM if anchor.get("explorer_item") else pyatspi.ROLE_PAGE_TAB
        for app, node in osd.atspi_walk(lambda n: n.getRole() == role and n.name == want and osd.atspi_showing(n),
                                        app_filter=lambda nm: nm.lower() in ("code", "electron")):
            r = osd.atspi_extents(node)
            if r[2] > 0 and r[3] > 0:
                label = "%s %r" % ("explorer item" if anchor.get("explorer_item") else "tab", want)
                return osd.cover_check(osd.rect_reply(r, "atspi", label), owner_class="code.Code")
        raise AppOpError("not_visible", "%r is not showing in VS Code" % want)
    if anchor.get("window"):
        wins = [w for w in osd.x11_windows() if "visual studio code" in w["title"].lower()]
        if not wins:
            raise AppOpError("not_visible", "no VS Code window")
        w = wins[0]
        r = osd.window_rect(w["id"])
        if r is None:
            return osd.rect_reply([w["x"], w["y"], w["w"], w["h"]], "wmctrl", "VS Code window")
        return osd.cover_check(osd.rect_reply(r, "xwininfo", "VS Code window"), owner_wid=w["id"])
    if anchor.get("line") is None and not anchor.get("text"):
        raise AppOpError("bad_argument", "anchor needs line, text, explorer_item, tab or window")
    info = bridge_or_none()
    if info is None:
        raise AppOpError("unavailable", "locating a line needs the VS Code bridge")
    st = bridge_call(info, "state")
    path = osd.resolve_path(anchor["file"]) if anchor.get("file") else ((st.get("active") or {}).get("path"))
    eds = [e for e in (st.get("visible") or []) if e and e.get("path") == path]
    if not eds:
        raise AppOpError("not_visible", "%s is not showing in an editor" % (path or "no file"))
    ed = eds[0]
    col0 = col1 = None
    if anchor.get("text"):
        doc = bridge_call(info, "doc", {"path": path})
        spans = osd.find_text_spans(doc["text"], anchor["text"], anchor.get("occurrence", "first"))
        if not spans:
            raise AppOpError("not_found", "the text is not in %s" % os.path.basename(path))
        s, e = spans[0]
        l0, c0 = offset_to_pos(doc["text"], s)
        l1, c1 = offset_to_pos(doc["text"], e)
        line, end_line, col0, col1 = l0 + 1, l1 + 1, c0, c1 if l1 == l0 else None
    else:
        line = int(anchor["line"])
        end_line = int(anchor.get("end_line") or line)
    vis = ed.get("visible_ranges") or []
    if not vis or not any(r[0] <= line <= r[1] for r in vis):
        return {"visible": False, "reason": "off_screen", "rect": None, "visible_rect": None, "method": "bridge",
                "summary": "not_visible: line %d of %s is scrolled out of view." % (line, os.path.basename(path))}
    area, entry = _editor_area(path)
    line_h, font_px = _line_height_px(st.get("config") or {})
    char_w = 0.6 * font_px  # monospace advance of VS Code's default fonts
    rows = visible_rows(vis)
    cur_line, cur_col = (ed.get("cursor") or [None, None])[:2]
    method = "cursor"
    # VS Code keeps its text input on the cursor's line: that line's top on screen is exact
    tiny = entry[3] <= 2 and entry[2] <= 2  # VS Code's hidden 1 by 1 input, at the cursor's top left
    if (cur_line in rows and (abs(entry[3] - line_h) <= 3 or tiny)
            and area[1] - 2 <= entry[1] <= area[1] + area[3]):
        top = entry[1] + (rows[line] - rows[cur_line]) * line_h
        if entry[2] > 4 * char_w:  # screen-reader mode: the input spans the text from its left edge
            content_x = entry[0]
        else:
            content_x = entry[0] - (int(cur_col or 1) - 1) * char_w
        phase = 0.0
    else:  # the cursor is off screen: count rows from the first visible line, refine from the gutter's pixels
        method = "rows"
        digits = max(len(str(ed.get("line_count") or 1)), 5)
        content_x = area[0] + (18 + 10) * (font_px / 14.0) + digits * char_w
        phase = _phase_refine(area, line_h, content_x)
        top = area[1] + rows[line] * line_h + phase
    content_x = min(max(content_x, area[0]), area[0] + area[2] - 1)
    bottom = top + (rows.get(end_line, rows[line]) - rows[line] + 1) * line_h
    x0, x1 = content_x, area[0] + area[2]
    if col0 is not None:
        x0 = content_x + col0 * char_w
        if col1 is not None:
            x1 = content_x + max(col1, col0 + 1) * char_w
    rect = [int(round(x0)), int(round(top)), int(round(x1 - x0)), int(round(bottom - top))]
    rep = osd.rect_reply(rect, "bridge+atspi:" + method, "line %d of %s" % (line, os.path.basename(path)),
                         clip=area, aim=(0.08 if col0 is None else 0.5, 0.5))
    rep.update({"line_height": round(line_h, 2), "first_visible_line": vis[0][0], "phase_px": round(phase, 2)})
    return osd.cover_check(rep, owner_class="code.Code")


def visible_rows(ranges):
    """{line: row on screen, 0 = first visible line} for the editor's visible ranges (folds removed)."""
    rows, k = {}, 0
    for r0, r1 in ranges:
        for ln in range(int(r0), int(r1) + 1):
            if ln not in rows:
                rows[ln] = k
                k += 1
    return rows


# --------------------------------------------------------------------------- snapshot, probe, setup
def installed_extensions():
    p = os.path.join(EXT_DIR, "extensions.json")
    out = []
    try:
        with open(p) as f:
            for e in json.load(f):
                ident = (e.get("identifier") or {}).get("id")
                if ident:
                    out.append({"id": ident.lower(), "version": e.get("version")})
    except (OSError, ValueError):
        try:
            for d in sorted(os.listdir(EXT_DIR)):
                m = re.match(r"^(.+?\..+?)-(\d+\.\d+\.\d+.*)$", d)
                if m:
                    out.append({"id": m.group(1).lower(), "version": m.group(2)})
        except OSError:
            pass
    return out


def op_snapshot(a):
    """State for the checker and the state probe (never sent to the agent)."""
    out = {"settings": None, "keybindings": None, "extensions": installed_extensions()}
    for key, fn, empty in (("settings", "settings.json", {}), ("keybindings", "keybindings.json", [])):
        try:
            out[key] = load_jsonc(os.path.join(USER_DIR, fn), empty)
        except AppOpError as e:
            out[key] = {"_error": e.message}
    info = bridge_or_none()
    if info:
        try:
            st = bridge_call(info, "state")
            out["window"] = {k: st.get(k) for k in ("folders", "workspace_file", "dirty", "tabs", "terminals",
                                                     "active")}
            wf = st.get("workspace_file")
            if wf and os.path.exists(wf):
                out["workspace"] = load_jsonc(wf, {})
            for folder in st.get("folders") or []:
                fs = os.path.join(folder, ".vscode", "settings.json")
                if os.path.exists(fs):
                    out.setdefault("folder_settings", {})[folder] = load_jsonc(fs, {})
        except AppOpError as e:
            out["window"] = {"_error": e.message}
    else:
        out["window"] = _storage_last_window()
    if a.get("paths"):
        out["files"], out["files_truncated"] = osd.snapshot_tree(a["paths"])
    out["summary"] = "vscode snapshot: %d settings, %d keybindings, %d extensions." % (
        len(out["settings"] or {}), len(out["keybindings"] or []), len(out["extensions"]))
    return out


def op_properties(a):
    """The open folder and the active file: the folder(s) or workspace file open in VS Code, the active editor's
 full path, folder, line count and unsaved state, and the open tabs' file paths. Reads only (properties tool)."""
    st = {}
    info = bridge_or_none()
    if info:
        try:
            st = bridge_call(info, "state") or {}
        except AppOpError:
            st = {}
    folders = [f for f in (st.get("folders") or []) if isinstance(f, str) and f] or open_folders()
    parts = []
    wf = st.get("workspace_file")
    if wf:
        parts.append("workspace file %s" % wf)
    parts.append("open folder%s: %s" % ("s" if len(folders) > 1 else "", ", ".join(folders)) if folders
                 else "no folder is open")
    act = st.get("active")
    if act and act.get("path"):
        path = act["path"]
        bits = ["active file %s, in the folder %s" % (path, os.path.dirname(path))]
        if isinstance(act.get("line_count"), int):
            bits.append("%d lines" % act["line_count"])
        bits.append("unsaved changes" if act.get("dirty") else "no unsaved changes")
        parts.append(", ".join(bits[:1]) + "; " + "; ".join(bits[1:]))
    else:
        parts.append("no file is active in the editor")
    tabs = []
    for t in st.get("tabs") or []:
        name = t.get("path") or t.get("label")
        if name and name not in tabs:
            tabs.append(name)
    if tabs:
        parts.append("open tabs: " + ", ".join(tabs))
    return {"summary": "VS Code properties. " + "; ".join(parts) + "."}


def op_probe(a):
    info = None
    ping = None
    try:
        info = bridge_or_none()
        ping = bridge_call(info, "ping") if info else None
    except AppOpError:
        pass
    try:
        cli = code_cli()
    except AppOpError:
        cli = None
    return {"summary": "vscode backend %s; bridge %s." % (VERSION, "up" if ping else "down"),
            "version": VERSION, "code_cli": cli, "bridge": ping, "bridge_windows": len(bridge_windows()),
            "bridge_installed": any(e["id"] == BRIDGE_ID for e in installed_extensions()),
            "pyatspi": osd._atspi() is not None}


def op_setup_bridge(a):
    """Provisioning: package and install the bridge extension, turn on the editor's accessibility tree
 (accessibility, default true) and switch off VS Code's unplanned pop-ups (quiet, default true), then
 (optionally) wait for a running VS Code window to start the bridge. VS Code activates a newly installed
 extension without a reload; argv.json and update.mode take effect at its next start."""
    js = BRIDGE_JS.replace("__VERSION__", BRIDGE_VERSION)
    vsix = build_vsix(BRIDGE_PACKAGE, {"extension.js": js}, bridge_vsix_path())
    rc, out, err = run_code(["--install-extension", vsix, "--force"], timeout=float(a.get("timeout_s", 24)))
    if rc != 0:
        raise AppOpError("failed", "installing the bridge failed: %s" % (err or out).strip()[-300:])
    a11y = enable_accessibility_tree() if a.get("accessibility", True) else None
    quiet = quiet_user_settings() if a.get("quiet", True) else None
    up = None
    deadline = time.time() + float(a.get("wait_s", 0))
    while time.time() < deadline:
        up = bridge_or_none()
        if up:
            break
        time.sleep(0.5)
    return {"summary": "Installed the VS Code bridge%s." % ("; it is running" if up else ""),
            "vsix": vsix, "running": bool(up), "accessibility": a11y, "quiet": quiet}


# VS Code's own pop-ups that no scenario plans, measured on the VM's VS Code 1.85.1 (OSWorld's image, which
# reaches the internet): "Do you want to install the recommended 'Python' extension" in the corner as soon as a
# .py file is open, and the update check, which puts a badge on the Manage gear within a minute and can raise
# "There is an available update". Contract section 7: every addition to the screen is planned, so these are off.
# git.openRepositoryInParentFolders: VS Code 1.85 asks whether to open a repository found above a file opened on
# its own. Each key is written only when the user's settings do not set it already (a scenario or an OSWorld
# task that sets one keeps its value); OSWorld's VS Code checkers read settings.json by containment, so an extra
# key does not change a score. update.mode is read at VS Code's start, so provisioning runs before the window.
QUIET_SETTINGS = {
    "extensions.ignoreRecommendations": True,
    "update.mode": "none",
    "git.openRepositoryInParentFolders": "never",
}


def quiet_user_settings(keys=None):
    """Write QUIET_SETTINGS (or `keys`) into the user's settings.json where they are not set; safe to repeat."""
    settings = os.path.join(USER_DIR, "settings.json")
    data = load_jsonc(settings, {})
    added = {}
    for k, v in (keys or QUIET_SETTINGS).items():
        if k not in data:
            data[k] = v
            added[k] = v
    if added:
        write_json(settings, data)
    return {"settings": settings, "added": sorted(added), "kept": sorted(k for k in (keys or QUIET_SETTINGS)
                                                                         if k not in added)}


A11Y_SWITCH = "force-renderer-accessibility"


def enable_accessibility_tree():
    """What `locate` needs in the editor, measured on the VM's VS Code 1.85.1: Chromium builds the
 renderer's accessibility tree only with the switch force-renderer-accessibility, which VS Code reads
 from ~/.vscode/argv.json at start (Linux only). That switch alone puts the editor in screen-reader
 mode (a "Screen Reader Optimized" status item and a pop-up about the title bar), so the user setting
 editor.accessibilitySupport is set to off: the editor looks as usual and keeps its text input in the
 tree. Takes effect at VS Code's next start; safe to repeat."""
    path = os.path.join(os.path.dirname(EXT_DIR), "argv.json")
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    argv_changed = False
    try:
        current = json.loads(strip_jsonc(text)) if text.strip() else {}
    except ValueError:
        current = None
    if current is None or current.get(A11Y_SWITCH) is not True:
        if current is not None and text.strip() and "{" in text and A11Y_SWITCH not in text:
            i = text.index("{") + 1  # keep VS Code's comments and crash-reporter id
            text = text[:i] + '\n\t"%s": true,' % A11Y_SWITCH + text[i:]
            try:
                json.loads(strip_jsonc(text))
            except ValueError:
                text = None
        else:
            text = None
        if text is None:
            data = dict(current or {})
            data[A11Y_SWITCH] = True
            text = json.dumps(data, indent=4) + "\n"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        argv_changed = True
    settings = os.path.join(USER_DIR, "settings.json")
    data = load_jsonc(settings, {})
    settings_changed = data.get("editor.accessibilitySupport") != "off"
    if settings_changed:
        data["editor.accessibilitySupport"] = "off"
        write_json(settings, data)
    return {"argv_json": path, "argv_changed": argv_changed, "settings_changed": settings_changed}


FOCUS_TRIES = 3


def _ancestors(pid, depth=6):
    out = []
    for _ in range(depth):
        st = osd._proc_stat(pid)
        if not st or not st.get("ppid") or st["ppid"] <= 1:
            break
        pid = st["ppid"]
        out.append(pid)
    return out


def bridge_of_window_pid(xpid):
    """The bridge of the VS Code window whose X window belongs to process xpid (_NET_WM_PID, VS Code's main
 process). The bridge runs in the window's extension host, a child of that process; with a single bridge,
 that one."""
    wins = bridge_windows()
    for w in wins:
        if xpid and (int(w.get("pid") or 0) == xpid or xpid in _ancestors(int(w.get("pid") or 0))):
            return w
    return wins[0] if len(wins) == 1 else None


def ensure_focused(win_id=None, tries=FOCUS_TRIES):
    """Make VS Code know it is the focused window when it is the active X window.

 Measured on the VM (VS Code 1.85.1, Electron 25, GNOME Shell 42.9): when xdotool or wmctrl activates VS Code's
 window, VS Code misses the focus event in about 1 to 4 of 10 switches (the window is active for X and in front,
 but window.state.focused stays false, however long one waits). VS Code then behaves as a window in the
 background: the git extension stops refreshing, so a file committed from the terminal keeps its "M" and the
 branch its "*" on screen. A second activation does not help, nor does `code FOLDER`; moving the input focus to
 another window without raising it (XSetInputFocus) and activating VS Code again did, 5 of 5 times.
 Returns {"focused": bool, "fixed": tries used,...}; does nothing when VS Code is not the active window."""
    env = osd.desktop_env()
    rc, act, _ = osd.sh(["xdotool", "getactivewindow"], timeout=3, env=env)
    try:
        active = int(act.strip())
    except ValueError:
        return {"focused": None, "reason": "no active window"}
    if win_id is not None and int(str(win_id), 0) != active:
        return {"focused": None, "reason": "not the active window"}
    wins = osd.x11_windows()
    me = next((w for w in wins if int(w["id"], 16) == active), None)
    if not me or "code" not in me["wm_class"].lower():
        return {"focused": None, "reason": "the active window is not VS Code"}
    info = bridge_of_window_pid(me["pid"])
    if info is None:
        return {"focused": None, "reason": "no bridge in that window"}

    def focused():
        try:
            return bool(bridge_call(info, "state", timeout=4).get("focused"))
        except AppOpError:
            return None
    if focused() is not False:
        return {"focused": True, "fixed": 0}
    other = next((w for w in wins if int(w["id"], 16) != active and w["desktop"] >= -1
                  and "code" not in w["wm_class"].lower()), None)
    if other is None:
        return {"focused": False, "reason": "no other window to move the focus to"}
    for i in range(1, tries + 1):
        osd.sh(["xdotool", "windowfocus", "--sync", str(int(other["id"], 16))], timeout=5, env=env)
        time.sleep(0.2)
        osd.sh(["xdotool", "windowactivate", "--sync", str(active)], timeout=5, env=env)
        time.sleep(0.4)
        if focused():
            return {"focused": True, "fixed": i}
    return {"focused": False, "fixed": tries}


def op_ensure_focused(a):
    """Internal: after activating a VS Code
 window, make sure VS Code itself knows it has the focus (see ensure_focused)."""
    r = ensure_focused(a.get("window_id"), int(a.get("tries", FOCUS_TRIES)))
    state = {True: "VS Code has the focus", False: "VS Code still thinks it is in the background",
             None: "nothing to do"}[r.get("focused")]
    return dict(r, summary="%s%s." % (state, " (fixed after %d tries)" % r["fixed"] if r.get("fixed") else ""))


osd.FOCUS_FIXERS["code.Code"] = lambda wid: ensure_focused(wid)


def op_admin_command(a):
    """Run a VS Code command id through the bridge (setup and tests only, never an agent tool)."""
    info = bridge_or_none()
    if info is None:
        raise AppOpError("unavailable", "the VS Code bridge is not running")
    return {"summary": "Ran %s." % a.get("id"), "result": bridge_call(info, "command", {"id": osd._str_arg(a, "id"),
                                                                                        "args": a.get("args") or []})}


# --------------------------------------------------------------------------- registry and stand-alone runner
OPS = {
    "vscode.open": op_open,
    "vscode.edit_file": op_edit_file,
    "vscode.create_file": op_create_file,
    "vscode.rename_file": op_rename_file,
    "vscode.set_setting": op_set_setting,
    "vscode.set_keybinding": op_set_keybinding,
    "vscode.install_extension": op_install_extension,
    "vscode.run_in_terminal": op_run_in_terminal,
    "vscode.locate": op_locate,
    "vscode.snapshot": op_snapshot,
    "vscode.probe": op_probe,
    "vscode.properties": op_properties,
    "vscode.setup_bridge": op_setup_bridge,
    "vscode.command_status": op_command_status,
    "vscode.admin_command": op_admin_command,
    "vscode.ensure_focused": op_ensure_focused,
}
MUTATING = {"vscode.open", "vscode.edit_file", "vscode.create_file", "vscode.rename_file", "vscode.set_setting",
            "vscode.set_keybinding", "vscode.install_extension", "vscode.run_in_terminal", "vscode.setup_bridge",
            "vscode.admin_command", "vscode.ensure_focused"}
READ_ONLY = {"vscode.locate", "vscode.snapshot", "vscode.probe", "vscode.command_status",
             "vscode.properties"}
AGENT_TOOLS = {"vscode_open": "vscode.open", "vscode_edit_file": "vscode.edit_file",
               "vscode_create_file": "vscode.create_file", "vscode_rename_file": "vscode.rename_file",
               "vscode_set_setting": "vscode.set_setting", "vscode_set_keybinding": "vscode.set_keybinding",
               "vscode_install_extension": "vscode.install_extension",
               "vscode_run_in_terminal": "vscode.run_in_terminal",
               "vscode_properties": "vscode.properties"}


# op: (class, required args, optional args, internal, long_running), for core.op
SPECS = {
    "vscode.open": ("mutating", ["path"], ["how", "line", "column", "wait_s"], False, False),
    "vscode.edit_file": ("mutating", ["path", "action"], ["find", "replace_with", "all_occurrences", "start_line",
                                                          "end_line", "after_line", "text"], False, False),
    "vscode.create_file": ("mutating", ["path"], ["text", "overwrite"], False, False),
    "vscode.rename_file": ("mutating", ["path", "new_name"], [], False, False),
    "vscode.set_setting": ("mutating", ["key"], ["value", "scope", "remove", "folder"], False, False),
    "vscode.set_keybinding": ("mutating", ["key", "command"], ["action", "when"], False, False),
    "vscode.install_extension": ("mutating", ["vsix_path"], ["timeout_s"], False, False),
    "vscode.run_in_terminal": ("mutating", ["command"], ["new_terminal", "wait_s"], False, True),
    "vscode.locate": ("read", ["anchor"], [], True, False),
    "vscode.snapshot": ("read", [], ["paths"], True, False),
    "vscode.probe": ("read", [], [], True, False),
    "vscode.properties": ("read", [], [], False, False),
    "vscode.setup_bridge": ("mutating", [], ["timeout_s", "wait_s", "accessibility", "quiet"], True, False),
    "vscode.command_status": ("read", ["command_id"], ["wait_s", "since"], True, False),
    "vscode.admin_command": ("mutating", ["id"], ["args"], True, False),
    "vscode.ensure_focused": ("view", [], ["window_id", "tries"], True, False),
}


def register(table):
    """Add this module's ops to a plain op table (tests and the stand-alone runner)."""
    table.update(OPS)
    return table


osd.register_with_core(SPECS, OPS)


def run(request):
    """Stand-alone runner (tests and debugging without core.py): JSON or dict in, JSON string out."""
    t0 = time.time()
    try:
        req = json.loads(request) if isinstance(request, str) else dict(request)
        op = req.get("op")
        if op not in OPS:
            raise AppOpError("bad_argument", "unknown op %r" % op)
        receipt = OPS[op](dict(req.get("args") or {}))
        out = {"status": "running" if receipt.get("state") == "running" else "ok", "receipt": receipt, "error": None}
    except AppOpError as e:
        out = {"status": "error", "receipt": None,
               "error": {"code": e.code, "reason": e.reason, "message": e.message}, "effect": e.effect}
        if e.extra.get("detail") is not None:
            out["error_detail"] = e.extra["detail"]  # for the records, never the agent
    except Exception as e:  # noqa: BLE001
        out = {"status": "error", "receipt": None,
               "error": {"code": "internal", "reason": "internal", "message": "%s: %s" % (type(e).__name__, e)}}
    if out.get("receipt") and "_detail" in out["receipt"]:
        out["detail"] = out["receipt"].pop("_detail")
    out["ms"] = int((time.time() - t0) * 1000)
    return json.dumps(out, ensure_ascii=True, default=str)


if __name__ == "__main__":
    payload = sys.stdin.read() if len(sys.argv) > 1 and sys.argv[1] == "-" else (sys.argv[1] if len(sys.argv) > 1 else "")
    res = run(payload)
    print(res)
    sys.exit(0 if json.loads(res)["status"] != "error" else 1)
