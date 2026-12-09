// A SAMPLE of building detail for ONE block around Kearny Street and Bush Street, San Francisco (overnight item 4,
//). California's live buildings have NO windows; this adds windows, building numbers over entrances,
// estimated doors, and the real shop/place names on street-level frontages, for one block only.
//
// OFF BY DEFAULT in the viewer: it draws nothing unless the address asks for it (?on=facades, or the layers panel).
// The live page is byte for byte unchanged. It is built and shown only from a separate preview copy of the page
// (experiments/world/city3d-buildings-preview/), which serves its own facades/8_3.json beside the shared tiles. The
// live page has no such file, so the toggle is a no-op there. Nothing here writes or rebuilds any live data.
//
// FACADE TECHNIQUE copied from NYC World's web/src/real/facade.js (commit 9030633, tag N10-review-fixes): its idea of
// a window pattern mapped in metres over each wall (a taller ground floor and lobby band, ordinary storeys above,
// window columns a whole number across the wall, a shopfront band at street level, no textures, drawn unlit). We do
// NOT import from NYC World; we copy the technique and credit it here. NYC bakes its pattern into vertex attributes
// in its Python build; California must not rebuild its tiles for a sample, so we instead draw the windows as our own
// thin panels laid on each wall, all from FIXED RULES and each building's OSM id, so a city and a replay look
// identical: any variety comes from the id, never true randomness.
//
// Where the variety comes from, all deterministic (a hash of the building's id picks a window style, a sill colour, a
// stair-core column and the odd blank; the id never changes, so the drawing never changes):
//- windows vary ACROSS buildings (a punched grid, a wider shopfront-above ribbon, or a narrow pair) and WITHIN one
//building by level: a taller ground floor and lobby (no upper windows there), a base band, a middle, a top band;
//- windows are occasionally OMITTED, never drawn in every column of every floor: one column is a blind stair core,
//the two corner columns are left solid, and a fixed scatter of single panes are blanked;
//- building numbers (REAL, from OSM `address`) ride on a small plaque over the entrance frontage;
//- the entrance is the frontage wall's middle, one estimated door (OSM here names no entrance node), marked
//estimated on the sample page;
//- a shop/place name (REAL, from OSM `name` + amenity/tourism) rides on a street-level sign band on its frontage,
//only where the data names one and the name is not merely the street number.
//
// Data: data/facades/8_3.json, written offline by experiments/world/city3d-buildings-preview/_extract_facades.py from
// the DataSF building footprints (PDDL; LiDAR heights) and OpenStreetMap addr/name tags (ODbL). Credit both.
//
//Actions: at(id) one building's facade record, all the records, report how many loaded and drawn and how many
// carry real numbers / names.
import * as THREE from "three";
import { loadIndex, url } from "../data.js";

const WIN_COLOUR = "#202a33";   // dark glass, unlit (the page bakes its light into the walls; the glass is a flat dark)
const SILL = ["#9a9488", "#8f8a7e", "#a39d90", "#86827a"]; // a few sill/frame greys, picked by the id
const DOOR_COLOUR = "#2b2620";
const SANS = "'DejaVu Sans', 'Liberation Sans', Arial, sans-serif";
const NARROW = "'DejaVu Sans Condensed', 'Liberation Sans Narrow', 'Arial Narrow', 'DejaVu Sans', sans-serif";

// a stable 32-bit hash of a string (FNV-1a): the one source of every per-building choice, so a replay is identical
function hash(s) {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  return h >>> 0;
}
// a deterministic 0..1 from the id and a salt (a different stream per decision)
function rnd(h, salt) {
  let x = (h ^ Math.imul(salt + 1, 0x9e3779b1)) >>> 0;
  x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0;
  return x / 4294967296;
}

function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}
function fit(g, text, font, max, width, min = 7) {
  let size = max;
  for (; size > min; size -= 1) { g.font = font(size); if (g.measureText(text).width <= width) break; }
  g.font = font(size);
  return size;
}

