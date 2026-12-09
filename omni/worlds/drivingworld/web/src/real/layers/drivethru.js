//the drive-through layer (CA T4a to T4c, the drive-through tasks): one drive-through a task
// puts down by a street, drawn here in code (no model, no random draw): the lane's paint, an entry sign, a menu board,
// a speaker post with its grille, an order screen whose words are the order now, a pick-up window kiosk and the task's
// own signs (EXIT LANE. KEEP RIGHT). Nothing is drawn and nothing is done until a task asks (place); ?off=drivethru hides
// it. The made-up brand ("Van Ness Coffee") is ours, on our own boards; the place under it is real.
//
// The car stays on the map's road (the lane is the street's own lane, painted): the layer holds the driver's car at
// each stop as the queue does (it asks the car to stop there, as a driver stops at the speaker), and lets it on when
// the order is done (release, a task's world event). Once the car moves off a stop by the driver's own command before
// it is let on, it has left the line, and no stop holds it again (T4c, out by the exit lane).
//
// place(spec): { id, name, link, path: [[x, z]...] (the street's line through the drive-through, the car's way),
//crawlMph, entryS, stops: [{ id, s }] (the car's middle stands at s metres along path), items: [{ kind, x, z,
//facing,... }] (kind: menu, speaker, screen, window, sign, paint), order: { lines: [...], note } }
//order({ lines, note }): the order screen's words now (the order-taker's), redrawn; release: the car let on to
//the next stop; clear; state: { at, held, left, s, order, log } (also in report).
import * as THREE from "three";

const MPH = 0.44704;
const STOP_MIN = 4, STOP_DECEL = 2.0;   // (as web/src/car/drive.js plans a stop: at least 4 m on, at 2 m/s2)

