// C06 stage 6, the layers panel and the hover card (src/real/ui/panel.js), modelled on NYC World's
// web/tests/seam1/real-panel.spec.js (tag N13-moving-life, commit 5b96ada): looking straight down at a moving vehicle
// and a walking person, the card under them names each by its id, with what the road network's block files and the
// walk graph say of where it is (read here from the data, not from the card's code), its speed, its posted limit
// and the sources; the switches turn layers off and on and keep it in the address.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

test.describe.configure({ mode: "serial" });

async function look(page, layer, up) {
  return page.evaluate(([layer, up]) => {
    const w = window.__world;
    for (const c of w.act(layer, "sample").filter(q => q.speed > 0.5 && !q.turning).slice(0, 40)) {
      w.view([c.x, c.y + up, c.z + 0.01], [c.x, c.y + 0.8, c.z]);
      w.advance(1 / 30);
      const now = w.act(layer, "sample").find(q => q.id === c.id);
      if (!now) continue;
      w.picture(0.5);
      const p = w.inView(now.x, now.y + 0.9, now.z);
      const px = [(p.x + 1) / 2 * 1280, (1 - p.y) / 2 * 720];
      const rec = w.inspect(px[0], px[1]);
      if (rec?.state?.id === now.id) return { rec, now };
    }
    return null;
  }, [layer, up]);
}

test("the hover card names a moving vehicle and a walking person, with where they are and the sources", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=1&traffic=300&people=1500");
  await page.evaluate(async () => {
    const w = window.__world;
    const s = w.index().spots.find(q => q.id === "market-4th").xz;
    w.view([s[0] - 60, 120, s[1] + 80], [s[0], 0, s[1]]);
    w.advance(0.05);
    await w.settle();
    w.advance(20);
  });
  const car = await look(page, "traffic", 14);
  expect(car).toBeTruthy();
  // the link as the build's block files have it
  const link = await page.evaluate(async id => {
    const w = window.__world, info = w.index().network;
    for (const b of w.act("roadnet", "blocks").window) {
      const doc = await fetch(`data/${info.dir}/${info.blocks.find(q => q.t.join("_") === b).file}`).then(r => r.json());
      const L = doc.links.find(q => `L${q.index}` === id);
      if (L) return { name: L.name, mph: L.mph, lanes: L.lanes.length };
    }
    return null;
  }, car.now.link);
  expect(link).toBeTruthy();
  expect(car.rec.id).toBe(`vehicle ${car.now.id}`);
  expect(car.rec.detail).toContain(`link ${car.now.link}`);
  if (link.name) expect(car.rec.detail).toContain(link.name);
  expect(car.rec.speed).toContain(`limit ${link.mph} mph`);
  expect(car.rec.source).toContain("OpenStreetMap");
  expect(car.rec.licence).toContain("ODbL");
  const person = await look(page, "crowd", 5);
  expect(person).toBeTruthy();
  expect(person.rec.id).toBe(`person ${person.now.id}`);
  const edge = await page.evaluate(async e => {
    const w = window.__world, t = w.act("crowd", "downtown"), info = w.index().walknet;
    const doc = await fetch(`data/${info.dir}/${info.downtowns.find(d => d.id === t).file}`).then(r => r.json());
    return doc.edges[e].kind;
  }, person.now.edge);
  expect(person.rec.detail).toContain(`walk graph edge ${person.now.edge} (${({ pave: "pavement", cross: "crossing", corner: "round a corner", door: "to a door" })[edge]}`);
  expect(person.rec.licence).toContain("PDDL"); // (San Francisco's pavements: DataSF's)
  expect(person.rec.source).toContain("seed 1");
  expect(car.rec.what).toBe(`${car.now.kind.replace(/_/g, " ")} (${car.now.waitingFor ? "stopped" : "moving"})`);
  expect(car.rec.source).toContain("seed 1");
  // and on the page, under the mouse: the card drawn there names him
  const px = await page.evaluate(id => {
    const w = window.__world, a = w.act("crowd", "sample").find(q => q.id === id);
    const p = w.inView(a.x, a.y + 0.9, a.z);
    return [(p.x + 1) / 2 * 1280, (1 - p.y) / 2 * 720];
  }, person.now.id);
  await page.mouse.move(px[0], px[1]);
  await expect(page.getByTestId("card")).toBeVisible();
  await expect(page.getByTestId("card")).toContainText(`person ${person.now.id}`);
});

test("the switches turn layers off and on, kept in the address", async ({ page }) => {
  test.setTimeout(300_000);
  await open(page, "seed=1");
  const ids = await page.evaluate(() => window.__world.switches());
  for (const id of ["traffic", "crowd", "signals", "network-view", "roadnet", "buildings"]) expect(ids).toContain(id);
  await page.getByTestId("layers-toggle").click();
  await expect(page.getByTestId("layer-switch-network-view")).not.toBeChecked(); // starts off
  await page.getByTestId("layer-switch-traffic").click();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers.traffic)).toBe(false);
  expect(new URL(page.url()).searchParams.get("off")).toContain("traffic");
  await page.getByTestId("layer-switch-network-view").click();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers["network-view"])).toBe(true);
  expect(new URL(page.url()).searchParams.get("on")).toContain("network-view");
  await page.getByTestId("layer-switch-traffic").click();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers.traffic)).toBe(true);
  await expect(page.getByTestId("sources")).toContainText("© OpenStreetMap contributors", { useInnerText: false });
});
