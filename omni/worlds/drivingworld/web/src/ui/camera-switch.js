// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/ui/camera-switch.js, with the R F hint from
// commit 7b443fa (tag N12-tilt-keys); adapted: a Fly button and its hint.
// The camera switch: a small cream glass pill at the bottom of the screen with three buttons,
// Overview, Follow and First person, in the settings menu's style (src/style.css, .wm-camera).
// A soft highlight slides under the chosen one (anime.js). Follow and First person are disabled
// while the caller is off, and the pill repaints itself when the mode falls back to Overview.
// Over it, one quiet line says what the mouse, trackpad and keys do in the chosen mode (W12),
// and whether the game mouse is captured (W13). V switches between Follow and First person, as
// PUBG does, and M goes back to the Overview map (W13).
import { animate } from "animejs";
import { typing } from "../nav/roam-input.js";
import { DEFAULT_ROLES } from "../core/roles.js";

const ICONS = {
  overview: `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 15c3-1.6 6-1.6 9 0s6 1.6 9 0"/>
    <path d="M5 13V9l3-2 3 2v4M13 12V6l3-2 3 2v7"/></svg>`,
  fly: `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 13.5l19-7-7 19-2.5-8.5z"/></svg>`,
  follow: `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="6" r="2.4"/>
    <path d="M12 9v6M9 21l3-6 3 6M8 12h8"/></svg>`,
  first: `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z"/>
    <circle cx="12" cy="12" r="2.6"/></svg>`,
};
const NEEDS_CALLER = { follow: "Follow the caller", first: "See through the caller's eyes" };
const HINTS = {
  overview: "Drag or swipe to move \u00b7 Pinch to zoom \u00b7 WASD move \u00b7 Q E turn \u00b7 R F tilt over \u00b7 Click a building \u00b7 V to walk",
  fly: "WASD fly the way you look (Shift faster) \u00b7 Space C up and down \u00b7 R F look up and down \u00b7 Drag to look \u00b7 Q E turn \u00b7 M map",
  follow: "WASD walk (Shift brisk) \u00b7 Click the ground to walk there \u00b7 Drag or swipe to look round him \u00b7 V first person \u00b7 M map",
  first: "WASD walk \u00b7 Drag or swipe to look \u00b7 Click with the dot on a building \u00b7 V third person \u00b7 M map",
  // W13, the game mouse
  free: "Click to look around with the mouse \u00b7 WASD walk \u00b7 V switch view \u00b7 M map",
  captured: "Move the mouse to look \u00b7 WASD walk (Shift brisk) \u00b7 Scroll to zoom \u00b7 Click: the building or spot under the dot \u00b7 V switch view \u00b7 Esc frees the mouse",
};

export function createCameraSwitch({ cameras, layers, stage, roles = DEFAULT_ROLES }) {
  const root = document.createElement("div");
  root.className = "wm-camera";
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", "Camera");
  root.dataset.testid = "camera-switch";
  const glow = document.createElement("span");
  glow.className = "wm-camera-glow";
  root.append(glow);

  const buttons = new Map();
  for (const [mode, label] of [["overview", "Overview"], ["fly", "Fly"], ["follow", "Follow"], ["first", "First person"]]) {
    const b = document.createElement("button");
    b.type = "button";
    b.innerHTML = `${ICONS[mode]}<span>${label}</span>`;
    b.dataset.testid = `camera-${mode}`;
    b.addEventListener("click", () => { cameras.set(mode); paint(); });
    b.addEventListener("pointerdown", () => animate(b, { scale: 0.94, duration: 90, ease: "outQuad" }));
    b.addEventListener("pointerup", () => animate(b, { scale: 1, duration: 260, ease: "outBack" }));
    root.append(b);
    buttons.set(mode, b);
  }
  document.body.append(root);
  const hint = document.createElement("div");
  hint.className = "wm-camera-hint";
  hint.dataset.testid = "camera-hint";
  document.body.append(hint);

  let shown = null;
  function paint() {
    const canFollow = layers.isOn(roles.walker) && cameras.canFollow();
    for (const [mode, title] of Object.entries(NEEDS_CALLER)) {
      const b = buttons.get(mode);
      b.disabled = !canFollow;
      b.title = canFollow ? title : "Needs the caller layer";
    }
    for (const [mode, b] of buttons) b.setAttribute("aria-pressed", String(cameras.mode === mode));
    const game = stage?.state.mouse !== "drag" && cameras.mode !== "overview" && cameras.mode !== "fly";
    hint.textContent = HINTS[!game ? cameras.mode : stage.state.captured ? "captured" : "free"] || "";
    if (shown !== cameras.mode) {
      const b = buttons.get(cameras.mode);
      const to = { translateX: b.offsetLeft - 4, width: b.offsetWidth };
      if (shown === null) Object.assign(glow.style, { transform: `translateX(${to.translateX}px)`, width: `${to.width}px` });
      else animate(glow, { ...to, duration: 380, ease: "outBack(1.4)" });
      shown = cameras.mode;
    }
  }
  paint();
  animate(root, { opacity: [0, 1], translateY: [12, 0], duration: 420, delay: 200, ease: "outCubic" });
  const off = cameras.onChange(paint);
  document.addEventListener("pointerlockchange", paint);
  // V: Follow and First person in turn (from the map, Follow); M: back to the map
  function onKey(e) {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || typing(e.target) || typing(document.activeElement)) return;
    if (e.code === "KeyV") { cameras.set(cameras.mode === "follow" ? "first" : "follow"); paint(); }
    else if (e.code === "KeyM") { cameras.set("overview"); paint(); }
  }
  window.addEventListener("keydown", onKey);
  const timer = window.setInterval(paint, 400); // the caller may be switched on or off in the menu
  return { root, paint, dispose() {
    off(); window.clearInterval(timer); root.remove(); hint.remove();
    document.removeEventListener("pointerlockchange", paint); window.removeEventListener("keydown", onKey);
  } };
}
