# hover, scrub and keyboard control for the call pages' timelines, and a copyable transcript rail
"""Shared timeline helpers for the call pages.

``CSS`` and ``JS`` go into the page before its own script. The page script then calls

 TLUX.attach({dur, getT, seek, video, who, targets}) # who(t, tol) -> [{k, name, text}]
 TLUX.copyText(text, button) # clipboard, with the button saying "Copied"
 TLUX.line(t, speaker, text) # "[m:ss] Speaker: text"

Each target (the "Both voices" strip, the "Timeline" lanes) gets: a guide line with the time under the pointer and a
tooltip saying who is speaking there; click to seek; press and drag to scrub (the video, so its sound, follows, and a
playing video resumes after); left and right arrows nudge 1 s (5 s with shift) when it has focus. Works with mouse,
pen and touch (a vertical swipe still scrolls the page). Nothing here turns off text selection.
"""

CSS = r"""
.tracks,.wavewrap{user-select:auto;-webkit-user-select:auto;touch-action:pan-y}
.scrub{position:relative;cursor:crosshair}
.scrub:focus-visible{outline:2px solid var(--accent);outline-offset:3px;border-radius:4px}
.hguide{position:absolute;top:0;bottom:0;width:0;border-left:1px dashed var(--text);opacity:.8;pointer-events:none;z-index:6;display:none}
.tracks .hguide{bottom:22px}
.hguide.on{display:block}
.hguide .hgt{position:absolute;top:0;left:4px;font-size:10.5px;font-weight:700;background:var(--surface);color:var(--text);padding:0 4px;border-radius:4px;border:1px solid var(--line);white-space:nowrap;font-variant-numeric:tabular-nums}
.hguide.flip .hgt{left:auto;right:4px}
.htip{position:fixed;z-index:60;pointer-events:none;max-width:min(330px,calc(100vw - 16px));background:var(--surface);color:var(--text);border:1px solid var(--line);border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.18);padding:6px 9px;font-size:12px;line-height:1.35;display:none}
.htip.on{display:block}
.htip .tt{font-weight:700;font-variant-numeric:tabular-nums;margin-bottom:2px}
.htip .r{display:flex;gap:6px;align-items:baseline;margin-top:2px}
.htip .r i{width:8px;height:8px;border-radius:50%;flex:none;display:inline-block}
.htip .r span{min-width:0}
.htip .q{display:block;color:var(--muted);font-size:11.5px}
.trhead{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:0 16px}
.trhead h2{padding:0 !important;margin-bottom:6px}
.rail .trhead + .sub{margin-top:2px}
button.cpall{all:unset;box-sizing:border-box;cursor:pointer;font-size:12px;font-weight:600;color:var(--accent);border:1px solid var(--line);border-radius:7px;padding:3px 9px;white-space:nowrap}
button.cpall:hover{background:var(--surface-2)} button.cpall:focus-visible{outline:2px solid var(--accent)}
button.cpall.ok{color:var(--ok);border-color:var(--ok)}
#tr li.trl{list-style:none;margin:2px 0;padding:7px 10px;border-radius:8px;border-left:3px solid transparent;user-select:text;-webkit-user-select:text}
#tr li.trl.sys{padding:4px 10px}
#tr li.trl.cur{background:var(--surface-2)}
#tr li.trl.cur.user{border-left-color:var(--user);background:var(--user-soft)}
#tr li.trl.cur.agent{border-left-color:var(--agent);background:var(--agent-soft)}
#tr li.trl.cur.sys{border-left-color:var(--tool)}
#tr li.trl .who{display:flex;align-items:center;flex-wrap:wrap;gap:4px 7px}
#tr li.trl .txt{user-select:text;-webkit-user-select:text;cursor:text}
#tr li.trl.sys .txt{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 6px}
#tr button.seekbtn{all:unset;box-sizing:border-box;display:inline-flex;align-items:center;gap:3px;cursor:pointer;color:var(--accent);font-size:11.5px;font-weight:600;font-variant-numeric:tabular-nums;padding:0 6px;border:1px solid var(--line);border-radius:6px;line-height:1.5;white-space:nowrap}
#tr button.seekbtn:hover{background:var(--surface-2)}
#tr button.seekbtn .pi{font-size:8px}
#tr button.cp{all:unset;box-sizing:border-box;cursor:pointer;font-size:11px;color:var(--muted);padding:0 7px;border:1px solid var(--line);border-radius:6px;line-height:1.5;margin-left:auto;white-space:nowrap;opacity:.6}
#tr li.trl:hover button.cp,#tr button.cp:focus-visible,#tr button.cp.ok{opacity:1}
#tr button.cp:hover{background:var(--surface-2)}
#tr button.cp.ok{color:var(--ok);border-color:var(--ok)}
#tr button.seekbtn:focus-visible,#tr button.cp:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
"""

