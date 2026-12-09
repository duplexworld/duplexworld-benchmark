# The walk map

**In plain words.** A clean street map of Midtown that plays a walk back. The buildings stand up a little by their
real height, the walker glides along the route it really walked with a growing trail, and what the user and the
assistant say pops up beside the walker as it is said, on one clock with the call's videos. Like a flight tracker
with the cockpit recording playing alongside: you see where on the street each sentence was said, and you can click
any moment to jump there.

**Say it out loud:** "One map shows the plan, the walk and the talk together, and you can click any moment to jump
there."

It is one self-contained script and stylesheet (no libraries), drawn in SVG from our own data: the map's frozen
release, the built index, the task files and a call's record. Its look and approach come from the DuplexWorld walk
map .

## Embed it (a call page)

1. Cut the call's record down to one file, offline, about a second (the harness Python or `.venv-map`):

   ```bash
   python web/walkmap/tools/build_call.py <call folder or its record/> <page dir>/walkmap_call.json
 ```

2. One script tag and one call where the map goes:

   ```html
   <div id="walkmap"></div>
   <script src="../../walkmap/lib/walkmap.js"></script>
   <script>PedWalkMap.mount('#walkmap', { call: 'walkmap_call.json', clock: document.getElementById('v') });</script>
 ```

 The script loads `walkmap.css` and the map base `base.json` from its own folder. `clock` is the page's master
 video: the map follows it, and the map's own play, seek and timeline move it. The path above is for a call page
 in the call's `page/` folder.

Options (all optional): `videos: [el, ...]` more videos to keep in step (only ones the page does not already sync),
`rail: false` hides the transcript rail, `lanes: false` hides the speech-lane timeline, `height: 560`, `theme:
'dark'` or `'auto'`, `rotate: 'north'` (default `'grid'`: avenues up, as the static maps), `follow: false`,
`autoplay: true`, `speed: 2`.

`mount()` returns a promise of a handle: `seek(t)`, `play()`, `pause()`, `time()`, `duration()`, `playing()`,
`on('time' | 'play' | 'pause', fn)`, `setSpeed(s)`, `fit()`, `layer(name, on)`, `destroy()`. Time is the call
clock: seconds from the call's start (`track.jsonl` `t`), which is also the call videos' time.

A task instead of a call (the planned legs, played at the world's walking pace with the user's lines and the cues
where the task puts them, and the oracle's steps as the ideal assistant's lines):

```html
<script>PedWalkMap.mount('#walkmap', { task: '../walkmap/data/task_ped_e01.json' });</script>
```

## What it shows

- The map: the map's footprints with an oblique lift by real height (compressed for towers: about 5 m for a 40 m
 building, at most 14 m), soft ground shadows, roads with a casing, pavements, zebra crossings, parks, plazas,
 trees at close zoom; the scenery outside the walkable fence washed back; the task zone as a faint dashed outline.
- Avenues up by default (the 29 degree grid turned upright, as on the static maps); the compass shows true north;
 the "North up" tile turns it back.
- Lines, in screen pixels at every zoom: the walked trail solid, 5 px, with a white casing, coloured by the stop
 being asked for (grey before the first request); the oracle's planned legs dashed, 3.4 px (on a task page: light
 and solid, the growing trail solid on top); the route the assistant set on the glasses (`route_set`) dotted
 purple; legs that share a street run side by side.
- The walker: a blue dot with a heading arrow and a view cone; the buildings in view light up.
- The stops: door plates as on the static maps (the kind icon and the number, a stem to the door), a tick on
 arrival, a red cross at the stage's time limit; the stop's building outlined in the leg's colour. Zoomed out they
 become numbered dots.
- Events where they happened: stage requests (flag), time limits, cues (U, A, V), tool calls (diamond), messages
 sent, HUD cards; each one pulses when it happens.
- Speech: the current line beside the walker, its words filling in as they are spoken; HUD cards as a phone-style
 card.
- Under the map: the stage bands, the assistant's and the user's speech lanes (talk-over in red, walking as a thin
 bar), the events row; click or drag to seek. A transcript rail with the events, click a line to jump.
- Hover: buildings (address, height, stop), plates, events, any point of the trail (its time and what was being
 said). Drag to pan, wheel or pinch to zoom, double click to zoom in, space to play, arrow keys for 5 s.

## Build (offline)

```bash
python web/walkmap/tools/build_base.py                       # the map base, data/base.json
python web/walkmap/tools/build_task.py config/scenarios/ped_e01.yaml               # a task's planned legs
python web/walkmap/tools/build_call.py <call>/record <out>/walkmap_call.json
```

| file | what |
|---|---|
| `walkmap.js`, `walkmap.css` | the component |
| `tools/build_base.py` | `releases/map2d/midtown.geojson` and `web/public/real/index.json` to `data/base.json` (about 0.3 MB) |
| `tools/build_task.py` | a task file and the oracle (`scripts/oracle_route.py`, read-only) to `task_<id>.json` |
| `tools/build_call.py` | a call record to `walkmap_call.json` (`scripts/after_call.py` runs it for a call page) |
| `data/` | generated, not in git |

The map credit, "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP", is drawn on the map in every mode.
