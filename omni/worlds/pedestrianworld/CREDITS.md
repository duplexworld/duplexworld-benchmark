# Credits: Pedestrian world

**In plain words.** Pedestrian world's map and 3D city stand on other people's work:
the city's surveyors and record keepers, thousands of OpenStreetMap volunteers, the U.S. Geological Survey, artists
who gave their models away, and the open-source tools and ideas the city was built with. Each is named here with its
licence, even where the licence does not ask for credit (CC0, public domain).

**Say it out loud:** "Everything in Pedestrian world that we did not make ourselves is credited, with its licence."

Rule: anything new from outside, data, a model, a library, or an idea or technique we learned from, gets a
line here with its licence and link in the same change that brings it in. The map credit,
"© OpenStreetMap contributors, NYC Open Data, USGS 3DEP" (`config/world.yaml` `city3d.credit`), stays on every rendered
page.

**Where this list came from.** Pedestrian world's map and 3D city were first built for an earlier Midtown world of ours; this list
carries every row that still applies to the files in this folder.

## Map data

| who | what we use | licence and the credit it asks for |
|---|---|---|
| **City of New York, NYC Open Data** (Office of Technology and Innovation's footprints, centrelines and planimetrics; Department of City Planning's PLUTO; Landmarks Preservation Commission; Parks Department's Forestry tree points; Department of Environmental Protection's hydrants; Department of Transportation's seating, bus shelters and pedestrian plazas; LinkNYC kiosks; Department of Transportation's Bus Lanes - Local Streets `ycrg-ses3` and New York City Bike Routes `mzxg-pwib`) | building footprints and heights, streets with lanes and widths, roadbed, pavements, medians, plazas, parks, water, kerbs, trees, hydrants, benches, bus shelters, kiosks, building ages and uses, landmark materials (dataset ids in `README.md`, "Map data sources"; URLs, dates and sha256 in `web/data/open/sources.json`, `web/data/open/broadway/sources.json` and `web/data/open/lanes/sources.json`) | NYC open data, no restrictions on use (NYC Admin Code 23-502(d)); credit the City of New York and the agency |
| **OpenStreetMap contributors** | building tiers, colours, materials and roof shapes, building names, traffic signals, stop signs, crossings; the roads' lane tags (`lanes`, `lanes:forward`, `lanes:backward`, `lanes:bus`, `turn:lanes`, `cycleway:*`, `parking:*`) and the facade tags (`building:facade:material`, `building:levels`, `window`, `building:architecture`); the snapshots' provenance in `web/data/open/sources.json`, `web/data/open/broadway/sources.json` and `web/data/open/lanes/sources.json` (Overpass URL, query, date, sha256) | Open Database License (ODbL) 1.0: "© OpenStreetMap contributors", shown on every map page (the 3D page and a walk's `replay.html` and demo page when the walk was on the real map: "© OpenStreetMap contributors, NYC Open Data, USGS 3DEP", `config/world.yaml` `city3d.credit`); a shared database made from it stays ODbL. https://www.openstreetmap.org/copyright |
| **U.S. Geological Survey, 3D Elevation Program (3DEP)** | the ground height of the real Midtown in 3D (`scripts/fetch_elevation.py`, which writes `web/data/elevation/provenance.json`) | public domain (U.S. Government work); credit "U.S. Geological Survey 3DEP" |
| **Wikipedia contributors** (en.wikipedia.org) | facts only, used as the tests' truth and never copied as text: places' coordinates and buildings' heights (Grand Central, the Chrysler Building, One Vanderbilt, Lever House 94 m, the Seagram Building 157 m, the four spots of the page tests), which building Grand Central's Lexington entrance and its market are in, and (review) that the UN Secretariat's narrow north and south ends are windowless Vermont marble and its east and west faces glass curtain walls  | CC BY-SA 4.0 for the text; we take facts, which carry no licence, and name the articles in the tests. https://en.wikipedia.org/wiki/United_Nations_Secretariat_Building |
| **Docomomo US**, register entry "United Nations Secretariat" | review: a second source for the same fact, the Secretariat's marble end walls and glass curtain walls | a fact read from the page, no text copied. https://www.docomomo-us.org/register/united-nations-secretariat |
| **New York City Building Code** (after the International Building Code's Table 705.8) | review: the rule that a wall on a lot line has no openings, behind drawing a party wall blank above a lower neighbour | a public law, its rule used, no text copied. https://www.nyc.gov/site/buildings/codes/2022-construction-codes.page |

## Models, figures and animation

Listed one by one in `web/CREDITS.md` (generated from `web/assets/credits.json`). In short:

| who | what | licence |
|---|---|---|
| **Kenney** (kenney.nl) | Car Kit and Cube Pets | CC0-1.0 |
| **Quaternius** (quaternius.com) | Universal Animation Library: idle, talking and walk clips | CC0-1.0 |
| **Quaternius** (quaternius.com) | the Universal Animation Library's Walk_Loop and Walk_Formal_Loop, retargeted onto the crowd's MakeHuman people by `web/tools/build_people.py` (the A_TPose clip gives the source's T pose) | CC0-1.0 |
| **VRoid Project, pixiv** | the AvatarSample and base figures behind the walker's own model  and the old crowd figures (`pedestrians.glb`, no longer drawn) | CC0-1.0 |
| **MakeHuman team** (makehumancommunity.org: Data Collection AB, Joel Palmius, Jonas Hauquier) | the crowd's and the walker's people: the hm08 base mesh, default skeleton, skin weights and 48 macro targets from github.com/makehumancommunity/makehuman, and the system assets pack (two low-poly body proxies, twelve skins, eleven garments, six shoes, ten hair styles, seven eyebrows, eyes), read as data by our own `web/tools/build_people.py` (no MakeHuman or MPFB code run or copied); the subset kept with sha256 and URLs in `web/assets/src/people/makehuman-*/SOURCE.txt` | CC0-1.0 (the assets; MakeHuman's program code is AGPL and is not used). https://github.com/makehumancommunity/makehuman/blob/master/LICENSE.md |
| made here | street furniture, task doors, barriers, kiosks, stop signs, the bus, road signs and generated facade patterns | original |
| the team, with Google Gemini's image model  | The Wave street banner, a fictional drink brand: its mockup border cropped off and resized for the city in `web/public/banners/the-wave.jpg` (Gemini's small sparkle mark is kept, bottom right) | made for this project under Google's Gemini terms of use |

## Sounds

| who | what | licence |
|---|---|---|
| **lezer** (PDSounds, pdsounds.org; on Wikimedia Commons as `File:American_police_siren_i.ogg`) | "American police siren in Washington DC", a wail siren: 15 s of it cut to loop, levelled and resampled to 16 kHz as NYC World's ambulance siren, mixed under the walker's microphone by distance (N27, `web/assets/sounds/siren/`, source URL, sha256 and how it was cut in its `provenance.json`) | public domain, as marked by PDSounds and Wikimedia Commons; credited all the same. https://commons.wikimedia.org/wiki/File:American_police_siren_i.ogg |

## Software we run on

| what | licence | link |
|---|---|---|
| three.js | MIT | https://threejs.org |
| Roboto Bold (Google, the font the ad boards' words are printed in: `web/src/real/layers/ads.js`) | Apache 2.0 | https://github.com/googlefonts/roboto |
| @pixiv/three-vrm | MIT | https://github.com/pixiv/three-vrm |
| anime.js | MIT | https://animejs.com |
| Vite | MIT | https://vitejs.dev |
| Playwright | Apache-2.0 | https://playwright.dev |
| TypeScript (type checks) | Apache-2.0 | https://www.typescriptlang.org |
| pngjs | MIT | https://github.com/pngjs/pngjs |
| Chromium and SwiftShader (the software renderer that draws every picture; `web/tools/walk-capture.mjs` can use the GPU instead, `--render gpu`) | BSD-3-Clause, Apache-2.0 | https://chromium.googlesource.com/chromium/src, https://github.com/google/swiftshader |
| Blender (builds the models; its output is ours) | GPL-3.0 (the tool) | https://www.blender.org |
| NumPy | BSD-3-Clause | https://numpy.org |
| Pillow  | MIT-CMU (HPND) | https://python-pillow.org |
| Shapely | BSD-3-Clause | https://shapely.readthedocs.io |
| PyYAML | MIT | https://pyyaml.org |
| Matplotlib (the walk capture's top-down map, `web/tools/walk_map.py`) | Matplotlib License (PSF-style) | https://matplotlib.org |

## Ideas and techniques we learned from

We read these and took ideas, not code (unless a row says so). They saved us a great deal of time.

| who | what we took | licence of their work | link |
|---|---|---|---|
| **Erik Ekstedt and Gabriel Skantze** (KTH), Voice Activity Projection (VAP; "Voice Activity Projection: Self-supervised Learning of Turn-taking Events", Interspeech 2022, arXiv 2205.09812) | when the walker may backchannel while the assistant talks (`src/call/duplex_user.py` through the harness's `tau2.user.listening`): the VAP model runs in the harness's sidecar on 127.0.0.1 and its backchannel prediction (`p_bc`) says when there is room; the thresholds are the harness's (`harness/duplex_user/`). The weights are Kyoto University's MaAI releases `maai-kyoto/vap_en_kyoto` and `maai-kyoto/vap_bc_en`; the listening code is ours | MIT (the model cards) | https://huggingface.co/maai-kyoto |
| **Phone navigation apps** (Google Maps, Apple Maps; the convention only) | the blue location dot with a heading cone and the red destination pin on the glasses mini-map variants (`src/hud/cards.py`); drawn from scratch with Pillow, no asset taken | a convention, no licence | https://maps.google.com |
| **DuplexWorld walk map** (`walkmap.js`, "nyc_geo walk map renderer", DEMO fork, and `map.css`; the team's own published code on the DuplexWorld site) | the walk map : the warm light map tokens, height-ramped roofs over one blurred shadow group, the greedy screen-space label solver with repeat spacing, the walker that glides with a growing trail, the field-of-view building highlight, the follow camera with a dead zone, the floating map tiles and the two-lane speech activity timeline on the call clock; approach and some token values reused, the code rewritten for real footprints and call records | our team's own work | https://duplexworld.github.io/samples.html, https://duplexworld.github.io/walkmap.js |
| **OSM2World**, Tobias Knerr and contributors | how to turn OSM buildings and tags into 3D; windows arranged so each wall holds a whole number of them, by building shape and storeys; which OSM tags mean which street props | LGPL | https://osm2world.org, https://github.com/tordanik/OSM2World |
| **Streets GL**, StrandedKitty | how a browser renderer draws OSM buildings by material and roofs | MIT | https://github.com/StrandedKitty/streets-gl |
| **CARLA**, its procedural building tool | building faces made from repeated sections, a column of windows each, by storey | MIT (code), CC-BY (assets) | https://carla.readthedocs.io/en/latest/adv_procedural_building_tool/ |
| **osm2streets**, A/B Street (Dustin Carlino and contributors) | lane and junction shapes from OSM roads; a street as an ordered list of lanes across it, from kerb to kerb, the lines drawn between neighbouring lanes | Apache-2.0 | https://github.com/a-b-street/osm2streets |
| **NYC DOT, Street Design Manual** | the widths we lay lanes out with (parking 8 ft, bus 11 ft, bike 6 ft, a protected lane 8 ft with its buffer), and the markings (double yellow between directions, dashed white between lanes, stop bars at signals) | City of New York publication (we use the figures, not the text) | https://www.nycstreetdesign.info |
| **Martin Treiber, Ansgar Hennecke and Dirk Helbing**, the Intelligent Driver Model ("Congested traffic states in empirical observations and microscopic simulations", Physical Review E 62, 1805, 2000) | the car following of today's traffic and, of the real Midtown's: each car's wanted speed, a time gap to the car ahead and a smooth brake for a queue or a red light | a published model, our own code | https://arxiv.org/abs/cond-mat/0002177 |
| **Arne Kesting, Martin Treiber and Dirk Helbing**, MOBIL ("General Lane-Changing Model MOBIL for Car-Following Models", Transportation Research Record 1999, 86-94, 2007) | the safety criterion of the real Midtown's lane changes: a car moves over only when neither it, behind its new leader, nor its new follower, behind it, would have to brake harder than a safe limit (4 m/s2, the paper's), as the Intelligent Driver Model brakes, both full lengths counted | a published model, our own code | https://doi.org/10.3141/1999-10 (preprint: https://www.mtreiber.de/publications/MOBIL_TRB.pdf) |
| **New York City** (the Mayor's Office and NYC DOT, Vision Zero), the city's default speed limit | the real Midtown's traffic drives at 25 mph (11.2 m/s), the limit on every New York City street without a posted one since 7 November 2014 | a public fact | https://www.nyc.gov/html/dot/html/pr2014/pr14-085.shtml |
| **NYC DOT, Street Design Manual**, Signal Timing Applications | that coordinated signals give a "green wave" along a road, behind the green wave of the real Midtown's signal plan | City of New York publication (the idea, no text) | https://www.nycstreetdesign.info/geometry/signal-timing-applications |
| **FHWA, Manual on Uniform Traffic Control Devices** (MUTCD, 2009 edition), section 4E.06 | pedestrian clearance (the flashing don't walk) timed at a walking speed of 3.5 ft/s, behind each crossing's flashing hand | public domain (U.S. Government work) | https://mutcd.fhwa.dot.gov |
| **FHWA, Manual on Uniform Traffic Control Devices** (MUTCD, 2009 edition), sections 2B.18 and 2B.40, 2D.43, and Standard Highway Signs (R3-1, R3-2, R6-1) | the real Midtown's road signs: the ONE WAY sign (36 x 12 in, black with a white arrow) on the near right and far left corners facing each approach, the no right and no left turn signs (24 x 24 in), and mixed-case street name signs | public domain (U.S. Government work) | https://mutcd.fhwa.dot.gov |
| **NYC DOT** street name signs, as the city puts them up and its City Store's replicas of them show (green, white mixed-case letters, "E 44 St", "Madison Av", no ordinal suffixes, 9 in tall and 24 to 30 in or more long; mounted on signal and lamp poles at the corner) | the look, size and naming of the real Midtown's street name blades (`signName` in `web/src/real/signplan.js`) | facts and a look, no image or text copied | https://a856-citystore.nyc.gov/collections/street-signs |
| **DejaVu Sans Bold** (Bitstream Vera derived fonts) | the words on the moved errand task's two door notices (`web/public/banners/bakery-closed.png`, `next-door-deliveries.png`) | Bitstream Vera licence (free, with the DejaVu changes public domain) | https://dejavu-fonts.github.io/License.html |
| **FHWA, Manual on Uniform Traffic Control Devices** (MUTCD), Standard Highway Signs R9-9 and R9-11a (SIDEWALK CLOSED; SIDEWALK CLOSED, USE OTHER SIDE: black on white, placed where people can still cross) and **DejaVu Sans Bold** (as above) | the blocker tasks' sign, its look, words and place near the corner (`web/public/banners/sidewalk-closed.png`) | public domain (U.S. Government work); the font under the Bitstream Vera licence | https://mutcd.fhwa.dot.gov |
| **California World's road sign sample** | code copied and adapted into `web/src/real/layers/signs.js`: the painting of the blade, the ONE WAY arrow and the no-turn sign, and its `fit()` ; nothing here reads that world's files | our own | the In-car assistance world's `web/src/real/layers/signs.js` |
| **Manhattan's 90 s signal cycle**, as public reporting of NYC DOT's practice describes it (about 90 s, the main road's green about twice the side street's; the avenues timed in sequence since the 1960s) | the cycle and the split of the real Midtown's assumed signal plan (real timings are not open data) | facts, no text copied | https://www.amny.com/nyc-transit/dot-green-wave-signal-timing-manhattan/ |
| **OpenStreetMap wiki**, Key:lanes, Key:cycleway, Key:parking, Key:building:material | what each lane and facade tag means, and that `left` and `right` are seen along the way's own direction | CC-BY-SA 2.0 (the wiki; we take the meaning, not the text) | https://wiki.openstreetmap.org/wiki/Key:lanes |
| **glTF-Transform**, Don McCurdy | instancing, joining and packing meshes for the web | MIT | https://gltf-transform.dev |
| **meshoptimizer**, Arseny Kapoulkine | fast mesh simplification and compression | MIT | https://github.com/zeux/meshoptimizer |
| **Khronos**, `EXT_mesh_gpu_instancing` | one model drawn many times from one file | Khronos specification | https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Vendor/EXT_mesh_gpu_instancing |
| **three.js docs**, InstancedMesh and BatchedMesh | the kit approach: one draw a kind of piece | MIT | https://threejs.org/docs/#api/en/objects/InstancedMesh |
| **RWTH Aachen**, "View-Dependent Realtime Rendering of Procedural Facades with High Geometric Detail" | facades built from a few window and door tiles combined by rules | research paper | https://diglib.eg.org/items/9e20cbe6-5b09-4a4a-8deb-c367439fb792 |
| **Brown University**, "Procedural Architectural Facade Modeling" (undergraduate thesis, 2013) | splitting a facade into storeys and window bays | research thesis | https://cs.brown.edu/research/pubs/theses/ugrad/2013/zweig.pdf |
| **W. Randolph Franklin**, PNPOLY | the even-odd point-in-polygon test (a ray from the point, counting the edges it crosses) the page tests and the door test use to check what stands where on the map | permissive licence; we use the method, the code is ours | https://wrfranklin.org/Research/Short_Notes/pnpoly.html |
| **Matt Pocock**, the skills (grilling, to-spec, code-review, domain modelling) | how every ticket here is planned, written and reviewed | MIT | https://github.com/mattpocock/skills |
| **Martin Fowler**, *Refactoring*, chapter 3 | the code smells our reviews check against | book | https://martinfowler.com/books/refactoring.html |


- Walker rules, kink folding, cue moments, the steady microphone and the VOID rule design were copied or adapted from the earlier Midtown world's calls and walker (our own team's code); `PROVENANCE.md` lists them.
- Four made-up shop names (Hadley Bookshop, Corliss Bakery, Thornbury Florist, Penhallow Stationers) and the other made-up names of `config/places.yaml` stand on real building fronts of the frozen map (OpenStreetMap contributors, NYC building footprints, as the rest of the map); no business is named. The end gate geometry is our own (no asset taken).
