// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/people/retarget.js; unchanged.
// Retargeting the Quaternius Universal Animation Library (CC0) onto a VRM, and the caller's
// own moves made from it. Pure three.js, no DOM.
//
// Why at runtime, onto three-vrm's normalized humanoid: in the normalized rig every bone rests
// with no rotation and the figure faces +z, so a move is just "how much each bone turned from
// the T pose", whatever the source rig's bone axes or rest pose were. The library ships an
// A_TPose clip, which gives the source's own T pose to measure from, so its rest pose (and
// any future CC0 clip on the same rig) maps across without hand-made offsets.
//
//const clips = retargetLibrary(movesGltf, vrm, { idle: "Idle_Loop", walk: "Walk_Loop" });
//const look = lookAroundClip(clips.idle, vrm); const phone = phoneClip(clips.talk, vrm);
import * as THREE from "three";

const SIDES = [["left", "L"], ["right", "R"]];
const FINGERS = [["Index", "f_index"], ["Middle", "f_middle"], ["Ring", "f_ring"], ["Little", "f_pinky"]];

// VRM humanoid bone -> Universal Animation Library bone (Rigify DEF- names)
export const UAL_BONES = (() => {
  const m = {
    hips: "DEF-hips", spine: "DEF-spine.001", chest: "DEF-spine.002", upperChest: "DEF-spine.003",
    neck: "DEF-neck", head: "DEF-head",
  };
  for (const [side, s] of SIDES) {
    Object.assign(m, {
      [`${side}Shoulder`]: `DEF-shoulder.${s}`, [`${side}UpperArm`]: `DEF-upper_arm.${s}`,
      [`${side}LowerArm`]: `DEF-forearm.${s}`, [`${side}Hand`]: `DEF-hand.${s}`,
      [`${side}UpperLeg`]: `DEF-thigh.${s}`, [`${side}LowerLeg`]: `DEF-shin.${s}`,
      [`${side}Foot`]: `DEF-foot.${s}`, [`${side}Toes`]: `DEF-toe.${s}`,
      [`${side}ThumbMetacarpal`]: `DEF-thumb.01.${s}`, [`${side}ThumbProximal`]: `DEF-thumb.02.${s}`,
      [`${side}ThumbDistal`]: `DEF-thumb.03.${s}`,
    });
    for (const [f, u] of FINGERS) {
      m[`${side}${f}Proximal`] = `DEF-${u}.01.${s}`;
      m[`${side}${f}Intermediate`] = `DEF-${u}.02.${s}`;
      m[`${side}${f}Distal`] = `DEF-${u}.03.${s}`;
    }
  }
  return m;
})();

const FPS = 30;
const _q = new THREE.Quaternion(), _p = new THREE.Vector3();

// the nearest ancestor of a normalized bone that is itself an animated humanoid bone
function animatedParents(vrm, names) {
  const byNode = new Map(names.map(n => [vrm.humanoid.getNormalizedBoneNode(n), n]));
  const parent = {};
  for (const n of names) {
    let o = vrm.humanoid.getNormalizedBoneNode(n).parent;
    while (o && !byNode.has(o)) o = o.parent;
    parent[n] = o ? byNode.get(o) : null;
  }
  return parent;
}

/**
 * Retarget library clips onto the VRM's normalized bones.
 * @param {{ scene: THREE.Object3D, animations: THREE.AnimationClip[] }} gltf the moves file
 * @param {any} vrm a loaded three-vrm VRM
 * @param {Record<string, string>} wanted our clip name -> library clip name
 * @returns {Record<string, THREE.AnimationClip>}
 */
