// the real Midtown's layers panel and hover card: a switch for each part of the city, each hiding exactly what
// is drawn of its own layer (and a street thing's switch exactly its own kind), the walk network view off until asked
// for, the state kept in the address, and a card that names what the mouse is over with its record: its id, its
// source and licence. Expected layers come from the spec's list, the expected records from the frozen map.
//
//review: every switch is checked on what is drawn (window.__world.draws: each layer's meshes three.js draws
// from the camera, and the renderer's draw calls), the ground and the roads too. As the spec's Notes decide, the
// ground and the roads carry what is drawn on them: the ground switch takes every layer with it (they all stand on
// it), the roads switch takes the lane paint, the bus lanes and the bike lanes; the buildings switch takes their
// facades (the real-facades layer, which draws nothing of its own). Every other switch takes only its own layer.
import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { BUILT, STAGE, INDEX, INDEX_PATH, releaseMap, openReal, inside, rings } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 6 || !INDEX?.layers?.paint_paint, "the finished real Midtown () is not built");

const LAYERS = ["real-ground", "real-roads", "real-paint", "real-bus-lanes", "real-bike-lanes", "real-buildings",
  "real-facades", "real-doors", "real-people", "real-cars", "real-walk-view",
  // the viaducts, the signals' timing (nothing drawn of its own: the signal heads show it) and the network view
  ...(INDEX?.network ? ["real-viaduct", "real-signals", "real-network-view", "real-traffic"] : []),
  //the road signs at every junction of named streets 
  ...(INDEX?.network ? ["real-signs"] : []),
  ...(INDEX?.walknet ? ["real-crowd"] : [])];
const VIEWS = ["real-walk-view", "real-network-view"]; // off until asked for
// the moving traffic takes the map's still cars' place, but for the parked ones: switched off, all of them stand
// again, so the still cars' draws may change with it (their layer stays on)
const SHOWS = { "real-traffic": ["real-cars"], "real-crowd": ["real-people", "caller"] }; //
const SILENT = ["real-facades", "real-signals"];      // draw nothing of their own
const KINDS = ["tree", "hydrant", "seating", "bus_shelter", "linknyc", "signal", "stop"];
// what else each switch takes with it (the spec's Notes): "all" for the ground
const CARRIES = { "real-ground": "all", "real-roads": ["real-paint", "real-bus-lanes", "real-bike-lanes"],
  "real-buildings": ["real-facades"] };
// a task's own layers stand on nothing and stay on with the ground off (real-city.spec.js): the ad boards and (N27) the
// street actors
const TASK_LAYERS = ["real-ads", "real-actors"];

// Grand Central from Park Avenue, south west of it, a little above the street: every kind of layer is in the picture
async function grandCentral(page) {
  await page.evaluate(() => {
    const w = window.__world;
    const b = w.act("real-buildings", "list").find(b => b.name === "Grand Central Terminal");
    w.view([b.x - 70, b.ground + 12, b.z + 90], [b.x, b.ground + 20, b.z]);
    w.advance(0.1);
  });
}

test("the panel has a switch for each part the spec lists, the walk network view off by default", async ({ page }) => {
  await openReal(page);
  const ids = await page.evaluate(() => window.__world.switches());
  expect(ids.sort()).toEqual([...LAYERS, ...KINDS.map(k => `real-things:${k}`)].sort());
  const s = await page.evaluate(() => window.__world.state());
  for (const id of VIEWS.filter(v => LAYERS.includes(v))) {
    expect(s.layers[id]).toBe(false);
    await expect(page.getByTestId(`layer-switch-${id}`)).not.toBeChecked();
  }
  await expect(page.getByTestId("layer-switch-real-buildings")).toBeChecked();
  await expect(page.getByTestId("real-sources")).toContainText("© OpenStreetMap contributors");
});

