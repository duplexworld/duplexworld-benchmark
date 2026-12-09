// Copied from NYC World, commit 5276221, web/src/real/layers/ads.js (the real-ads layer, SPEECH-389), and adapted:
//the task boards layer (the errand tasks), notices a task puts up by the road, as drive.boards lists them.
// for a car, a board stands on two posts on the pavement, its face looking the way the car comes (a shop's notice, an
// A-board), its
// words drawn here on the face. A notice "CLOSED. Now at the Old Mint" is drawn as a heading ("CLOSED.", large, red)
// over the rest (smaller, dark, wrapped), so the heading reads from further than the rest: the small print is what the
// driver cannot read from his seat and the assistant must read from the dashcam picture. Nothing is up until a task
// asks (place); ?off=boards hides them.
//
// Actions: place(boards) puts up [{ id, x, z, facing, text, width?, height?, lift?, colour?, ink?, arrow? }] (facing: the
//heading the face looks toward, degrees clockwise from north, as the car's), replacing any up before; clear; list;
//corners each face's four corners in world metres. report: boards (how many are up).
//arrow (the blocker tasks): "left" or "right", a thick arrow beside the rest of the words, the way the
// detour goes, as on a DETOUR sign (MUTCD M4-9): "ROAD CLOSED. DETOUR" with arrow "right" reads ROAD CLOSED in red over
// DETOUR and an arrow to the right. The face's canvas keeps the board's own shape (1024 wide, as tall as the board is
// for its width; a 4 by 3 board, the errand notices', is drawn exactly as before).
import * as THREE from "three";
import { levelAt, liftAt } from "../roadnet.js";

const W = 1.2, H = 0.9, LIFT = 0.7, POST = 0.06;

