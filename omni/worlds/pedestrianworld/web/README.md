# Pedestrian world: the 3D city in the browser

This browser application renders Pedestrian world's one map, the OSM-derived Midtown city 

## Start

```bash
npm ci
npm run dev            # the dev server, http://127.0.0.1:8953/
npm run build && node tools/serve.mjs 8951   # the built page, http://127.0.0.1:8951/
```

Both bind 127.0.0.1 only; open them through an SSH tunnel or a VS Code port forward.

## Controls

- Overview: drag or WASD to move, wheel or pinch to zoom
- V: switch to the walker
- M: return to overview
- Follow and first person: WASD or arrows walk
- Q and E: turn
- R and F: roll the overview camera

The layer panel can switch generated OSM layers, people, traffic, signs and network diagnostics on or off.

Levers: the crowd and the traffic default from `../config/world.yaml` `settings` (people 100, traffic 0:
no cars, parked ones hidden too), built in at `npm run build`; `?people=`, `?traffic=` override them for one page.
`?ss=2` draws at twice the pixels and `window.__world.picture()` scales back down (sharper agent frames).

## Source layout

- `src/main.js`: OSM-only entry point
- `src/real/`: city layers, walker, crowd, traffic and UI
- `src/real/figures.js`: the people as drawn, for the crowd, the still people and the walker seen from
 outside; their model `public/models/crowd/crowd-people.glb` is built by `tools/build_people.py` (CC0 MakeHuman data in
 `assets/src/people/makehuman-*`, about 20 s, no Blender)
- `src/core/`: shared stage, cameras, deterministic clock and test interface
- `public/real/`: generated map geometry and networks
- `public/models/`: retained walker, pedestrian, vehicle and street-prop models
- `blender/`: retained model builders

## Checks

```bash
npm run typecheck
npm run test:seam2
npm run test:seam1
npm run build
```

Test mode uses `?test=1` and exposes `window.__world` for the sidecar and browser tests.

## Attribution

The rendered city displays `© OpenStreetMap contributors, NYC Open Data, USGS 3DEP`.