test("each switch hides exactly what is drawn of its layer, and writes it in the address", async ({ page }) => {
  test.setTimeout(600_000);
  // the moving traffic moves between two looks, so it is checked last, on its own (it starts off here)
  //traffic=80: at the world default 0 the map's cars are not drawn, and this checks their switch too
  await openReal(page, "clock=manual&off=real-traffic,real-crowd&traffic=80");
  await grandCentral(page);
  const look = () => page.evaluate(() => ({ s: window.__world.state().layers, d: window.__world.draws() }));
  const before = await look();
  // every layer the switches name draws something here (the facades draw on the buildings, the walk view is off)
  for (const id of LAYERS.filter(id => !SILENT.includes(id) && !VIEWS.includes(id) && !SHOWS[id])) {
    expect(before.d.layers[id], `${id} draws nothing in this view`).toBeGreaterThan(0);
  }
  for (const id of LAYERS.filter(id => !VIEWS.includes(id) && !SHOWS[id])) {
    const carried = CARRIES[id] === "all" ? Object.keys(before.s).filter(o => !TASK_LAYERS.includes(o)) : [id, ...(CARRIES[id] || [])];
    await page.getByTestId(`layer-switch-${id}`).uncheck();
    await expect.poll(() => page.evaluate(i => window.__world.state().layers[i], id)).toBe(false);
    const now = await look();
    // the layers: the switched one and what it carries off, every other as it was
    for (const [other, was] of Object.entries(before.s)) {
      expect(now.s[other], `${id}: ${other}`).toBe(carried.includes(other) ? false : was);
    }
    // what is drawn: nothing of them, every other layer's draws unchanged, the draw calls fewer by exactly theirs
    let gone = 0;
    for (const [group, n] of Object.entries(before.d.layers)) {
      const theirs = CARRIES[id] === "all" || carried.includes(group);
      if (theirs) { expect(now.d.layers[group] || 0, `${id} left ${group} drawn`).toBe(0); gone += n; }
      else if ((SHOWS[id] || []).includes(group)) gone += n - (now.d.layers[group] || 0);
      else expect(now.d.layers[group], `${id} changed ${group}`).toBe(n);
    }
    expect(now.d.calls, id).toBe(before.d.calls - gone);
    if (SILENT.includes(id)) expect(gone).toBe(0); // the facades are the buildings' pattern, the signals a clock
    expect(new URL(page.url()).searchParams.get("off")).toBe(`real-traffic,real-crowd,${id}`); // (life off from the start)
    await page.getByTestId(`layer-switch-${id}`).check();
    await expect.poll(() => page.evaluate(i => window.__world.state().layers[i], id)).toBe(true);
    if (CARRIES[id]) { // what it carried comes back with it
      await expect.poll(() => page.evaluate(() => window.__world.state().layers)).toEqual(before.s);
    }
    await grandCentral(page);
    // (the moving traffic comes back as a new fill of cars, so what it draws is its own again, not as before)
    if (!carried.some(c => SHOWS[c])) expect((await look()).d.calls, `${id} back on`).toBe(before.d.calls);
    else before.d = (await look()).d;
  }
  // the walk network view: off by default; on, it adds its own draws and nothing else changes
  await page.getByTestId("layer-switch-real-walk-view").check();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers["real-walk-view"])).toBe(true);
  const on = await look();
  expect(on.d.layers["real-walk-view"]).toBeGreaterThan(0);
  for (const [group, n] of Object.entries(before.d.layers)) expect(on.d.layers[group], group).toBe(n);
  expect(on.d.calls).toBe(before.d.calls + on.d.layers["real-walk-view"]);
  expect(new URL(page.url()).searchParams.get("on")).toBe("real-walk-view");
  expect((await page.evaluate(() => window.__world.state())).counts["real-walk-view"].cells).toBeGreaterThan(100000);
  // the road network view the same way
  if (!LAYERS.includes("real-network-view")) return;
  await page.getByTestId("layer-switch-real-walk-view").uncheck();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers["real-walk-view"])).toBe(false);
  await page.getByTestId("layer-switch-real-network-view").check();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers["real-network-view"])).toBe(true);
  const net = await look();
  expect(net.d.layers["real-network-view"]).toBeGreaterThan(0);
  for (const [group, n] of Object.entries(before.d.layers)) expect(net.d.layers[group], group).toBe(n);
  expect(net.d.calls).toBe(before.d.calls + net.d.layers["real-network-view"]);
  expect(new URL(page.url()).searchParams.get("on")).toBe("real-network-view");
  // the moving traffic and the moving crowd: on, each draws; off again, exactly its draws go (and the still cars or
  // people it stood in for return)
  await page.getByTestId("layer-switch-real-network-view").uncheck();
  for (const id of Object.keys(SHOWS).filter(k => LAYERS.includes(k))) {
    await page.getByTestId(`layer-switch-${id}`).check();
    await expect.poll(() => page.evaluate(i => window.__world.state().layers[i], id)).toBe(true);
    await page.evaluate(() => window.__world.advance(20));
    await grandCentral(page);
    const moving = await look();
    expect(moving.d.layers[id], id).toBeGreaterThan(0);
    await page.getByTestId(`layer-switch-${id}`).uncheck();
    await expect.poll(() => page.evaluate(i => window.__world.state().layers[i], id)).toBe(false);
    const still = await look();
    expect(still.d.layers[id] || 0).toBe(0);
    for (const [group, n] of Object.entries(moving.d.layers)) if (group !== id && !SHOWS[id].includes(group)) expect(still.d.layers[group], `${id}: ${group}`).toBe(n);
  }
});

