// The real-ads layer (SPEECH-389, the ad-recall tasks' skeleton): free-standing street boards a task puts up, each a
// 3 m by 1.5 m face on two posts, its lower edge 1.2 m up, standing on the pavement and facing the way the walker
// comes. A board shows its banner image when one is given (public/banners/<id>.png, the art printed with the exact
// words by scripts/make_banners.py), else a placeholder drawn here: the exact words, white on a coloured panel, so a
// task can be reviewed before its art is made. Nothing is up until a task asks (place); ?off=real-ads hides them.
//
// Actions: place(boards) puts up [{ id, x, z, facing, text, image?, colour?, width?, height?, lift?, posts? }] (facing:
//the heading the face looks toward, degrees clockwise from north, as the walker's), replacing any up before; clear;
//list what is up; corners each face's four corners in world metres (for an in-view check).
// A banner is a board with its own size: width and height in metres (default 3 by 1.5), lift its lower edge over the
// ground (default 1.2), posts false when it hangs from something already there (a viaduct's face), so no posts are drawn.
//report: boards (how many are up), images (how many show a banner image).
import * as THREE from "three";
import { loadGround } from "../data.js";

const W = 3.0, H = 1.5, LIFT = 1.2, POST = 0.08;
const COLOURS = ["#1f4e79", "#7a2e2e", "#2f6b3a", "#5b3f8c", "#8c5a1f", "#245e66"];

// the placeholder face: the board's exact words, centred, as large as fits
function placeholder(text, colour) {
  const c = document.createElement("canvas");
  c.width = 1024; c.height = 512;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = colour; g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = "rgba(255,255,255,0.12)"; g.fillRect(0, c.height * 0.66, c.width, c.height * 0.34);
  g.fillStyle = "#ffffff"; g.textAlign = "center"; g.textBaseline = "middle";
  let size = 150;
  do { g.font = `700 ${size}px Roboto, Arial, sans-serif`; size -= 6; } while (g.measureText(text).width > c.width * 0.9 && size > 20);
  g.fillText(text, c.width / 2, c.height / 2);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export const realAdsLayer = {
  id: "real-ads",
  needs: [],
  label: "Task ad boards",
  async build({ stage }) {
    const ground = await loadGround();
    const group = new THREE.Group();
    group.name = "real-ads";
    stage.scene.add(group);
    const postMat = new THREE.MeshBasicMaterial({ color: 0x3a3d44 });
    const backMat = new THREE.MeshBasicMaterial({ color: 0x55585f });
    // unit pieces, scaled per board, so a banner can take any size
    const postGeo = new THREE.BoxGeometry(POST, 1, POST);
    const faceGeo = new THREE.PlaneGeometry(1, 1);
    const backGeo = new THREE.BoxGeometry(1, 1, 0.06);
    const loader = new THREE.TextureLoader();
    /** @type {{ id: string, x: number, z: number, facing: number, text: string, image: string | null, shown: string, width: number, height: number, lift: number, posts: boolean }[]} */
    let up = [];
    /** @type {Map<string, THREE.Mesh>} */
    const faces = new Map();
    const owned = [];

    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      faces.clear();
      up = [];
    }

    function board(b, i) {
      const y0 = ground.at(+b.x, +b.z);
      const node = new THREE.Group();
      node.position.set(+b.x, y0, +b.z);
      // (the face looks toward `facing`: a plane faces +z, and heading h looks along (sin h, -cos h))
      node.rotation.y = Math.PI - (+b.facing || 0) * Math.PI / 180;
      const w = +b.width || W, h = +b.height || H, lift = b.lift != null ? +b.lift : LIFT, posts = b.posts !== false;
      if (posts) {
        for (const sx of [-w / 2 + 0.3, w / 2 - 0.3]) {
          const post = new THREE.Mesh(postGeo, postMat);
          post.scale.y = lift + h;
          post.position.set(sx, (lift + h) / 2, -0.06);
          node.add(post);
        }
      }
      const back = new THREE.Mesh(backGeo, backMat);
      back.scale.set(w + 0.12, h + 0.12, 1);
      back.position.set(0, lift + h / 2, -0.04);
      node.add(back);
      const colour = b.colour || COLOURS[i % COLOURS.length];
      const mat = new THREE.MeshBasicMaterial({ map: placeholder(String(b.text || ""), colour) });
      owned.push(mat);
      let shown = "placeholder";
      if (b.image) {
        shown = "loading";
        loader.load(String(b.image), tex => {
          tex.colorSpace = THREE.SRGBColorSpace;
          if (mat.map) mat.map.dispose();
          mat.map = tex; mat.needsUpdate = true;
          const rec = up.find(r => r.id === String(b.id));
          if (rec) rec.shown = "image";
        }, undefined, () => { const rec = up.find(r => r.id === String(b.id)); if (rec) rec.shown = "placeholder (no image)"; });
      }
      const face = new THREE.Mesh(faceGeo, mat);
      face.scale.set(w, h, 1);
      face.position.set(0, lift + h / 2, 0);
      node.add(face);
      group.add(node);
      faces.set(String(b.id), face);
      up.push({ id: String(b.id), x: +b.x, z: +b.z, facing: +b.facing || 0, text: String(b.text || ""), image: b.image || null, shown,
        width: w, height: h, lift, posts });
    }

    return {
      actions: {
        place(boards) { clear(); (boards || []).forEach(board); return up.map(r => r.id); },
        clear() { clear(); return []; },
        list: () => up.map(r => ({ ...r })),
        corners: () => up.map(r => {
          const face = faces.get(r.id);
          if (!face) return { id: r.id, corners: [] };
          face.updateWorldMatrix(true, false);
          const corners = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]]
            .map(([u, v]) => new THREE.Vector3(u, v, 0).applyMatrix4(face.matrixWorld).toArray().map(n => +n.toFixed(2)));
          return { id: r.id, corners };
        }),
      },
      report: () => ({ boards: up.length, images: up.filter(r => r.shown === "image").length }),
      dispose() { clear(); stage.scene.remove(group); postGeo.dispose(); faceGeo.dispose(); backGeo.dispose(); postMat.dispose(); backMat.dispose(); },
    };
  },
};
