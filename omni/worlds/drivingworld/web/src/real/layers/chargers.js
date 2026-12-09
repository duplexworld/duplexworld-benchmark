//the electric car chargers layer (CA T5, charging-free-working-charger-that-fits): charger
// posts a task puts down at the head of a car park's bays, each a pedestal with a screen that says what the charger is
// doing (AVAILABLE, CHARGING, OUT OF ORDER), the plug it has (CCS) and a holstered cable. Our own procedural drawing,
// boxes, a cylinder and a canvas face, as fuel.js draws a forecourt; no model, no brand logo, no random draw. Nothing is
// drawn until a task places one; ?off=chargers hides them.
//
// Actions: place(posts) puts up [{ id, x, z, facing, status, plug?, label?, colour? }] (facing: the way the screen looks,
// degrees clockwise from north, as the car's heading; status: "AVAILABLE", "CHARGING" or "OUT OF ORDER", or any short
//text; label: the bay's number shown over the screen), replacing any up before; clear; list; screens each
//screen's middle and the way it faces. report: posts.
import * as THREE from "three";

const POST = { w: 0.55, h: 1.75, d: 0.36 };      // the pedestal, metres
const SCREEN = { w: 0.46, h: 0.34, y: 1.32 };      // the screen on its face, its middle's height
const LIFT = 0.12;                                 // the plinth

const LOOK = {
  "AVAILABLE": { bg: "#0f5e2e", ink: "#ffffff" },
  "CHARGING": { bg: "#123a73", ink: "#ffffff" },
  "OUT OF ORDER": { bg: "#a3161b", ink: "#ffffff" },
};

function screenTex(status, plug, label) {
  const c = document.createElement("canvas");
  c.width = 512; c.height = 384;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  const look = LOOK[status] || { bg: "#20242a", ink: "#ffffff" };
  g.fillStyle = "#0b0d10"; g.fillRect(0, 0, 512, 384);
  g.fillStyle = look.bg; g.fillRect(14, 14, 484, 356);
  g.fillStyle = look.ink; g.textAlign = "center"; g.textBaseline = "middle";
  const words = String(status || "").split(" ");
  // (two lines when the status has more than one word: OUT OF / ORDER, each as large as fits)
  const lines = words.length > 2 ? [words.slice(0, -1).join(" "), words[words.length - 1]] : [words.join(" ")];
  lines.forEach((ln, i) => {
    let s = 128;
    do { g.font = `800 ${s}px Roboto, Arial, sans-serif`; s -= 4; } while (g.measureText(ln).width > 450 && s > 24);
    g.fillText(ln, 256, lines.length > 1 ? 120 + i * 120 : 160);
  });
  g.font = "700 46px Roboto, Arial, sans-serif";
  g.fillText(`${label ? `${label}  ` : ""}${plug || "CCS"}`, 256, 330);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}

function labelTex(text) {
  const c = document.createElement("canvas");
  c.width = 256; c.height = 128;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = "#f2f2ee"; g.fillRect(0, 0, 256, 128);
  g.fillStyle = "#15181d"; g.textAlign = "center"; g.textBaseline = "middle";
  g.font = "800 96px Roboto, Arial, sans-serif"; g.fillText(String(text), 128, 68);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}

export const chargersLayer = {
  id: "chargers",
  needs: ["ground"],
  label: "car chargers",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "chargers";
    stage.scene.add(group);
    const body = new THREE.MeshBasicMaterial({ color: 0xdfe2e6 });
    const trim = new THREE.MeshBasicMaterial({ color: 0x2c3036 });
    const cable = new THREE.MeshBasicMaterial({ color: 0x17191c });
    const box = new THREE.BoxGeometry(1, 1, 1);
    const plane = new THREE.PlaneGeometry(1, 1);
    const ring = new THREE.TorusGeometry(0.16, 0.025, 6, 16);
    const owned = [];
    /** @type {{ id: string, x: number, z: number, facing: number, status: string, grounded: boolean, node: THREE.Group }[]} */
    let up = [];
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const r of up) r.grounded = false; });

    function mesh(geo, mat, sx, sy, sz, x, y, z, parent) {
      const m = new THREE.Mesh(geo, mat);
      m.scale.set(sx, sy, sz); m.position.set(x, y, z);
      parent.add(m);
      return m;
    }
    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      up = [];
    }
    function place(list) {
      clear();
      for (const p of list || []) {
        const node = new THREE.Group();
        node.name = `chargers:${p.id}`;
        node.position.set(+p.x, 0, +p.z);
        // (local +z is the screen's way: facing f degrees clockwise from north, north being -z)
        node.rotation.y = Math.PI - (+p.facing || 0) * Math.PI / 180;
        mesh(box, trim, POST.w + 0.12, LIFT, POST.d + 0.12, 0, LIFT / 2, 0, node);                       // the plinth
        mesh(box, body, POST.w, POST.h, POST.d, 0, LIFT + POST.h / 2, 0, node);                         // the pedestal
        mesh(box, trim, POST.w + 0.04, 0.08, POST.d + 0.04, 0, LIFT + POST.h + 0.04, 0, node);          // its cap
        const mat = new THREE.MeshBasicMaterial({ map: screenTex(String(p.status || ""), p.plug, p.label) });
        owned.push(mat, mat.map);
        const s = mesh(plane, mat, SCREEN.w, SCREEN.h, 1, 0, LIFT + SCREEN.y, POST.d / 2 + 0.006, node);
        s.name = `chargers:screen:${p.id}`;
        if (p.label != null) {
          const lm = new THREE.MeshBasicMaterial({ map: labelTex(p.label) });
          owned.push(lm, lm.map);
          mesh(plane, lm, 0.36, 0.18, 1, 0, LIFT + POST.h - 0.16, POST.d / 2 + 0.006, node);
        }
        // the cable: coiled on a hook on the post's side, its plug holstered below the screen
        const coil = new THREE.Mesh(ring, cable);
        coil.position.set(POST.w / 2 + 0.04, LIFT + 1.0, 0); coil.rotation.y = Math.PI / 2;
        node.add(coil);
        mesh(box, cable, 0.1, 0.16, 0.12, 0.14, LIFT + 0.86, POST.d / 2 + 0.06, node);
        group.add(node);
        up.push({ id: String(p.id), x: +p.x, z: +p.z, facing: +p.facing || 0, status: String(p.status || ""), grounded: false, node });
      }
      update();
      return up.map(r => r.id);
    }
    function update() {
      for (const r of up) {
        if (r.grounded) continue;
        const h = groundAt(r.x, r.z);
        if (h != null) { r.node.position.y = h; r.grounded = true; }
      }
    }
    return {
      actions: {
        place: list => place(list),
        clear() { clear(); return []; },
        list: () => up.map(r => ({ id: r.id, x: r.x, z: r.z, facing: r.facing, status: r.status })),
        screens: () => up.map(r => {
          const f = r.facing * Math.PI / 180;
          return { id: r.id, x: +(r.x + Math.sin(f) * (POST.d / 2)).toFixed(2), z: +(r.z - Math.cos(f) * (POST.d / 2)).toFixed(2),
            y: LIFT + SCREEN.y, facing: [+Math.sin(f).toFixed(4), +(-Math.cos(f)).toFixed(4)] };
        }),
      },
      update() { update(); },
      report: () => ({ posts: up.length }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); },
    };
  },
};
