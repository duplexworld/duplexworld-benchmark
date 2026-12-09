# 2D maps first, frozen as releases; 3D built later from a copy, with a kit of reusable pieces

The 2D maps (here and in NYC World) are built and finished first, then frozen as numbered releases (`map2d`, ...:
the map file plus the provenance of every source). The 3D world is a separate build that starts from a copy of a
frozen release, never from the 2D work in progress, so 2D changes cannot break 3D and a 3D city can always say which
map it was raised from (with the team's suggestion to keep driving in 2D for now).

The 3D build uses a kit of reusable pieces, made once and repeated wherever the map says they fit (a stretch of road
with its kerbs and markings, a junction of each shape, a crossing, a pavement corner, a building shell by type and
height band, a tree, a lamp post), with only the obvious one-offs (landmarks, the bridge) made on their own. Making
every road and junction as its own unique model would take ages to render and to build.

## Considered Options

- **One evolving map for both.** Rejected: every 2D fix would ripple into 3D, and the 3D city could not be traced to
 the map it came from.
- **Unique geometry for every piece of the city.** Rejected: too slow to build and to draw in software, and most
 stretches of road look the same.