export function retargetLibrary(gltf, vrm, wanted) {
  const src = gltf.scene;
  const find = name => src.getObjectByName(THREE.PropertyBinding.sanitizeNodeName(name));
  const names = Object.keys(UAL_BONES).filter(n => vrm.humanoid.getNormalizedBoneNode(n) && find(UAL_BONES[n]));
  const parent = animatedParents(vrm, names);
  const mixer = new THREE.AnimationMixer(src);
  const clipOf = name => {
    const c = gltf.animations.find(a => a.name === name);
    if (!c) throw new Error(`moves file has no clip ${name}`);
    return c;
  };
  function pose(clip, t) {
    mixer.stopAllAction();
    mixer.clipAction(clip).play();
    mixer.setTime(t);
    src.updateMatrixWorld(true);
  }

  // the source's T pose: world rotation of every bone, and where the hips are
  pose(clipOf("A_TPose"), 0);
  const ref = Object.fromEntries(names.map(n => [n, find(UAL_BONES[n]).getWorldQuaternion(new THREE.Quaternion()).invert()]));
  const hipsRef = find(UAL_BONES.hips).getWorldPosition(new THREE.Vector3());
  // which way the source faces: its toes point forward. The VRM faces +z.
  const toe = find(UAL_BONES.leftToes).getWorldPosition(new THREE.Vector3());
  const foot = find(UAL_BONES.leftFoot).getWorldPosition(new THREE.Vector3());
  const turn = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), toe.z - foot.z < 0 ? Math.PI : 0);
  const turnInv = turn.clone().invert();
  const hipsNode = vrm.humanoid.getNormalizedBoneNode("hips");
  const hipsRest = hipsNode.position.clone();
  const scale = hipsRest.y / Math.max(0.1, hipsRef.y);

  const out = {};
  for (const [ours, theirs] of Object.entries(wanted)) {
    const clip = clipOf(theirs);
    const frames = Math.max(2, Math.round(clip.duration * FPS) + 1);
    const times = new Float32Array(frames);
    const rot = Object.fromEntries(names.map(n => [n, new Float32Array(frames * 4)]));
    const pos = new Float32Array(frames * 3);
    const delta = {};
    for (let f = 0; f < frames; f++) {
      const t = Math.min(clip.duration, f / FPS);
      times[f] = t;
      pose(clip, t);
      // how far each bone turned from the T pose, in the VRM's facing
      for (const n of names) {
        delta[n] = turn.clone().multiply(find(UAL_BONES[n]).getWorldQuaternion(_q)).multiply(ref[n]).multiply(turnInv);
      }
      for (const n of names) {
        const q = parent[n] ? delta[parent[n]].clone().invert().multiply(delta[n]) : delta[n];
        q.normalize().toArray(rot[n], f * 4);
      }
      find(UAL_BONES.hips).getWorldPosition(_p).sub(hipsRef).applyQuaternion(turn).multiplyScalar(scale).add(hipsRest);
      _p.toArray(pos, f * 3);
    }
    // loops walk on the spot: take out any steady drift so the clip joins up
    for (const axis of [0, 2]) {
      const drift = pos[(frames - 1) * 3 + axis] - pos[axis];
      for (let f = 0; f < frames; f++) pos[f * 3 + axis] -= drift * f / (frames - 1);
    }
    // keep consecutive quaternions on the same hemisphere so interpolation never spins
    for (const n of names) {
      const a = rot[n];
      for (let f = 1; f < frames; f++) {
        const dot = a[f * 4] * a[f * 4 - 4] + a[f * 4 + 1] * a[f * 4 - 3] + a[f * 4 + 2] * a[f * 4 - 2] + a[f * 4 + 3] * a[f * 4 - 1];
        if (dot < 0) for (let k = 0; k < 4; k++) a[f * 4 + k] *= -1;
      }
    }
    const tracks = names.map(n => new THREE.QuaternionKeyframeTrack(`${vrm.humanoid.getNormalizedBoneNode(n).name}.quaternion`, times, rot[n]));
    tracks.push(new THREE.VectorKeyframeTrack(`${hipsNode.name}.position`, times, pos));
    out[ours] = new THREE.AnimationClip(ours, clip.duration, tracks);
  }
  mixer.stopAllAction();
  mixer.uncacheRoot(src);
  return out;
}

// --- moves made from the retargeted clips ---------------------------------------------------

const smooth = x => x * x * (3 - 2 * x);
// a value that eases between keys: keys [[t, v], ...] sorted by t
function eased(keys, t) {
  if (t <= keys[0][0]) return keys[0][1];
  for (let i = 1; i < keys.length; i++) {
    if (t <= keys[i][0]) {
      const [t0, v0] = keys[i - 1], [t1, v1] = keys[i];
      return v0 + (v1 - v0) * smooth((t - t0) / (t1 - t0));
    }
  }
  return keys[keys.length - 1][1];
}