// the face: the heading (the words up to the first full stop) large and red, the rest wrapped below it
function face(text, colour, ink, arrow = null, aspect = 0.75, plain = false) {
  const c = document.createElement("canvas");
  c.width = 1024; c.height = Math.max(256, Math.round(1024 * aspect));
  const k = c.height / 768;   // (the layout below was made for 1024 by 768)
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = colour; g.fillRect(0, 0, c.width, c.height);
  g.strokeStyle = "#20242a"; g.lineWidth = 18; g.strokeRect(9, 9, c.width - 18, c.height - 18);
  const s = String(text || "");
  const cut = s.indexOf(". ");
  const head = cut > 0 ? s.slice(0, cut + 1) : s, rest = cut > 0 ? s.slice(cut + 2) : "";
  g.textAlign = "center"; g.textBaseline = "middle";
  let size = Math.round((rest ? 230 : 180) * k);
  do { g.font = `800 ${size}px Roboto, Arial, sans-serif`; size -= 6; } while (g.measureText(head).width > c.width * 0.88 && size > 30);
  g.fillStyle = rest && !plain ? "#c0141c" : ink;   // (an advert's heading in its own ink, plain)
  g.fillText(head, c.width / 2, rest ? 190 * k : c.height / 2);
  if (rest && (arrow === "left" || arrow === "right")) {
    // (the rest, one line, beside a thick arrow the way the detour goes: the arrow on that side)
    const top = 340 * k, h = c.height - top - 40 * k, right = arrow === "right";
    let body = Math.round(h * 0.62);
    do { g.font = `800 ${body}px Roboto, Arial, sans-serif`; body -= 4; } while (g.measureText(rest).width > c.width * 0.5 && body > 30);
    g.fillStyle = ink;
    g.fillText(rest, right ? c.width * 0.31 : c.width * 0.69, top + h / 2);
    const x0 = right ? c.width * 0.6 : c.width * 0.4, x1 = right ? c.width * 0.95 : c.width * 0.05, cy = top + h / 2;
    const shaft = h * 0.17, head = h * 0.42, tip = (x1 - x0) * 0.42;
    g.beginPath();
    g.moveTo(x0, cy - shaft); g.lineTo(x1 - tip, cy - shaft); g.lineTo(x1 - tip, cy - head); g.lineTo(x1, cy);
    g.lineTo(x1 - tip, cy + head); g.lineTo(x1 - tip, cy + shaft); g.lineTo(x0, cy + shaft); g.closePath();
    g.fill();
  } else if (rest) {
    // the rest, wrapped to the face's width, as large as fits in the lower part
    let body = 92, lines = [];
    for (; body >= 30; body -= 4) {
      g.font = `600 ${body}px Roboto, Arial, sans-serif`;
      lines = [];
      let line = "";
      for (const w of rest.split(/\s+/)) {
        const tryLine = line ? `${line} ${w}` : w;
        if (g.measureText(tryLine).width > c.width * 0.86 && line) { lines.push(line); line = w; } else line = tryLine;
      }
      if (line) lines.push(line);
      if (lines.length * body * 1.15 <= c.height - 380 * k) break;
    }
    g.fillStyle = ink;
    lines.forEach((ln, i) => g.fillText(ln, c.width / 2, 380 * k + body * 0.6 + i * body * 1.15));
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

export const boardsLayer = {
  id: "boards",
  needs: ["ground"],
  label: "task boards",
  async build({ stage, layers }) {
    const ground = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    //(dr-h16 and dr-e15's boards, put up at the first request while the car still stood at its start: no
    //ground tile at the board was in yet, the ground's height stood in 0 there, and the board stood at 0 for the
    //whole drive, 6 to 11 m under Oakland's streets and 4 m under Treasure Island's, never in the dashcam's picture.
    //The loaded tile's height only, null while none is in (the ground's detail; its height where it has none).)
    const detail = (x, z) => { const a = layers.get("ground")?.actions; return a?.detail ? a.detail(x, z) : a?.height?.(x, z) ?? null; };
    // Where a board stands: { y, deck } (deck: the deck's height where it stands on one, else null), or undefined while
    // the network round it is not in yet.
    //(signs2: a board by a raised road, a bridge's deck or a viaduct drawn at its own height, stood on the
    //ground under it, out of the driver's sight (the Bay Bridge's LANES CLOSED board 50 m below the upper deck). It
    //stands at that road's height where the road nearest it, among those whose traffic comes up to its face (within
    //45 degrees), is one drawn at its own level over the ground; a board by a street under a deck keeps the ground,
    //that street being nearer.)
    //(dr-h16 and dr-e15: the ground at the board is height's, the loaded tile's or else the far view's
    //coarse one, as before, so a board standing right today does not move. Only where neither is in yet, where
    //height said 0, it is the ground under the nearest road within 60 m that is drawn on the ground (its level less
    //its lift, the solver's numbers the tile will draw it at), in any direction: a deck, a bridge or a tunnel (drawn
    //at its own level, liftAt null) is never that road, so a board on a street under a freeway stays at the street.
    //A placed board stands on its tile when it comes in (the ground's subscribe, below), as before.)
    const stand = (x, z, facing) => {
      const net = layers.isOn?.("roadnet") ? layers.get("roadnet")?.actions?.net?.() : null;
      if (!net?.edges?.length) return undefined;
      const fx = Math.sin(facing * Math.PI / 180), fz = -Math.cos(facing * Math.PI / 180);
      let best = null, bestD = 18 * 18, street = null, streetD = 60 * 60, any = false;
      for (const e of net.edges) {
        for (let k = 0; k < e.px.length - 1; k++) {
          const ax = e.px[k], az = e.pz[k], dx = e.px[k + 1] - ax, dz = e.pz[k + 1] - az, n = Math.hypot(dx, dz) || 1e-9;
          const t = Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / (n * n)));
          const d2 = (ax + t * dx - x) ** 2 + (az + t * dz - z) ** 2;
          if (d2 < 60 * 60) any = true;
          if (d2 < streetD) {
            const s = e.cum[k] + t * n, lift = liftAt(e, s);
            if (lift !== null) { streetD = d2; street = levelAt(e, s) - lift; }
          }
          if (d2 >= bestD || (dx * fx + dz * fz) / n > -0.7) continue;
          bestD = d2; best = { e, s: e.cum[k] + t * n };
        }
      }
      if (!any) return undefined;
      const tile = detail(x, z), far = tile === null ? layers.get("far")?.actions?.height?.(x, z) : null;
      const g = tile !== null ? tile : Number.isFinite(far) ? far : street ?? ground(x, z);
      if (best && liftAt(best.e, best.s) === null) {
        const y = levelAt(best.e, best.s);
        if (g == null || y > g + 2) return { y, deck: y };
      }
      return { y: g, deck: null };
    };
    const group = new THREE.Group();
    group.name = "boards";
    stage.scene.add(group);
    const postMat = new THREE.MeshBasicMaterial({ color: 0x3a3d44 });
    const backMat = new THREE.MeshBasicMaterial({ color: 0x55585f });
    const frameMat = new THREE.MeshBasicMaterial({ color: 0xb9bcc2 });   // (a poster's aluminium frame)
    const postGeo = new THREE.BoxGeometry(POST, 1, POST);
    const faceGeo = new THREE.PlaneGeometry(1, 1);
    const backGeo = new THREE.BoxGeometry(1, 1, 0.04);
    /** @type {{ id: string, x: number, z: number, facing: number, text: string, width: number, height: number, lift: number, grounded: boolean, fixed: boolean, deck: number | null, style?: string, arrow?: string, node: THREE.Group }[]} */
    let up = [];
    /** @type {Map<string, THREE.Mesh>} */
    const faces = new Map();
    const owned = [];
    // (each ground tile in or out lifts the boards again at the next update, as the road signs' posts, signs.js)
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const r of up) if (!r.fixed) r.grounded = false; });

    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      faces.clear();
      up = [];
    }

    function board(b, during = false) {
      const node = new THREE.Group();
      // (a board put up during a drive stands at the ground's height then, or, where its ground tile is not in
      //yet, at the camera's ground (the car's), and stays: a tile coming in later at a moment the manual clock does not
      //fix would lift it at a different frame in a replay)
      const st = stand(+b.x, +b.z, +b.facing || 0);
      let y0 = st ? st.y : ground(+b.x, +b.z);
      const fixed = during;
      if (during && y0 == null) y0 = stage.camera.position.y - 1.3;
      node.position.set(+b.x, y0 ?? 0, +b.z);
      // (the face looks toward `facing`: a plane faces +z, and heading h looks along (sin h, -cos h))
      node.rotation.y = Math.PI - (+b.facing || 0) * Math.PI / 180;
      const w = +b.width || W, h = +b.height || H, lift = b.lift != null ? +b.lift : LIFT;
      //(the adverts: "billboard", a big panel on two steel legs high over the pavement; "poster", a
      //bus-shelter poster in a lit frame; each its words in its own ink, no red heading)
      const style = b.style === "billboard" || b.style === "poster" ? b.style : null;
      const arrow = b.arrow === "left" || b.arrow === "right" ? b.arrow : null;
      for (const sx of [-w / 2 + 0.1, w / 2 - 0.1].map(x => style === "billboard" ? x * 0.6 : x)) {
        const post = new THREE.Mesh(postGeo, postMat);
        post.scale.set(style === "billboard" ? 4 : 1, lift + h * (style === "billboard" ? 0.5 : 1), style === "billboard" ? 4 : 1);
        post.position.set(sx, (lift + h * (style === "billboard" ? 0.5 : 1)) / 2, -0.15 * (style === "billboard" ? 2 : 1) + 0.1);
        node.add(post);
      }
      const back = new THREE.Mesh(backGeo, style === "poster" ? frameMat : backMat);
      back.scale.set(w + (style ? 0.24 : 0.06), h + (style ? 0.24 : 0.06), style === "billboard" ? 6 : 1);
      back.position.set(0, lift + h / 2, -0.03);
      node.add(back);
      const mat = new THREE.MeshBasicMaterial({ map: face(String(b.text || ""), b.colour || "#f4f1e8", b.ink || "#15181d", arrow, h / w, !!style || !!b.plain) });
      owned.push(mat);
      const f = new THREE.Mesh(faceGeo, mat);
      f.scale.set(w, h, 1);
      f.position.set(0, lift + h / 2, style === "billboard" ? 0.14 : 0);
      node.add(f);
      group.add(node);
      faces.set(String(b.id), f);
      up.push({ id: String(b.id), x: +b.x, z: +b.z, facing: +b.facing || 0, text: String(b.text || ""), width: w, height: h, lift, ...(style ? { style } : {}),
        ...(arrow ? { arrow } : {}), grounded: st !== undefined && (fixed || y0 != null), fixed, node, deck: st?.deck ?? null });
    }

    return {
      actions: {
        place(boards) { clear(); (boards || []).forEach(board); return up.map(r => r.id); },
        //(the world cues: boards put up during a drive beside those up already; one of the same id replaced)
        add(boards) {
          for (const b of boards || []) {
            const i = up.findIndex(r => r.id === String(b.id));
            if (i >= 0) { group.remove(up[i].node); up.splice(i, 1); faces.delete(String(b.id)); }
            board(b, true);
          }
          return up.map(r => r.id);
        },
        clear() { clear(); return []; },
        list: () => up.map(({ node, fixed: _f, ...r }) => ({ ...r, y: +node.position.y.toFixed(2) })),
        corners: () => up.map(r => {
          const f = faces.get(r.id);
          if (!f) return { id: r.id, corners: [] };
          f.updateWorldMatrix(true, false);
          const corners = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]]
            .map(([u, v]) => new THREE.Vector3(u, v, 0).applyMatrix4(f.matrixWorld).toArray().map(n => +n.toFixed(2)));
          return { id: r.id, corners };
        }),
      },
      // (a board placed before its ground tile was in stands on the ground once the tile comes in)
      update() {
        for (const r of up) {
          if (r.grounded) continue;
          // (a board put up during a drive keeps its height unless a deck lifts it; the rest stand on the ground)
          const st = stand(r.x, r.z, r.facing);
          const y = st === undefined ? (r.fixed ? null : ground(r.x, r.z)) : r.fixed ? st.deck : st.y;
          if (y != null) r.node.position.y = y;
          if (st !== undefined && (y != null || r.fixed)) { r.grounded = true; r.deck = st.deck; }
        }
      },
      report: () => ({ boards: up.length }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); postGeo.dispose(); faceGeo.dispose(); backGeo.dispose(); postMat.dispose(); backMat.dispose(); frameMat.dispose(); },
    };
  },
};