// a small white plaque carrying the building number in black (San Francisco style, a number over the door)
function paintNumber(cv, text) {
  const g = cv.getContext("2d"), W = cv.width, H = cv.height;
  g.clearRect(0, 0, W, H);
  g.fillStyle = "#f4f1ea"; roundRect(g, 0, 0, W, H, H * 0.14); g.fill();
  g.strokeStyle = "#2b2620"; g.lineWidth = H * 0.05; roundRect(g, H * 0.05, H * 0.05, W - H * 0.1, H - H * 0.1, H * 0.1); g.stroke();
  g.fillStyle = "#1a1712"; g.textAlign = "center"; g.textBaseline = "middle";
  fit(g, text, s => `800 ${s}px ${SANS}`, Math.round(H * 0.62), W * 0.82);
  g.fillText(text, W / 2, H * 0.56);
}
// a shopfront sign band: the real name in white on a dark green band (a shop sign, not a logo)
function paintShop(cv, name) {
  const g = cv.getContext("2d"), W = cv.width, H = cv.height;
  g.clearRect(0, 0, W, H);
  g.fillStyle = "#14312a"; roundRect(g, 0, 0, W, H, H * 0.1); g.fill();
  g.fillStyle = "#f4f1ea"; g.textAlign = "center"; g.textBaseline = "middle";
  fit(g, name, s => `700 ${s}px ${NARROW}`, Math.round(H * 0.56), W * 0.92);
  g.fillText(name, W / 2, H * 0.54);
}

// a flat panel (w by h) carrying a canvas texture, centred at a point, facing a normal (nx, nz), lifted off the wall
function signMesh(canvas, w, h, x, y, z, nx, nz, push) {
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  const mat = new THREE.MeshBasicMaterial({ map: tex, fog: true });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat);
  mesh.position.set(x + nx * push, y, z + nz * push);
  mesh.rotation.y = Math.atan2(nx, nz);
  mesh.userData.dispose = () => { tex.dispose(); mat.dispose(); mesh.geometry.dispose(); };
  return mesh;
}

// the storey bands of a building (metres above its ground): a taller ground floor and lobby (no upper windows), then
// ordinary storeys. A fixed rule; the lobby is the ground floor, the window rows run from there to the roof.
function storeyPlan(b, G) {
  const ground = G;                      // the taller ground floor / lobby height (metres)
  const upper = Math.max(1, b.storeys - 1);
  const top = b.height_m;
  const bandH = Math.max(2.6, (top - ground) / upper); // the height of one upper storey
  return { ground, upper, bandH, top };
}

// the window columns across a wall of length L: a whole number of them (OSM2World's idea: windows a fixed pitch,
// a whole count at the far corner), with the two corner columns left solid
function columnCount(L, pitch) {
  return Math.max(0, Math.floor(L / pitch));
}