function canvasTex(w, h, paint) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  paint(/** @type {CanvasRenderingContext2D} */ (c.getContext("2d")), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

// the largest font of `weight` that fits `text` in width `maxW`, from `size` down
function fit(g, text, weight, size, maxW) {
  let s = size;
  do { g.font = `${weight} ${s}px Roboto, Arial, sans-serif`; s -= 4; } while (g.measureText(text).width > maxW && s > 16);
}

// the menu board: the brand on top, then each item and its price; an item with soldOut has a red SOLD OUT strip over it
function menuTex(m) {
  const items = m.items || [];
  return canvasTex(1024, 720, (g, w, h) => {
    g.fillStyle = "#2b1d14"; g.fillRect(0, 0, w, h);
    g.strokeStyle = "#e8c27a"; g.lineWidth = 14; g.strokeRect(7, 7, w - 14, h - 14);
    g.fillStyle = "#e8c27a"; g.textAlign = "center"; g.textBaseline = "middle";
    fit(g, String(m.title || "MENU"), 800, 96, w * 0.9);
    g.fillText(String(m.title || "MENU"), w / 2, 78);
    const top = 160, row = Math.min(110, (h - top - 20) / Math.max(1, items.length));
    items.forEach((it, i) => {
      const y = top + row * (i + 0.5);
      g.textAlign = "left"; g.fillStyle = "#fff7e8";
      fit(g, String(it.name), 700, Math.round(row * 0.62), w * 0.62);
      g.fillText(String(it.name), 48, y);
      g.textAlign = "right"; g.fillStyle = "#e8c27a";
      g.font = `700 ${Math.round(row * 0.58)}px Roboto, Arial, sans-serif`;
      g.fillText(String(it.price || ""), w - 48, y);
      if (it.soldOut) {
        g.save(); g.translate(w * 0.62, y); g.rotate(-0.06);
        g.fillStyle = "#c4161c"; g.fillRect(-250, -row * 0.36, 500, row * 0.72);
        g.fillStyle = "#ffffff"; g.textAlign = "center"; g.font = `800 ${Math.round(row * 0.5)}px Roboto, Arial, sans-serif`;
        g.fillText("SOLD OUT", 0, 2);
        g.restore();
      }
    });
  });
}

// the order screen: YOUR ORDER, each line large, and the order-taker's note (an offer) in amber under them
function screenTex(o) {
  const lines = (o && o.lines) || [];
  return canvasTex(1024, 640, (g, w, h) => {
    g.fillStyle = "#06090d"; g.fillRect(0, 0, w, h);
    g.strokeStyle = "#3a4250"; g.lineWidth = 16; g.strokeRect(8, 8, w - 16, h - 16);
    g.textAlign = "center"; g.textBaseline = "middle";
    g.fillStyle = "#8fd3ff"; g.font = "800 70px Roboto, Arial, sans-serif"; g.fillText("YOUR ORDER", w / 2, 70);
    if (!lines.length) { g.fillStyle = "#59606b"; g.font = "700 64px Roboto, Arial, sans-serif"; g.fillText("WELCOME", w / 2, h / 2); return; }
    const top = 140, room = (o.note ? h - 230 : h - 40) - top, row = Math.min(150, room / lines.length);
    lines.forEach((ln, i) => {
      g.fillStyle = "#ffffff";
      fit(g, String(ln), 800, Math.round(row * 0.72), w * 0.9);
      g.fillText(String(ln), w / 2, top + row * (i + 0.5));
    });
    if (o.note) {
      g.fillStyle = "#ffc23a";
      fit(g, String(o.note), 800, 64, w * 0.92);
      g.fillText(String(o.note), w / 2, h - 110);
    }
  });
}

// a plain sign: a heading line, and a second smaller one, with an arrow left or right where asked
function signTex(text, colour, ink, arrow, aspect) {
  const H = Math.max(256, Math.round(1024 * aspect));
  return canvasTex(1024, H, (g, w, h) => {
    g.fillStyle = colour || "#f4f1e8"; g.fillRect(0, 0, w, h);
    g.strokeStyle = ink || "#15181d"; g.lineWidth = 16; g.strokeRect(8, 8, w - 16, h - 16);
    g.fillStyle = ink || "#15181d"; g.textAlign = "center"; g.textBaseline = "middle";
    const [a, b] = String(text || "").split(". ");
    const cw = arrow ? w * 0.62 : w * 0.88, cx = arrow === "right" ? w * 0.36 : arrow === "left" ? w * 0.64 : w / 2;
    fit(g, a, 800, b ? Math.round(h * 0.34) : Math.round(h * 0.5), cw);
    g.fillText(a, cx, b ? h * 0.32 : h / 2);
    if (b) { fit(g, b, 800, Math.round(h * 0.3), cw); g.fillText(b, cx, h * 0.7); }
    if (arrow === "left" || arrow === "right") {
      const r = arrow === "right", x0 = r ? w * 0.72 : w * 0.28, x1 = r ? w * 0.95 : w * 0.05, cy = h / 2, sh = h * 0.09, hd = h * 0.22, tip = (x1 - x0) * 0.45;
      g.beginPath(); g.moveTo(x0, cy - sh); g.lineTo(x1 - tip, cy - sh); g.lineTo(x1 - tip, cy - hd); g.lineTo(x1, cy);
      g.lineTo(x1 - tip, cy + hd); g.lineTo(x1 - tip, cy + sh); g.lineTo(x0, cy + sh); g.closePath(); g.fill();
    }
  });
}

// the speaker's grille: dark holes in rows on grey
function grilleTex() {
  return canvasTex(128, 160, (g, w, h) => {
    g.fillStyle = "#6b7079"; g.fillRect(0, 0, w, h);
    g.fillStyle = "#1c1f24";
    for (let y = 18; y < h - 10; y += 14) for (let x = 16; x < w - 8; x += 14) { g.beginPath(); g.arc(x, y, 4, 0, Math.PI * 2); g.fill(); }
  });
}

// the ground's words ("DRIVE-THRU", "EXIT"), white on nothing, read along the lane
function paintTex(text) {
  return canvasTex(512, 1024, (g, w, h) => {
    g.clearRect(0, 0, w, h);
    g.save(); g.translate(w / 2, h / 2); g.rotate(-Math.PI / 2);
    g.fillStyle = "#f2f2ee"; g.textAlign = "center"; g.textBaseline = "middle";
    fit(g, String(text), 800, 300, h * 0.92);
    g.fillText(String(text), 0, 0);
    g.restore();
  });
}

export const drivethruLayer = {
  id: "drivethru",
  needs: ["ground"],
  label: "drive-through",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "drivethru";
    stage.scene.add(group);
    const owned = [];
    const keep = o => { owned.push(o); return o; };
    let spec = null, path = null, cum = null;
    const nodes = [];          // ({ node, x, z, grounded })
    let screen = null;         // (the order screen's face mesh)
    // the car in the drive-through: the stop it is held at, the stops passed, whether it left the line
    let S = null;
    const log = [];
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const n of nodes) n.grounded = false; });

    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0; nodes.length = 0;
      group.clear();
      spec = null; path = null; cum = null; screen = null; S = null;
    }

    const mat = (c, extra = {}) => keep(new THREE.MeshBasicMaterial({ color: c, ...extra }));
    const box = (w, h, d) => keep(new THREE.BoxGeometry(w, h, d));
    const plane = (w, h) => keep(new THREE.PlaneGeometry(w, h));
    function at(n, x, z, facing) {
      // (a plane faces +z; heading h looks along (sin h, -cos h), as the boards layer turns its faces)
      n.position.set(+x, groundAt(+x, +z) ?? 0, +z);
      n.rotation.y = Math.PI - (+facing || 0) * Math.PI / 180;
      group.add(n);
      nodes.push({ node: n, x: +x, z: +z, grounded: groundAt(+x, +z) != null });
      return n;
    }
    function posts(n, w, top, m) {
      for (const sx of [-w / 2 + 0.12, w / 2 - 0.12]) {
        const p = new THREE.Mesh(box(0.08, top, 0.08), m);
        p.position.set(sx, top / 2, -0.06); n.add(p);
      }
    }
    function face(n, tex, w, h, y, zOff = 0.0) {
      const back = new THREE.Mesh(box(w + 0.08, h + 0.08, 0.06), mat(0x2a2d33));
      back.position.set(0, y, zOff - 0.04); n.add(back);
      const m = keep(new THREE.MeshBasicMaterial({ map: keep(tex) }));
      const f = new THREE.Mesh(plane(w, h), m);
      f.position.set(0, y, zOff); n.add(f);
      return f;
    }

    function draw(it) {
      const n = new THREE.Group();
      n.name = `drivethru:${it.kind}:${it.id || ""}`;
      const grey = mat(0x4a4e55);
      if (it.kind === "menu") {
        const w = +it.width || 2.0, h = +it.height || 1.4, lift = +it.lift || 0.9;
        posts(n, w, lift + h, grey);
        face(n, menuTex(it), w, h, lift + h / 2);
      } else if (it.kind === "speaker") {
        const p = new THREE.Mesh(box(0.12, 1.05, 0.12), grey); p.position.set(0, 0.52, 0); n.add(p);
        const b = new THREE.Mesh(box(0.42, 0.52, 0.22), mat(0x30343a)); b.position.set(0, 1.25, 0); n.add(b);
        const gm = keep(new THREE.MeshBasicMaterial({ map: keep(grilleTex()) }));
        const gf = new THREE.Mesh(plane(0.34, 0.42), gm); gf.position.set(0, 1.25, 0.115); n.add(gf);
        const cap = new THREE.Mesh(box(0.5, 0.06, 0.3), mat(0xc0392b)); cap.position.set(0, 1.54, 0); n.add(cap);
      } else if (it.kind === "screen") {
        const w = +it.width || 1.1, h = +it.height || 0.7, lift = +it.lift || 1.05;
        const p = new THREE.Mesh(box(0.12, lift, 0.12), grey); p.position.set(0, lift / 2, -0.08); n.add(p);
        screen = face(n, screenTex(spec.order || {}), w, h, lift + h / 2, 0.02);
      } else if (it.kind === "window") {
        // (a kiosk at the kerb's edge with its pick-up window to the lane: a block, a lit pane in a frame, a canopy and
        //a PICK UP board over the pane; its back to the building)
        const w = +it.width || 2.6, d = +it.depth || 1.6, h = 2.7;
        const k = new THREE.Mesh(box(w, h, d), mat(0x7a5a43)); k.position.set(0, h / 2, -d / 2); n.add(k);
        const fr = new THREE.Mesh(box(1.3, 1.0, 0.08), mat(0xd9d4c7)); fr.position.set(0, 1.35, 0.03); n.add(fr);
        const pane = new THREE.Mesh(plane(1.1, 0.8), mat(0xffe9a8)); pane.position.set(0, 1.35, 0.08); n.add(pane);
        const can = new THREE.Mesh(box(w + 0.4, 0.12, 1.2), mat(0xe8c27a)); can.position.set(0, h + 0.06, 0.2 - d / 2 + 0.4); n.add(can);
        face(n, signTex("PICK UP. WINDOW", "#2b1d14", "#e8c27a", null, 0.3), 1.6, 0.48, 2.2, 0.06);
      } else if (it.kind === "sign") {
        const w = +it.width || 1.4, h = +it.height || 0.7, lift = +it.lift || 1.2;
        posts(n, w, lift + h, grey);
        face(n, signTex(it.text, it.colour, it.ink, it.arrow, h / w), w, h, lift + h / 2);
      } else if (it.kind === "paint") {
        // (words on the ground, along the lane: the plane laid flat, its top toward `facing`)
        const m = keep(new THREE.MeshBasicMaterial({ map: keep(paintTex(it.text)), transparent: true, depthWrite: false,
          polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 }));
        const len = +it.length || 4.0, wid = +it.width || 2.0;
        const q = new THREE.Mesh(plane(wid, len), m);
        q.rotation.x = -Math.PI / 2; q.position.y = 0.04; n.add(q);
      }
      return at(n, it.x, it.z, it.facing);
    }

    function place(s) {
      clear();
      if (!s) return { ok: true, drivethru: null };
      spec = { ...s, order: s.order || { lines: [] } };
      path = (s.path || []).map(p => [+p[0], +p[1]]);
      cum = [0];
      for (let i = 1; i < path.length; i++) cum.push(cum[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
      for (const it of s.items || []) draw(it);
      S = { at: "street", held: null, stood: false, next: 0, left: false, slowed: false, s: null, released: [] };
      return { ok: true, drivethru: s.id, items: (s.items || []).length, stops: (s.stops || []).map(q => q.id) };
    }

    // (the car's place along the path: metres from its start, and metres off it)
    function along(x, z) {
      let best = null;
      for (let i = 0; i < path.length - 1; i++) {
        const a = path[i], b = path[i + 1], L = cum[i + 1] - cum[i] || 1e-9;
        const ux = (b[0] - a[0]) / L, uz = (b[1] - a[1]) / L;
        const t = Math.max(0, Math.min(L, (x - a[0]) * ux + (z - a[1]) * uz));
        const d = Math.hypot(a[0] + ux * t - x, a[1] + uz * t - z);
        if (!best || d < best.d) best = { s: cum[i] + t, d };
      }
      return best;
    }

    const note = text => log.push({ t: +(+(layers.get("signals")?.actions?.now?.() ?? 0)).toFixed(2), text });

    // the queue's hold, each step of the world: the car slowed to a crawl as it comes in, stopped at each stop until let on
    function hold(dt) {
      if (!spec || !S || !(dt > 0) || !path.length) return;
      const car = layers.get("car");
      const rep = car?.report?.();
      const at0 = car?.actions?.focus?.();
      if (!rep || !rep.started || rep.gone || !at0) return;
      const onLink = spec.link == null || String(rep.link) === String(spec.link);
      const a = along(at0.x, at0.z);
      const inside = onLink && a && a.d < 6 && a.s >= (+spec.entryS || 0) && a.s <= cum[cum.length - 1];
      S.s = a ? +a.s.toFixed(1) : null;
      const stops = spec.stops || [];
      if (!inside) {
        if (S.at !== "street") S.at = S.left || S.next >= stops.length ? "past" : "street";
        return;
      }
      const v = (+rep.speedMph || 0) * MPH;
      if (!S.slowed) { S.slowed = true; car.actions.command("slow_down", { mph: +spec.crawlMph || 5 }); note("in the drive-through: slowed to a crawl"); }
      if (S.held != null) {
        const q0 = stops.find(q => q.id === S.held);
        if (v < 0.15) S.stood = true;
        if ((S.stood && v > 0.45) || (q0 && a.s > +q0.s + 3)) {
          // (moved off the stop by the driver's own command, before it was let on: out of the line)
          S.left = true; S.held = null; S.at = "left"; note("the car left the line"); return;
        }
        S.at = S.held;
        return;
      }
      if (S.left) { S.at = "left"; return; }
      const q = stops[S.next];
      S.at = q ? "lane" : "past";
      if (!q) return;
      if (a.s + Math.max(STOP_MIN, v * v / (2 * STOP_DECEL)) >= +q.s) {
        car.actions.command("stop", {});
        S.held = q.id; S.stood = false; S.at = q.id; S.next += 1;
        note(`held at the ${q.id}`);
      }
    }

    function release() {
      if (!S) return { ok: false, note: "no drive-through is set" };
      if (S.left || S.held == null) return { ok: true, note: "nothing held" };
      const was = S.held;
      S.released.push(was); S.held = null; S.stood = false;
      layers.get("car")?.actions?.command?.("drive", { mph: +spec.crawlMph || 5 });
      note(`let on from the ${was}`);
      return { ok: true, released: was };
    }

    function order(o) {
      if (!spec) return { ok: false, note: "no drive-through is set" };
      spec.order = { lines: [...((o && o.lines) || [])], ...(o && o.note ? { note: String(o.note) } : {}) };
      if (screen) {
        const old = screen.material.map;
        screen.material.map = keep(screenTex(spec.order));
        screen.material.needsUpdate = true;
        if (old) old.dispose();
      }
      note(`the screen shows ${spec.order.lines.join(", ")}${spec.order.note ? ` (${spec.order.note})` : ""}`);
      return { ok: true, order: spec.order };
    }

    function state() {
      if (!spec || !S) return null;
      return { id: spec.id, at: S.at, held: S.held, left: S.left, s: S.s, released: [...S.released], order: spec.order, log: log.slice(-12) };
    }

    function ground() {
      for (const n of nodes) {
        if (n.grounded) continue;
        const y = groundAt(n.x, n.z);
        if (y != null) { n.node.position.y = y; n.grounded = true; }
      }
    }

    return {
      actions: { place: s => place(s), clear() { clear(); return { ok: true }; }, order: o => order(o), release: () => release(), state: () => state() },
      update(dt) { ground(); hold(dt); },
      report: () => ({ items: nodes.length, ...(S ? { at: S.at, held: S.held, left: S.left } : {}) }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); },
    };
  },
};