test("each kind of street thing switches off on its own, the others still drawn", async ({ page }) => {
  await openReal(page);
  await page.evaluate(() => { const w = window.__world; w.view([-1380, 40, 1990], [-1384, 18, 1954]); w.advance(0.2); w.picture(0.9); });
  const drawn = () => page.evaluate(() => window.__world.state().counts["real-things"].drawn);
  const all = await drawn();
  await page.getByTestId("layer-switch-real-things:tree").uncheck();
  const now = await drawn();
  expect(now["props:street_tree"]).toBe(0);
  for (const [k, n] of Object.entries(all)) if (k !== "props:street_tree") expect(now[k], k).toBe(n);
  expect(new URL(page.url()).searchParams.get("off")).toBe("real-things:tree");
  // the address brings it back as it was
  await openReal(page, "off=real-things:tree");
  await expect(page.getByTestId("layer-switch-real-things:tree")).not.toBeChecked();
});

test("the card names the building under the mouse, with its source and licence", async ({ page }) => {
  await openReal(page);
  // Grand Central Terminal from Park Avenue, south of it, in the middle of the picture
  const rec = await page.evaluate(() => {
    const w = window.__world;
    const b = w.act("real-buildings", "list").find(b => b.name === "Grand Central Terminal");
    w.view([b.x - 70, b.ground + 12, b.z + 90], [b.x, b.ground + 20, b.z]);
    w.advance(0.1);
    w.picture(0.9);
    return w.inspect(640, 360);
  });
  expect(rec.what).toBe("Grand Central Terminal");
  expect(rec.source).toContain("Building Footprints");
  expect(rec.licence).toContain("NYC");
  expect(rec.facade).toContain("punched");
  await expect(page.getByTestId("real-card")).toContainText("Grand Central Terminal");
});

// ---- review: the card shows each thing's own record (its map feature id, its source and licence)

// look at a point from `back` metres south of it and `up` metres over the walk network there, the point in the middle
// of the picture, and ask the card what is there
async function cardAt(page, [x, z], { back = 6, up = 1.6, aim = 0.9 } = {}) {
  return page.evaluate(([x, z, back, up, aim]) => {
    const w = window.__world;
    const h = w.act("real-walk", "height", x, z) ?? w.act("real-ground", "height", x, z);
    w.view([x, h + up, z + back], [x, h + aim, z]);
    w.advance(0.1);
    w.picture(0.9);
    return w.inspect(640, 360);
  }, [x, z, back, up, aim]);
}
const markers = kind => releaseMap().features.filter(f => f.properties.kind === "marker" && f.properties.marker === kind);

