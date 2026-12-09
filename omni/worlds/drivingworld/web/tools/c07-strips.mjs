// C07, a drive's frame strip from its record (stage 6): the cabin pictures a drive kept
// (experiments/drives/<id>/<name>/cabin_<turn>.jpg), a few spread evenly over it, side by side, each labelled with its
// turn, world time, street, speed and what was said, read from the record. No page and no world: a blank tab's canvas.
//
//node tools/c07-strips.mjs <record dir> <out.jpg> [pictures, default 6]
import { chromium } from "@playwright/test";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const dir = resolve(process.argv[2]), out = resolve(process.argv[3]), n = Number(process.argv[4] || 6);
const turns = readFileSync(join(dir, "record.jsonl"), "utf8").split("\n").filter(Boolean).map(l => JSON.parse(l));
const kept = readdirSync(dir).filter(f => /^cabin_\d+\.jpg$/.test(f)).sort();
const m = Math.min(n, kept.length);
const pick = Array.from({ length: m }, (_, i) => kept[Math.round(i * (kept.length - 1) / Math.max(1, m - 1))]);
const pics = pick.map(f => "data:image/jpeg;base64," + readFileSync(join(dir, f)).toString("base64"));
const labels = pick.map(f => {
  const t = turns[Number(f.match(/\d+/)[0])] || {};
  const c = t.car || {}, said = t.assistant?.said || t.driver?.said || "";
  return [`turn ${t.turn}, ${Math.round(t.t || 0)} s, ${c.street || "a road with no name"}, ${Math.round(c.speedMph || 0)} mph`, said.slice(0, 64)];
});
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  const data = await page.evaluate(async ([pics, labels]) => {
    const imgs = await Promise.all(pics.map(src => new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = src; })));
    const w = 480, h = 270, top = 38, c = document.createElement("canvas");
    c.width = w * imgs.length; c.height = h + top;
    const g = c.getContext("2d");
    g.fillStyle = "#f4efe4"; g.fillRect(0, 0, c.width, c.height);
    imgs.forEach((im, i) => {
      g.drawImage(im, i * w, top, w, h);
      g.fillStyle = "#1d2830"; g.font = "13px sans-serif"; g.fillText(labels[i][0], i * w + 6, 15);
      g.fillStyle = "#4a5560"; g.font = "italic 12px sans-serif"; g.fillText(labels[i][1], i * w + 6, 31);
    });
    return c.toDataURL("image/jpeg", 0.85);
  }, [pics, labels]);
  writeFileSync(out, Buffer.from(data.slice(data.indexOf(",") + 1), "base64"));
  console.log(out, pick.join(" "));
} finally {
  await browser.close();
}
