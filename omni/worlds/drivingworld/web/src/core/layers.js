// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/layers.js; unchanged.
// The layer registry. Every visible part of the world is a layer that can be switched off on
// its own; switching one off also switches off every layer that needs it.
//
// A layer is { id, needs: [ids], label?, build(ctx) -> Promise<instance> } and an instance is
//{ report -> counts, update?(dt, t), dispose, actions?: { name: fn } }. Actions are a
// layer's public handles for other layers and test mode (for example buildings.hide(id)).

export function createLayers(defs) {
  const byId = new Map(defs.map(d => [d.id, d]));
  const live = new Map();
  const failed = new Map(); // id -> message, for layers whose build threw

  // a layer is effectively off when it, or anything it needs, is off
  function resolveOff(off) {
    const result = new Set(off);
    let changed = true;
    while (changed) {
      changed = false;
      for (const d of defs) {
        if (!result.has(d.id) && (d.needs || []).some(n => result.has(n) || !byId.has(n))) {
          result.add(d.id); changed = true;
        }
      }
    }
    return result;
  }

  async function apply(ctx, off) {
    const offAll = resolveOff(off);
    for (const d of [...defs].reverse()) {
      if (offAll.has(d.id) && live.has(d.id)) { live.get(d.id).dispose(); live.delete(d.id); }
    }
    for (const d of defs) {
      if (offAll.has(d.id) || live.has(d.id)) continue;
      // a layer whose dependency failed to build is skipped, like one switched off
      if ((d.needs || []).some(n => !live.has(n))) continue;
      try {
        // ctx.layers is this registry, so a layer can reach the layers it needs (landmarks hide buildings)
        live.set(d.id, await d.build({ ...ctx, layers: registry }));
        failed.delete(d.id);
      } catch (e) {
        // one broken layer (a missing file, a bad model) must never stop the rest of the world
        console.warn(`layer ${d.id} failed to build:`, e);
        failed.set(d.id, String(e?.message || e));
      }
    }
    return offAll;
  }

  const registry = {
    ids: defs.map(d => d.id),
    needs: id => [...(byId.get(id)?.needs || [])],
    label: id => byId.get(id)?.label || id, // optional friendlier name for the settings menu
    apply,
    isOn: id => live.has(id),
    get: id => live.get(id),
    update(dt, t) { for (const inst of live.values()) inst.update?.(dt, t); },
    report() {
      const layers = {}, counts = {};
      for (const d of defs) {
        layers[d.id] = live.has(d.id);
        if (live.has(d.id)) counts[d.id] = live.get(d.id).report();
      }
      return { layers, counts, failed: Object.fromEntries(failed) };
    },
  };
  return registry;
}