// sample a clip's tracks at time t (looping), into { trackName: values }
function sampler(clip) {
  const ips = clip.tracks.map(tr => [tr.name, tr.createInterpolant()]);
  return t => {
    const tt = ((t % clip.duration) + clip.duration) % clip.duration;
    return Object.fromEntries(ips.map(([name, ip]) => [name, Array.from(ip.evaluate(tt))]));
  };
}

/**
 * Build a new clip of `duration` seconds that plays `base` on a loop with some bones changed.
 * @param {(t: number, at: Record<string, number[]>) => void} change edits the sampled values
 */
function derive(name, base, duration, change) {
  const frames = Math.round(duration * FPS) + 1;
  const sample = sampler(base);
  const times = new Float32Array(frames);
  const values = Object.fromEntries(base.tracks.map(tr => [tr.name, new Float32Array(frames * tr.getValueSize())]));
  const extra = {};
  for (let f = 0; f < frames; f++) {
    const t = (f / (frames - 1)) * duration;
    times[f] = t;
    const at = sample(t);
    change(t, at);
    for (const [k, v] of Object.entries(at)) {
      if (!values[k]) { values[k] = extra[k] = new Float32Array(frames * v.length); }
      values[k].set(v, f * v.length);
    }
  }
  const tracks = Object.entries(values).map(([k, v]) => k.endsWith(".position")
    ? new THREE.VectorKeyframeTrack(k, times, v)
    : new THREE.QuaternionKeyframeTrack(k, times, v));
  return new THREE.AnimationClip(name, duration, tracks);
}

const Y = new THREE.Vector3(0, 1, 0), X = new THREE.Vector3(1, 0, 0), Z = new THREE.Vector3(0, 0, 1);
const turnBy = (values, q) => { _q.fromArray(values).premultiply(q).normalize().toArray(values); };
const qAxis = (axis, deg) => new THREE.Quaternion().setFromAxisAngle(axis, deg * Math.PI / 180);

/** Standing still and looking around: up at the towers on one side, then along the street. */
export function lookAroundClip(idle, vrm, name = "lookAround") {
  const neck = `${vrm.humanoid.getNormalizedBoneNode("neck").name}.quaternion`;
  const head = `${vrm.humanoid.getNormalizedBoneNode("head").name}.quaternion`;
  const chest = vrm.humanoid.getNormalizedBoneNode("upperChest") || vrm.humanoid.getNormalizedBoneNode("chest");
  const chestKey = `${chest.name}.quaternion`;
  const yaw = [[0, 0], [1.3, 48], [2.9, 52], [4.1, -36], [5.6, -40], [6.8, 0], [7.5, 0]];
  const pitch = [[0, 0], [1.3, -16], [2.9, -14], [4.1, 0], [5.6, 2], [6.8, 0], [7.5, 0]];
  return derive(name, idle, 7.5, (t, at) => {
    const y = eased(yaw, t), p = eased(pitch, t);
    const look = (share, pshare) => qAxis(Y, y * share).multiply(qAxis(X, p * pshare));
    if (at[chestKey]) turnBy(at[chestKey], look(0.18, 0.1));
    if (at[neck]) turnBy(at[neck], look(0.32, 0.4));
    if (at[head]) turnBy(at[head], look(0.5, 0.5));
  });
}

/**
 * The right hand holds a phone to the ear while the rest of the body plays `base` (a talking
 * idle). The arm is posed with a small two-bone reach from the VRM's own bone lengths.
 */
