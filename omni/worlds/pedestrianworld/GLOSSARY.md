# Pedestrian world

The words for the map and the 3D city.

## The map

**Block**:
A city block, the stretch of street between two crossings; routes are counted in blocks.
_Avoid_: using it for anything placed on the map

**Footprint**:
The real outline of the ground a building covers, with its roof height kept alongside.
_Avoid_: block, box, rectangle

**Part**:
One tier or setback of a footprint, with its own outline and heights (an OpenStreetMap `building:part`); a footprint
has none or many.
_Avoid_: block, tier piece

**Box**:
The map's area: 8th Avenue to 1st Avenue, 41st to 50th Street, its edges the four edge streets' centre
lines; the edge streets are kept whole, kerb to kerb, with their inner pavements only (`releases/map2d/manifest.json`).
_Avoid_: patch, area alone

**Bow tie**:
Where Broadway's diagonal cuts an avenue, making two triangles that meet at a point: Times Square (7th Avenue), Herald
Square (6th Avenue), Madison Square (5th Avenue). A `junction` on the map.
_Avoid_: intersection (any two streets), diamond

**Pedestrian plaza**:
A car-free, walkable stretch the city's transport department made from roadway, many of them on Broadway; its own area
kind on the map.
_Avoid_: plaza alone (a plaza on the map is any paved open space in the survey)

**Marker**:
A simple piece standing for something on the map that is not a building: a person, a car, a tree, or other street
furniture.
_Avoid_: block, prop, object

## The 3D city

**Release**:
A frozen copy of a finished 2D map (`releases/map2d`): the map file and its sources' provenance, kept on disk in
`releases/<name>/` with its manifest in git. The 3D city is raised from a copy of a release, never from the map's work
in progress, so it can always say which map it came from.
_Avoid_: snapshot (a snapshot is one source's download), version, export

**Kit piece**:
One model of a repeated thing in the 3D city (a tree, a hydrant, a signal pole, a person, a car, a task door), drawn
many times from one copy (instancing) wherever the map has one.
_Avoid_: prop, asset (an asset is any file with a licence), marker (a marker is the 2D map's dot it stands for)

**Task entrance**:
Where a task's door stands on the real map, on the outer wall of the building its place is in: the spot arrival is
judged against (standing within 3 m of it). The task's own point on the map is the middle of its crossing, out in the
road; the built task data carries both (`at` and `entrance`).
_Avoid_: task point (that is the crossing), goal node

**Real block**:
Something that shuts the walker's way on the real map, such as a closure across a pavement: the one thing that stops
him, however short the way round it (when the straight way to where he is sent crosses it, he is not sent); anything
else (a person, a tree, a kiosk) he steps round.
_Avoid_: obstacle, blockage (he steps round obstacles), block (a block is a stretch of street between crossings)
