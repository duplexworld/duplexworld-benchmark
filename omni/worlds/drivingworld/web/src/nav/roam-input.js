// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/nav/roam-input.js, with R and F from commit
// 7b443fa (tag N12-tilt-keys); adapted: Space and C for the free camera.
// Keyboard input: walking the caller in Follow and First person (src/layers/caller.js owns the
// motion; clicks on the ground reach it through stage.clicks), and moving the view itself
// (src/core/navigation.js reads its own copy).
//
//WASD or the arrow keys move relative to the camera; Shift walks briskly (in Overview they
//slide the map instead, ticket W12)
//Q and E turn the view left and right (ticket W12)
//R and F roll the view along an arc over what it looks at, like a rainbow:
//R from the side up over the top and down the far side, F back
//(ticket N12; in First person they look up and down)
//+ and - zoom in and out (ticket W12)
//Space and C California World's free camera (Fly): rise and fall
//
// Keys typed into a text field, a slider or a menu never move him. Every held key is let go when
// the window loses focus or the page is hidden, and whenever Cmd (Meta) goes down or up: on a
// Mac the keyup of a letter held with Cmd never arrives, so a Cmd shortcut would otherwise leave
// him walking forever (ticket W11).
const FORWARD = new Set(["KeyW", "ArrowUp"]), BACK = new Set(["KeyS", "ArrowDown"]);
const LEFT = new Set(["KeyA", "ArrowLeft"]), RIGHT = new Set(["KeyD", "ArrowRight"]);
const SHIFT = new Set(["ShiftLeft", "ShiftRight"]);
const TURN_LEFT = new Set(["KeyQ"]), TURN_RIGHT = new Set(["KeyE"]);
const ARC_ON = new Set(["KeyR"]), ARC_BACK = new Set(["KeyF"]);
const RISE = new Set(["Space"]), FALL = new Set(["KeyC"]); // California World: the free camera
const ZOOM_IN = new Set(["Equal", "NumpadAdd"]), ZOOM_OUT = new Set(["Minus", "NumpadSubtract"]);
const META = new Set(["MetaLeft", "MetaRight", "OSLeft", "OSRight"]);
const MOVE = new Set([...FORWARD, ...BACK, ...LEFT, ...RIGHT, ...TURN_LEFT, ...TURN_RIGHT, ...ARC_ON, ...ARC_BACK, ...RISE, ...FALL, ...ZOOM_IN, ...ZOOM_OUT]);

/** true while the user is typing or adjusting a control, so keys belong to it */
export function typing(target) {
  const el = /** @type {HTMLElement | null} */ (target instanceof HTMLElement ? target : null);
  if (!el) return false;
  if (el.isContentEditable) return true;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

export function createRoamInput() {
  const down = new Set();
  let shift = false;
  const meta = e => META.has(e.code) || e.key === "Meta" || e.metaKey;
  function onKeyDown(e) {
    if (meta(e)) { release(); return; }
    if (e.ctrlKey || e.altKey) return;
    if (typing(e.target) || typing(document.activeElement)) return;
    if (SHIFT.has(e.code)) shift = true;
    if (MOVE.has(e.code)) { down.add(e.code); if (e.code.startsWith("Arrow") || e.code === "Space") e.preventDefault(); }
  }
  function onKeyUp(e) {
    if (meta(e)) { release(); return; }
    if (SHIFT.has(e.code)) shift = false;
    down.delete(e.code);
  }
  function release() { down.clear(); shift = false; }
  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("keyup", onKeyUp);
  window.addEventListener("blur", release);
  document.addEventListener("visibilitychange", release);

  const has = set => { for (const c of down) if (set.has(c)) return true; return false; };
  const axes = { forward: 0, right: 0, turn: 0, arc: 0, zoom: 0, rise: 0, brisk: false };
  return {
    // what the keys ask for now: forward, right, turn (right positive), arc (R positive) and
    // zoom (in positive), each in -1..1, and whether Shift is held (one reused object, read
    // every frame)
    read() {
      axes.forward = (has(FORWARD) ? 1 : 0) - (has(BACK) ? 1 : 0);
      axes.right = (has(RIGHT) ? 1 : 0) - (has(LEFT) ? 1 : 0);
      axes.turn = (has(TURN_RIGHT) ? 1 : 0) - (has(TURN_LEFT) ? 1 : 0);
      axes.arc = (has(ARC_ON) ? 1 : 0) - (has(ARC_BACK) ? 1 : 0);
      axes.zoom = (has(ZOOM_IN) ? 1 : 0) - (has(ZOOM_OUT) ? 1 : 0);
      axes.rise = (has(RISE) ? 1 : 0) - (has(FALL) ? 1 : 0);
      axes.brisk = shift;
      return axes;
    },
    release,
    dispose() {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", release);
      document.removeEventListener("visibilitychange", release);
      release();
    },
  };
}
