// C07, the car's music; C10 : five songs in the same upbeat electronic style, by Kevin
// MacLeod (incompetech.com), CC BY 4.0, each licence read on its own page and the files kept here
// (web/public/audio/music/, their sources and sha256 in web/public/audio/provenance.json, credited in CREDITS.md and
// on the screen's media panel), in two stations; a player that plays them, with the horn and the indicator's tick
// (CC0, OpenGameArt) and the engine's hum (our own, a low tone that rises with the speed). The library is data, so
// the car's state, the tools and the tests read it without sound; the page plays it when a person is there to hear
// it (the browser lets sound start only after a click or a key; a task's pictures never wait for it, and the manual
// clock makes no sound). NCS songs, as first asked for, are not allowed: NCS's usage policy allows free use only in
//creators' videos.
//
//nextIndex(media, { atEnd }) the track after this one: in order, or shuffled (a fixed order, the same every run),
//again (repeat one, at a track's end), round from the first (repeat all), or none
//(null: the list played out, repeat off)
//previousIndex(media) the one before, in the same order
//createPlayer(url) play(track, position, volume), stop, volume(v), horn, tick, hum(on, mph)

// (the credit the media panel shows, src/car/bigscreen.js)
export const ATTRIBUTION = "Music by Kevin MacLeod (incompetech.com), CC BY 4.0";
export const REPEAT = Object.freeze(["off", "all", "one"]);
// [title, file, seconds, station]
/** @type {[string, string, number, string][]} */
const LIBRARY = [["Voxel Revolution", "voxel-revolution", 130, "Synth"], ["Neon Laser Horizon", "neon-laser-horizon", 179, "Synth"],
  ["Newer Wave", "newer-wave", 175, "Synth"], ["Rhinoceros", "rhinoceros", 204, "Electro"], ["Ouroboros", "ouroboros", 162, "Electro"]];
export const STATIONS = Object.freeze([{ name: "Synth", mood: "upbeat" }, { name: "Electro", mood: "upbeat" }]);
export const TRACKS = Object.freeze(LIBRARY.map(([title, file, seconds, station]) => Object.freeze({ title, artist: "Kevin MacLeod", station,
  stationIndex: STATIONS.findIndex(s => s.name === station), seconds, file: `audio/music/${file}.mp3`, licence: "CC BY 4.0" })));

// (shuffled: a fixed step round the list, the first above one with no factor in common with the number of songs, so
// every song comes once before any comes again: 2 for five)
const gcd = (a, b) => (b ? gcd(b, a % b) : a);
const STEP = [2, 3, 5, 7].find(k => k < LIBRARY.length && gcd(k, LIBRARY.length) === 1) ?? 1;
export function nextIndex(m, { atEnd = false } = {}) {
  const n = TRACKS.length;
  if (atEnd && m.repeat === "one") return m.track;
  const i = m.shuffle ? (m.track + STEP) % n : (m.track + 1) % n;
  // (the list played out: shuffled, back where it began; in order, past the last)
  const wrapped = m.shuffle ? i === (m.shuffleFrom ?? 0) : i === 0;
  if (atEnd && wrapped && m.repeat !== "all") return null;
  return i;
}
export function previousIndex(m) {
  const n = TRACKS.length;
  return m.shuffle ? (m.track + n - STEP) % n : (m.track + n - 1) % n;
}

// the player (in the page only)
export function createPlayer(url = s => s) {
  const audio = typeof Audio !== "undefined" ? new Audio() : null;
  let ctx = null, buffers = {}, hum = null, playing = null;
  if (audio) audio.preload = "auto";
  function ensure() {
    if (ctx) return true;
    const AC = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!AC) return false;
    ctx = new AC();
    for (const k of ["horn", "tick"]) fetch(url(`audio/${k}.ogg`)).then(r => r.arrayBuffer()).then(b => ctx.decodeAudioData(b)).then(d => { buffers[k] = d; }).catch(() => {});
    return true;
  }
  function shot(k, gain) {
    if (!ensure() || !buffers[k]) return;
    const s = ctx.createBufferSource(), g = ctx.createGain();
    s.buffer = buffers[k]; g.gain.value = gain; s.connect(g); g.connect(ctx.destination); s.start();
  }
  return {
    // (a click or a key lets sound start: the page calls it from one)
    unlock() { if (ensure()) ctx.resume?.(); if (audio && !audio.src) { audio.muted = true; audio.play().catch(() => {}); audio.pause(); audio.muted = false; } },
    play(track, position = 0, volume = 12) {
      if (!audio) return false;
      playing = track;
      if (!audio.src.endsWith(track.file)) audio.src = url(track.file);
      try { audio.currentTime = position; } catch { /* not loaded yet */ }
      this.volume(volume);
      audio.play().catch(() => { playing = null; });
      return true;
    },
    stop() { playing = null; audio?.pause(); },
    volume(v) { if (audio) audio.volume = Math.max(0, Math.min(30, v)) / 30 * 0.8; },
    horn() { shot("horn", 0.9); },
    tick() { shot("tick", 1.0); },
    // (the engine's hum: a low tone, its pitch and loudness with the speed)
    hum(on, mph = 0) {
      if (!on) { if (hum) { hum.g.gain.value = 0; } return; }
      if (!ensure()) return;
      if (!hum) { const o = ctx.createOscillator(), g = ctx.createGain(); o.type = "sawtooth"; g.gain.value = 0; o.connect(g); g.connect(ctx.destination); o.start(); hum = { o, g }; }
      hum.o.frequency.value = 38 + mph * 1.4; hum.g.gain.value = 0.012 + Math.min(0.02, mph / 3000);
    },
    get on() { return !!playing && !!audio && !audio.paused; },
  };
}
