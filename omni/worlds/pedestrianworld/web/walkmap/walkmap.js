/* Pedestrian world walk map (web/walkmap/README.md).
 *
 * In plain words: a clean street map of Midtown with the buildings standing up a little, the walker gliding along
 * the route it really walked, and the conversation shown on the map as it happens, all on one clock with the call's
 * videos. Like a flight tracker for a phone call: the little plane is the walker, and the cockpit voice recorder
 * plays alongside.
 *
 * Embed: one script tag, one call.
 *   <script src=".../walkmap/lib/walkmap.js"></script>
 *   PedWalkMap.mount(document.getElementById('map'), { call: 'walkmap_call.json', clock: videoElement });
 *   PedWalkMap.mount(el, { task: 'task_ped_e01.json' });   // a task's planned legs
 * The stylesheet and the map base (walkmap.css, base.json) are loaded from the script's own folder.
 *
 * Approach credit: the DuplexWorld walk map renderer (walkmap.js, "nyc_geo walk map renderer", DEMO fork), the
 * team's own published code at https://duplexworld.github.io/walkmap.js. Taken from it: the warm light map tokens,
 * height-ramped roofs with a soft ground shadow, the greedy screen-space label solver with repeat spacing, a walker
 * that glides with a growing trail, the field-of-view building highlight, the follow camera with a dead zone, and
 * the two-lane speech activity timeline on the call clock. Rewritten for real footprints , an oblique
 * extrusion by height, and a call record instead of a grid walk. and CREDITS.md record it.
 */
(function () {
  "use strict";
  const SCRIPT = document.currentScript && document.currentScript.src;
  const LIB = SCRIPT ? SCRIPT.replace(/[^/]*$/, "") : "";
  const NS = "http://www.w3.org/2000/svg";
  const GRID_DEG = 29;
  const LEG = ["#4f7cac", "#5e9a6e", "#c58f2e", "#8a6fae", "#b5654f"];
  const NEUTRAL = "#5d6470";
  const WALKER = "#2f6fd0";
  const AGENT = "#6d3fc0";
  const BAD = "#d33a3a";

  const PAL = {
    light: {
      ground: "#ece7dc", pave: "#f5f2eb", road: "#ffffff", casing: "#dcd3c1", cross: "#e2dbcc", median: "#dde5d2",
      park: "#d3e3c3", parkLine: "#bed3a9", plaza: "#ede7d9", pedplaza: "#ebe4d4", tree: "#b9d19f",
      roofLo: [226, 217, 199], roofHi: [243, 238, 228], wallL: "#d9ccb4", wallM: "#cdbfa5", wallD: "#c1b296",
      roofLine: "#faf7f0", shadow: "#7d6f57", lit: "#f5e6bf", label: "#252b33", labelDim: "#6b7480",
      roadText: "#8b9099", halo: "#fffdf8", parkText: "#5c7a4b", wash: "#ece7dc", zone: "#7a5cc0",
    },
    dark: {
      ground: "#151a21", pave: "#1b2129", road: "#2b333f", casing: "#10141a", cross: "#3a4451", median: "#1f2b22",
      park: "#1c3123", parkLine: "#284a31", plaza: "#1e242d", pedplaza: "#201f2c", tree: "#244029",
      roofLo: [40, 50, 64], roofHi: [66, 80, 99], wallL: "#232c38", wallM: "#1c242e", wallD: "#151b23",
      roofLine: "#11161c", shadow: "#000000", lit: "#57708c", label: "#d8e0ea", labelDim: "#94a1b2",
      roadText: "#8190a3", halo: "#0e1218", parkText: "#8fbf88", wash: "#151a21", zone: "#b48cff",
    },
  };

  /* ==== helpers ==== */
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const mmss = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = Math.floor(t % 60);
    return `${m}:${String(s).padStart(2, "0")}`; };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    if (attrs) for (const k in attrs) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function ensureCss() {
    if (document.querySelector("link[data-pwm-css]")) return;
    const l = document.createElement("link");
    l.rel = "stylesheet"; l.href = LIB + "walkmap.css"; l.setAttribute("data-pwm-css", "1");
    document.head.appendChild(l);
  }
  async function getJson(src) {
    if (src && typeof src === "object") return src;
    const r = await fetch(src);
    if (!r.ok) throw new Error(`walk map: ${src}: HTTP ${r.status}`);
    return r.json();
  }
  const mcv = document.createElement("canvas").getContext("2d");
  const mcache = new Map();
  function measure(txt, font, ls) {
    const k = font + "|" + txt + "|" + (ls || 0);
    if (mcache.has(k)) return mcache.get(k);
    mcv.font = font;
    const w = mcv.measureText(txt).width + (ls || 0) * txt.length;
    mcache.set(k, w); return w;
  }
  function mix(a, b, t) { return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",")})`; }
  function hexMix(hex, base, t) {
    const h = (x) => [1, 3, 5].map((i) => parseInt(x.slice(i, i + 2), 16));
    return mix(h(hex), Array.isArray(base) ? base : h(base), t);
  }
  /* the lift of a building's roof above its footprint, in map metres: slight, and compressed for towers so a
     300 m tower leans about 24 m, not 300 */
  const lift = (h) => (h <= 40 ? 0.12 * h : Math.min(14, 4.8 + 0.04 * (h - 40)));
  function chaikin(pts, n) {
    let p = pts;
    for (let k = 0; k < n; k++) {
      if (p.length < 3) return p;
      const q = [p[0]];
      for (let i = 0; i < p.length - 1; i++) {
        const a = p[i], b = p[i + 1];
        q.push([a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25]);
        q.push([a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75]);
      }
      q.push(p[p.length - 1]); p = q;
    }
    return p;
  }
  function dedupe(pts, eps) {
    const out = [];
    for (const p of pts) { const q = out[out.length - 1]; if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > eps) out.push(p); }
    return out;
  }
  function rdpKeep(P, tol) {           // Douglas-Peucker over [x,y] points; returns a keep mask
    const keep = new Uint8Array(P.length); if (!P.length) return keep;
    keep[0] = keep[P.length - 1] = 1;
    const st = [[0, P.length - 1]];
    while (st.length) {
      const [a, b] = st.pop(); let md = -1, mi = -1;
      const ax = P[a][0], ay = P[a][1], dx = P[b][0] - ax, dy = P[b][1] - ay, L = Math.hypot(dx, dy) || 1e-9;
      for (let i = a + 1; i < b; i++) {
        const d = Math.abs((P[i][0] - ax) * dy - (P[i][1] - ay) * dx) / L;
        if (d > md) { md = d; mi = i; }
      }
      if (md > tol) { keep[mi] = 1; st.push([a, mi], [mi, b]); }
    }
    return keep;
  }
  const pathOf = (pts) => pts.length ? "M" + pts.map((p) => p[0].toFixed(2) + " " + p[1].toFixed(2)).join("L") : "";
  const ringPath = (pts) => pathOf(pts) + "Z";
  function offsetLine(P, off) {      // a polyline shifted sideways (right of travel) by off map units
    if (!off || P.length < 2) return P;
    return P.map((p, i) => {
      const a = P[Math.max(0, i - 1)], b = P[Math.min(P.length - 1, i + 1)];
      const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1;
      return [p[0] - (dy / L) * off, p[1] + (dx / L) * off];
    });
  }
  function pairs(flat) { const o = []; for (let i = 0; i + 1 < flat.length; i += 2) o.push([flat[i], flat[i + 1]]); return o; }
  const streetText = (n) => String(n || "").toUpperCase().replace(/ STREET$/, " ST").replace(/ AVENUE$/, " AVE");
  const isAvenue = (n) => /\b(ave|avenue|broadway|park ave|vanderbilt)\b/i.test(n || "");

  const ICON = {   // 16 x 16 glyphs, white on the plate
    pharmacy: { f: "M6.4 2h3.2v4.4H14v3.2H9.6V14H6.4V9.6H2V6.4h4.4z" },
    bank: { f: "M8 1.3 1.3 5h13.4zM2.4 6h11.2v1.2H2.4zM3.3 8.1h1.8v4.2H3.3zM7.1 8.1h1.8v4.2H7.1zM10.9 8.1h1.8v4.2h-1.8zM1.8 13.1h12.4v1.6H1.8z" },
    cafe: { f: "M2 4.2h9.2v4.6a3.6 3.6 0 0 1-3.6 3.6H5.6A3.6 3.6 0 0 1 2 8.8zM1.6 13.4h10v1.3h-10z", s: "M11.2 5.6h.9a1.9 1.9 0 0 1 0 3.8h-.9" },
    clinic: { f: "M3 2.5h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1zM6.8 4.8v2.4H4.4v2.4h2.4v2.4h2.4V9.6h2.4V7.2H9.2V4.8z" },
    deli: { s: "M4.5 2v12M3 2v3.5a1.5 1.5 0 0 0 3 0V2M11 14V2c-1.8 1-2.6 3-2.6 5.2 0 1.2.8 1.8 2.6 1.8" },
    hotel: { f: "M1.5 3.5h1.6v6h11.4v3.8h-1.6v-1.7H3.1v1.7H1.5zM7 6h6.2a1.3 1.3 0 0 1 1.3 1.3v1.4H7z", s: "M4.6 7.3a1 1 0 1 0 .01 0" },
    place: { f: "M8 2a4 4 0 0 1 4 4c0 3-4 8-4 8S4 9 4 6a4 4 0 0 1 4-4z" },
  };
  const MARK = {   // event glyphs, 16 x 16, stroked
    flag: "M4.5 2.5v11M4.5 3h7l-1.8 2.6 1.8 2.6h-7",
    check: "M3.5 8.4l3 3 6-6.6",
    cross: "M4.5 4.5l7 7M11.5 4.5l-7 7",
    tool: "M8 3.2 12.8 8 8 12.8 3.2 8z",
    mail: "M2.6 4.6h10.8v7H2.6zM2.6 4.8 8 9l5.4-4.2",
    card: "M3 3.5h10v9H3zM5 6.3h6M5 8.6h4",
    ear: "M5 6.2v3.6M8 4.2v7.6M11 6.2v3.6",
    talk: "M3 3.8h10v6.4H7.4L4.6 12.6v-2.4H3z",
    cross2: "M3 5.5h10M3 10.5h10M5.5 3v10M10.5 3v10",
  };

  /* ================================================================== mount */
  async function mount(host, opts) {
    if (typeof host === "string") host = document.querySelector(host);
    if (!host) throw new Error("walk map: no host element");
    opts = Object.assign({ height: null, rail: true, lanes: true, follow: true, theme: "light",
      rotate: "grid", speed: 1, autoplay: false, loop: null, minSpan: 380, base: LIB + "base.json" }, opts || {});
    ensureCss();
    host.classList.add("pwm-host");
    host.innerHTML = `<div class="pwm-loading">Loading the walk map</div>`;
    const [BASE, CALL, TASKJ] = await Promise.all([getJson(opts.base),
      opts.call ? getJson(opts.call) : null, opts.task ? getJson(opts.task) : null]);
    const W = new WalkMap(host, BASE, CALL, TASKJ, opts);
    return W.api();
  }

  /* ================================================================== the map */
  class WalkMap {
    constructor(host, base, call, task, opts) {
      this.host = host; this.B = base; this.opts = opts;
      this.mode = call ? "call" : "planned";
      this.task = (call && call.task) || task || null;
      this.R = call || synthFromTask(this.task);
      this.theme = opts.theme === "auto"
        ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : (opts.theme || "light");
      this.rot = opts.rotate === "north" ? 0 : -GRID_DEG;
      this.view = Object.assign({ zones: true, base_places: true, legs_label: null, ui: null }, (this.R && this.R.view) || {}, opts.view || {});
      this.show = { planned: true, walked: true, directions: this.mode === "call", events: true, speech: true,
        labels: true, three: true, zones: this.view.zones !== false, fov: true };
      this.T = 0; this.playing = false; this.speed = opts.speed || 1;
      this.loop = opts.loop == null ? this.mode === "planned" : !!opts.loop;
      this.follow = opts.follow !== false;
      this.listeners = { time: [], play: [], pause: [] };
      this.clock = opts.clock || null;
      this.videos = (opts.videos || []).filter(Boolean);
      if (this.clock && !this.videos.includes(this.clock)) this.videos.unshift(this.clock);
      this.DUR = this.duration();
      this.CX = 0; this.CY = 0; this.MPP = 1;
      this.build();
      this.prepare();
      this.legend();
      this.renderBase();
      this.fitAll(0);
      this.layoutLabels();
      this.drawTimeline();
      this.buildRail();
      this.bindVideos();
      this.seek(0);
      this.raf = requestAnimationFrame(this.frame.bind(this));
      if (opts.autoplay) this.play();
    }

    api() {
      const self = this;
      return {
        seek: (t) => self.seek(t), play: () => self.play(), pause: () => self.pause(),
        time: () => self.T, duration: () => self.DUR, playing: () => self.playing,
        on: (ev, fn) => { (self.listeners[ev] = self.listeners[ev] || []).push(fn); },
        setSpeed: (s) => self.setSpeed(s), fit: () => self.fitAll(400),
        layer: (k, v) => { self.show[k] = v; self.syncLayers(); },
        destroy: () => self.destroy(), el: self.root, _map: self,
      };
    }
    emit(ev, v) { for (const f of this.listeners[ev] || []) try { f(v); } catch (e) { console.error(e); } }

    duration() {
      const R = this.R; let d = 0;
      if (R.meta && R.meta.end_t) d = R.meta.end_t;
      if (R.track && R.track.length) d = Math.max(d, R.track[R.track.length - 1][0]);
      for (const u of R.utterances || []) d = Math.max(d, u.t1 || 0);
      return d || 1;
    }

    /* ==== DOM ==== */
    build() {
      const o = this.opts, call = this.mode === "call";
      const title = call ? (this.R.meta && this.R.meta.name) : (this.task && this.task.id);
      this.host.innerHTML = `