test("the card names a person and a car by their map feature ids, with the map's source and licence", async ({ page }) => {
  test.setTimeout(180_000);
  // (with the traffic still, every car of the map stands, as made the card for them)
  await openReal(page, "off=real-things,real-walker,real-traffic,real-crowd&traffic=80"); // cars drawn
  // people and cars from the frozen map's own markers: the first few the card can see unobstructed
  for (const [kind, what] of [["person", "person"], ["car", "car"]]) {
    let seen = null;
    for (const f of markers(kind).slice(0, 12)) {
      const rec = await cardAt(page, f.geometry.coordinates, kind === "car" ? { back: 9, up: 2.5, aim: 0.7 } : {});
      if (rec?.what.startsWith(what)) { seen = { rec, id: f.properties.id }; break; }
    }
    expect(seen, `no ${kind} seen`).not.toBeNull();
    expect(seen.rec.id).toBe(seen.id); // the map feature's own id (person12, car40)
    expect(seen.rec.source).toContain(INDEX.release.name);
    expect(seen.rec.licence).toContain("ODbL");
  }
});

test("the card names a task door by its tasks, the building it stands on and the door's source", async ({ page }) => {
  await openReal(page, "off=real-people,real-things,real-cars,real-walker");
  const door = INDEX.doors.find(d => d.place_id === "poi_helmsley_building");
  // the tasks that end or stop there, from the frozen map's task features
  const tasks = [...new Set(releaseMap().features.filter(f => f.properties.kind === "task" && f.properties.place_id === door.place_id)
    .map(f => f.properties.task))];
  const front = [door.at[0] + door.normal[0] * 6, door.at[1] + door.normal[1] * 6];
  const rec = await page.evaluate(([d, f]) => {
    const w = window.__world;
    w.view([f[0], d.y + 1.7, f[1]], [d.at[0], d.y + 1.6, d.at[1]]);
    w.advance(0.1);
    w.picture(0.9);
    return w.inspect(640, 360);
  }, [door, front]);
  expect(rec.what).toContain("task door");
  expect(rec.id.split(", ").sort()).toEqual(tasks.sort());
  expect(rec.detail).toContain("BIN 1036185"); // the Helmsley Building's own BIN (NYC Building Footprints)
  expect(rec.source).toContain("benchmark");
  expect(rec.source).toContain("Building Footprints");
});

test("the card names a surface by its map feature id: the pavement under a person's spot", async ({ page }) => {
  await openReal(page, "off=real-people,real-things,real-cars,real-walker,real-paint,real-bus-lanes,real-bike-lanes");
  const feats = releaseMap().features;
  // a person's spot is on a pavement or a car-free plaza: which area feature holds it, by PNPOLY over the frozen map
  const spot = markers("person")[3].geometry.coordinates;
  const order = ["crossing", "pedestrian_plaza", "median", "plaza", "pavement"];
  const under = feats.map((f, n) => ({ f, n })).filter(({ f }) => f.properties.kind === "area" && order.includes(f.properties.area)
    && rings(f.geometry).some(r => inside(spot, r))).sort((a, b) => order.indexOf(a.f.properties.area) - order.indexOf(b.f.properties.area))[0];
  expect(under).toBeTruthy();
  const rec = await cardAt(page, spot, { back: 0.5, up: 4, aim: 0 });
  expect(rec.id).toBe(`${INDEX.release.name}#${under.n}`);
  expect(rec.licence).toContain("NYC Open Data");
});

test("the card names the lane paint under the mouse by its lane line's id", async ({ page }) => {
  await openReal(page, "off=real-people,real-things,real-cars,real-walker");
  // a double yellow centre line of the frozen map, and its paint: found by asking the paint layer where it is drawn
  const line = releaseMap().features.find(f => f.properties.kind === "lane_line" && f.properties.lane_line === "centre");
  const c = line.geometry.coordinates, m = c[Math.floor(c.length / 2)];
  const hit = await page.evaluate(([x, z]) => {
    const w = window.__world;
    for (let r = 0; r < 3; r += 0.05) for (const [dx, dz] of [[r, 0], [-r, 0], [0, r], [0, -r]]) {
      if (w.act("real-paint", "surfaceAt", x + dx, z + dz) !== null) return [x + dx, z + dz];
    }
    return null;
  }, m);
  expect(hit).not.toBeNull();
  const rec = await cardAt(page, hit, { back: 0.3, up: 3, aim: 0 });
  expect(rec.what).toContain("lane paint");
  expect(rec.id).toMatch(new RegExp(`^${line.properties.of.replace(/[/.]/g, "\\$&")}:line`)); // a line of that street piece
  expect(rec.source).toContain("Centerline");
});