export function phoneClip(base, vrm, name = "phone") {
  const node = n => vrm.humanoid.getNormalizedBoneNode(n);
  const key = n => `${node(n).name}.quaternion`;
  const world = n => node(n).getWorldPosition(new THREE.Vector3());
  vrm.humanoid.resetNormalizedPose();
  vrm.scene.updateMatrixWorld(true);
  const S = world("rightUpperArm"), E0 = world("rightLowerArm"), H0 = world("rightHand"), head = world("head");
  const upper = S.distanceTo(E0), fore = H0.distanceTo(E0);
  // the hand at the right ear, a little forward; the elbow down, out and forward
  const target = head.clone().add(new THREE.Vector3(-0.07, 0.035, 0.02).multiplyScalar(head.y / 1.5));
  const pole = new THREE.Vector3(-0.35, -1, 0.55).normalize();
  const reach = target.clone().sub(S), d = Math.min(reach.length(), upper + fore - 1e-3);
  const dir = reach.clone().normalize();
  const a = (upper * upper + d * d - fore * fore) / (2 * d), h = Math.sqrt(Math.max(0, upper * upper - a * a));
  const side = pole.clone().sub(dir.clone().multiplyScalar(pole.dot(dir))).normalize();
  const E = S.clone().add(dir.multiplyScalar(a)).add(side.multiplyScalar(h));
  const H = E.clone().add(target.clone().sub(E).normalize().multiplyScalar(fore));
  // T pose: the right arm points along -x
  const armAxis = new THREE.Vector3(-1, 0, 0);
  const wUpper = new THREE.Quaternion().setFromUnitVectors(armAxis, E.clone().sub(S).normalize());
  const wFore0 = new THREE.Quaternion().setFromUnitVectors(armAxis, H.clone().sub(E).normalize());
  // twist the forearm so the palm faces the cheek
  const foreDir = H.clone().sub(E).normalize();
  const wFore = new THREE.Quaternion().setFromAxisAngle(foreDir, -95 * Math.PI / 180).multiply(wFore0);
  const wHand = wFore.clone().multiply(qAxis(Z, 18)).multiply(qAxis(Y, -12));
  const lUpper = wUpper.clone();
  const lFore = wUpper.clone().invert().multiply(wFore);
  const lHand = wFore.clone().invert().multiply(wHand);
  const curl = (deg) => qAxis(Z, deg);
  const fingers = [];
  for (const f of ["Index", "Middle", "Ring", "Little"]) {
    for (const [part, deg] of [["Proximal", 38], ["Intermediate", 55], ["Distal", 35]]) {
      if (node(`right${f}${part}`)) fingers.push([key(`right${f}${part}`), curl(deg)]);
    }
  }
  const thumb = [["rightThumbProximal", qAxis(Y, 25)], ["rightThumbDistal", qAxis(Y, 20)]].filter(([n]) => node(n)).map(([n, q]) => [key(n), q]);
  const headKey = key("head"), shoulderKey = node("rightShoulder") ? key("rightShoulder") : null;
  return derive(name, base, 12, (t, at) => {
    const breathe = 1.5 * Math.sin(t * 2 * Math.PI / 4);
    if (shoulderKey) at[shoulderKey] = qAxis(Z, -4).toArray();
    at[key("rightUpperArm")] = qAxis(X, breathe * 0.4).multiply(lUpper).toArray();
    at[key("rightLowerArm")] = lFore.toArray();
    at[key("rightHand")] = lHand.toArray();
    for (const [k, q] of [...fingers, ...thumb]) at[k] = q.toArray();
    // lean the head toward the phone a little
    if (at[headKey]) turnBy(at[headKey], qAxis(Z, -7 + 0.8 * Math.sin(t * 0.9)));
  });
}

/**
 * Walking speed a walk clip was made for: how fast a planted foot slides back under the hips.
 * Measured on the VRM by playing the clip, so it already includes the avatar's leg length.
 */
export function walkSpeed(clip, vrm) {
  const mixer = new THREE.AnimationMixer(vrm.scene);
  mixer.clipAction(clip).play();
  const foot = vrm.humanoid.getNormalizedBoneNode("leftFoot");
  const samples = [];
  const steps = 60;
  for (let i = 0; i <= steps; i++) {
    mixer.setTime(clip.duration * i / steps);
    vrm.scene.updateMatrixWorld(true);
    const p = foot.getWorldPosition(new THREE.Vector3());
    samples.push([clip.duration * i / steps, p.y, p.z]);
  }
  mixer.stopAllAction();
  mixer.uncacheRoot(vrm.scene);
  vrm.humanoid.resetNormalizedPose();
  const low = Math.min(...samples.map(s => s[1]));
  const v = [];
  for (let i = 1; i < samples.length; i++) {
    const [t0, y0, z0] = samples[i - 1], [t1, y1, z1] = samples[i];
    if (y0 < low + 0.02 && y1 < low + 0.02) v.push(-(z1 - z0) / (t1 - t0));
  }
  v.sort((a, b) => a - b);
  const median = v.length ? v[Math.floor(v.length / 2)] : 1.3;
  return median > 0.3 && median < 3 ? median : 1.3;
}