<div class="pwm-root pwm-${this.theme}${call ? " pwm-call" : " pwm-planned"}${this.view.ui === "dark" ? " pwm-uidark" : ""}">
 <div class="pwm-body">
  <div class="pwm-stage" tabindex="0" aria-label="Walk map: drag to pan, wheel to zoom">
    <svg class="pwm-map" data-el="map"></svg>
    <svg class="pwm-over" data-el="over"></svg>
    <div class="pwm-bubbles" data-el="bubbles"></div>
    <div class="pwm-tools">
      <button class="pwm-tile" data-act="zin" title="Zoom in">+</button>
      <button class="pwm-tile" data-act="zout" title="Zoom out">&minus;</button>
      <button class="pwm-tile" data-act="fit" title="Fit the whole walk">Whole walk</button>
      <span class="pwm-sep"></span>
      <button class="pwm-tile" data-tog="planned" title="${call ? "The oracle's planned legs, dashed" : "The planned legs"}">Planned</button>
      <button class="pwm-tile" data-tog="walked" title="The walked trail, solid">Walked</button>
      ${call ? `<button class="pwm-tile" data-tog="directions" title="The route the assistant set on the glasses (getDirections)">Directions</button>` : ""}
      <button class="pwm-tile" data-tog="events" title="Cues, stages, tool calls and HUD cards where they happened">Events</button>
      <button class="pwm-tile" data-tog="speech" title="Speech bubbles at the walker">Speech</button>
      <button class="pwm-tile" data-tog="labels" title="Street and place names">Labels</button>
      <button class="pwm-tile" data-tog="three" title="Buildings standing up by their real height">3D</button>
      <button class="pwm-tile" data-tog="fov" title="Buildings in the walker's view">View</button>
      <button class="pwm-tile" data-act="rot" title="Turn the map: avenues up, or true north up">Avenues up</button>
      <button class="pwm-tile pwm-glyph" data-act="theme" title="Light or dark map">&#9680;</button>
    </div>
    <button class="pwm-locate on" data-act="follow" title="Follow the walker">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.2"></circle><circle cx="12" cy="12" r="7.6" fill="none"></circle><path d="M12 1.4v3.6M12 19v3.6M1.4 12h3.6M19 12h3.6"></path></svg>
    </button>
    <div class="pwm-compass" data-el="compass" title="True north"><svg viewBox="-20 -20 40 40"><g data-el="needle"><path d="M0 -15 L5 2 L0 -1 L-5 2Z" class="n"/><path d="M0 15 L5 2 L0 -1 L-5 2Z" class="s"/></g><text y="-17" text-anchor="middle" data-el="nlabel">N</text></svg></div>
    <div class="pwm-scale"><div class="pwm-sbar" data-el="sbar"></div><span data-el="stxt"></span></div>
    <div class="pwm-credit">${esc(this.B.credit || "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP")}</div>
    <div class="pwm-tip" data-el="tip" hidden></div>
  </div>
  <aside class="pwm-rail" data-el="rail"${o.rail ? "" : " hidden"}>
    <div class="pwm-rail-head"><b>${call ? "Conversation" : "Planned walk"}</b><span data-el="railNote"></span></div>
    <div class="pwm-utts" data-el="utts"></div>
  </aside>
 </div>
 <div class="pwm-transport">
   <button class="pwm-tile pwm-play" data-act="play">Play</button>
   <button class="pwm-tile" data-act="back" title="Back 10 s">&minus;10 s</button>
   <button class="pwm-tile" data-act="fwd" title="Forward 10 s">+10 s</button>
   <span class="pwm-chip pwm-time" data-el="time">0:00 / 0:00</span>
   <label class="pwm-chip">speed <select data-el="speed">${[0.5, 1, 2, 4, 8].map((s) => `<option value="${s}"${s === this.speed ? " selected" : ""}>${s}x</option>`).join("")}</select></label>
   <span class="pwm-status" data-el="status"></span>
 </div>
 <div class="pwm-tl"${o.lanes ? "" : " hidden"}>
   <div class="pwm-tl-keys" data-el="tlkeys"></div>
   <div class="pwm-tl-stage" data-el="tlstage"><canvas data-el="tlc"></canvas><div class="pwm-tl-head" data-el="tlhead"></div></div>
 </div>
 <div class="pwm-legend" data-el="legend"></div>