// stage 6: the moving ones. Looked at from straight above, the card under the middle of the picture names a
// vehicle or a person by its state now, and the network it says it is on is the build's own (network.json's links,
// walknet.json's edges): its street's name, a lane it has, the kind of walk edge.
test("the card names a moving vehicle and a moving person by their state now: kind, link and lane or walk edge, speed, what they wait for, and their record", async ({ page }) => {
  test.skip(!INDEX?.network || !INDEX?.walknet, "the real Midtown's moving life () is not built");
  test.setTimeout(300_000);
  const dir = dirname(INDEX_PATH);
  const links = new Map(JSON.parse(readFileSync(join(dir, "network.json"), "utf8")).links.map(l => [`L${l.index}`, l]));
  const edges = JSON.parse(readFileSync(join(dir, "walknet.json"), "utf8")).edges;
  await openReal(page, "clock=manual&seed=3&traffic=300&people=1500&off=real-things,real-walker,real-viaduct");
  const seen = await page.evaluate(() => {
    const w = window.__world;
    w.advance(30);
    const over = (layer, want, up) => {
      // the first few of the sample the card can see from above (a tree or a signal arm may be over some)
      for (const c of w.act(layer, "sample").filter(want).slice(0, 25)) {
        w.view([c.x, (c.y ?? 0) + up, c.z + 0.05], [c.x, c.y ?? 0, c.z]);
        w.advance(1 / 30); // drawn from this camera
        const now = w.act(layer, "sample").find(q => q.id === c.id);
        if (!now) continue;
        w.view([now.x, now.y + up, now.z + 0.05], [now.x, now.y, now.z]);
        w.picture(0.5);
        const rec = w.inspect(640, 360);
        if (rec?.state?.id === now.id) return { rec, now };
      }
      return null;
    };
    return {
      moving: over("real-traffic", v => v.speed > 3 && !v.turning, 16),
      waiting: over("real-traffic", v => v.speed < 0.3 && !v.turning, 16),
      walking: over("real-crowd", a => a.state === "walk" && a.speed > 0.5, 5),
      kerb: over("real-crowd", a => a.state === "wait", 5),
    };
  });
  for (const k of ["moving", "waiting"]) {
    const s = seen[k];
    expect(s, `no ${k} vehicle seen`).not.toBeNull();
    const { rec, now } = s;
    expect(rec.id).toBe(`vehicle ${now.id}`);
    expect(rec.what).toContain(now.kind.replace(/_/g, " "));
    const link = links.get(now.link);
    expect(link, now.link).toBeTruthy();
    expect(rec.state.street).toBe(link.name);
    expect(now.lane).toBeLessThan(link.lanes.length);
    expect(rec.detail).toContain(`link ${now.link} (${link.name}), lane ${now.lane}`);
    expect(rec.speed).toContain(`${now.speed.toFixed(1)} m/s`);
    expect(rec.source).toContain("Intelligent Driver Model");
    expect(rec.licence).toContain("ODbL");
  }
  expect(seen.moving.rec.waiting).toBeNull();
  expect(seen.moving.rec.what).toContain("moving");
  expect(seen.waiting.rec.waiting).toBe(seen.waiting.now.waitingFor);
  expect(seen.waiting.rec.waiting.length).toBeGreaterThan(3);
  for (const k of ["walking", "kerb"]) {
    const s = seen[k];
    expect(s, `no ${k} person seen`).not.toBeNull();
    const { rec, now } = s;
    expect(rec.id).toBe(`person ${now.id}`);
    expect(edges[now.edge].kind).toBe(now.kind);
    expect(rec.detail).toContain(`walk network edge ${now.edge}`);
    expect(rec.source).toContain("crowd");
    expect(rec.licence).toContain("ODbL");
  }
  expect(seen.walking.rec.what).toBe("person (walking)");
  expect(seen.kerb.rec.what).toBe("person (waiting)");
  expect(seen.kerb.rec.waiting).toBe("the walk signal");
});
