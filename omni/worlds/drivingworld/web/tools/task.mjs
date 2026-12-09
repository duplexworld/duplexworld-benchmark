// C06, run a task of the Bay Area's moving life and record it, or replay a record and check it is the same, byte for
// byte ("in a task"; the task's form in tools/tasks.mjs):
//
//node tools/task.mjs market-walk --url http://127.0.0.1:5350/ [--name run_1]
//node tools/task.mjs --replay../experiments/tasks/market-walk/run_1 --url http://127.0.0.1:5350/ [--name again_1]
//
// A run writes experiments/tasks/<id>/<name>/: record.json (the task as run, its address, each picture's time and
// sha256, the life's counts at the end, when and from which build) and pictures/<n>.jpg. A replay runs the record's
// own copy of the task (so it is the same walk even if the task file changed) and exits 1 unless every picture is the
// same, byte for byte; it refuses to replay on another build of the moving life (the record names the road network's
// and the walk graphs' sha256). The page must be a static server of experiments/world/city3d/ on 127.0.0.1.
import { chromium } from "@playwright/test";
import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { SOFT_ARGS, TEST_URL } from "../playwright.config.js";
import { readTask, runTask } from "./tasks.mjs";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const arg = (name, dflt = null) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const base = arg("--url", TEST_URL);
const replay = arg("--replay");
// the experiments folder (config/world.yaml paths.experiments, or its variable)
const yaml = readFileSync(join(ROOT, "config/world.yaml"), "utf8");
const experiments = resolve(ROOT, process.env.CALIFORNIAWORLD_EXPERIMENTS || yaml.match(/^\s*experiments:\s*(\S+)/m)[1]);

let task, record = null;
if (replay) {
  record = JSON.parse(readFileSync(join(resolve(replay), "record.json"), "utf8"));
  task = record.task;
} else {
  const id = process.argv[2];
  const file = existsSync(id) ? id : join(ROOT, "config/tasks", `${id}.yaml`);
  task = readTask(file);
}
const name = arg("--name", `${replay ? "replay" : "run"}_${new Date().toISOString().replace(/[:.]/g, "").slice(0, 15)}`);
const out = join(experiments, "tasks", task.id, name);
mkdirSync(join(out, "pictures"), { recursive: true });

// the build of the moving life the page serves (its road network's and walk graphs' sha256): a replay only on its own
const index = await fetch(new URL("data/index.json", base)).then(r => r.json());
const life = { network: index.network?.sha256 ?? null, walknet: index.walknet?.sha256 ?? null };
if (record && JSON.stringify(record.build?.life) !== JSON.stringify(life)) {
  console.log(`the record ran on another build of the moving life (${JSON.stringify(record.build?.life)}; this page: ${JSON.stringify(life)})`);
  process.exit(2);
}
const browser = await chromium.launch({ args: SOFT_ARGS });
let same = true;
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const t0 = Date.now();
  const run = await runTask(page, task, { base, onPicture: async pic => {
    const n = String(Math.round(pic.t * 100)).padStart(5, "0");
    writeFileSync(join(out, "pictures", `${n}.jpg`), pic.data);
    console.log(`t = ${pic.t} s: ${pic.sha256.slice(0, 16)}`);
  } });
  const rec = {
    task, url: base, query: run.query, at: new Date().toISOString(), seconds: Math.round((Date.now() - t0) / 1000),
    build: { built_utc: index.built_utc, release: index.release.name, moving: index.moving, life },
    pictures: run.pictures.map(p => ({ t: p.t, file: `pictures/${String(Math.round(p.t * 100)).padStart(5, "0")}.jpg`, sha256: p.sha256 })),
    state: run.state, errors, replayOf: replay ? resolve(replay) : null,
  };
  if (record) {
    rec.same = rec.pictures.length === record.pictures.length && rec.pictures.every((p, i) => p.sha256 === record.pictures[i].sha256);
    same = rec.same;
    console.log(rec.same ? "the same, byte for byte" : "DIFFERENT from the record");
  }
  writeFileSync(join(out, "record.json"), JSON.stringify(rec, null, 1) + "\n");
  console.log(`${task.id}: ${rec.pictures.length} pictures in ${rec.seconds} s, recorded in ${out}`);
  if (errors.length) console.log("page errors:", errors);
} finally {
  await browser.close();
}
process.exit(same ? 0 : 1);