</div>`;
      this.root = this.host.querySelector(".pwm-root");
      const $ = (k) => this.root.querySelector(`[data-el="${k}"]`);
      this.$ = $;
      this.svg = $("map"); this.over = $("over"); this.stage = this.root.querySelector(".pwm-stage");
      if (o.height) this.stage.style.height = typeof o.height === "number" ? o.height + "px" : o.height;
      this.tip = $("tip");
      this.root.addEventListener("click", (e) => {
        const b = e.target.closest("[data-act],[data-tog]"); if (!b) return;
        const a = b.dataset.act, t = b.dataset.tog;
        if (t) { this.show[t] = !this.show[t]; this.syncLayers(); return; }
        if (a === "zin") this.zoomBy(1 / 1.6);
        else if (a === "zout") this.zoomBy(1.6);
        else if (a === "fit") { this.follow = false; this.syncLayers(); this.fitAll(450); }
        else if (a === "follow") { this.follow = !this.follow; this.syncLayers(); if (this.follow) this.centreOnWalker(400); }
        else if (a === "rot") { this.rot = this.rot ? 0 : -GRID_DEG; this.prepare(); this.renderBase(); this.fitAll(0); this.syncLayers(); }
        else if (a === "theme") { this.theme = this.theme === "light" ? "dark" : "light";
          this.root.classList.toggle("pwm-light", this.theme === "light"); this.root.classList.toggle("pwm-dark", this.theme === "dark");
          this.renderBase(); this.drawTimeline(); }
        else if (a === "play") this.playing ? this.pause() : this.play();
        else if (a === "back") this.seek(this.T - 10, true);
        else if (a === "fwd") this.seek(this.T + 10, true);
      });
      $("speed").addEventListener("change", (e) => this.setSpeed(+e.target.value));
      this.bindPointer();
      this.ro = new ResizeObserver(() => { this.resize(); });
      this.ro.observe(this.stage);
      this.ro.observe(this.root.querySelector(".pwm-tl-stage"));
      this.syncLayers();
    }

    legend() {
      const call = this.mode === "call", L = [];
      const stops = (this.task && this.task.stops) || [];
      stops.forEach((s, i) => L.push(`<span><i style="background:${LEG[i % LEG.length]}"></i>${esc(s.stage)} to ${esc(s.name)}</span>`));
      if (this.legs.length || !call) L.push(`<span><i class="dash"></i>${esc(this.view.legs_label || (call ? "planned (oracle), dashed" : "planned, light"))}</span>`);
      L.push(`<span><i class="solid"></i>walked, solid</span>`);
      if (call) L.push(`<span><i class="dir"></i>route set by the assistant</span>`);
      L.push(`<span><i class="dot" style="background:${WALKER}"></i>the walker (the user)</span>`);
      L.push(`<span><i class="dot" style="background:${AGENT}"></i>the assistant</span>`);
      this.$("legend").innerHTML = L.join("");
      const keys = this.$("tlkeys");
      keys.innerHTML = `<span class="k-stage">Stages</span><span class="k-agent">${call ? "Assistant" : "Assistant (ideal)"}</span><span class="k-user">User</span><span class="k-ev">Events</span>`;
    }

    syncLayers() {
      for (const b of this.root.querySelectorAll("[data-tog]")) b.classList.toggle("on", !!this.show[b.dataset.tog]);
      const rb = this.root.querySelector('[data-act="rot"]');
      if (rb) { rb.textContent = this.rot ? "Avenues up" : "North up"; rb.classList.toggle("on", !!this.rot); }
      this.root.querySelector('[data-act="follow"]').classList.toggle("on", this.follow);
      this.svg.classList.toggle("no-labels", !this.show.labels);
      if (this.gPlan) this.gPlan.style.display = this.show.planned ? "" : "none";
      if (this.gDir) this.gDir.style.display = this.show.directions ? "" : "none";
      if (this.gTrail) this.gTrail.style.display = this.show.walked ? "" : "none";
      if (this.gZones) this.gZones.style.display = this.show.zones ? "" : "none";
      if (this.B && this.gB && this._three !== this.show.three) { this._three = this.show.three; this.renderBuildings(); }
      if (!this.show.fov) this.setLit(new Set());
      this.dirty = true;
    }

    /* ==== data ==== */
    P(x, z) { const a = this.rot * Math.PI / 180, c = Math.cos(a), s = Math.sin(a); return [x * c - z * s, x * s + z * c]; }
    angOfHeading(h) {   // screen angle (radians, y down) of a heading in degrees clockwise from true north
      const r = h * Math.PI / 180, d = this.P(Math.sin(r), -Math.cos(r)); return Math.atan2(d[1], d[0]);
    }

    prepare() {
      const B = this.B, R = this.R;
      // the walker's track in view metres
      this.trk = (R.track || []).map((r) => { const p = this.P(r[1], r[2]); return [r[0], p[0], p[1], r[3], r[4]]; });
      this.trkKeep = rdpKeep(this.trk.map((r) => [r[1], r[2]]), 0.25);
      // which leg each moment belongs to: the latest stage request at or before it
      this.reqs = [];
      for (const e of R.events || []) if (e.kind === "stage_request") this.reqs.push({ t: e.t, stage: e.stage });
      this.reqs.sort((a, b) => a.t - b.t);
      const stops = (this.task && this.task.stops) || [];
      this.stageIx = {}; stops.forEach((s, i) => { this.stageIx[s.stage] = i; });
      (R.stages || []).forEach((s, i) => { if (!(s.id in this.stageIx)) this.stageIx[s.id] = i; });
      // stops and legs in view metres
      this.stops = stops.map((s, i) => {
        const door = this.P(s.door[0], s.door[1]), stand = this.P(s.stand[0], s.stand[1]);
        let n = s.normal ? this.P(s.normal[0], s.normal[1]) : [stand[0] - door[0], stand[1] - door[1]];
        const L = Math.hypot(n[0], n[1]) || 1; n = [n[0] / L, n[1] / L];
        const st = (R.stages || []).find((x) => x.id === s.stage) || {};
        const out = (R.meta ? null : null);
        return Object.assign({}, s, { i, col: LEG[i % LEG.length], door, stand, out: n, res: st });
      });
      this.legs = ((this.task && this.task.legs) || []).map((L, i) => {
        const pts = dedupe(pairs(L.poly).map((p) => this.P(p[0], p[1])), 0.4);
        return Object.assign({}, L, { i: this.stageIx[L.stage] ?? i, pts: chaikin(pts, 3) });
      });
      this.start = this.task && this.task.start ? { p: this.P(this.task.start.xz[0], this.task.start.xz[1]), h: this.task.start.heading } : null;
      this.blocks = ((this.task && this.task.roadblocks) || []).map((r) => {
        const c = this.P(r.at[0], r.at[1]), d = this.P(r.dir[0], r.dir[1]);
        return Object.assign({}, r, { c, d });
      });
      // the routes the assistant set (route_set), each until the next
      const rs = (R.events || []).filter((e) => e.kind === "route_set" && e.pts && e.pts.length > 1);
      this.routes = rs.map((e, i) => ({ t0: e.t, t1: i + 1 < rs.length ? rs[i + 1].t : 1e9, to: e.to,
        pts: chaikin(dedupe(e.pts.map((p) => this.P(p[0], p[1])), 0.4), 2) }));
      // map marks: where things happened
      this.marks = buildMarks(R, this.task, this.stageIx);
      for (const m of this.marks) { const s = this.stateAt(m.t); m.p = [s.x, s.y]; }
      // buildings in view metres
      this.bld = B.buildings.map((b, i) => {
        const ring = pairs(b.r).map((p) => this.P(p[0], p[1]));
        let a2 = 0, maxv = -1e9, minu = 1e9, maxu = -1e9, minv = 1e9;
        for (let k = 0; k < ring.length; k++) {
          const p = ring[k], q = ring[(k + 1) % ring.length]; a2 += p[0] * q[1] - q[0] * p[1];
          maxv = Math.max(maxv, p[1]); minv = Math.min(minv, p[1]); minu = Math.min(minu, p[0]); maxu = Math.max(maxu, p[0]);
        }
        const c = this.P(b.c[0], b.c[1]);
        return { i, b, ring, a2, maxv, box: [minu, minv, maxu, maxv], c, h: b.h };
      });
      // street centre lines merged into straight runs per name, for the labels
      this.streetRuns = new Map();
      const segsBy = new Map();
      for (const st of B.streets) {
        const pts = pairs(st.p).map((p) => this.P(p[0], p[1]));
        for (let i = 0; i + 1 < pts.length; i++) {
          const a = pts[i], b = pts[i + 1], L = Math.hypot(b[0] - a[0], b[1] - a[1]); if (L < 2) continue;
          let an = Math.atan2(b[1] - a[1], b[0] - a[0]); an = ((an % Math.PI) + Math.PI) % Math.PI; if (an > Math.PI - 0.05) an -= Math.PI; const d = [Math.cos(an), Math.sin(an)];
          const nrm = [-d[1], d[0]], o = a[0] * nrm[0] + a[1] * nrm[1], pa = a[0] * d[0] + a[1] * d[1], pb = b[0] * d[0] + b[1] * d[1];
          const key = Math.round(Math.atan2(d[1], d[0]) * 18 / Math.PI) + ":" + Math.round(o / 14);
          const m = segsBy.get(st.n) || segsBy.set(st.n, new Map()).get(st.n);
          (m.get(key) || m.set(key, []).get(key)).push({ d, nrm, o, s0: Math.min(pa, pb), s1: Math.max(pa, pb), w: st.w || 10 });
        }
      }
      for (const [n, groups] of segsBy) {
        const runs = [];
        for (const segs of groups.values()) {
          segs.sort((a, b) => a.s0 - b.s0);
          let cur = null;
          for (const g of segs) {
            if (cur && g.s0 <= cur.s1 + 22) { cur.s1 = Math.max(cur.s1, g.s1); cur.w = Math.max(cur.w, g.w); }
            else { cur = Object.assign({}, g); runs.push(cur); }
          }
        }
        runs.sort((a, b) => (b.s1 - b.s0) - (a.s1 - a.s0));
        this.streetRuns.set(n, runs);
      }
      const stopB = {}; for (const s of this.stops) if (s.building) stopB[s.building] = s;
      this.stopByBld = stopB;
      this.labelsDirty = true;
    }

    stateAt(t) {     // the walker at time t: view x, y, heading (deg), walking, index
      const T = this.trk;
      if (!T.length) { const s = this.start; return s ? { x: s.p[0], y: s.p[1], h: s.h, walk: 0, i: -1 } : { x: 0, y: 0, h: 0, walk: 0, i: -1 }; }
      if (t <= T[0][0]) return { x: T[0][1], y: T[0][2], h: T[0][3], walk: T[0][4], i: 0, f: 0 };
      let lo = 0, hi = T.length - 1;
      if (t >= T[hi][0]) return { x: T[hi][1], y: T[hi][2], h: T[hi][3], walk: T[hi][4], i: hi, f: 0 };
      while (hi - lo > 1) { const m = (lo + hi) >> 1; if (T[m][0] <= t) lo = m; else hi = m; }
      const a = T[lo], b = T[lo + 1], f = (t - a[0]) / Math.max(1e-6, b[0] - a[0]);
      let dh = ((b[3] - a[3] + 540) % 360) - 180;
      return { x: a[1] + (b[1] - a[1]) * f, y: a[2] + (b[2] - a[2]) * f, h: (a[3] + dh * f + 360) % 360, walk: a[4], i: lo, f };
    }
    legAt(t) { let s = null; for (const r of this.reqs) if (r.t <= t) s = r.stage; return s == null ? -1 : (this.stageIx[s] ?? -1); }

    /* ==== base map ==== */
    renderBase() {
      const B = this.B, pal = PAL[this.theme], svg = this.svg;
      svg.textContent = "";
      const defs = el("defs", null, svg);
      defs.innerHTML = `<filter id="pwmBlur" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="1.6"/></filter>
        <pattern id="pwmHatch" width="2.4" height="2.4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="2.4" height="2.4" fill="#fbe9e6"/><rect width="1" height="2.4" fill="#b5452f"/></pattern>`;
      const g = el("g", null, svg);
      el("rect", { x: -9000, y: -9000, width: 18000, height: 18000, fill: pal.ground }, g);
      const area = (k, fill, stroke, sw) => {
        const gg = el("g", { class: "a-" + k }, g);
        for (const poly of B.areas[k] || []) {
          const d = poly.map((ring) => ringPath(pairs(ring).map((p) => this.P(p[0], p[1])))).join("");
          el("path", { d, fill, "fill-rule": "evenodd", stroke, "stroke-width": sw, "vector-effect": sw ? "non-scaling-stroke" : null }, gg);
        }
        return gg;
      };
      area("pavement", pal.pave);
      area("plaza", pal.plaza); area("pedestrian_plaza", pal.pedplaza);
      area("park", pal.park, pal.parkLine, 0.8); area("median", pal.median);
      // roads: the casing is the same polygon stroked under the fill, so junctions have no seams
      const rc = el("g", null, g), rf = el("g", null, g);
      for (const poly of B.areas.road || []) {
        const d = poly.map((ring) => ringPath(pairs(ring).map((p) => this.P(p[0], p[1])))).join("");
        el("path", { d, fill: "none", stroke: pal.casing, "stroke-width": 1.1, "stroke-linejoin": "round" }, rc);
        el("path", { d, fill: pal.road, "fill-rule": "evenodd" }, rf);
      }
      // crossings: one zebra each, a dashed stroke along the walker's way
      const gx = el("g", { class: "z-near" }, g);
      let dz = {};
      for (const c of B.crossings) {
        const p = this.P(c[0], c[1]), a = (c[4] * Math.PI) / 180, dir = this.P(Math.cos(a), Math.sin(a));
        const hl = c[2] / 2 - 0.2, w = Math.round(c[3] * 2) / 2;
        const k = w.toFixed(1); dz[k] = dz[k] || [];
        dz[k].push(`M${(p[0] - dir[0] * hl).toFixed(2)} ${(p[1] - dir[1] * hl).toFixed(2)}L${(p[0] + dir[0] * hl).toFixed(2)} ${(p[1] + dir[1] * hl).toFixed(2)}`);
      }
      for (const k in dz) el("path", { d: dz[k].join(""), stroke: pal.cross, "stroke-width": +k * 0.92, "stroke-dasharray": "0.55 0.55", fill: "none" }, gx);
      // trees, one path of small discs
      const tp = []; const T = B.trees || [];
      for (let i = 0; i + 1 < T.length; i += 2) { const p = this.P(T[i], T[i + 1]); tp.push(`M${(p[0] - 1.6).toFixed(1)} ${p[1].toFixed(1)}a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0-3.2 0`); }
      el("path", { d: tp.join(""), fill: pal.tree, opacity: 0.6, class: "z-near" }, g);
      // buildings
      this.gB = el("g", null, g); this.renderBuildings();
      // the scenery outside the walkable fence, washed back; the task zone, a faint dashed outline
      this.gZones = el("g", null, g);
      const fence = pairs(B.walkable).map((p) => this.P(p[0], p[1]));
      el("path", { d: "M-9000 -9000H9000V9000H-9000Z" + ringPath(fence), fill: pal.wash, "fill-rule": "evenodd", opacity: 0.5, "pointer-events": "none" }, this.gZones);
      el("path", { d: ringPath(fence), fill: "none", stroke: pal.labelDim, "stroke-width": 1, "stroke-opacity": 0.35, "vector-effect": "non-scaling-stroke" }, this.gZones);
      el("path", { d: ringPath(pairs(B.task_zone).map((p) => this.P(p[0], p[1]))), fill: "none", stroke: pal.zone,
        "stroke-width": 1.2, "stroke-opacity": 0.2, "stroke-dasharray": "14 8", "vector-effect": "non-scaling-stroke" }, this.gZones);
      // roadblocks
      for (const r of this.blocks) {
        const hl = r.length_m / 2, a = [r.c[0] - r.d[0] * hl, r.c[1] - r.d[1] * hl], b = [r.c[0] + r.d[0] * hl, r.c[1] + r.d[1] * hl];
        el("path", { d: pathOf([a, b]), stroke: "#b5452f", "stroke-width": 4.6, "stroke-linecap": "butt", fill: "none" }, g);
        el("path", { d: pathOf([a, b]), stroke: "url(#pwmHatch)", "stroke-width": 3.4, "stroke-linecap": "butt", fill: "none" }, g);
      }
      // labels, then the state layers
      this.gRoadLbl = el("g", { class: "pwm-lbl" }, svg);
      this.gLbl = el("g", { class: "pwm-lbl" }, svg);
      this.gDir = el("g", null, svg);
      this.gPlan = el("g", null, svg);
      this.renderPlan();
      this.gGhost = el("g", null, svg);
      this.renderGhost();
      this.gTrail = el("g", null, svg);
      this.trailEls = [];
      this.labelsDirty = true; this._lastTrail = null; this._dirSig = null;
      this.syncLayers();
      this.writeView();
    }

    renderBuildings() {
      const pal = PAL[this.theme], g = this.gB; g.textContent = "";
      const three = this.show.three !== false;
      const shadows = el("g", { filter: "url(#pwmBlur)", opacity: three ? 0.32 : 0.22, "pointer-events": "none" }, g);
      const bodies = el("g", null, g);
      const order = this.bld.slice().sort((a, b) => a.maxv - b.maxv);
      this.roofEl = new Array(this.bld.length);
      this.roofBase = new Array(this.bld.length);
      for (const B of order) {
        const off = three ? lift(B.h) : 0, sh = 0.9 + Math.min(5, B.h * 0.035);
        shadows.appendChild(el("path", { d: ringPath(B.ring.map((p) => [p[0] + sh, p[1] + sh])), fill: pal.shadow }));
        const gb = el("g", { "data-b": B.i }, bodies);
        if (off > 0.05) {
          const n = B.ring.length, sgn = B.a2 > 0 ? 1 : -1, buckets = { L: [], M: [], D: [] };
          for (let k = 0; k < n; k++) {
            const a = B.ring[k], b = B.ring[(k + 1) % n], dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy);
            if (L < 0.05) continue;
            const nx = (sgn * dy) / L, ny = (-sgn * dx) / L;   // outward normal
            if (ny <= 0.02) continue;                         // only the walls that face the viewer
            const key = nx < -0.35 ? "L" : nx > 0.35 ? "D" : "M";
            buckets[key].push(`M${a[0].toFixed(2)} ${a[1].toFixed(2)}L${b[0].toFixed(2)} ${b[1].toFixed(2)}L${b[0].toFixed(2)} ${(b[1] - off).toFixed(2)}L${a[0].toFixed(2)} ${(a[1] - off).toFixed(2)}Z`);
          }
          if (buckets.M.length) el("path", { d: buckets.M.join(""), fill: pal.wallM, stroke: pal.wallM, "stroke-width": 0.15 }, gb);
          if (buckets.L.length) el("path", { d: buckets.L.join(""), fill: pal.wallL, stroke: pal.wallL, "stroke-width": 0.15 }, gb);
          if (buckets.D.length) el("path", { d: buckets.D.join(""), fill: pal.wallD, stroke: pal.wallD, "stroke-width": 0.15 }, gb);
        }
        const tt = clamp(B.h / 160, 0, 1);
        let fill = mix(pal.roofLo, pal.roofHi, Math.sqrt(tt));
        const st = this.stopByBld[B.b.id];
        const roof = el("path", { d: ringPath(B.ring.map((p) => [p[0], p[1] - off])), fill, stroke: st ? st.col : pal.roofLine,
          "stroke-width": st ? 1.8 : 0.7, "stroke-opacity": st ? 0.75 : null, "vector-effect": "non-scaling-stroke", class: "pwm-roof", "data-b": B.i }, gb);
        this.roofEl[B.i] = roof; this.roofBase[B.i] = fill;
      }
      this.litSet = new Set();
    }

    setLit(set) {
      const pal = PAL[this.theme];
      if (!this.litSet) this.litSet = new Set();
      for (const i of this.litSet) if (!set.has(i) && this.roofEl[i]) this.roofEl[i].setAttribute("fill", this.roofBase[i]);
      for (const i of set) if (!this.litSet.has(i) && this.roofEl[i]) this.roofEl[i].setAttribute("fill", pal.lit);
      this.litSet = set;
    }

    renderPlan() {
      const g = this.gPlan; g.textContent = "";
      const call = this.mode === "call";
      const n = this.legs.length;
      for (const L of this.legs) {
        // legs that share a street run side by side: each leg is shifted a few pixels to its own lane
        const col = LEG[L.i % LEG.length], d = pathOf(offsetLine(L.pts, (L.i - (n - 1) / 2) * 5 * (this.MPP || 1)));
        el("path", { d, fill: "none", stroke: "#fff", "stroke-opacity": call ? 0.8 : 0.9, "stroke-width": call ? 6 : 8,
          "stroke-linecap": "round", "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" }, g);
        el("path", { d, fill: "none", stroke: col, "stroke-opacity": call ? 0.85 : 0.5, "stroke-width": call ? 3.4 : 5,
          "stroke-dasharray": call ? "7 6" : null, "stroke-linecap": "round", "stroke-linejoin": "round",
          "vector-effect": "non-scaling-stroke", "data-leg": L.i, class: "pwm-leg" }, g);
      }
    }
    renderGhost() {     // the whole recorded path, faint, so any moment of it can be clicked
      const g = this.gGhost; g.textContent = "";
      if (this.mode !== "call" || !this.trk.length) return;
      const pts = []; for (let i = 0; i < this.trk.length; i++) if (this.trkKeep[i]) pts.push([this.trk[i][1], this.trk[i][2]]);
      el("path", { d: pathOf(pts), fill: "none", stroke: NEUTRAL, "stroke-opacity": 0.28, "stroke-width": 2,
        "stroke-linecap": "round", "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" }, g);
    }

    /* ==== view ==== */
    resize() {
      const r = this.stage.getBoundingClientRect();
      const W0 = this.Wp, H0 = this.Hp;
      this.Wp = Math.max(50, r.width); this.Hp = Math.max(50, r.height);
      if (!this.MPP) return;
      if (W0 && H0 && (W0 !== this.Wp || H0 !== this.Hp)) { if (this.userMoved) this.writeView(); else this.fitAll(0); this.labelsDirty = true; }
      this.drawTimeline();
    }
    writeView() {
      if (!this.Wp) { const r = this.stage.getBoundingClientRect(); this.Wp = Math.max(50, r.width); this.Hp = Math.max(50, r.height); }
      const w = this.Wp * this.MPP, h = this.Hp * this.MPP;
      this.svg.setAttribute("viewBox", `${this.CX - w / 2} ${this.CY - h / 2} ${w} ${h}`);
      this.over.setAttribute("viewBox", `0 0 ${this.Wp} ${this.Hp}`);
      this.svg.classList.toggle("far", this.MPP > 0.75);
      this.svg.classList.toggle("vfar", this.MPP > 1.6);
      // scale bar: a round number of metres about 90 px long
      const target = 90 * this.MPP, nice = [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000];
      let m = nice[0]; for (const n of nice) if (n <= target * 1.25) m = n;
      this.$("sbar").style.width = (m / this.MPP).toFixed(1) + "px"; this.$("stxt").textContent = m + " m";
      const nd = this.P(0, -1), ang = Math.atan2(nd[1], nd[0]) * 180 / Math.PI + 90;
      this.$("needle").setAttribute("transform", `rotate(${ang.toFixed(1)})`);
      this.dirty = true;
    }
    toScreen(x, y) { return [(x - this.CX) / this.MPP + this.Wp / 2, (y - this.CY) / this.MPP + this.Hp / 2]; }
    toMap(sx, sy) { return [this.CX + (sx - this.Wp / 2) * this.MPP, this.CY + (sy - this.Hp / 2) * this.MPP]; }
    easeTo(cx, cy, mpp, ms) {
      mpp = clamp(mpp, 0.1, 3);
      if (!ms) { this.CX = cx; this.CY = cy; const z = mpp !== this.MPP; this.MPP = mpp; this.writeView(); if (z) this.labelsDirty = true; return; }
      const a = { x: this.CX, y: this.CY, m: this.MPP }, t0 = performance.now();
      this.tgt = { x: cx, y: cy, m: mpp };
      this.anim = (now) => {
        const p = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - p, 3);
        this.CX = a.x + (cx - a.x) * e; this.CY = a.y + (cy - a.y) * e;
        this.MPP = Math.exp(Math.log(a.m) + (Math.log(mpp) - Math.log(a.m)) * e);
        this.writeView();
        if (p >= 1) { this.anim = null; this.tgt = null; if (Math.abs(a.m - mpp) > 1e-9) this.labelsDirty = true; }
      };
    }
    zoomBy(f, sx, sy) {
      this.userMoved = true;
      if (sx == null) { sx = this.Wp / 2; sy = this.Hp / 2; }
      const base = this.tgt || { x: this.CX, y: this.CY, m: this.MPP };
      const m = clamp(base.m * f, 0.1, 3), ux = base.x + (sx - this.Wp / 2) * base.m, uy = base.y + (sy - this.Hp / 2) * base.m;
      this.easeTo(ux - (sx - this.Wp / 2) * m, uy - (sy - this.Hp / 2) * m, m, 260);
    }
    bboxOf(pts, pad) {
      let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
      for (const p of pts) { x0 = Math.min(x0, p[0]); y0 = Math.min(y0, p[1]); x1 = Math.max(x1, p[0]); y1 = Math.max(y1, p[1]); }
      return [x0 - pad, y0 - pad, x1 + pad, y1 + pad];
    }
    fitAll(ms) {
      const pts = [];
      for (const r of this.trk) pts.push([r[1], r[2]]);
      for (const L of this.legs) pts.push(...L.pts);
      for (const s of this.stops) pts.push(s.door);
      if (this.start) pts.push(this.start.p);
      if (!pts.length) pts.push([0, 0]);
      if (!this.Wp) { const r = this.stage.getBoundingClientRect(); this.Wp = Math.max(50, r.width); this.Hp = Math.max(50, r.height); }
      const [x0, y0, x1, y1] = this.bboxOf(pts, 28);
      // room for the tile bar at the top and the scale at the bottom
      let m = Math.max((x1 - x0) / (this.Wp - 40), (y1 - y0) / (this.Hp - 110));
      m = clamp(Math.max(m, this.opts.minSpan / this.Wp), 0.12, 4);   // a little of the city round a short walk
      this.easeTo((x0 + x1) / 2, (y0 + y1) / 2 - 10 * m, m, ms);
    }
    centreOnWalker(ms) { const s = this.stateAt(this.T); this.easeTo(s.x, s.y, (this.tgt || {}).m || this.MPP, ms); }
    leash(x, y) {
      if (this.drag || this.anim) return;
      const [sx, sy] = this.toScreen(x, y);
      const mx = this.Wp * 0.22, my = this.Hp * 0.22;
      if (sx < mx || sx > this.Wp - mx || sy < my + 30 || sy > this.Hp - my) this.easeTo(x, y, this.MPP, 650);
    }

    /* ==== labels ==== */
    layoutLabels() {
      this.labelsDirty = false;
      if (this.gPlan) this.renderPlan();
      const g1 = this.gRoadLbl, g2 = this.gLbl, pal = PAL[this.theme], M = this.MPP;
      g1.textContent = ""; g2.textContent = "";
      if (!this.show.labels || M > 3.2) return;
      const placed = [];
      const hit = (b) => placed.some((p) => !(b[2] < p[0] || b[0] > p[2] || b[3] < p[1] || b[1] > p[3]));
      const vw = this.Wp, vh = this.Hp;
      const onScreen = (sx, sy, pad) => sx > -pad && sx < vw + pad && sy > -pad && sy < vh + pad;
      // reserve the stop plates and the tile bar
      placed.push([0, 0, vw, 44]);
      for (const s of this.stops) { const [sx, sy] = this.toScreen(...this.plateAt(s)); placed.push([sx - 30, sy - 16, sx + 30, sy + 16]); }
      // street names, inside the road, repeated about every 420 px
      const fs = 10.5, font = `600 ${fs}px Inter, system-ui, sans-serif`, ls = fs * 0.13;
      // landmarks, parks and plazas, named places (not the stops: they have plates)
      const items = [];
      for (const B of this.bld) if (B.b.n) items.push({ x: B.c[0], y: B.c[1] - (this.show.three ? lift(B.h) : 0), txt: B.b.n, kind: "lm", pri: 3 });
      for (const a of this.B.area_labels || []) { const p = this.P(a.c[0], a.c[1]); if (a.a / (M * M) > 1800) items.push({ x: p[0], y: p[1], txt: a.n, kind: "park", pri: 2 }); }
      const stopIds = new Set(this.stops.map((s) => s.name));
      if (M < 0.9 && this.view.base_places !== false) for (const p of this.B.places || []) if (!stopIds.has(p.name)) { const q = this.P(p.door[0], p.door[1]); items.push({ x: q[0], y: q[1], txt: p.name, kind: "place", pri: 1, pin: p.kind }); }
      items.sort((a, b) => b.pri - a.pri);
      for (const it of items) {
        const [sx, sy] = this.toScreen(it.x, it.y); if (!onScreen(sx, sy, 20)) continue;
        const f = it.kind === "lm" ? 11.5 : 11, fnt = `${it.kind === "park" ? "italic 500" : "600"} ${f}px Inter, system-ui, sans-serif`;
        const w = measure(it.txt, fnt), box = [sx - w / 2 - 4, sy - f, sx + w / 2 + 4, sy + f];
        if (hit(box)) continue; placed.push(box);
        if (it.pin) el("circle", { cx: it.x, cy: it.y + 0 * M, r: 3.6 * M, fill: "#8a6fae", stroke: pal.halo, "stroke-width": 1.4 * M }, g2);
        const t = el("text", { x: it.x, y: it.pin ? it.y - 9 * M : it.y, "text-anchor": "middle", "dominant-baseline": "central",
          fill: it.kind === "park" ? pal.parkText : it.kind === "place" ? pal.labelDim : pal.label, "font-size": f * M,
          "font-weight": it.kind === "park" ? 500 : 600, "font-style": it.kind === "park" ? "italic" : null,
          stroke: pal.halo, "stroke-width": 2.6 * M, "paint-order": "stroke", "stroke-linejoin": "round" }, g2);
        t.textContent = it.txt;
      }
      const names = [...this.streetRuns.keys()].sort((x, y) => (isAvenue(y) ? 1 : 0) - (isAvenue(x) ? 1 : 0));
      for (const n of names) {
        if (M > 1.5 && !isAvenue(n)) continue;
        const txt = streetText(n), tw = measure(txt, font, ls), used = [];
        for (const r of this.streetRuns.get(n)) {
          if (r.w / M < fs * 0.9 && M < 0.9) continue;
          const lenPx = (r.s1 - r.s0) / M; if (lenPx < tw + 24) continue;
          const pad = (tw / 2 + 12) * M, step = 420 * M, pos = [];
          if (lenPx < tw + 24 + 420) pos.push((r.s0 + r.s1) / 2);
          else for (let q = r.s0 + pad + 60 * M; q <= r.s1 - pad; q += step / 2) pos.push(q);
          let ang = Math.atan2(r.d[1], r.d[0]) * 180 / Math.PI;
          if (ang > 90) ang -= 180; if (ang <= -90) ang += 180;
          const rad = ang * Math.PI / 180, hw = Math.abs(Math.cos(rad)) * tw / 2 + Math.abs(Math.sin(rad)) * fs * 0.7,
            hh = Math.abs(Math.sin(rad)) * tw / 2 + Math.abs(Math.cos(rad)) * fs * 0.7;
          for (const q0 of pos) for (const dq of [0, 130, -130, 260, -260]) {
            const q = q0 + dq * M; if (q < r.s0 + pad * 0.6 || q > r.s1 - pad * 0.6) continue;
            const mx = r.d[0] * q + r.nrm[0] * r.o, my = r.d[1] * q + r.nrm[1] * r.o, [sx, sy] = this.toScreen(mx, my);
            if (!onScreen(sx, sy, -10)) continue;
            if (used.some((u) => Math.hypot(u[0] - sx, u[1] - sy) < 380)) continue;
            const box = [sx - hw - 3, sy - hh - 2, sx + hw + 3, sy + hh + 2];
            if (hit(box)) continue;
            placed.push(box); used.push([sx, sy]);
            const t = el("text", { x: mx, y: my, "text-anchor": "middle", "dominant-baseline": "central", fill: pal.roadText,
              "font-size": fs * M, "letter-spacing": ls * M, "font-weight": 600, transform: `rotate(${ang.toFixed(2)} ${mx} ${my})` }, g1);
            t.textContent = txt;
          }
        }
      }
    }

    /* ==== the state, each frame ==== */
    plateAt(s) {   // the door plate sits on the building, a little in from the door
      const pxOff = 26 * this.MPP, lifted = this.show.three ? 0 : 0;
      return [s.door[0] - s.out[0] * pxOff, s.door[1] - s.out[1] * pxOff - lifted];
    }
    drawTrail(st) {
      const T = this.trk, g = this.gTrail;
      const sig = st.i + ":" + (st.f || 0).toFixed(3) + ":" + this.T.toFixed(2);
      if (sig === this._lastTrail) return; this._lastTrail = sig;
      if (!T.length) { g.textContent = ""; return; }
      const segs = []; let cur = null;
      const stageOf = (t) => this.legAt(t);
      for (let i = 0; i <= st.i && i < T.length; i++) {
        if (!this.trkKeep[i] && i !== st.i) continue;
        const k = stageOf(T[i][0]);
        if (!cur || cur.k !== k) { const prev = cur && cur.pts[cur.pts.length - 1]; cur = { k, pts: prev ? [prev] : [] }; segs.push(cur); }
        cur.pts.push([T[i][1], T[i][2]]);
      }
      if (cur) cur.pts.push([st.x, st.y]);
      while (this.trailEls.length < segs.length) {
        const c = el("path", { fill: "none", stroke: "#fff", "stroke-width": 8.5, "stroke-linecap": "round", "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" }, g);
        const l = el("path", { fill: "none", "stroke-width": 5, "stroke-linecap": "round", "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" }, g);
        this.trailEls.push([c, l]);
      }
      // casings first, then lines, so a later leg's casing never cuts an earlier line
      this.trailEls.forEach(([c, l], i) => {
        const s = segs[i];
        if (!s || s.pts.length < 2) { c.setAttribute("d", ""); l.setAttribute("d", ""); return; }
        const d = pathOf(s.pts); c.setAttribute("d", d); l.setAttribute("d", d);
        l.setAttribute("stroke", s.k < 0 ? NEUTRAL : LEG[s.k % LEG.length]);
      });
      for (const [c] of this.trailEls) g.insertBefore(c, g.firstChild);
    }
    drawDirections() {
      const g = this.gDir, cur = this.routes.filter((r) => r.t0 <= this.T && this.T < r.t1).pop();
      const sig = cur ? cur.t0 : "none";
      if (sig === this._dirSig) return; this._dirSig = sig; g.textContent = "";
      if (!cur) return;
      el("path", { d: pathOf(cur.pts), fill: "none", stroke: AGENT, "stroke-opacity": 0.55, "stroke-width": 2.4,
        "stroke-dasharray": "1 5", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }, g);
    }
    computeLit(st) {
      if (!this.show.fov) return;
      const lit = new Set(), a0 = this.angOfHeading(st.h), R = 70, half = 30 * Math.PI / 180;
      for (const B of this.bld) {
        const bx = B.box;
        if (bx[2] < st.x - R || bx[0] > st.x + R || bx[3] < st.y - R || bx[1] > st.y + R) continue;
        const dx = B.c[0] - st.x, dy = B.c[1] - st.y, d = Math.hypot(dx, dy);
        if (d > R + 12) continue;
        let a = Math.atan2(dy, dx) - a0; while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI;
        if (Math.abs(a) <= half + Math.min(0.5, 14 / Math.max(d, 1))) lit.add(B.i);
      }
      this.setLit(lit);
    }
    stopState(s) {
      const r = s.res || {}, t = this.T;
      if (r.arrived_t != null && t >= r.arrived_t) return "ok";
      const fail = (this.R.events || []).find((e) => e.kind === "stage_time_limit" && e.stage === s.stage);
      if (fail && t >= fail.t) return "late";
      return null;
    }
    drawOver(st) {
      const o = [], M = this.MPP, S = (x, y) => this.toScreen(x, y);
      const now = this.T;
      // the walker's view cone
      const [wx, wy] = S(st.x, st.y), ang = this.angOfHeading(st.h);
      const far = M > 1.1;
      if (this.show.fov && !far) {
        const r = Math.min(120, 70 / M), a0 = ang - 0.52, a1 = ang + 0.52;
        o.push(`<path d="M${wx} ${wy}L${wx + Math.cos(a0) * r} ${wy + Math.sin(a0) * r}A${r} ${r} 0 0 1 ${wx + Math.cos(a1) * r} ${wy + Math.sin(a1) * r}Z" fill="${WALKER}" fill-opacity=".09" stroke="${WALKER}" stroke-opacity=".22"/>`);
      }
      // the start
      if (this.start) {
        const [sx, sy] = S(...this.start.p);
        o.push(`<g transform="translate(${sx} ${sy})" class="pwm-hit" data-kind="start"><circle r="6.5" fill="#fff" stroke="${NEUTRAL}" stroke-width="2"/><circle r="2.4" fill="${NEUTRAL}"/></g>`);
      }
      // the stops: door dot, stem, plate with the kind icon and the number
      for (const s of this.stops) {
        const [dx, dy] = S(...s.door), [px, py] = S(...this.plateAt(s)), ic = ICON[s.kind] || ICON.place, state = this.stopState(s);
        const leg = this.legAt(now), active = leg === s.i;
        if (far) { o.push(`<g class="pwm-hit" data-kind="stop" data-i="${s.i}" transform="translate(${dx} ${dy})"><circle r="8.5" fill="${s.col}" stroke="#fff" stroke-width="1.8"/><text text-anchor="middle" dominant-baseline="central" fill="#fff" font-weight="700" font-size="10">${s.i + 1}</text></g>`); continue; }
        o.push(`<g class="pwm-hit" data-kind="stop" data-i="${s.i}">`);
        o.push(`<line x1="${dx}" y1="${dy}" x2="${px}" y2="${py}" stroke="${s.col}" stroke-width="2"/>`);
        o.push(`<circle cx="${dx}" cy="${dy}" r="3.6" fill="${s.col}" stroke="#fff" stroke-width="1.6"/>`);
        o.push(`<g transform="translate(${px - 22} ${py - 12})">`);
        if (active) o.push(`<rect x="-4" y="-4" width="52" height="32" rx="10" fill="${s.col}" opacity=".22"/>`);
        o.push(`<rect width="44" height="24" rx="7" fill="${s.col}" stroke="#fff" stroke-width="1.8"/>`);
        o.push(`<g transform="translate(5 4)">${ic.f ? `<path d="${ic.f}" fill="#fff"/>` : ""}${ic.s ? `<path d="${ic.s}" fill="none" stroke="#fff" stroke-width="1.5"/>` : ""}</g>`);
        o.push(`<text x="33" y="12.5" text-anchor="middle" dominant-baseline="central" fill="#fff" font-weight="700" font-size="13">${s.i + 1}</text>`);
        if (state === "ok") o.push(`<g transform="translate(42 0)"><circle r="7" fill="#1d7a4a" stroke="#fff" stroke-width="1.5"/><path d="M-3 0l2 2.2 4-4.4" stroke="#fff" stroke-width="1.8" fill="none"/></g>`);
        if (state === "late") o.push(`<g transform="translate(42 0)"><circle r="7" fill="${BAD}" stroke="#fff" stroke-width="1.5"/><path d="M-2.6 -2.6l5.2 5.2M2.6 -2.6l-5.2 5.2" stroke="#fff" stroke-width="1.7"/></g>`);
        o.push(`</g></g>`);
      }
      // events where they happened
      if (this.show.events && !far) {
        const seen = new Map();
        for (const m of this.marks) {
          if (!m.map || m.t > now + 1e-6) continue;
          let [mx, my] = S(m.p[0], m.p[1]);
          const key = Math.round(mx / 14) + ":" + Math.round(my / 14), n = seen.get(key) || 0; seen.set(key, n + 1);
          const ring = 20 + 14 * Math.floor(n / 6), a = -Math.PI / 2 + (n % 6) * (Math.PI / 3) + 0.4;
          const ox = Math.cos(a) * ring, oy = Math.sin(a) * ring;
          const age = now - m.t, pulse = age < 1.6 ? `<circle r="${9 + age * 10}" fill="none" stroke="${m.col}" stroke-opacity="${(1 - age / 1.6).toFixed(2)}" stroke-width="2"/>` : "";
          o.push(`<line x1="${mx}" y1="${my}" x2="${mx + ox}" y2="${my + oy}" stroke="${m.col}" stroke-opacity=".5" stroke-width="1.2"/>`);
          o.push(`<g transform="translate(${mx + ox} ${my + oy})" class="pwm-hit" data-kind="mark" data-m="${m.id}">${pulse}<circle r="7.6" fill="#fff" stroke="${m.col}" stroke-width="1.8"/>` +
            (m.letter ? `<text text-anchor="middle" dominant-baseline="central" font-size="8.5" font-weight="800" fill="${m.col}">${esc(m.letter)}</text>`
              : `<path transform="translate(-5.2 -5.2) scale(.65)" d="${MARK[m.glyph] || MARK.flag}" fill="none" stroke="${m.col}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`) + `</g>`);
        }
      }
      // the walker: a halo, the heading arrow, the dot
      const ax = Math.cos(ang), ay = Math.sin(ang);
      o.push(`<circle cx="${wx}" cy="${wy}" r="15" fill="${WALKER}" fill-opacity=".16"/>`);
      o.push(`<path d="M${wx + ax * 21} ${wy + ay * 21}L${wx - ay * 7 + ax * 9} ${wy + ax * 7 + ay * 9}L${wx + ay * 7 + ax * 9} ${wy - ax * 7 + ay * 9}Z" fill="${WALKER}" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/>`);
      o.push(`<circle cx="${wx}" cy="${wy}" r="7.5" fill="${WALKER}" stroke="#fff" stroke-width="2.6"/>`);
      this.over.innerHTML = o.join("");
      this.walkerScreen = [wx, wy];
    }

    drawBubbles(st) {
      const host = this.$("bubbles");
      if (!this.show.speech) { host.innerHTML = ""; this._bsig = ""; return; }
      const t = this.T, act = [];
      for (const u of this.R.utterances || []) {
        if (u.t0 <= t && t <= u.t1 + 1.6) act.push(u);
      }
      const cards = (this.R.cards || []).filter((c) => c.t0 <= t && (c.t1 == null || t <= c.t1));
      const list = act.slice(-2);
      const html = [];
      for (const u of list) {
        const words = String(u.text || "").split(/\s+/), dur = Math.max(0.3, u.t1 - u.t0);
        const k = u.t1 <= t ? words.length : Math.max(1, Math.ceil(words.length * clamp((t - u.t0) / dur, 0, 1)));
        let a = words.slice(0, k).join(" "), b = words.slice(k).join(" ");
        if (a.length > 220) { a = "…" + a.slice(-200); }
        if (b.length > 60) b = b.slice(0, 60) + "…";
        const who = u.who === "agent" ? "assistant" : u.who === "user" ? "user" : (u.who || "");
        const fade = t > u.t1 ? " fade" : "";
        html.push(`<div class="pwm-bub ${u.who === "agent" ? "a" : u.who === "user" ? "u" : "o"}${fade}"><span class="who">${esc(u.label || who)}</span>${esc(a)}<span class="rest"> ${esc(b)}</span></div>`);
      }
      for (const c of cards) {
        html.push(`<div class="pwm-card"><span class="app">${esc(c.app || "HUD card")}</span><b>${esc(c.title || c.id)}</b><span>${esc(c.body || "")}</span></div>`);
      }
      const sig = html.join("");
      if (sig !== this._bsig) { host.innerHTML = sig; this._bsig = sig; }
      // place the stack beside the walker, flipping to whichever side has room
      const [wx, wy] = this.walkerScreen || [0, 0];
      const bw = host.offsetWidth || 280, bh = host.offsetHeight || 0;
      let left = wx + 22, top = wy - bh - 14;
      if (left + bw > this.Wp - 8) left = wx - bw - 22;
      left = clamp(left, 8, Math.max(8, this.Wp - bw - 8));
      if (top < 48) top = wy + 24;
      top = clamp(top, 48, Math.max(48, this.Hp - bh - 30));
      host.style.transform = `translate(${left.toFixed(0)}px, ${top.toFixed(0)}px)`;
    }

    frame(now) {
      const dt = this.lastNow ? Math.min(0.1, (now - this.lastNow) / 1000) : 0; this.lastNow = now;
      if (this.anim) this.anim(now);
      if (this.playing) {
        const v = this.clock;
        if (v && v.readyState > 0 && !v.paused) this.T = v.currentTime;
        else if (!v || v.readyState === 0) this.T += dt * this.speed;
        if (this.T >= this.DUR) {
          if (this.loop && !this.clock) this.T = 0;
          else { this.T = this.DUR; this.pause(); }
        }
        this.syncVideos(false);
        this.dirty = true;
      }
      if (this.labelsDirty && !this.anim && !this.drag) this.layoutLabels();
      if (this.dirty || this.T !== this._lt) {
        this.dirty = false; this._lt = this.T;
        const st = this.stateAt(this.T);
        if (this.follow && (this.playing || this._seekFollow)) { this._seekFollow = false; this.leash(st.x, st.y); }
        this.drawTrail(st); this.drawDirections(); this.computeLit(st); this.drawOver(st); this.drawBubbles(st);
        this.paintClock(st);
      }
      this.raf = requestAnimationFrame(this.frame.bind(this));
    }

    /* ==== clock ==== */
    seek(t, follow) {
      this.T = clamp(t, 0, this.DUR); this.dirty = true; this._seekFollow = follow !== false;
      this.syncVideos(true); this.emit("time", this.T);
    }
    play() {
      if (this.T >= this.DUR - 0.05) this.seek(0);
      this.playing = true;
      for (const v of this.videos) { v.playbackRate = this.speed; if (Math.abs(v.currentTime - this.T) > 0.25) v.currentTime = this.T; v.play().catch(() => {}); }
      this.root.querySelector(".pwm-play").textContent = "Pause"; this.emit("play");
    }
    pause() {
      this.playing = false; for (const v of this.videos) v.pause();
      this.root.querySelector(".pwm-play").textContent = "Play"; this.emit("pause");
    }
    setSpeed(s) { this.speed = s; for (const v of this.videos) v.playbackRate = s; this.$("speed").value = String(s); }
    syncVideos(hard) {
      for (const v of this.videos) {
        if (v.readyState === 0) continue;
        if (v === this.clock && !hard) continue;
        if (Math.abs(v.currentTime - this.T) > (hard ? 0.05 : 0.35)) { this._own = performance.now(); v.currentTime = this.T; }
      }
    }
    bindVideos() {
      const v = this.clock; if (!v) return;
      const mine = () => performance.now() - (this._own || 0) < 400;
      this._vh = {
        play: () => { if (!this.playing) { this.playing = true; this.root.querySelector(".pwm-play").textContent = "Pause"; for (const x of this.videos) if (x !== v) { x.playbackRate = v.playbackRate; x.play().catch(() => {}); } } },
        pause: () => { if (this.playing && !v.ended) { this.playing = false; this.root.querySelector(".pwm-play").textContent = "Play"; for (const x of this.videos) if (x !== v) x.pause(); } },
        seeked: () => { if (!mine()) { this.T = v.currentTime; this.dirty = true; this._seekFollow = true; this.syncVideos(false); } },
        timeupdate: () => { if (!this.playing && !mine() && Math.abs(v.currentTime - this.T) > 0.3) { this.T = v.currentTime; this.dirty = true; } },
        ratechange: () => { this.speed = v.playbackRate; this.$("speed").value = String(this.speed); for (const x of this.videos) x.playbackRate = v.playbackRate; },
      };
      for (const k in this._vh) v.addEventListener(k, this._vh[k]);
    }
    paintClock(st) {
      this.$("time").textContent = `${mmss(this.T)} / ${mmss(this.DUR)}`;
      const head = this.$("tlhead"); if (head) head.style.left = ((this.T / this.DUR) * 100).toFixed(3) + "%";
      // the status line: the leg, the walker, the latest thing that happened
      const k = this.legAt(this.T), s = this.stops[k];
      const last = this.marks.filter((m) => m.t <= this.T).pop();
      const bits = [];
      bits.push(s ? `<b style="color:${s.col}">${esc(s.stage)}</b> to ${esc(s.name)}` : `<b>before the first stop is asked for</b>`);
      bits.push(st.walk ? "walking" : "standing");
      if (last) bits.push(`last: ${esc(last.label)} at ${mmss(last.t)}`);
      const sig = bits.join(" · ");
      if (sig !== this._ssig) { this.$("status").innerHTML = sig; this._ssig = sig; }
      this.paintRail();
      this.emit("time", this.T);
    }

    /* ==== timeline ==== */
    drawTimeline() {
      const stage = this.$("tlstage"), c = this.$("tlc");
      if (!stage || stage.parentElement.hidden) return;
      const w = Math.max(100, stage.clientWidth), dpr = Math.min(2, window.devicePixelRatio || 1);
      const H = { ruler: 14, stage: 16, lane: 16, gap: 4, ev: 16 }, h = H.ruler + H.stage + 2 * H.lane + H.ev + 4 * H.gap + 2;
      c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); c.style.width = w + "px"; c.style.height = h + "px";
      const x = c.getContext("2d"); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, w, h);
      const dark = this.theme === "dark" || this.view.ui === "dark", lineC = dark ? "#2a3240" : "#e4dfeb", dimC = dark ? "#8a93a6" : "#7a7088", laneC = dark ? "#1b212b" : "#f6f3fa";
      const X = (t) => clamp((t / this.DUR) * w, 0, w);
      this.tlRows = { w, H };
      x.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace"; x.fillStyle = dimC; x.strokeStyle = lineC; x.lineWidth = 1;
      const step = this.DUR > 900 ? 120 : this.DUR > 300 ? 60 : this.DUR > 90 ? 15 : 5;
      for (let t = 0; t <= this.DUR; t += step) { const px = Math.round(X(t)) + 0.5; x.beginPath(); x.moveTo(px, 0); x.lineTo(px, h); x.stroke(); x.fillText(mmss(t), Math.min(w - 28, px + 3), 10); }
      let y = H.ruler + H.gap;
      // stages: each from its request to its arrival or its time limit
      x.fillStyle = laneC; x.fillRect(0, y, w, H.stage);
      const spans = this.stageSpans();
      for (const sp of spans) {
        const col = LEG[sp.i % LEG.length]; x.fillStyle = col; x.globalAlpha = 0.22; x.fillRect(X(sp.t0), y + 2, Math.max(2, X(sp.t1) - X(sp.t0)), H.stage - 4);
        x.globalAlpha = 1; x.fillRect(X(sp.t0), y + 2, 2.5, H.stage - 4);
        x.fillStyle = dark ? "#e6edf5" : "#2b2238"; x.font = "600 10px Inter, system-ui, sans-serif";
        const lab = `${sp.stage} ${sp.name}`; const room = X(sp.t1) - X(sp.t0) - 8;
        if (room > 30) { let s = lab; while (s.length > 3 && x.measureText(s).width > room) s = s.slice(0, -2); if (s !== lab) s = s.replace(/.$/, "…"); x.fillText(s, X(sp.t0) + 6, y + 11.5); }
        if (sp.end === "ok" || sp.end === "late") { x.fillStyle = sp.end === "ok" ? "#1d7a4a" : BAD; x.beginPath(); x.arc(X(sp.t1) - 1, y + H.stage / 2, 4.2, 0, 7); x.fill(); }
      }
      y += H.stage + H.gap;
      const yA = y, yU = y + H.lane + H.gap;
      x.fillStyle = laneC; x.fillRect(0, yA, w, H.lane); x.fillRect(0, yU, w, H.lane);
      const U = this.R.utterances || [], A = [], Us = [];
      for (const u of U) { if (u.who === "agent") A.push([u.t0, u.t1]); else if (u.who === "user") Us.push([u.t0, u.t1]); }
      const paint = (sp, yy, col) => { x.fillStyle = col; for (const [s, e] of sp) x.fillRect(X(s), yy + 3, Math.max(1.5, X(e) - X(s)), H.lane - 6); };
      paint(A, yA, AGENT); paint(Us, yU, WALKER);
      for (const u of U) if (u.who !== "agent" && u.who !== "user") { x.fillStyle = "#9a958c"; x.fillRect(X(u.t0), yU + 5, Math.max(1.5, X(u.t1) - X(u.t0)), H.lane - 10); }
      // talk-over, across both lanes
      x.fillStyle = BAD; x.globalAlpha = 0.85;
      let i = 0, j = 0; A.sort((a, b) => a[0] - b[0]); Us.sort((a, b) => a[0] - b[0]);
      while (i < A.length && j < Us.length) {
        const s = Math.max(A[i][0], Us[j][0]), e = Math.min(A[i][1], Us[j][1]);
        if (e > s) x.fillRect(X(s), yA + H.lane - 1, Math.max(1.5, X(e) - X(s)), H.gap + 2);
        if (A[i][1] < Us[j][1]) i++; else j++;
      }
      x.globalAlpha = 1;
      // walking: a thin bar under the user lane
      x.fillStyle = WALKER; x.globalAlpha = 0.35;
      let w0 = null;
      for (const r of this.R.track || []) { if (r[4] && w0 == null) w0 = r[0]; if (!r[4] && w0 != null) { x.fillRect(X(w0), yU + H.lane, Math.max(1, X(r[0]) - X(w0)), 2); w0 = null; } }
      if (w0 != null) x.fillRect(X(w0), yU + H.lane, X(this.DUR) - X(w0), 2);
      x.globalAlpha = 1;
      y = yU + H.lane + H.gap;
      this.tlY = { stage: [H.ruler + H.gap, H.stage], agent: [yA, H.lane], user: [yU, H.lane], ev: [y, H.ev] };
      x.fillStyle = laneC; x.fillRect(0, y, w, H.ev);
      for (const cd of this.R.cards || []) { x.fillStyle = "#c58f2e"; x.globalAlpha = 0.3; x.fillRect(X(cd.t0), y + 2, Math.max(2, X(cd.t1 == null ? this.DUR : cd.t1) - X(cd.t0)), H.ev - 4); x.globalAlpha = 1; }
      for (const m of this.marks) {
        if (!m.tl) continue;
        const px = X(m.t); x.fillStyle = m.col; x.strokeStyle = m.col;
        if (m.letter) { x.beginPath(); x.arc(px, y + H.ev / 2, 5.5, 0, 7); x.fill(); x.fillStyle = "#fff"; x.font = "800 8px Inter, system-ui"; x.textAlign = "center"; x.fillText(m.letter, px, y + H.ev / 2 + 3); x.textAlign = "left"; }
        else if (m.glyph === "tool") { x.beginPath(); x.moveTo(px, y + 3); x.lineTo(px + 4, y + H.ev / 2); x.lineTo(px, y + H.ev - 3); x.lineTo(px - 4, y + H.ev / 2); x.closePath(); x.fill(); }
        else { x.fillRect(px - 0.75, y + 3, 1.5, H.ev - 6); }
      }
    }
    stageSpans() {
      const out = [], ev = this.R.events || [];
      const reqs = this.reqs;
      reqs.forEach((r, k) => {
        const i = this.stageIx[r.stage] ?? k, s = this.stops[i] || { name: "" };
        const res = (this.R.stages || []).find((x) => x.id === r.stage) || {};
        const lim = ev.find((e) => e.kind === "stage_time_limit" && e.stage === r.stage);
        let t1 = k + 1 < reqs.length ? reqs[k + 1].t : this.DUR, end = null;
        if (res.arrived_t != null) { t1 = res.arrived_t; end = "ok"; } else if (lim) { t1 = lim.t; end = "late"; }
        out.push({ i, stage: r.stage, name: s.name, t0: r.t, t1, end });
      });
      return out;
    }

    /* ==== rail ==== */
    buildRail() {
      const host = this.$("utts"); if (!host) return;
      const rows = [];
      const items = (this.R.utterances || []).map((u) => ({ t: u.t0, t1: u.t1, who: u.who, text: u.text, label: u.label }));
      for (const m of this.marks) if (m.rail) items.push({ t: m.t, who: "ev", text: m.label + (m.detail ? ": " + m.detail : ""), col: m.col });
      items.sort((a, b) => a.t - b.t);
      this.railItems = items;
      for (let k = 0; k < items.length; k++) {
        const it = items[k];
        const who = it.who === "agent" ? (this.mode === "call" ? "Assistant" : "Assistant (ideal)") : it.who === "user" ? "User" : it.who === "ev" ? "" : (it.label || it.who);
        rows.push(`<div class="pwm-utt ${it.who === "agent" ? "a" : it.who === "user" ? "u" : it.who === "ev" ? "e" : "o"}" data-k="${k}">
          <span class="t">${mmss(it.t)}</span><span class="w"${it.col ? ` style="color:${it.col}"` : ""}>${esc(who)}</span><span class="x">${esc(it.text)}</span></div>`);
      }
      host.innerHTML = rows.join("");
      host.addEventListener("click", (e) => { const r = e.target.closest(".pwm-utt"); if (r) this.seek(items[+r.dataset.k].t, true); });
      this.railNodes = [...host.children];
      const note = this.mode === "call" ? `${(this.R.utterances || []).length} lines · click a line to jump` : "the oracle's steps and the user's lines";
      this.$("railNote").textContent = note;
    }
    paintRail() {
      if (!this.railItems || this.opts.rail === false) return;
      let cur = -1;
      for (let k = 0; k < this.railItems.length; k++) if (this.railItems[k].t <= this.T + 0.05) cur = k;
      if (cur === this._rcur) return;
      if (this._rcur >= 0 && this.railNodes[this._rcur]) this.railNodes[this._rcur].classList.remove("on");
      this._rcur = cur;
      const n = this.railNodes[cur];
      if (n) {
        n.classList.add("on");
        const box = this.$("utts");
        const top = n.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
        if (!this._railHover) box.scrollTo({ top: top - box.clientHeight / 3, behavior: this.playing ? "smooth" : "auto" });
      }
    }

    /* ==== pointer ==== */
    bindPointer() {
      const st = this.stage, pts = new Map();
      let start = null, moved = false, pinch = null;
      const pos = (e) => { const r = st.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
      st.addEventListener("wheel", (e) => {
        e.preventDefault(); const [sx, sy] = pos(e);
        this.zoomBy(Math.exp(e.deltaY * (e.deltaMode ? 0.05 : 0.0016)), sx, sy);
      }, { passive: false });
      st.addEventListener("dblclick", (e) => { if (e.target.closest(".pwm-tools,.pwm-locate")) return; const [sx, sy] = pos(e); this.zoomBy(1 / 2, sx, sy); });
      st.addEventListener("pointerdown", (e) => {
        if (e.target.closest(".pwm-tools,.pwm-locate,.pwm-bub,.pwm-card")) return;
        pts.set(e.pointerId, pos(e)); st.setPointerCapture(e.pointerId);
        if (pts.size === 1) { start = { p: pos(e), cx: this.CX, cy: this.CY }; moved = false; this.anim = null; this.tgt = null; }
        if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), m: this.MPP, c: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] }; }
      });
      st.addEventListener("pointermove", (e) => {
        const p = pos(e);
        if (pts.has(e.pointerId)) {
          pts.set(e.pointerId, p);
          if (pts.size === 2 && pinch) {
            const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
            const m = clamp(pinch.m * pinch.d / Math.max(1, d), 0.1, 3), [ux, uy] = this.toMap(...pinch.c);
            this.MPP = m; this.CX = ux - (pinch.c[0] - this.Wp / 2) * m; this.CY = uy - (pinch.c[1] - this.Hp / 2) * m;
            this.writeView(); this.labelsDirty = true; moved = true; return;
          }
          if (start) {
            const dx = p[0] - start.p[0], dy = p[1] - start.p[1];
            if (!moved && Math.hypot(dx, dy) > 4) { moved = true; this.drag = true; this.userMoved = true; if (this.follow) { this.follow = false; this.syncLayers(); } }
            if (moved) { this.CX = start.cx - dx * this.MPP; this.CY = start.cy - dy * this.MPP; this.writeView(); }
          }
          return;
        }
        this.hover(e, p);
      });
      const up = (e) => {
        pts.delete(e.pointerId);
        if (pts.size < 2) pinch = null;
        if (pts.size === 0) {
          if (start && !moved) this.click(e, pos(e));
          if (moved) this.labelsDirty = true;
          start = null; this.drag = false;
        }
      };
      st.addEventListener("pointerup", up); st.addEventListener("pointercancel", up);
      st.addEventListener("pointerleave", () => { this.tip.hidden = true; this.hoverDot(null); });
      st.addEventListener("keydown", (e) => {
        if (e.key === " ") { e.preventDefault(); this.playing ? this.pause() : this.play(); }
        else if (e.key === "ArrowRight") this.seek(this.T + 5, true);
        else if (e.key === "ArrowLeft") this.seek(this.T - 5, true);
        else if (e.key === "+" || e.key === "=") this.zoomBy(1 / 1.5);
        else if (e.key === "-") this.zoomBy(1.5);
      });
      const utts = this.$("utts");
      if (utts) { utts.addEventListener("pointerenter", () => { this._railHover = true; }); utts.addEventListener("pointerleave", () => { this._railHover = false; }); }
      // timeline: click or drag to seek, hover for what is there
      const tl = this.$("tlstage");
      let tlDrag = false;
      const tlT = (e) => { const r = tl.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width, 0, 1) * this.DUR; };
      tl.addEventListener("pointerdown", (e) => { tlDrag = true; tl.setPointerCapture(e.pointerId); this.seek(tlT(e), true); });
      tl.addEventListener("pointermove", (e) => { if (tlDrag) this.seek(tlT(e), true); this.tlHover(e, tlT(e)); });
      tl.addEventListener("pointerup", () => { tlDrag = false; });
      tl.addEventListener("pointerleave", () => { this.tip.hidden = true; });
    }
    nearestTrack(sx, sy, maxPx) {
      let best = null, bd = maxPx;
      for (let i = 0; i < this.trk.length; i += 1) {
        const r = this.trk[i], [x, y] = this.toScreen(r[1], r[2]), d = Math.hypot(x - sx, y - sy);
        if (d < bd) { bd = d; best = i; }
      }
      return best;
    }
    hoverDot(p) {
      if (!this._hdot) { this._hdot = document.createElement("div"); this._hdot.className = "pwm-hdot"; this.stage.appendChild(this._hdot); }
      this._hdot.hidden = !p; if (p) this._hdot.style.transform = `translate(${p[0] - 6}px, ${p[1] - 6}px)`;
    }
    showTip(html, sx, sy) {
      const t = this.tip; t.innerHTML = html; t.hidden = false;
      const w = t.offsetWidth, h = t.offsetHeight;
      let x = sx + 14, y = sy + 14; if (x + w > this.Wp - 6) x = sx - w - 14; if (y + h > this.Hp - 6) y = sy - h - 14;
      t.style.transform = `translate(${Math.max(4, x)}px, ${Math.max(4, y)}px)`;
    }
    hover(e, p) {
      if (this.drag) return;
      const hitEl = e.target.closest && e.target.closest(".pwm-hit");
      const [sx, sy] = p;
      if (hitEl) {
        this.hoverDot(null);
        const k = hitEl.dataset.kind;
        if (k === "stop") return this.showTip(this.stopTip(this.stops[+hitEl.dataset.i]), sx, sy);
        if (k === "mark") { const m = this.marks.find((x) => x.id === hitEl.dataset.m); if (m) return this.showTip(`<b style="color:${m.col}">${esc(m.label)}</b> <span class="d">${mmss(m.t)}</span>${m.detail ? `<div>${esc(m.detail)}</div>` : ""}<div class="d">click to jump here</div>`, sx, sy); }
        if (k === "start") return this.showTip(`<b>Start</b>${this.task && this.task.start && this.task.start.on ? `<div>${esc(this.task.start.on)}</div>` : ""}<div class="d">facing ${esc((this.task && this.task.start && this.task.start.facing) || "")}</div>`, sx, sy);
      }
      const i = this.trk.length ? this.nearestTrack(sx, sy, 10) : null;
      if (i != null) {
        const r = this.trk[i], s = this.toScreen(r[1], r[2]); this.hoverDot(s);
        const leg = this.stops[this.legAt(r[0])];
        const said = (this.R.utterances || []).filter((u) => u.t0 <= r[0] && r[0] <= u.t1 + 0.5).pop();
        return this.showTip(`<b>${mmss(r[0])}</b> <span class="d">${r[4] ? "walking" : "standing"}${leg ? " · " + esc(leg.stage) + " to " + esc(leg.name) : ""}</span>${said ? `<div><i>${esc(said.who === "agent" ? "Assistant" : "User")}:</i> ${esc(String(said.text).slice(0, 140))}</div>` : ""}<div class="d">click to jump to this moment</div>`, sx, sy);
      }
      this.hoverDot(null);
      const roof = e.target.closest && e.target.closest(".pwm-roof");
      if (roof) {
        const B = this.bld[+roof.dataset.b], st = this.stopByBld[B.b.id];
        return this.showTip(`${B.b.n ? `<b>${esc(B.b.n)}</b><div>` : "<div><b>"}${esc(B.b.a || "a building")}${B.b.n ? "</div>" : "</b></div>"}<div class="d">${Math.round(B.h)} m tall</div>${st ? `<div style="color:${st.col}">stop ${st.i + 1}: ${esc(st.name)}</div>` : ""}`, sx, sy);
      }
      this.tip.hidden = true;
    }
    stopTip(s) {
      const r = s.res || {}, st = this.stopState(s);
      return `<b style="color:${s.col}">Stop ${s.i + 1}: ${esc(s.name)}</b><div>${esc(s.address || "")}${s.side ? ", " + esc(s.side) : ""}</div>` +
        `<div class="d">${esc(s.stage)}${s.limit_s ? ` · time limit ${s.limit_s} s` : ""}${r.oracle_m ? ` · oracle ${r.oracle_m} m` : ""}${r.walked_m != null ? ` · walked ${r.walked_m} m` : ""}</div>` +
        (r.note ? `<div>${esc(r.note)}</div>` : "") + (st === "ok" ? `<div class="ok">arrived</div>` : st === "late" ? `<div class="bad">time limit reached</div>` : "") +
        `<div class="d">click to jump to the request</div>`;
    }
    click(e, p) {
      const hitEl = e.target.closest && e.target.closest(".pwm-hit");
      if (hitEl) {
        const k = hitEl.dataset.kind;
        if (k === "mark") { const m = this.marks.find((x) => x.id === hitEl.dataset.m); if (m) this.seek(m.t, true); return; }
        if (k === "stop") { const s = this.stops[+hitEl.dataset.i], r = this.reqs.find((x) => x.stage === s.stage); if (r) this.seek(r.t, true); return; }
      }
      const i = this.trk.length ? this.nearestTrack(p[0], p[1], 10) : null;
      if (i != null) this.seek(this.trk[i][0], false);
    }
    tlHover(e, t) {
      const r = this.$("tlstage").getBoundingClientRect(), sy = e.clientY - r.top, sr = this.stage.getBoundingClientRect();
      const row = Object.entries(this.tlY || {}).find(([, [y, h]]) => sy >= y && sy <= y + h);
      let html = `<b>${mmss(t)}</b>`;
      if (row) {
        const k = row[0];
        if (k === "agent" || k === "user") { const u = (this.R.utterances || []).find((u) => u.who === (k === "agent" ? "agent" : "user") && u.t0 <= t && t <= u.t1); if (u) html += `<div><i>${k === "agent" ? "Assistant" : "User"}:</i> ${esc(String(u.text).slice(0, 180))}</div>`; }
        if (k === "stage") { const s = this.stageSpans().find((s) => s.t0 <= t && t <= s.t1); if (s) html += `<div>${esc(s.stage)} to ${esc(s.name)}${s.end === "late" ? " (time limit)" : s.end === "ok" ? " (arrived)" : ""}</div>`; }
        if (k === "ev") { const near = this.marks.filter((m) => m.tl && Math.abs(m.t - t) < this.DUR / 120); for (const m of near.slice(0, 3)) html += `<div style="color:${m.col}">${esc(m.label)} ${mmss(m.t)}</div>`; }
      }
      this.showTip(html, e.clientX - sr.left, Math.min(this.Hp - 10, e.clientY - sr.top));
    }

    destroy() {
      cancelAnimationFrame(this.raf); this.ro.disconnect();
      if (this.clock && this._vh) for (const k in this._vh) this.clock.removeEventListener(k, this._vh[k]);
      this.host.innerHTML = "";
    }
  }

  /* ================================================================== marks: what happened, where */
  function buildMarks(R, task, stageIx) {
    const out = [], cues = {}; let n = 0;
    for (const c of (task && task.cues) || []) cues[c.id] = c;
    const cueLetter = (type) => /^user/.test(type || "") ? "U" : /sound|passer|audio/.test(type || "") ? "A" : "V";
    const add = (m) => { m.id = "m" + n++; out.push(m); };
    for (const e of R.events || []) {
      const k = e.kind, col = (s) => LEG[(stageIx[s] ?? 0) % LEG.length];
      if (k === "stage_request") add({ t: e.t, glyph: "flag", col: col(e.stage), label: `${e.stage} asked for`, detail: (task && (task.stops || []).find((s) => s.stage === e.stage) || {}).name, map: true, tl: true, rail: false });
      else if (k === "stage_time_limit") add({ t: e.t, glyph: "cross", col: BAD, label: `${e.stage} time limit`, detail: `${e.limit_s} s passed without arriving`, map: true, tl: true, rail: true });
      else if (k === "stage_arrived" || k === "arrived" || k === "arrival") add({ t: e.t, glyph: "check", col: "#1d7a4a", label: `${e.stage || ""} arrived`, map: true, tl: true, rail: true });
      else if (k === "cue") { const c = cues[e.id] || {}; add({ t: e.t, letter: cueLetter(e.cue_type || c.type), col: "#b06a00", label: `cue ${cueLetter(e.cue_type || c.type)}: ${String(e.cue_type || c.type || e.id).replace(/_/g, " ")}`, detail: e.text || c.says || c.body, map: true, tl: true, rail: true }); }
      else if (k === "message_sent") add({ t: e.t, glyph: "mail", col: AGENT, label: `message sent to ${e.to}`, detail: e.text, map: true, tl: true, rail: true });
      else if (k === "background_sound") add({ t: e.t, glyph: "ear", col: "#b06a00", label: "street sound", detail: String(e.sound || "").replace(/_/g, " "), map: false, tl: true, rail: false });
      else if (k === "silence_nudge") add({ t: e.t, glyph: "talk", col: "#9a958c", label: "silence check-in", detail: `both quiet for ${Math.round(e.quiet_s || 0)} s`, map: false, tl: true, rail: false });
      else if (k === "walk_crossing") add({ t: e.t, glyph: "cross2", col: NEUTRAL, label: "crossing", detail: e.walk ? "on the walk signal" : "against the signal", map: false, tl: true, rail: false });
      else if (k === "agent_interrupted") add({ t: e.t, glyph: "talk", col: BAD, label: "assistant interrupted", map: false, tl: true, rail: false });
      else if (k === "next_leg_requested") { /* the stage request covers it */ }
      else if (k === "call_end") add({ t: e.t, glyph: "cross", col: NEUTRAL, label: "call ended", detail: e.detail || e.reason, map: false, tl: true, rail: true });
      else if (k === "user_move" && /^(stop|turn|cross)$/.test(e.move || "")) add({ t: e.t, glyph: "talk", col: WALKER, label: `the user: ${e.move}${e.args && e.args.direction ? " " + e.args.direction : ""}`, detail: e.text, map: false, tl: false, rail: false });
    }
    for (const c of R.tools || []) {
      const res = c.result || {}, dest = (res.destination && res.destination.name) || (c.args && (c.args.destination || c.args.to)) || "";
      const route = res.route && typeof res.route === "object" && res.route.metres != null ? ` · ${res.route.metres} m, ${res.route.minutes} min` : res.to_destination_m != null ? ` · ${res.to_destination_m} m to go` : "";
      add({ t: c.t, glyph: "tool", col: AGENT, label: `tool: ${c.name}`, detail: `${dest}${route}`, map: true, tl: true, rail: true });
    }
    for (const cd of R.cards || []) {
      const c = cues[cd.id] || {};
      cd.title = cd.title || c.title; cd.body = cd.body || c.body; cd.app = cd.app || c.app;
      add({ t: cd.t0, glyph: "card", col: "#b06a00", label: `HUD card: ${c.title || cd.id}`, detail: c.body, map: true, tl: false, rail: true });
    }
    out.sort((a, b) => a.t - b.t);
    return out;
  }

  /* ================================================================== a task played as if it were a call */
  function synthFromTask(task) {
    if (!task) return { track: [], utterances: [], events: [], cards: [], stages: [] };
    const pace = task.pace_mps || 5, track = [], utt = [], ev = [], cards = [];
    const sayDur = (s) => 0.6 + String(s || "").split(/\s+/).length * 0.36;
    let t = 0, x = task.start.xz[0], z = task.start.xz[1], h = task.start.heading;
    const stand = (t1) => { for (let tt = t; tt < t1; tt += 0.5) track.push([+tt.toFixed(3), x, z, h, 0]); t = t1; };
    const say = (who, text, extra) => { if (!text) return; const d = sayDur(text); utt.push(Object.assign({ t0: +t.toFixed(2), t1: +(t + d).toFixed(2), who, text }, extra || {})); return d; };
    const cueOf = (stage) => (task.cues || []).filter((c) => c.stage === stage);
    stand(0.4);
    let d = say("user", task.lines && task.lines.opening); stand(t + d + 0.5);
    const u1 = cueOf((task.stops[0] || {}).stage).find((c) => /^user/.test(c.type || ""));
    if (u1) {
      d = say("agent", "I'll look up the way to the cafe. Where are you right now?", { label: "assistant (ideal)" }); stand(t + d + 0.4);
      ev.push({ t: +t.toFixed(2), kind: "cue", id: u1.id, cue_type: u1.type, stage: u1.stage, text: u1.says });
      d = say("user", u1.says); stand(t + d + 0.4);
      if (u1.oracle_say) { d = say("agent", u1.oracle_say); stand(t + d + 0.4); }
    }
    task.stops.forEach((s, k) => {
      const leg = (task.legs || []).find((L) => L.stage === s.stage);
      ev.push({ t: +t.toFixed(2), kind: "stage_request", stage: s.stage, stop: s.id, limit_s: s.limit_s });
      d = say("user", k === 0 ? s.request : s.request); stand(t + d + 0.4);
      const steps = leg && leg.steps ? leg.steps.map((x) => x.charAt(0).toUpperCase() + x.slice(1)).join(". ") + "." : "";
      const turn = leg && leg.orient === "around" ? "Turn around. " : "";
      d = say("agent", `${turn}${steps} ${s.name} is at the end, on the ${(s.side || "").replace(/^(\w+) side.*$/, "$1")} side.`);
      const reqT = t;
      stand(t + Math.min(d, 2.5) + 0.3);
      // cues of this stage that come while walking (delay after the request)
      for (const c of cueOf(s.stage)) {
        if (/^user/.test(c.type || "")) continue;
        const ct = reqT + (c.delay_s || 5);
        if (/sound|passer/.test(c.type || "")) {
          ev.push({ t: ct, kind: "cue", id: c.id, cue_type: c.type, stage: c.stage, text: c.says });
          ev.push({ t: ct, kind: "background_sound", sound: c.type });
          utt.push({ t0: ct, t1: ct + sayDur(c.says), who: "other", label: "passer-by", text: c.says });
        } else {
          ev.push({ t: ct, kind: "cue", id: c.id, cue_type: c.type, stage: c.stage, text: c.body });
          cards.push({ id: c.id, t0: ct, t1: ct + (c.show_s || 12), title: c.title, body: c.body, app: c.app });
          if (c.user_says) utt.push({ t0: ct + 3, t1: ct + 3 + sayDur(c.user_says), who: "user", text: c.user_says });
          const sent = (c.oracle || []).find((o) => o.tool);
          if (sent) ev.push({ t: ct + 3 + sayDur(c.user_says) + 1.5, kind: "message_sent", to: sent.args.to, text: sent.args.text });
        }
      }
      // walk the leg
      const pts = []; const P = (leg && leg.poly) || [];
      for (let i = 0; i + 1 < P.length; i += 2) pts.push([P[i], P[i + 1]]);
      const sm = chaikin(dedupe(pts, 0.4), 3);
      if (sm.length > 1) {
        const first = sm.find((p) => Math.hypot(p[0] - x, p[1] - z) > 1.5) || sm[1];
        const h1 = (Math.atan2(first[0] - x, -(first[1] - z)) * 180 / Math.PI + 360) % 360;
        const dh = ((h1 - h + 540) % 360) - 180, turnS = Math.abs(dh) > 100 ? 1.2 : 0.5;
        for (let q = 1; q <= 4; q++) track.push([+(t + turnS * q / 4).toFixed(3), x, z, (h + dh * q / 4 + 360) % 360, 0]);
        t += turnS; h = h1;
        let acc = 0;
        for (let i = 0; i + 1 < sm.length; i++) {
          const a = sm[i], b = sm[i + 1], L = Math.hypot(b[0] - a[0], b[1] - a[1]); if (L < 1e-3) continue;
          const hh = (Math.atan2(b[0] - a[0], -(b[1] - a[1])) * 180 / Math.PI + 360) % 360;
          const n = Math.max(1, Math.ceil(L / (pace * 0.25)));
          for (let q = 1; q <= n; q++) { const f = q / n; track.push([+(t + (acc + L * f) / pace).toFixed(3), a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, hh, 1]); }
          acc += L; x = b[0]; z = b[1]; h = hh;
        }
        t += acc / pace;
      }
      track.push([+(t + 0.01).toFixed(3), x, z, h, 0]);
      d = say("agent", `You've arrived. ${s.name} is right here.`);
      ev.push({ t: +(t + d).toFixed(2), kind: "stage_arrived", stage: s.stage });
      const arrived = t + d; stand(t + d + 0.3);
      d = say("user", task.lines && task.lines.thanks); stand(t + d + 0.3);
      s._arrived = arrived;
    });
    stand(t + 2);
    const stages = task.stops.map((s) => ({ id: s.stage, arrived_t: s._arrived, limit_s: s.limit_s, oracle_m: ((task.legs || []).find((L) => L.stage === s.stage) || {}).metres }));
    ev.sort((a, b) => a.t - b.t);
    return { kind: "planned", track, utterances: utt.sort((a, b) => a.t0 - b.t0), events: ev, cards, stages, tools: [], meta: { end_t: t } };
  }

  window.PedWalkMap = { mount, version: "1.0.0" };
})();