export const facadesLayer = {
  id: "facades",
  needs: ["ground"],
  label: "building facades (windows, numbers, shops; Kearny/Bush sample)",
  async build({ stage, layers }) {
    await loadIndex();
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "facades";
    stage.scene.add(group);

    let data = null, placed = false;
    const disposers = [];
    const counts = { buildings: 0, windows: 0, numbers: 0, doors: 0, shops: 0 };
    try {
      const r = await fetch(url("facades/8_3.json"));
      if (r.ok) data = await r.json();
    } catch (e) { console.warn("facades: sample not found", e); }

    // the shared window material (one dark glass, unlit) and a sill material per grey, drawn as thin instanced panels
    const winMat = new THREE.MeshBasicMaterial({ color: WIN_COLOUR, fog: true });
    const doorMat = new THREE.MeshBasicMaterial({ color: DOOR_COLOUR, fog: true });
    const sillMats = SILL.map(c => new THREE.MeshBasicMaterial({ color: c, fog: true }));
    disposers.push(() => { winMat.dispose(); doorMat.dispose(); sillMats.forEach(m => m.dispose()); });
    // a window is a small quad a few cm off the wall (the sill a slightly larger quad just behind it)
    const winGeo = new THREE.PlaneGeometry(1, 1);
    const doorGeo = new THREE.PlaneGeometry(1, 1);
    disposers.push(() => { winGeo.dispose(); doorGeo.dispose(); });

    // gather all window quads into two instanced meshes (glass, sills), filled once the ground is known
    function place() {
      if (!data || placed) return;
      // need the ground under the block centre at least
      const cy = groundAt(data.centre[0], data.centre[1]);
      if (cy == null) return;
      placed = true;
      const G = data.ground_floor_m;

      // count the quads first (two per window: glass + sill), plus doors
      const quads = []; // { x,y,z, nx,nz, w,h, mat }  mat: "win" | sill index | "door"
      const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0);
      const vv = new THREE.Vector3(), ss = new THREE.Vector3();

      for (const b of data.buildings) {
        const h = hash(b.id);
        const style = Math.floor(rnd(h, 1) * 3);  // 0 punched, 1 ribbon-over-shopfront, 2 narrow pair
        const sill = Math.floor(rnd(h, 2) * SILL.length);
        const plan = storeyPlan(b, G);
        const bg = groundAt(b.centre[0], b.centre[1]);
        const y0 = (bg == null ? cy : bg);
        counts.buildings++;

        // walls: each edge of the ring (its outward normal), windows gridded on it by the fixed rules
        const ring = b.ring;
        // outward: away from the centroid
        const cx = b.centre[0], cz = b.centre[1];
        for (let i = 0; i < ring.length - 1; i++) {
          const ax = ring[i][0], az = ring[i][1], bx = ring[i + 1][0], bz = ring[i + 1][1];
          const ex = bx - ax, ez = bz - az;
          const L = Math.hypot(ex, ez);
          if (L < 3.0) continue; // skip tiny edges (chamfers)
          const ux = ex / L, uz = ez / L;      // along the wall
          let nx = -ez, nz = ex; const nL = Math.hypot(nx, nz) || 1; nx /= nL; nz /= nL;
          const mx = (ax + bx) / 2, mz = (az + bz) / 2;
          if ((mx - cx) * nx + (mz - cz) * nz < 0) { nx = -nx; nz = -nz; } // point outward

          // window pitch and size by style (metres), a whole column count with the corners left solid
          const pitch = style === 2 ? 2.2 : (style === 1 ? 3.4 : 2.8);
          const ncol = columnCount(L, pitch);
          if (ncol < 3) continue; // too short a wall to window (leave plain)
          const inset = (L - (ncol - 1) * pitch) / 2; // centre the row; corners stay solid
          const winW = style === 1 ? pitch * 0.62 : (style === 2 ? pitch * 0.34 : pitch * 0.42);
          const winH = style === 1 ? plan.bandH * 0.58 : plan.bandH * 0.52;

          // one stair-core column (a whole column blind) at a fixed position from the id
          const coreCol = ncol > 4 ? 1 + Math.floor(rnd(h, 3 + i) * (ncol - 2)) : -1;

          for (let r = 0; r < plan.upper; r++) {
            const vy = plan.ground + r * plan.bandH + plan.bandH * 0.5; // the row's centre above the building ground
            if (vy + winH / 2 > plan.top - 0.4) break; // no window pokes through the roof
            for (let c = 0; c < ncol; c++) {
              if (c === 0 || c === ncol - 1) continue;    // corners solid
              if (c === coreCol) continue;                // the stair core, a blind column
              // a fixed scatter of single blanks (machinery floors, the odd closed pane), never every column/floor
              if (rnd(h, 1000 + r * 97 + c * 13 + i * 7) < 0.12) continue;
              // style 2 draws a narrow PAIR per column; style 1 a wide ribbon pane; style 0 a punched square-ish pane
              const along = inset + c * pitch;
              const px = ax + ux * along, pz = az + uz * along;
              const yy = y0 + vy;
              if (style === 2) {
                for (const off of [-winW * 0.6, winW * 0.6]) {
                  quads.push({ x: px + ux * off, y: yy, z: pz + uz * off, nx, nz, w: winW, h: winH, m: "win", s: sill });
                }
              } else {
                quads.push({ x: px, y: yy, z: pz, nx, nz, w: winW, h: winH, m: "win", s: sill });
              }
            }
          }
        }

        // the entrance + number + shop, on the frontage wall (the address street), at its middle
        const fr = b.frontage;
        if (fr) {
          const [dx, dz] = fr.mid;
          const fnx = fr.normal[0], fnz = fr.normal[1];
          // the estimated door: a dark panel at the frontage middle, floor to ~2.4 m
          const doorH = 2.4, doorW = 1.6;
          quads.push({ x: dx, y: y0 + doorH / 2, z: dz, nx: fnx, nz: fnz, w: doorW, h: doorH, m: "door" });
          counts.doors++;
          // the building number plaque over the door (REAL, from OSM address)
          const num = (b.numbers && b.numbers.length) ? b.numbers[0] : null;
          if (num) {
            const cv = document.createElement("canvas"); cv.width = 256; cv.height = 128;
            paintNumber(cv, num);
            const nm = signMesh(cv, 1.4, 0.7, dx, y0 + doorH + 0.55, dz, fnx, fnz, 0.06);
            disposers.push(nm.userData.dispose); group.add(nm);
            counts.numbers++;
          }
          // the shop/place name band at street level (REAL, only where named and not just the street number)
          const shop = b.shop;
          if (shop && shop.name && !shop.is_building_name) {
            const cv = document.createElement("canvas"); cv.width = 1024; cv.height = 160;
            paintShop(cv, shop.name);
            const bandW = Math.min(fr.length * 0.8, 9.0);
            const sm = signMesh(cv, bandW, bandW * 160 / 1024, dx, y0 + G - 0.6, dz, fnx, fnz, 0.07);
            disposers.push(sm.userData.dispose); group.add(sm);
            counts.shops++;
          }
        }
      }

      // build the instanced meshes: glass windows, sill backs, doors
      const wins = quads.filter(qd => qd.m === "win");
      const doors = quads.filter(qd => qd.m === "door");
      counts.windows = wins.length;
      const glass = new THREE.InstancedMesh(winGeo, winMat, wins.length);
      glass.name = "facades:windows";
      // sills: one instanced mesh per grey (a slightly larger quad just behind the glass, so a frame shows)
      const byGrey = SILL.map(() => []);
      wins.forEach(qd => byGrey[qd.s].push(qd));
      const sillMeshes = byGrey.map((list, gi) => {
        const im = new THREE.InstancedMesh(winGeo, sillMats[gi], list.length);
        im.name = `facades:sills${gi}`;
        im.frustumCulled = false;
        list.forEach((qd, k) => {
          q.setFromAxisAngle(up, Math.atan2(qd.nx, qd.nz));
          m4.compose(vv.set(qd.x + qd.nx * 0.02, qd.y, qd.z + qd.nz * 0.02), q, ss.set(qd.w * 1.18, qd.h * 1.16, 1));
          im.setMatrixAt(k, m4);
        });
        im.instanceMatrix.needsUpdate = true;
        group.add(im);
        return im;
      });
      glass.frustumCulled = false;
      wins.forEach((qd, k) => {
        q.setFromAxisAngle(up, Math.atan2(qd.nx, qd.nz));
        m4.compose(vv.set(qd.x + qd.nx * 0.06, qd.y, qd.z + qd.nz * 0.06), q, ss.set(qd.w, qd.h, 1));
        glass.setMatrixAt(k, m4);
      });
      glass.instanceMatrix.needsUpdate = true;
      group.add(glass);

      const doorMesh = new THREE.InstancedMesh(doorGeo, doorMat, doors.length);
      doorMesh.name = "facades:doors"; doorMesh.frustumCulled = false;
      doors.forEach((qd, k) => {
        q.setFromAxisAngle(up, Math.atan2(qd.nx, qd.nz));
        m4.compose(vv.set(qd.x + qd.nx * 0.05, qd.y, qd.z + qd.nz * 0.05), q, ss.set(qd.w, qd.h, 1));
        doorMesh.setMatrixAt(k, m4);
      });
      doorMesh.instanceMatrix.needsUpdate = true;
      group.add(doorMesh);

      disposers.push(() => { glass.dispose(); doorMesh.dispose(); sillMeshes.forEach(m => m.dispose()); });
    }

    place();

    const byId = data ? new Map(data.buildings.map(b => [b.id, b])) : new Map();
    return {
      actions: {
        at: id => byId.get(id) || null,
        all: () => (data ? data.buildings : []),
        async settle() { place(); },
      },
      report: () => ({ loaded: !!data, placed, centre: data?.centre, block: data?.block,
        buildings: counts.buildings, windows: counts.windows, numbers: counts.numbers,
        doors: counts.doors, shops: counts.shops,
        real_numbers: data ? data.buildings.filter(b => b.numbers?.length).length : 0,
        real_names: data ? data.buildings.filter(b => b.name).length : 0 }),
      update() { if (!placed) place(); },
      dispose() {
        stage.scene.remove(group);
        for (const d of disposers) d();
        group.traverse(o => { if (o.isMesh) { o.geometry?.dispose?.(); } });
      },
    };
  },
};
