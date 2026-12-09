# California World

A world of Duplex World-Omni for driving: an assistant on a live call helps a driver through a hard-to-drive patch of
downtown San Francisco. The map terms are copied from NYC World's `GLOSSARY.md`; the driving terms are
our own, added as they settle.

## Who is on a call

**Assistant**:
The model under test. It helps the driver on a live call.
_Avoid_: agent, guide, copilot

**Driver**:
The simulated person at the wheel who talks to the assistant; a test fixture, not under test.
_Avoid_: user, walker

## The map

**Block**:
A city block, the stretch of street between two crossings; routes are counted in blocks.
_Avoid_: using it for anything placed on the map

**Footprint**:
The real outline of the ground a building covers, with its roof height kept alongside.
_Avoid_: block, box, rectangle

**Part**:
A piece of a footprint with its own height (a tier or a setback), from OpenStreetMap's `building:part`.
_Avoid_: block, sub-building

**Marker**:
A simple piece standing for something on the map that is not a building: a person, a car, a tree, or other street
furniture.
_Avoid_: block, prop, object

**Area**:
The whole extent of the map since C02: three sections laid end to end (San Francisco, the bridge with the islands,
Oakland), each a polygon with its city; the code and the map's header call them `parts`. C01's smaller area is the
**patch**.
_Avoid_: using part for a section (a part is a piece of a footprint)

**Roadway**:
A freeway, ramp, bridge deck or tunnel from OpenStreetMap, drawn in its direction of travel, with its lanes.
_Avoid_: street (a street segment is the city's own centre line)

**Deck**:
One level of the Bay Bridge: on the west span and in the Yerba Buena Island tunnel westbound runs on the upper deck and
eastbound on the lower; on the east span the two directions run side by side.

**Street segment**:
One piece of a street's centre line between two crossings, as the city's Streets dataset draws it (one `cnn` id).
_Avoid_: edge, link, road

## Driving

**Lane**:
One strip of a street for one line of cars, with a direction of travel.
_Avoid_: track

**Forward, backward**:
A lane's direction against its street segment's drawn line: forward runs from the segment's first point to its last.

**One-way street**:
A street segment whose lanes all run the same way.
_Avoid_: single-direction road

**Signal**:
A traffic light at a crossing, from the city's Traffic Signals list.
_Avoid_: light, stoplight

**Stop sign**:
A stop sign facing one approach to a crossing, from the city's Stop Signs list.

## The Bay Area map

**Region**:
The whole of C03's map, the ring round the bay inside its outline (`bayarea.ring`); C02's three parts lie inside it
and keep their own build.
_Avoid_: area (C02's word for its three parts)

**Edge**:
One piece of a road between two junctions, as citymap splits OSM's ways; it keeps the OSM node ids of its two ends,
so the edges form a graph.
_Avoid_: segment (a street segment is DataSF's centre line)

**Interchange**:
A cluster of freeway ramps that share a node or lie within 250 m, naming the freeways and streets it joins.

**Exit**:
A numbered junction where a ramp leaves a freeway (OSM's `motorway_junction`).

**Tile**:
A square of the map in plan metres at one level of detail (level 2: 32 km; level 8: 512 m), loaded by the page as
you pan and zoom.

**Release**:
A frozen copy of a built map (`map2d`) with the provenance of every source, from which the 3D build starts
(`docs/adr/0003`).