JS = r"""
(function(){
const fmt = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = Math.floor(t % 60); return m + ':' + String(s).padStart(2, '0'); };
const fmt1 = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = t - 60 * m; return m + ':' + (s < 10 ? '0' : '') + s.toFixed(1); };
const COL = {user: 'var(--user)', agent: 'var(--agent)', tool: 'var(--tool)', home: '#f6c445', wrong: 'var(--bad)', point: 'var(--user)', none: 'var(--muted)'};
let tip = null;
function tipEl(){ if (!tip) { tip = document.createElement('div'); tip.className = 'htip'; tip.setAttribute('role', 'tooltip'); tip.id = 'htip'; document.body.appendChild(tip); } return tip; }
function done(btn, ok){
  if (!btn) return; if (!btn.dataset.label) btn.dataset.label = btn.textContent;
  btn.textContent = ok ? 'Copied' : 'Copy failed'; btn.classList.toggle('ok', ok); clearTimeout(btn._t);
  btn._t = setTimeout(() => { btn.textContent = btn.dataset.label; btn.classList.remove('ok'); }, 1600);
}
function copyText(text, btn){
  TLUX.lastCopied = text;
  const fallback = () => { const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.top = '-1000px'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select(); let ok = false; try { ok = document.execCommand('copy'); } catch (e) {} ta.remove(); done(btn, ok); };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(() => done(btn, true), fallback); else fallback();
}
function line(t, who, text){ return '[' + fmt(t) + '] ' + who + ': ' + String(text || '').replace(/\s+/g, ' ').trim(); }
function attach(o){
  const dur = o.dur, video = o.video;
  const targets = (o.targets || []).filter(Boolean);
  let dragging = null, wasPlaying = false, want = null, rafSeek = null, hideT = null;
  const tAt = (el, x) => { const r = el.getBoundingClientRect(); return Math.min(Math.max(0, (x - r.left) / Math.max(1, r.width)), 1) * dur; };
  function applySeek(){ rafSeek = null; if (want != null) { o.seek(want); } }
  function scrub(t){ want = t; if (!rafSeek) rafSeek = requestAnimationFrame(applySeek); }
  function fill(t, el){
    const tp = tipEl(); tp.textContent = '';
    const head = document.createElement('div'); head.className = 'tt'; head.textContent = fmt1(t); tp.appendChild(head);
    const w = el.getBoundingClientRect().width || 1; const tol = 6 / w * dur;
    let rows = []; try { rows = o.who(t, tol) || []; } catch (e) { rows = []; }
    if (!rows.length) rows = [{k: 'none', name: 'Nobody speaking'}];
    rows.slice(0, 5).forEach(r => { const d = document.createElement('div'); d.className = 'r'; const i = document.createElement('i'); i.style.background = COL[r.k] || COL.none; d.appendChild(i);
      const s = document.createElement('span'); s.textContent = r.name; if (r.text) { const q = document.createElement('span'); q.className = 'q';
        const tx = String(r.text).replace(/\s+/g, ' ').trim(); q.textContent = '“' + (tx.length > 90 ? tx.slice(0, 88).replace(/\s+\S*$/, '') + '…' : tx) + '”'; s.appendChild(q); }
      d.appendChild(s); tp.appendChild(d); });
    return tp;
  }
  function show(el, t, cx, cy){
    clearTimeout(hideT);
    targets.forEach(x => { if (x !== el) x._g.classList.remove('on'); });
    const g = el._g, r = el.getBoundingClientRect(), x = (Math.min(Math.max(t, 0), dur) / dur) * r.width;
    g.style.left = x + 'px'; g.classList.add('on'); g.classList.toggle('flip', x > r.width - 60); g.firstChild.textContent = fmt1(t);
    const tp = fill(t, el); tp.classList.add('on');
    const tw = tp.offsetWidth, th = tp.offsetHeight, vw = document.documentElement.clientWidth;
    const px = cx != null ? cx : r.left + x, py = cy != null ? cy : r.top;
    let left = Math.min(Math.max(8, px - tw / 2), vw - tw - 8), top = py - th - 14;
    if (top < 6) top = Math.min(window.innerHeight - th - 6, py + 22);
    tp.style.left = left + 'px'; tp.style.top = top + 'px';
    el.setAttribute('aria-valuetext', fmt(t));
  }
  function hide(el, later){
    clearTimeout(hideT);
    const go = () => { if (dragging) return; targets.forEach(x => x._g.classList.remove('on')); if (tip) tip.classList.remove('on'); };
    if (later) hideT = setTimeout(go, later); else go();
  }
  targets.forEach(el => {
    el.classList.add('scrub');
    const g = document.createElement('div'); g.className = 'hguide'; g.setAttribute('aria-hidden', 'true'); const lab = document.createElement('span'); lab.className = 'hgt'; g.appendChild(lab); el.appendChild(g); el._g = g;
    el.tabIndex = 0; el.setAttribute('role', 'slider'); el.setAttribute('aria-valuemin', '0'); el.setAttribute('aria-valuemax', String(Math.round(dur)));
    if (!el.getAttribute('aria-label')) el.setAttribute('aria-label', 'Call position: hover to see who speaks, click or drag to move, arrow keys for 1 second');
    el.addEventListener('selectstart', e => e.preventDefault());
    el.addEventListener('pointermove', e => { const t = tAt(el, e.clientX); if (dragging === el) scrub(t); if (e.pointerType === 'mouse' || e.pointerType === 'pen' || dragging === el) show(el, t, e.clientX, e.clientY); });
    el.addEventListener('pointerleave', e => { if (dragging !== el) hide(el); });
    el.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      dragging = el; wasPlaying = !!(video && !video.paused && !video.ended); if (wasPlaying) video.pause();
      try { el.setPointerCapture(e.pointerId); } catch (err) {}
      const t = tAt(el, e.clientX); want = t; o.seek(t); show(el, t, e.clientX, e.clientY);
      if (e.pointerType === 'mouse') e.preventDefault();
    });
    const end = e => { if (dragging !== el) return; dragging = null; if (want != null) o.seek(want); if (rafSeek) { cancelAnimationFrame(rafSeek); rafSeek = null; }
      if (wasPlaying && video) video.play().catch(() => {}); wasPlaying = false; if (e.pointerType !== 'mouse') hide(el, 1400); };
    el.addEventListener('pointerup', end); el.addEventListener('pointercancel', end);
    el.addEventListener('keydown', e => {
      let t = o.getT(); const k = e.key;
      if (k === 'ArrowLeft' || k === 'ArrowRight') t += (k === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 5 : 1);
      else if (k === 'Home') t = 0; else if (k === 'End') t = dur;
      else return;
      e.preventDefault(); t = Math.min(Math.max(0, t), dur); o.seek(t); show(el, t, null, null); hide(el, 1400);
    });
    el.addEventListener('blur', () => hide(el));
  });
  const sync = () => { const t = o.getT(); targets.forEach(el => { el.setAttribute('aria-valuenow', t.toFixed(1)); if (!el._g.classList.contains('on')) el.setAttribute('aria-valuetext', fmt(t)); }); };
  if (video) ['timeupdate', 'seeked'].forEach(ev => video.addEventListener(ev, sync));
  sync();
}
window.TLUX = {attach, copyText, line, fmt, fmt1, lastCopied: null};
})();
"""
