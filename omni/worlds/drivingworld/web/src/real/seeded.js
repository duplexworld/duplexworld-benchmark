// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/seeded.js; unchanged.
// N13, the real Midtown's own seeded generators: mulberry32, as src/core/replayable.js seeds Math.random. Each moving
// layer draws from its own generator, seeded from its base and the page's ?seed= (lifeSeed), so the same seed and
// moves give the same crowd and traffic whatever else draws random numbers.
export function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// a layer's seed: its own base, another for each page seed (null: the page has none)
export const lifeSeed = (base, pageSeed) => base + (pageSeed ?? 0) * 7919;
