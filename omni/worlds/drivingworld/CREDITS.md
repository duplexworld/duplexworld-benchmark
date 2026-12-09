# Credits: California World

**In plain words.** California World's maps stand on other people's work: San Francisco's open data team, thousands of
OpenStreetMap volunteers, Geofabrik who package their work, the U.S. Geological Survey, and the open-source tools and
ideas we learned from. Each is named here with its licence, even where the licence does not ask for credit (public
domain), because their work is what got us here in time.

**Say it out loud:** "Everything in California World that we did not make ourselves is credited, with its licence."

## Map data

| who | what we use | licence and the credit it asks for |
|---|---|---|
| **City and County of San Francisco, DataSF** | building footprints with LiDAR heights, streets, trees, pavement widths, traffic signals, stop signs, parks, the Assessor's roll (dataset ids in `README.md`; URLs and sha256 in `data/open/provenance.json` and `data/region/provenance.json`) | Open Data Commons Public Domain Dedication and License (PDDL); credit DataSF |
| **OpenStreetMap contributors** | every road of the Bay Area with lanes, one-ways, freeways, ramps and bridges; buildings outside San Francisco; Oakland; the shore, the bay and parks; colours, tiers, signals and crossings | Open Database License (ODbL) 1.0: "© OpenStreetMap contributors", shown on every map page; a shared database made from it stays ODbL. https://www.openstreetmap.org/copyright |
| **Geofabrik GmbH** | the Northern California extract of OpenStreetMap (`norcal-261015.osm.pbf`) | ODbL 1.0 (OpenStreetMap's data); credit Geofabrik for the extract. https://download.geofabrik.de |
| **U.S. Geological Survey, 3D Elevation Program (3DEP)** | ground height for the whole Bay Area (1/3 arc-second DEM) | public domain (U.S. Government work); credit "U.S. Geological Survey 3DEP" |
| **City of Oakland** | its open data portal's licence terms, checked (`docs/adr/0002-oakland-map-data.md`); Oakland's map itself comes from OSM | checked, not used |

## Models (the 3D city)

Copied from NYC World (`web/public/models/` at commit 9030633, its `web/assets/credits.json` names each source) into
`web/public/models/`:

| who | what | licence | link |
|---|---|---|---|
| **VRoid Project, pixiv** | AvatarSample D to G, Base_Male and HairSample_Male (VRoid Studio's CC0 samples), restyled by NYC World as the walker (`people/caller.vrm`) and the still people (`people/pedestrians.glb`) | CC0-1.0 | https://opengameart.org/content/vroid-studio-cc0-models |
| **Quaternius** | Universal Animation Library, Standard: the walker's idle, talking and walk clips (`people/caller-moves.glb`) | CC0-1.0 | https://quaternius.com/packs/universalanimationlibrary.html |
| **Kenney** | Car Kit (sedan, SUV, hatchback, van, pickup, delivery, taxi, police, ambulance, garbage truck, fire engine; restyled, `vehicles/traffic.glb`); Cube Pets (the dog in `people/pedestrians.glb`, not drawn here) | CC0-1.0 | https://kenney.nl/assets/car-kit, https://kenney.nl/assets/cube-pets |
| **NYC World** (our sister world) | its street furniture and props (`props/street.glb`: signal poles and heads, hydrants, benches, bus shelters, lamp posts, mailboxes, litter baskets; `props/props.glb`: the street tree), the city bus, the crowd's accessories; its kit pieces in code (stop sign) | original | `../nycworld` |
| made here | the yield sign, bike rack and drinking fountain kit pieces (`web/src/real/kit.js`), every tile's ground, roads, bridges and buildings (built from the map) | original | |
| **Duplex World-Omni task sketch** (our own) | the task catalogue's California tasks, copied to `web/data/catalogue/tasks.json` (source path, sha256 and date in `provenance.json` beside it); the drives are made from it. Its points and lines are drawn on this world's frozen map (OpenStreetMap contributors, DataSF) | original | `../task-sketch/data/tasks.json` |

## Software we run on

| what | licence | link |
|---|---|---|
| pyosmium (reads the OSM extract) | BSD-2-Clause | https://osmcode.org/pyosmium |
| Shapely | BSD-3-Clause | https://shapely.readthedocs.io |
| pyproj and PROJ | MIT | https://pyproj4.github.io/pyproj |
| rasterio and GDAL | BSD-3-Clause, MIT | https://rasterio.readthedocs.io |
| NumPy | BSD-3-Clause | https://numpy.org |
| Requests | Apache-2.0 | https://requests.readthedocs.io |
| Click, affine, attrs, certifi, idna, pyparsing, urllib3, charset-normalizer | BSD, MIT, MPL-2.0 (certifi), Apache-2.0 | their PyPI pages |
| Playwright (review screenshots) | Apache-2.0 | https://playwright.dev |
| PyYAML | MIT | https://pyyaml.org |
| Chromium | BSD-3-Clause | https://chromium.googlesource.com/chromium/src |
| three.js (draws the 3D city) | MIT | https://threejs.org |
| meshoptimizer, Arseny Kapoulkine (C04 tile compression prototype: the vertex and index codec that shrinks a tile's geometry losslessly; encoded by the npm package in `web/tools/meshopt-rewrite.mjs`, decoded in the browser by three.js's `MeshoptDecoder`, the same codec glTF uses) | MIT | https://github.com/zeux/meshoptimizer |
| @pixiv/three-vrm (the walker's VRM model) | MIT | https://github.com/pixiv/three-vrm |
| anime.js (the camera switch's motion) | MIT | https://animejs.com |
| Vite (builds the page) | MIT | https://vitejs.dev |
| Playwright for Node (the page tests and review shots) | Apache-2.0 | https://playwright.dev |
| SwiftShader (the software renderer every picture time is measured in) | Apache-2.0 | https://github.com/google/swiftshader |
| Node.js and npm | MIT, Artistic-2.0 | https://nodejs.org |
| TypeScript (the page's type check, `npm run typecheck`) | Apache-2.0 | https://www.typescriptlang.org |

## Bridge facts (the real bridges)

Facts only (figures, never text, drawings or photos), each written down with its source in
`docs/research/bridges.md`, which lists every document; the publishers here.

| who | what we use | licence | link |
|---|---|---|---|
| **NOAA**, Office of Coast Survey and CO-OPS | U.S. Coast Pilot 7's bridge clearances; the electronic navigational charts' piers, towers and clearances (ENC Direct); the tide stations' datums (mean high water over NAVD88) | public domain (U.S. Government work) | https://nauticalcharts.noaa.gov/publications/coast-pilot/, https://encdirect.noaa.gov, https://tidesandcurrents.noaa.gov |
| **National Park Service**, Historic American Engineering Record and National Register | HAER CA-32 (the Bay Bridge) and CA-33 (Alvord Lake Bridge) written data on loc.gov; the National Register forms 00000525 and 04001137 | public domain (U.S. Government work) | https://www.loc.gov/pictures/collection/hh/, https://npgallery.nps.gov |
| **FHWA**, National Bridge Inventory 2024 and 2025 | lengths, spans, widths, clearances and coordinates of the bridges | public domain (U.S. Government work) | https://www.fhwa.dot.gov/bridge/nbi.cfm |
| **U.S. Coast Guard**, drawbridge notices in the Federal Register | the movable bridges' closed clearances and openings | public domain (U.S. Government work) | https://www.federalregister.gov |
| **Caltrans** (California Department of Transportation) and the State of California | the historical significance lists and map service, the 2004 historic bridge inventory updates, the 2003 evaluation sheets, the Bay Bridge's fact sheets (baybridgeinfo.org, archived), its engineers' seminar papers; the Department of Public Works' Bay Bridge progress reports 1934 to 1936 and California Highways and Public Works (archive.org) | Caltrans' site terms; facts only | https://dot.ca.gov, https://archive.org |
| **MTC and the Bay Area Toll Authority** | the bridges' pages, Fast Facts, Toll Bridge Program reports, the SAS design criteria | MTC's site terms; facts only | https://mtc.ca.gov |
| **City and County of San Francisco** (Planning, Public Works), **City of Oakland**, **Alameda County Public Works** | landmark reports, the Islais Creek bridge's environmental assessment, the Leimert Bridge's page, the estuary bridges' pages (archived) | their site terms; facts only | https://sfplanning.org, https://sfpublicworks.org, https://www.oaklandca.gov, https://www.acpwa.org |
| **Engineering papers and trade press**: E. C. Mensch (1936), PCI Journal, STRUCTURE magazine, the 11th CCEE and 15th WCEE papers, T.Y. Lin International, ASBI, Flatiron, Bridge Design and Engineering, Bay Crossings, Biggs Cardosa, HMdb, PCAD, HistoricBridges.org (as host of Caltrans' sheets), ASCE | figures their papers and pages publish | copyright their publishers; facts only | in `docs/research/bridges.md` |
| **Wikipedia** contributors | leads to the sources above, never a figure used alone | CC BY-SA 4.0 | https://en.wikipedia.org |
| **Internet Archive**, the Wayback Machine | archived copies of pages now offline | its terms; facts only | https://web.archive.org |

## Ideas and techniques we learned from

| who | what we took | licence of their work | link |
|---|---|---|---|
| **Geofabrik**, regional extracts | cutting a region from one downloaded file instead of many small queries | ODbL data, free service | https://download.geofabrik.de |
| **Slippy-map tiling** (OpenStreetMap's tile scheme) | the 2D page drawn as zoom-level tiles, like a web map | OSM wiki, CC-BY-SA | https://wiki.openstreetmap.org/wiki/Slippy_map_tilenames |
| **NYC World** (our own sister world) | the map maker's method and page, copied with provenance; for C04 its reviewed 3D city (tag `N10-review-fixes`, commit 9030633): the stage, cameras, layers, test mode, walker, walk network, kit, screenshot tool and the Python mesh code, copied into `web/` and `src/city3d/` (each file names its source); and its R and F tilt keys with their test (tag `N12-tilt-keys`, commit 7b443fa), merged into `web/src/core/navigation.js`, `web/src/nav/roam-input.js`, `web/src/ui/camera-switch.js` and `web/tests/controls.spec.js` | ours | `../nycworld` |
| **OSM2World**, Tobias Knerr and contributors (via NYC World) | how OSM buildings, tiers and tags become 3D | LGPL (we took the idea, not the code) | https://osm2world.org |
| **glTF-Transform**, Don McCurdy (via NYC World) | merging many small meshes into a few per tile for the web | MIT | https://gltf-transform.dev |
| **three.js docs**, InstancedMesh | the kit approach: one draw for each kind of street thing, person and car | MIT | https://threejs.org/docs/#api/en/objects/InstancedMesh |
| **Cesium 3D Tiles** and web-map tiling (OGC 3D Tiles) | a 3D city drawn like a web map: tiles loaded and dropped by distance, coarser far tiles in place of the near ones | OGC specification, CC-BY 4.0 | https://www.ogc.org/standard/3dtiles/ |
| **Mikola Lysenko**, "Meshing in a Minecraft Game" | greedy meshing: merging equal neighbouring cells into rectangles (the far view's building columns) | blog post (the method) | https://0fps.net/2012/06/30/meshing-in-a-minecraft-game/ |
| **Matt Pocock**, the skills (grilling, to-spec, code-review, domain modelling) | how every ticket here is planned, written and reviewed | MIT | https://github.com/mattpocock/skills |
| **Martin Fowler**, *Refactoring*, chapter 3 | the code smells our reviews check against | book | https://martinfowler.com/books/refactoring.html |

## The moving life

Our sister world's code (copied with provenance), two published methods, and facts read on the web (no text
copied); each one's use is in.

| who | what we took | licence of their work | link |
|---|---|---|---|
| **NYC World** (our own sister world) | its moving life (tag `N13-moving-life`, commit 5b96ada): the traffic engine, the road network and signal plan, the seeded generator, the crowd, their layers, the network view, the signal heads' lights, the walk graph builder and the shot tool, copied into `web/src/` and `src/city3d/` (each file names its source) and adapted for a region | ours | `../nycworld` |
| **Martin Treiber, Ansgar Hennecke and Dirk Helbing**, the Intelligent Driver Model (Physical Review E 62, 2000), via NYC World | how each car follows the one ahead, brakes for a queue, a red light or a gap | the method (a published paper) | https://arxiv.org/abs/cond-mat/0002177 |
| **Caltrans**, California MUTCD (2014 revision): Table 4D-102, minimum yellow intervals; 4E.06, pedestrian clearance at 3.5 ft/s | the yellow of every signal by its approach's speed, the flashing don't walk outside San Francisco | a California government publication (facts) | https://dot.ca.gov/programs/safety-programs/camutcd |
| **California Traffic Control Devices Committee**, report on the minimum yellow interval timing (2018) | the 2014 rule: with no speed survey, the posted speed plus 7 mph (plus 10 at 25 mph and below) | a Caltrans committee record (facts) | https://dot.ca.gov/-/media/dot-media/programs/safety-programs/documents/ctcdc/20180218/20180218-ctcdc-item-18-08-report-min-yellow-light-interval-timing-v3-a11y.pdf |
| **California State Senate**, analysis of AB 612 (2013) | the yellow table's span: 3.0 s at 25 mph to 5.8 s at 65 mph | a legislative record (facts) | https://www.leginfo.ca.gov/pub/13-14/bill/asm/ab_0601-0650/ab_612_cfa_20130620_115005_sen_comm.html |
| **SFMTA**, pedestrian signal improvements | San Francisco's crossing time at 3.0 ft/s since 2018 | a City and County of San Francisco page (facts) | https://www.sfmta.com/pedestrian-signal-improvements |
| **SFMTA**, signals on Sunset Boulevard | an arterial's cycle of 60 to 75 s, the base of the plan's cycles | a City and County of San Francisco release (facts) | https://archives.sfmta.com/cms/apress/SFMTAtoAddandUpgradeSignalsonSunsetBoulevard.htm |
| **State of California**, Vehicle Code 22349, 22352, 22406 | the speeds where no limit is posted (65 mph on a freeway, 55 on a two-lane highway, 25 in a business or residential district) and a three-axle truck's 55 mph | California law (public) | https://leginfo.legislature.ca.gov/faces/codes.xhtml |
| **Tommy Ettinger**, mulberry32, via NYC World | the seeded random numbers every moving thing draws from | public domain | https://gist.github.com/tommyettinger/46a874533244883189143505d203312c |
| **Glenn Fowler, Landon Curt Noll and Kiem-Phong Vo**, the FNV-1a hash, via NYC World | each person's own generator, seeded from a key (web/src/real/crowd.js) | public domain | http://www.isthe.com/chongo/tech/comp/fnv/ |

The 3D city added its rows above: models, the page's libraries and the ideas behind its tiles.

## The car

The research behind the car (`docs/research/car.md`, read; facts only, nothing copied in), and the ideas
the car and its traffic take:

| who | what we took | licence of their work | link |
|---|---|---|---|
| **Android Open Source Project**, Android Automotive's Vehicle HAL properties (`VehicleProperty.aidl`, its enums, the emulator car's `DefaultProperties.json`) and the Android for Cars pages | the catalogue of what a car exposes: the climate's, wipers', lights', windows', locks' and status properties, their value names and ranges (16 to 28 C in 0.5 C steps, fan 1 to 7) | Apache-2.0 (code), CC BY 4.0 (pages) | https://source.android.com/docs/automotive/vhal |
| **NHTSA**, FMVSS 101 (controls and displays), 103 (defrosting), 104 (wiping), 108 (lamps), 49 CFR 571, and NHTSA's compliance test reports | which tell-tales a car has, the wipers' two speeds (at least 45 cycles a minute, 15 apart), the measured wiper speeds, the flash rate, the defrost test | public domain (U.S. Government work) | https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571 |
| **Transport Canada**, CMVSS 101 (Justice Laws) | the tell-tales' colours in a text table (FMVSS 101's is published as images) | federal law, reproduction permitted | https://laws-lois.justice.gc.ca/eng/regulations/C.R.C.,_c._1038/ |
| **FHWA**, Determination of motor vehicle eye height for highway design (1978), and IHSDM | the driver's eye 1.12 m over the road | public domain (U.S. Government work) | https://trid.trb.org/View/84427 |
| **CARLA** | the low-level controller's outputs named as CARLA names them (throttle, brake, steer, the lamp flags) | MIT (code) | https://carla.readthedocs.io/en/latest/python_api/ |
| **Toyota, Honda, Hyundai and Kia**, published specifications and owner's manuals (2025 Camry, 2024 Accord, Sonata, Kia manuals) | a mid-size saloon's figures (length, width, height, wheelbase, track, tyres, steering, tank) and what its cabin offers; the car is our own design to rounded figures, no make's shape or interface | facts only (their documents are their own) | `docs/research/car.md` section 5 |
| **McLaren, Null and Quinn**, "Heat stress from enclosed vehicles", Pediatrics 116 (2005) | the closed cabin's time constant (about 18.6 minutes) and how far it soaks over the outside air in the sun (about 22 C in an hour) | facts only | https://doi.org/10.1542/peds.2004-2368 |
| **Lahimer, Alghoul, Sopian and Khrit**, a solar reflective cover's effect on a car cabin's cool-down, Applied Thermal Engineering (2018) | the measured AC pull-down to comfort (27 C at minute 14), a bound of the cabin test and of the climate's time constant | facts only | https://pure.kfupm.edu.sa/en/publications/potential-of-solar-reflective-cover-on-regulating-the-car-cabin-c/ |
| **T. L. Nunes**, master's thesis, ISEL Lisbon (2023) | the simulated pull-down from a 56.5 C soak (27 minutes to 25 C), the other bound | facts only | https://repositorio.ipl.pt/bitstreams/eb31e433-77ab-4220-b592-01dcb2fcfe08/download |
| **State of California**, Vehicle Code 22108, 24400, 24409 and the California Driver Handbook | headlights with the wipers on, signalling 100 ft before a turn, dipping the high beam within 500 ft | California law and a State publication (facts) | https://www.dmv.ca.gov/portal/handbook/california-driver-handbook/ |
| **SAE International**, J3016 levels of driving automation (as summarised publicly) | the car's controller as Level 2 like: it steers and keeps the speed, the driver chooses and supervises | facts only (the standard itself not read) | https://www.sae.org/standards/content/j3016_202104/ |
| **Wikipedia** | the coordinates of Coit Tower and Jack London Square for the place search (`config/world.yaml` car.places) | CC BY-SA 4.0 (facts used) | https://en.wikipedia.org/wiki/Coit_Tower |
| **Arne Kesting, Martin Treiber and Dirk Helbing**, "General Lane-Changing Model MOBIL for Car-Following Models", Transportation Research Record 1999 (2007) | the safety criterion every lane change must meet (no car brakes harder than a safe 4 m/s2 for it), C07 stage 1 | the method (a published paper) | https://doi.org/10.3141/1999-10 |
| **Jakob Erdmann**, "SUMO's Lane-Changing Model", Modeling Mobility with Open Data, Lecture Notes in Mobility (Springer, 2015), and the Eclipse SUMO project | strategic lane changing before a turn: the car that must change lanes adjusts its speed to fall in behind the one beside it, and the follower in the lane it wants eases back to let it in (`rules.egoLaneGap` in `web/src/traffic/sim.js`) | the method (a published paper; SUMO is EPL 2.0, no code taken) | https://doi.org/10.1007/978-3-319-15024-6_7 |
| **Moritz Magnus**, the Magnus formula (Alduchov and Eskridge's constants) | the dew point that fogs the windscreen (src/car/systems.js) | the method (public) | https://en.wikipedia.org/wiki/Dew_point |
| **the kinematic bicycle model** (as in Rajamani, *Vehicle Dynamics and Control*, 2012, chapter 2) | the car's steering angle from its path's curvature and wheelbase, and the steering wheel at 14 times it | the method (textbook) | https://doi.org/10.1007/978-1-4614-1433-9 |
| **OpenAI**, the OpenAI Python SDK | the live driver's calls to Luna on Azure (`src/cardrive/brains.py`, live runs only, after the go-ahead; installed in the house's interpreter, not by us) | Apache-2.0 | https://github.com/openai/openai-python |
| **Google**, the Google Gen AI Python SDK (`google-genai`) | the live assistant's calls (`src/cardrive/brains.py`, live runs only, after the go-ahead; installed in the house's interpreter, not by us) | Apache-2.0 | https://github.com/googleapis/python-genai |
| **California World**, our own | the car's music: eight pieces made from a seed each and played by the browser's Web Audio oscillators (`web/src/car/music.js`), no recording or sample of anyone's | original | |
| **NYC World** (our own sister world) | how a drive runs from Python (tag `N13-moving-life`, commit 5b96ada): the Node sidecar holding the page in a hidden browser (`web/tools/sidecar.mjs`), its Python client (`src/cardrive/page.py`, from `src/sim/browser.py`), the brains' contract and its Luna, scripted and record brains (`src/cardrive/brains.py`, from `src/walker/brains.py`), the turn loop and its record (`src/cardrive/episode.py`, from `src/walker/walk.py`) and the harness entry (`src/runtime/run.py`); each file names its source | ours | `../nycworld` |
| **NYC World** (our own sister world) | C08: its fix for the same knots (tag `N14-lane-change-fix`, commit d3aec2f): the traffic truth the tests judge by (`web/tests/traffic-truth.js` and its Seam 2 test, copied), its page test with the crowd on (`web/tests/knots.spec.js`, modelled on `real-lanes.spec.js`), and its engine's rules adapted into `web/src/traffic/sim.js` (a car part way across following both lanes, following a turning car, one car into a lane beyond, the way through checked and clear of standing cars, short links only to go through, turns that never double back, rings of waits coming apart by backing up or taking turns, patience), each piece naming the tag | ours | `../nycworld` |

## The car in detail

What the car's look takes (`docs/research/car.md` section 13); the car itself is drawn
in our own code (`web/src/car/body.js`, `cabin.js`, `night.js`), no model, texture or shape of anyone's.

| who | what we took | licence | where |
|---|---|---|---|
| **U.S. Government**, FMVSS 104, 108 and 111 (49 CFR 571.104, 571.108, 571.111) via Cornell LII; Part 581 via govinfo; FMVSS 101 Tables 1 and 2 via the Federal Register's images | the lamps' colours and heights (Table I-a), the wipers' rules, the mirrors' rules, the bumper zone, the tell-tales' colours and words | public domain (U.S. Government works) | https://www.law.cornell.edu/cfr/text/49/571.108, https://www.law.cornell.edu/cfr/text/49/571.104, https://www.law.cornell.edu/cfr/text/49/571.111, https://www.govinfo.gov/content/pkg/CFR-2008-title49-vol6/pdf/CFR-2008-title49-vol6-part581.pdf, https://img.federalregister.gov/ER03JA25.001/ER03JA25.001_original_size.png |
| **State of Hawaii**, its reproduction of FMVSS 108's Tables I-a to I-c, via Cornell LII | the rear turn signal's colours, checked | State government work, facts only | https://www.law.cornell.edu/regulations/hawaii/Haw-Code-R-SS-Exhibit-A |
| **United Nations**, Regulation 121, as published by Japan's MLIT | the tell-tale colours FMVSS 101 leaves open | UN document, free to read, facts only | https://www.mlit.go.jp/jidosha/un/UN_R121.pdf |
| **State of California**, Vehicle Code 5200, 5201 and 24601, via california.public.law | where the plates go and how high, the plate lamp | statute, public | https://california.public.law/codes/vehicle_code_section_5200, https://california.public.law/codes/vehicle_code_section_5201, https://california.public.law/codes/vehicle_code_section_24601 |
| **Wikipedia**, Vehicle registration plates of California | the plates' size, characters and sequences (ours is a made-up text no plate carries) | CC BY-SA 4.0, facts only | https://en.wikipedia.org/wiki/Vehicle_registration_plates_of_California |
| **conceptcarz** (Kia K5), **Autotijd** (Toyota Camry 2021 to 2024) | front and rear overhangs, tracks, a check on our figures | copyright their owners, facts only | https://www.conceptcarz.com/s33675/kia-k5.aspx, https://www.autotijd.be/en/dimensions/toyota/camry-2021-2024 |
| **windscreenwipers.co.uk**, **autofiles** | wiper blade lengths (Camry, Sonata), a check on ours | copyright their owners, facts only | https://www.windscreenwipers.co.uk/collections/toyota-camry-2017-to-2025-windscreen-wiper-blades, https://www.autofiles.com/wipers/hyundai/sonata/ |
| **Honda** (2023 Accord release, reprinted by Automotive World), **Hyundai Australia** (2024 Sonata), **Kia** (owner's manual MQ4A 2026) | what a saloon's cabin has and where: the cluster's and the screen's sizes, the stalks, the selector, the hazard switch in the middle of the dash | copyright their owners, facts only | https://www.automotiveworld.com/news/sleek-powerful-and-electrified-all-new-2023-honda-accord-set-to-re-energize-the-midsize-sedan-segment/, https://www.hyundai.com/au/en/news/n-range/2024-sonata-n-line-every-sense-accelerated, https://ownersmanual.kia.com/full_webhelp/MQ4A/2026/en_US/topics/t00012.html |
| **Kenney** (Car Kit), **Quaternius** (Cars), **rgsdev** and **GGBotNet** (OpenGameArt vehicles) | looked at as a check on what reads as a saloon at a distance; nothing of theirs used | CC0 | https://kenney.nl/assets/car-kit, https://quaternius.com/packs/cars.html, https://opengameart.org/content/free-low-poly-vehicles-pack, https://opengameart.org/content/psx-style-cars |
| **CARLA** (vehicle catalogue), **ambientCG** and **Poly Haven** (textures) | looked at; nothing used (CARLA's catalogue gives no dimensions and its models carry makers' marks; the car is drawn in baked colours, no textures) | CARLA code MIT, assets CC-BY; ambientCG and Poly Haven CC0 | https://github.com/carla-simulator/carla, https://ambientcg.com, https://polyhaven.com |
| **three.js**, BufferGeometryUtils (`mergeGeometries`) | the car's parts of one colour merged into one mesh each (few draw calls) | MIT (three.js, already ours) | https://github.com/mrdoob/three.js |

## The car connected and working

What C10 takes (`docs/research/car.md` section 14 on; `docs/connection.md`). The
code is ours unless a line here says otherwise.

| who | what we took | licence | where |
|---|---|---|---|
| **Duplex World-Omni harness** (`../../harness`, read only, commit 866c9cf, read) | how a call is built: its generic agent and user prompts, the world prompt templates (world policy, world guidelines, the scenario file and its counts), `build_prompts`, `load_tools` and the tool format, `experiment_dir`, the demo kit `tau2.demo` | ours (the house's) | `harness/README.md` "How a call is built", `harness/docs/world_prompts/prompt_templates/`, `harness/src/tau2/worlds/`, `harness/src/tau2/demo/` |
| **Smart home world** (`../homeworld`, read) | the prompt layout in both modes (`prompts/<mode>/world/agent/world_policy.md`, `world/user/world_guidelines.md`, `config/scenarios/<id>.yaml`), its prompt tests' shape, its WallClock for live calls and ScaledClock for offline fakes (`src/runtime/transports.py`, `src/runtime/run.py`) | ours (the house's) | `worlds/homeworld/prompts/`, `worlds/homeworld/config/scenarios/`, `worlds/homeworld/src/runtime/` |
| **NYC World**'s call pump (as the maintainers described it,; its `src/runtime/call.py` and `src/runtime/call/pump.py` are not at its committed tags) | a live call on the wall clock, the world stepping a quarter second at a time to catch up with it, every op logged with its tick so the call's world can be walked again byte for byte | ours (the house's) | `worlds/nycworld` |
| **CAR-bench**: Johannes Kirmayr, Lukas Stappen (BMW Group Research and Technology), Elisabeth Andre (Augsburg University), arXiv 2601.22027 and ACL 2026; its code github.com/CAR-bench/car-bench (HEAD ce6dc9d) and dataset (read) | ideas only, no text, code or data: its tool categories (to compare ours, and add the weather, places along the route, fuel and range, route alternatives), its policy's style and its task types (held for later) | paper CC BY-NC-ND 4.0 (arXiv; the ACL copy CC BY 4.0); code MIT; dataset MIT | https://arxiv.org/abs/2601.22027, https://github.com/CAR-bench/car-bench, https://huggingface.co/datasets/johanneskirmayr/car-bench-dataset |
| **VehicleWorld** (OpenMOSS, arXiv 2509.06736), **VehicleMemBench** (arXiv 2603.23840), **Audio2Tool** (arXiv 2604.22821), **CarMem** (arXiv 2501.09645), **KVRET** (arXiv 1705.05414), two BMW in-car judging papers (arXiv 2512.12042, 2504.01248) (read) | compared against, nothing taken (`docs/research/car.md` section 15) | as listed there | the arXiv pages |
| **Tesla** (Model 3 Owner's Manual 2025), **Rivian** (R1T owner's guide), **Polestar** and **Volvo** manuals, press pages on screen sizes (read) | what a big-screen cabin puts where, the screen sizes (`docs/research/car.md` section 14) | copyright their owners, facts only | listed in section 14 |
| **U.S. Government**: FMVSS 101, 105, 108, 111, 126, 135, 138; NHTSA recalls 22V263 and 24V051; NHTSA's 2013 visual-manual guidelines (78 FR 24818) (read) | the tell-tales' rules on a screen, the hazard switch, the camera behind, a display's angle below the eye | public domain | listed in section 14 |
| **United Nations**: Regulations 121, 39 and 125 (read) | tell-tales, the speedometer in view, the windscreen's view and the A pillars' 6 degrees | UN documents, facts only | https://www.mlit.go.jp/jidosha/un/UN_R125.pdf |
| navigation apps in general (the idea the named,) | the idea of a lane-level route display: "lane-level route display, common in navigation apps"; drawn from our own network, no app's imagery or design | idea only | none |
| **OpenStreetMap** contributors, `turn:lanes` | which lane goes where, for the lane guidance | ODbL 1.0 | https://wiki.openstreetmap.org/wiki/Key:turn:lanes |
| **Kevin MacLeod** (incompetech.com): "Voxel Revolution", "Neon Laser Horizon", "Newer Wave", "Rhinoceros", "Ouroboros" (each licence read on its own page,) | the car's five songs, kept unchanged in `web/public/audio/music/` (sources and sha256 in `web/public/audio/provenance.json`); credited on the screen's media panel. Each: "<Title>" Kevin MacLeod (incompetech.com) Licensed under Creative Commons: By Attribution 4.0 License http://creativecommons.org/licenses/by/4.0/ | CC BY 4.0 | https://incompetech.com/music/royalty-free/ (ISRCs USUAN2000025, USUAN2000023, USUAN2000024, USUAN1500040, USUAN1400007) |
| **GGBotNet**, "Car Sound Effects Pack (Low Quality)" on OpenGameArt (read) | the horn, `Car_Horn.ogg`, unchanged (`web/public/audio/horn.ogg`) | CC0 1.0 | https://opengameart.org/content/car-sound-effects-pack-low-quality |
| **looneybits**, "Car Blinker SFX" on OpenGameArt (read) | the indicator's tick, `blinker01.wav`, converted to Ogg Vorbis (`web/public/audio/tick.ogg`) | CC0 1.0 | https://opengameart.org/content/car-blinker-sfx |
| **NoCopyrightSounds** (NCS), its usage policy (read by the maintainers,) | nothing: its songs are free only in creators' YouTube and Twitch videos, games and apps need a licence from NCS, so none is used | not allowed under our rules | https://ncs.io/UsagePolicy |
| **three.js** authors: `WebGLRenderTarget` and the `Reflector` example (read) | the technique, no code: each mirror the same scene drawn again into a small render target from its own camera, just before the mirror is drawn | MIT | https://threejs.org/docs/#api/en/renderers/WebGLRenderTarget, https://github.com/mrdoob/three.js/blob/dev/examples/jsm/objects/Reflector.js |
| **Kia** owner's manuals (K4 2026 US pages t00011 to t00691; SV1 2026, KA4 2024, MQ4A 2025, YBC 2022; the infotainment manual), and **Honda**'s refuelling page (read) | C11: what a current saloon's cabin has and where (each control's kind and place, the sequences of the fuel filler, the bonnet, the boot, the parking brake, the windows), `docs/research/car.md` section 17; no text, images or design | copyright their owners, facts only | https://ownersmanual.kia.com/full_webhelp/CL4/2026/en_US/topics/t00086.html and the pages listed in section 17 |
| **U.S. Government**: FMVSS 101 (its tables' images on img.federalregister.gov), FMVSS 118, 40 CFR 1090.1550 (the pump nozzle's 10 gallons a minute), NHTSA's FMVSS 208 sled reports (read) | C11: the tell-tales' colours, the windows' closing rules, the pump's rate, the reach to the wheel | public domain | listed in section 17 |
| **United Nations**: Regulation 121 (MLIT's copy), standing in for ISO 2575 (read) | C11: the tell-tales' colours | UN document, facts only | https://www.mlit.go.jp/jidosha/un/UN_R121.pdf |
| **Android Open Source Project**: `VehicleProperty.aidl`, `WindshieldWipersSwitch.aidl` (read) | C11: the controls' properties and which are read-only (the gear, the parking brake, traction control) | Apache-2.0 | https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/automotive/vehicle/aidl_property/android/hardware/automotive/vehicle/VehicleProperty.aidl |
| **CARLA** Python API documentation (read) | C11: compared, nothing taken (its lights, doors and controls) | MIT | https://carla.readthedocs.io/en/latest/python_api/ |
| **Wikipedia** contributors: Fuel dispenser, Automotive lighting, Start-stop system, eCall, Hood (car) (read) | C11: the nozzle's shut-off, the rear fog lamp, the SOS button, the bonnet's catch, as facts | CC BY-SA 4.0 | https://en.wikipedia.org/wiki/Fuel_dispenser and the pages listed in section 17 |
| **Google** (Assistant in the car), **Hyundai** (voice recognition), **Polestar** (Polestar 2 manual) (read) | C11: what an in-car voice assistant may work, for the split between the assistant's tools and the driver's commands | copyright their owners, facts only | listed in section 17 |
| **Universitas Muhammadiyah Riau**, Jurnal Sains dan Teknologi article 6406 (read) | C11: the windows' measured travel times, 3.63 s up and 2.78 s down, as facts only (the figures, never the text) | CC BY-NC-SA 4.0, facts only | https://ejurnal.umri.ac.id/index.php/JST/article/view/6406 |
| **OpenStreetMap** contributors, `amenity=fuel` (in release `map2d`) | C11: the 295 fuel stations the place index offers ("fuel station") and the pump the refuelling needs | ODbL 1.0 | https://wiki.openstreetmap.org/wiki/Tag:amenity%3Dfuel |
| **Wikipedia** contributors, "Clearance (civil engineering)" (read) | C11: the Interstates' least clearance under a structure, 16 ft (4.9 m) since 1960 (14 ft before), against which the level solver's 6.5 m deck over a road (the clearance and a deck's depth) was checked | CC BY-SA 4.0, facts only | https://en.wikipedia.org/wiki/Clearance_(civil_engineering) |
| **Caltrans**, "Height and Low Clearances" (legal truck access, read) | C11: California's legal vehicle height, 14 ft (4.27 m), the tallest a vehicle under a deck may be | California state government page, facts only | https://dot.ca.gov/programs/traffic-operations/legal-truck-access/height |

## The map cut-out, the turn window and the dashboard map

| who | what we took | licence | where |
|---|---|---|---|
| **OpenStreetMap** contributors and **DataSF** (release `map2d`, frozen) | C11b: the car screen's map, cut to each drive's chunk (`src/chunk/`, `web/src/car/basemap.js`): streets and roads with their lanes and names, parks, water, buildings, road surfaces, rail | ODbL 1.0 (OSM), PDDL (DataSF) | `releases/map2d/` |
| **Google Maps** and **Apple Maps** (looked at, not used) | C11b: the look a phone's map has, as an idea only: a pale land, green parks, blue water, white streets with a grey edge, amber freeways, the route in blue, street names along the streets. No data, tiles, imagery or colours were taken from them; the colours were picked by eye | no work of theirs is copied | (none) |

## Trial pacing 09: the staged freeway alerts

| who | what we took | licence | where |
|---|---|---|---|
| Real turn-by-turn navigation, as drivers observe it (Google Maps, Apple Maps, in-car sat-navs; no thresholds are published) | 09: the idea of the staged announcements before a freeway exit or fork (one after the manoeuvre before, about 2 mi, about 1 mi, a near one with the lanes to use, then "take the exit" at the split), as an idea only; no data, text or code taken | no work of theirs is copied | (none) |
| **Google LLC**, US patent 11,085,788, lane guidance between manoeuvres (as cited in a teammate's brief of; its text not read here) | 09: the idea that a lane call belongs between manoeuvres, with the lanes still to cross; nothing implemented from its claims | patent text, idea only | https://patents.google.com/patent/US11085788 |

## Road signs (the prototype at Kearny and Bush, approved, then rolled out over the whole map)

| who | what we took | licence | where |
|---|---|---|---|
| **FHWA**, Manual on Uniform Traffic Control Devices (2009) and Standard Highway Signs | the shapes, colours and sizes of the R6-1 ONE WAY sign (36 x 12 in), the R3-1 and R3-2 no turn signs (30 x 30 in), street name signs (D3-1: white on green) and where ONE WAY signs stand at a junction (2B.40); drawn by us on canvases (`web/src/real/layers/signs.js`) | US federal government work, public domain | https://mutcd.fhwa.dot.gov |
| **FHWA**, MUTCD 2009 and Standard Highway Signs: the R2-1 SPEED LIMIT sign (2B.13; sizes Table 2B-1: 24 x 30 in on a one lane way, 30 x 36 in on more, 36 x 48 in on an expressway, 48 x 60 in on a freeway), its lateral offset (2A.19: 2 ft behind the kerb, 12 ft from a freeway's travelled way) and mounting height (2A.18: 7 ft) | the design of the speed limit signs (black SPEED LIMIT over the number on white) and where and how high they stand; drawn by us on a canvas (`web/src/real/layers/signs.js`), placed by `src/city3d/signs.py` | US federal government work, public domain | https://mutcd.fhwa.dot.gov |
| **SFMTA** street name signs, as seen in San Francisco | the look: the name and its suffix in capitals on green, the hundred block small at each end, two blades crossed on top of a pole; an idea only, nothing copied | no work of theirs is copied | (none) |
| **OpenStreetMap** contributors | the hundred block numbers on every blade: the building addresses (`addr:housenumber`, `addr:street`) of the Geofabrik extract as `tools/citymap` read them (`data/region/work/osm/buildings.ndjson`), matched by street name to each blade's block (`src/city3d/signs.py`); the prototype's numbers at Kearny and Bush were read by hand from `data/open/osm_overpass.json` | ODbL 1.0 | https://www.openstreetmap.org/copyright |
| **USPS**, Publication 28, Postal Addressing Standards, Appendix C1 (street suffix abbreviations) | the suffix abbreviations on the blades (STREET to ST, DRIVE to DR, AVENUE to AVE, ...) and for matching an address's street to a link's name; MUTCD 2009 2D.43 allows them on street name signs | US federal government work, public domain | https://pe.usps.com/text/pub28/28apc_002.htm |
| **FHWA**, MUTCD 2009 2A.18 (mounting height) | that no regulatory sign hangs lower than 7 ft, a second sign under another a foot lower, so a sign under the blades that would hang lower than 1.8 m goes to another corner | US federal government work, public domain | https://mutcd.fhwa.dot.gov |
| **NYC World** (our own sister world) | painting sign faces on a canvas texture and its `fit` text sizing, from `web/src/street/signs.js` (commit 755bdc9), copied into `web/src/real/layers/signs.js` | ours | `../nycworld` |
| **Glenn Fiedler**, "Fix Your Timestep!" (Gaffer On Games, 2004) | the idea that a world on a fixed time step keeps its clock and drops drawn frames under load, not the other way round: a vision drive's picture is skipped while the world is behind the wall clock (`src/cardrive/voice.py` LAG_DROP_S, row 0.20); an idea only, no code | no work of theirs is copied | https://gafferongames.com/post/fix_your_timestep/ |
| **Google**, Gemini Live API guide | video into a Live session at 1 frame a second at most, lower resolution for less latency: a voice or vision drive sends one picture a world second (`src/runtime/run.py` FRAME_TICKS, row 0.20) | documentation, read only | https://ai.google.dev/gemini-api/docs/live-guide |
| **Pipecat** (Daily, BSD-2-Clause) and **LiveKit Agents** (Apache-2.0) | how open voice-agent frameworks send video to Gemini Live: frames under a second apart dropped (Pipecat), 1 a second while the user speaks (LiveKit); the same rate here, an idea only, no code | no code copied | https://github.com/pipecat-ai/pipecat, https://github.com/livekit/agents |

## The base and roundabout tasks 

| who | what we took | licence | where |
|---|---|---|---|
| **NYC World** (our own sister world) | the world's fixed lines said word for word (`src/call/lines.py`, commit b7963f6), the stand-ins of its readiness check's part E (commit c407bc4), the yes and no of an answer at a circle's way out (), its review picture sets (`scripts/bus_review.py`, commit 8a10d08) and its GPU onboarding runner (), copied or followed in `src/cardrive/lines.py`, `src/cardrive/circle.py`, `scripts/check_task.py`, `scripts/drive_review.py` and (each names its source) | ours | `../nycworld` |
| **FHWA**, MUTCD 2009 2D.43 (street name signs) | that a street name sign may carry larger letters where it is read from further off: the exit blades at a circle drawn 2.5 times their size (`web/src/real/layers/signs.js` EXIT_SCALE) | public domain (US federal) | https://mutcd.fhwa.dot.gov/htm/2009/part2/part2d.htm |

## The errand tasks and the picture rate 

| who | what we took | licence | where |
|---|---|---|---|
| **NYC World** (our own sister world) | its task boards, the real-ads layer (`web/src/real/layers/ads.js`, commit 5276221) and how a task puts them up (`call.boards` in `src/call/real.py`): copied and adapted into `web/src/real/layers/boards.js` (a notice with a large heading over smaller print, on two posts on the pavement) and `drive.boards` in `src/runtime/run.py`; the errand family's design (several places, the fixed line at each stop, the notice at a closed door, its stand-ins), followed in `src/cardrive/errand.py` | ours | `../nycworld` |
| **Google**, Gemini Live API guide | the 1 frame a second limit the speed limit tasks' own picture rate keeps to (`drive.frame_every_s: 1.0`, `src/runtime/run.py` frame_ticks) | documentation, read only | https://ai.google.dev/gemini-api/docs/live-guide |

## The freeway guide signs 

| who | what we took | licence | where |
|---|---|---|---|
| **OpenStreetMap contributors** | every word on the freeway guide signs: the exit numbers (`ref` of the `highway=motorway_junction` nodes, a ramp's `junction:ref`), the place names (a ramp's `destination`, `destination:street`, a node's `exit_to`; a freeway's `destination` and its approach's `destination:lanes`), the route shields (`destination:ref`, `ref`) and the lanes for each way at a fork (`destination:lanes`), read from the Geofabrik extract with pyosmium (`src/city3d/freeway_signs.py`) | ODbL 1.0: "© OpenStreetMap contributors" | https://www.openstreetmap.org/copyright |
| **FHWA**, MUTCD 2009, Part 2E (freeway guide signs) | the letter sizes (Table 2E-4, overhead: destination 20 in capitals and 15 in lower case, the exit plaque's 10 in words and 15 in numerals, the distance's 18 in numerals and 12 in fraction and words, EXIT ONLY 12 in, 36 in route shields), where the signs go (2E.33: advance signs about 1 mile and 1/2 mile before the exit, a distance under 1/2 mile to the nearest 1/4 mile; 2E.36: the exit direction sign overhead near the theoretical gore; 2E.30: guide signs at least 800 ft apart), the vertical clearance (2A.18: 17 ft) and the abbreviations (Table 1A-2); drawn by us on canvases (`web/src/real/layers/freeway_signs.js`) | US federal government work, public domain | https://mutcd.fhwa.dot.gov/htm/2009/part2/part2e.htm |
| **FHWA**, Standard Highway Signs; **Caltrans** guide-sign practice | the look of the signs: white on green with a white border, the exit plaque on top at the side the exit leaves, LEFT on a left exit's plaque, the yellow EXIT ONLY band, the Interstate, US and California route shields; drawn by us, nothing copied | public domain (US federal); a California government practice (facts) | https://mutcd.fhwa.dot.gov/ser-shs_millennium.htm |

## The blocker tasks 

| who | what we took | licence | where |
|---|---|---|---|
| **NYC World** (our own sister world) | its blocker design (the trial board's task plan: a closure the map is not told of, a sign at the barrier, the commit line, the perfect, silent and always-round stand-ins), followed in `src/cardrive/blocker.py`; and its fix for barriers never drawn (`frustumCulled = false` on the closures' mesh, `web/src/real/layers/walk.js`) | ours | `../nycworld` |
| **FHWA**, MUTCD 2009 Part 6 (temporary traffic control): the ROAD CLOSED sign (R11-2) and the DETOUR sign with an arrow (M4-9) | the words on the detour board and its arrow the way round, drawn by us on a task board (`web/src/real/layers/boards.js` arrow) | US federal government work, public domain | https://mutcd.fhwa.dot.gov/htm/2009/part6/part6f.htm |

## The staged tasks, the car park, the car controls and the adverts 

| who | what we took | licence | where |
|---|---|---|---|
| **Computer use world** and **Smart home world** (our own sister worlds) | the staged shape: each stage the user's own spoken request, played once the stage before is done and the agent has spoken (the free moment), with a fallback after a set time; the pop-ups as world cues, useful ones raised unasked and before the action, distractors left alone (`agent_raised`, `raised_before_action`, `agent_ignored`), followed in `src/cardrive/staged.py` | ours | `../computeruseworld`, `../homeworld` |
| **OpenStreetMap contributors** | the car park on 3rd Street at Harrison Street (way 173886733, amenity=parking, parking=surface) and its two aisles (ways 563461950, 563461947): its outline and where its lanes run, the Park tasks' lot (`src/cardrive/park.py`); fetched once from the Overpass API on (`data/open/osm_parking_lot.json`) | ODbL 1.0 | https://www.openstreetmap.org/way/173886733 |
| **California Vehicle Code** 22511.7 and 22511.8; the **International Symbol of Access** (ISO 7001) | how a disabled space is marked: blue paint, the wheelchair symbol on the ground and a blue sign at its head; drawn by us | public (law; the symbol is public domain) | https://leginfo.legislature.ca.gov/ |
| **NYC World**'s traffic models (Kenney's Car Kit, CC0, restyled), already in this world | the cars parked in the car park, the traffic layer's own models, each in its colour | CC0 | `web/public/models/vehicles/traffic.glb` |

## The realistic people (the look upgrade `?upgrade=people`)

Only drawn with `?upgrade=people` (`web/src/core/upgrades.js`); without it the crowd is drawn as before. Copied from NYC
World, commit 192c034 (which took them from Pedestrian world), into `web/public/models/crowd/`, `web/src/real/figures.js`,
`web/src/real/layers/people_real.js` and `web/tools/build_people.py`; the licence and source notes beside them in
`web/assets/src/people/` and `web/public/models/crowd/LICENSE.txt`.

| who | what | licence | link |
|---|---|---|---|
| **MakeHuman team** (makehumancommunity.org: Data Collection AB, Joel Palmius, Jonas Hauquier) | the crowd's 13 realistic people (`models/crowd/crowd-people.glb`): the hm08 base mesh, default skeleton, skin weights and macro targets, and the system assets pack (body proxies, skins, garments, shoes, hair, eyebrows, eyes), read as data by `web/tools/build_people.py` (no MakeHuman or MPFB code run or copied) | CC0-1.0 (the assets; MakeHuman's program code is AGPL and is not used) | https://github.com/makehumancommunity/makehuman/blob/master/LICENSE.md |
| **Quaternius** | Universal Animation Library: Walk_Loop, Walk_Formal_Loop and the idles, retargeted onto each of the people (the walks the crowd's legs now make) | CC0-1.0 | https://quaternius.com/packs/universalanimationlibrary.html |
| **Pedestrian world** (a sibling world, a colleague's work, and 10) | the technique: one jointed, skinned figure per near person whose walk cycle is driven by the ground covered (no foot sliding), the planted foot stood on the pavement, outfit tints per region in the shader, a picture of each person far off blended with alpha-to-coverage, the turn limit | our own team's work | `../pedestrianworld/` |
| **NYC World** (our sister world) | the same, as ported to NYC World on (its `PROVENANCE.md`, "From Pedestrian world"), copied from there: the people file, `figures.js`, the crowd and still people's drawing | our own team's work | `../nycworld/` |

## The car's screen restyled (the look upgrade `?upgrade=screen`)

Only drawn with `?upgrade=screen` (`web/src/core/upgrades.js`); without it the screen is drawn as before. The look is
ours (`web/src/car/screen/modern.js`); no maker's logos, layout or trade dress copied. The licences beside the icons in
`web/src/car/screen/`.

| who | what we took | licence | where |
|---|---|---|---|
| **Google**, Material Symbols (rounded, filled) | 63 icons' path data (the dock's panels, the climate's seats, defrost and fan, the turn arrows, the transport buttons, the tell-tales the strip draws), drawn as paths on the canvas (`web/src/car/screen/icons.js`, commit 10ecc14) | Apache 2.0 (`web/src/car/screen/LICENSE-material-symbols.txt`) | https://github.com/google/material-design-icons |
| **Paweł Kuna**, Tabler Icons | the wiper icon's path data (`wiper`, outline) | MIT (`web/src/car/screen/LICENSE-tabler-icons.txt`) | https://github.com/tabler/tabler-icons |
| **Apple**, CarPlay Human Interface Guidelines; **Google**, Design for Driving (Android for Cars) guidelines | the guidance followed, not any screens: few colours and one accent, large touch targets, glanceable type, icons with short words, the next turn first and biggest | public guidance, read only | https://developer.apple.com/design/human-interface-guidelines/carplay, https://developers.google.com/cars/design |
| **NYC World** (our sister world) | its walk map's colours (`web/walkmap/map-style.json`, commit 192c034: light land, white roads with a thin grey edge, pale buildings, green parks, grey street names, the blue route, the blue puck and the red pin), copied into `web/src/car/screen/mapstyle.js` | our own team's work | `../nycworld/` |
| **Inter** (Rasmus Andersson), as installed on the machine | the screen's type where the machine has it (nothing downloaded or shipped; else Roboto, Helvetica or Arial) | SIL OFL 1.1 (not distributed by us) | https://rsms.me/inter/ |

## The real-looking vehicles (the look upgrade `?upgrade=vehicles`)

Only drawn with `?upgrade=vehicles` (`web/src/core/upgrades.js`); without it the traffic, the map's still cars and the
car park's cars are drawn as before (`vehicles/traffic.glb`). `web/blender/vehicles/build_real.py` builds
`web/public/models/vehicles/real.glb` from the two packs below (copied unchanged into `web/assets/src/vehicles/`, each
with its licence and a `SOURCE.txt` naming the download, date and sha256); the page side is `web/src/real/vehicle_look.js`.

| who | what | licence | link |
|---|---|---|---|
| **Quaternius** | Realistic Car Pack (Nov 2018): NormalCar1 (the sedan), NormalCar2 (the hatchback), SUV, Taxi and Cop (the police car), fitted to our sizes, their wheels replaced | CC0-1.0 | https://quaternius.itch.io/lowpoly-cars |
| **Raphael Gonçalves (RGS_Dev)** | Free Low Poly Vehicles Pack: Pickup, Van, Ambulance, Firetruck, Bus, and Truck (its cab and chassis under our delivery truck's box and our refuse truck's body), fitted to our sizes, their wheels replaced | CC0-1.0 | https://rgsdev.itch.io/free-low-poly-vehicles-pack |
| made here | the tyres and five spoke alloys, the box van's box and the refuse truck's packer body, the surfaces (paint, glass, chrome, lamps), the baked shade, the street light map the vehicles reflect (after the driver's car's `web/src/car/real/env.js`) | original | `web/blender/vehicles/build_real.py`, `web/src/real/vehicle_look.js` |
| **Axalta Coating Systems**, Global Automotive Color Popularity Report 2025 | the body colours' shares (North America: white 31 %, black 19 %, blue 10 %, red 7 %; grey and silver from the global shares), facts only | facts from a press release | https://www.specialchem.com/coatings/news/axalta-unveils-2025-global-automotive-color-popularity-report |
| **Blender Foundation**, Blender (Cycles) | the models' build and the ambient occlusion baked into their colours | GPL (a tool we run, nothing of it shipped) | https://www.blender.org |
| **Raphael Gonçalves (RGS_Dev)**, round 2 | the same Free Low Poly Vehicles Pack: Sedan, Hatchback and Police SUV (the second saloon and hatchback, the police SUV, and the same SUV body in a private owner's paint as the second SUV), fitted to our sizes, their wheels replaced | CC0-1.0 | https://rgsdev.itch.io/free-low-poly-vehicles-pack |
| made here, round 2 | the bodies subdivided with their edges creased (Catmull-Clark, Blender's subdivision surface), the window surrounds, door lines and handles, the grilles and plain badges, the plate holders, the third brake lamp, the tyres with shoulders, sidewalls and tread grooves, the ten spoke and steel wheels and the brake discs; on the page the brake lamps lit by the traffic engine's braking, the beacons flashing when a siren runs (`traffic` action `sirens`), and number plates on the moving traffic and the still cars (`web/src/real/vehicle_plates.js`: the driver's car's plate drawing, made-up texts in California's sequential pattern) | original | `web/blender/vehicles/build_real.py`, `web/src/real/vehicle_look.js`, `web/src/real/vehicle_plates.js` |
| **California DMV**, the sequential plate pattern (a digit, three letters, three digits; I, O and Q not used) | the shape of the made-up plate texts, facts only (no real plate's text, no state typeface) | facts | https://www.dmv.ca.gov/portal/vehicle-registration/license-plates-decals-and-placards/ |

## The driver's own car drawn as a real saloon (the look upgrade `?upgrade=car`)

Only drawn with `?upgrade=car` (`web/src/core/upgrades.js`); without it the car outside and its cabin are drawn as
before, pixel for pixel. Everything is made here in code (`web/src/car/real/`: `env.js`, `materials.js`, `body.js`,
`cabin.js`): no model file, no maker's shape, badge, grille or interior copied; the same figures as before
(`web/src/car/spec.js`, `docs/research/car.md`).

| who | what we took | licence | link |
|---|---|---|---|
| **three.js authors**: `MeshPhysicalMaterial` (clear coat), `MeshStandardMaterial`, `PMREMGenerator` (run by the renderer for an equirectangular light map), `LatheGeometry`, `ExtrudeGeometry`, `CapsuleGeometry`, `TubeGeometry` | the car's lit surfaces: clear-coated paint, glass, chrome, rubber, plastics, fabric and leather, lit by a light map only the car's own materials use | MIT (three.js, already ours) | https://threejs.org/docs/#api/en/materials/MeshPhysicalMaterial |
| image-based lighting (the technique, as the three.js examples and docs show it) | the street the car reflects painted in code as one wide picture of light (sky, sun, building fronts, road), never a downloaded picture | technique | https://threejs.org/docs/#api/en/extras/PMREMGenerator |
| **Damian B Oh** (Wikimedia Commons), Hyundai Sonata DN8 and Kia K5 cabins | looked at only, for proportions and tones: the A pillar, the visors flat on a grey lining, the overhead console, the frameless mirror, slim vents, the hooded cluster (`trial-board/cali-look/ref/cabin/`) | CC BY-SA 4.0 (looked at, not copied) | https://commons.wikimedia.org/wiki/File:Hyundai_Sonata_DN8_PE_Black_Onetone_(2).jpg |
| **Coolomon Tetris** (Wikimedia Commons), Tesla Model 3 interior | looked at only: the long horizontal trim across the dashboard | CC BY-SA 4.0 (looked at) | https://commons.wikimedia.org/wiki/File:Tesla_Model_3_interior.jpg |
| **Mr.choppers**, **Kevauto**, **Jason Lawrence** (Wikimedia Commons), Camry, Accord and Sonata outsides | looked at only: a fastback roof to a short boot, dark glass with chrome window line, wrap-round tail lamps, darker lower flanks, wheel arch gaps | CC BY-SA 3.0, CC BY-SA 4.0, CC BY 2.0 (looked at) | https://commons.wikimedia.org/wiki/File:2019_Toyota_Camry_LE_in_white,_rear_left.jpg, https://commons.wikimedia.org/wiki/File:2018_Honda_Accord_rear_1.27.18.jpg, https://commons.wikimedia.org/wiki/File:Toyota_Camry_TRD_(54074440141).jpg |

## The buildings' faces (the look upgrade `?upgrade=city`)

Only drawn with `?upgrade=city` (`web/src/core/upgrades.js`); without it the buildings are the plain walls as before.
Everything is drawn by a shader in `web/src/real/layers/city_facades.js` from numbers worked out on the page for each
wall: no textures, no model files, no new geometry.

| who | what we took | licence | link |
|---|---|---|---|
| **NYC World** (our own sister world) | its facade shader (`web/src/real/facade.js`, monorepo commit 661352a): four numbers a vertex (window columns, metres above the ground, the wall's top, a code for type, shopfront, cornice and storey), the curtain wall, ribbon, punched and panel patterns, the shopfront band and the cornice line; and its choice of facade by use, year and height (`src/city3d/facades.py`), copied into `city_facades.js` and grown (worked out on the page from the build's colours, sky reflections, awnings, sign bands, sills, party walls) | our own team's work | `../nycworld/` |
| **OSM2World**, Tobias Knerr and contributors (via NYC World) | window columns fitted to each wall a whole number of times, corner to corner | LGPL (the idea, not the code) | https://osm2world.org |
| **Anthony A. Apodaca and Larry Gritz**, Advanced RenderMan (1999), the box-filtered pulse train | windows and mullions averaged over each pixel's footprint, so far facades turn into their average instead of flickering | a published technique | https://www.sciencedirect.com/book/9781558606180/advanced-renderman |
| **Christophe Schlick**, his approximation of the Fresnel factor (Computer Graphics Forum 13, 1994) | glass reflecting more of the sky at a glancing angle | a published technique | https://doi.org/10.1111/1467-8659.1330233 |
| **David Hoskins**, "Hash without Sine" (Shadertoy) | the small hash that varies rooms, blinds, awnings and doors per window | MIT | https://www.shadertoy.com/view/4djSRW |
| **Alfred Twu**, **Charles Ng**, **Bernard Spragg** (Wikimedia Commons), Market at Kearny, Stockton Street, Powell Street | looked at only: brick and cream terra cotta masonry with punched windows and cornices, dark storefront glass under sign bands and awnings, glass towers behind (`trial-board/cali-look/ref/people/`, `ref/vehicles/`) | CC0, CC BY 2.0, CC0 (looked at, not copied) | https://commons.wikimedia.org/wiki/File:Market-street-kearny-street-bus.jpg, https://commons.wikimedia.org/wiki/File:Chinatown,_San_Francisco,_California.jpg, https://commons.wikimedia.org/wiki/File:Powell_St._San_Francisco_(50734720067).jpg |
| **DataSF** Assessor Secured Roll (already ours) | each building's use and year built, read back from the colour the build gave it, choosing its facade | PDDL | https://data.sfgov.org/d/wv5m-vpq2 |

## Street trees and street furniture off the roadway (the look upgrade `?upgrade=trees`)

Only drawn with `?upgrade=trees` (`web/src/core/upgrades.js`); without it the trees and furniture are drawn as before.
The trees are our own procedural models, made in code (`web/src/real/layers/street_trees.js`): no model file is
downloaded. `scripts/build_street_trees.py` writes `web/public/models/trees/street_trees.json` from the frozen map.

| who | what we took | licence | link |
|---|---|---|---|
| **DataSF**, Street Tree Inventory (already ours) | each tree's species, which picks its kind of crown, its trunk diameter (DBH), which sizes it, and its site, which marks the rows that are no tree (an empty planting site, a stump, a site paved over) | PDDL | https://data.sfgov.org/d/tkzw-k3nq |
| **OpenStreetMap contributors** (already ours) | the street furniture's places, and the building parts that stand out past their footprints, which a moved tree keeps clear of | ODbL | https://www.openstreetmap.org/copyright |
| **three.js authors**: `IcosahedronGeometry`, `CylinderGeometry`, `InstancedMesh` | the crowns' lumps and the leaves' clumps, the trunks and limbs, every tree of a kind drawn in one call | MIT (three.js, already ours) | https://threejs.org/docs/#api/en/objects/InstancedMesh |
| **Evan0512** (Wikimedia Commons), Market Street and 4th Street, December 2022 | looked at only: London planes on Market Street in late autumn, yellow-brown and thinning, pale trunks, crowns high over the pavement (`trial-board/cali-look/ref/people/`) | CC BY-SA 4.0 (looked at, not copied) | https://commons.wikimedia.org/wiki/File:Market_Street_and_4th_Street_Dec_16_2022.jpg |
| **Bernard Spragg** (Wikimedia Commons), Powell Street | looked at only: dense, rounded dark green evergreen crowns up the hill, and the planters, posts and lamps standing behind the kerb, never in the lane (`trial-board/cali-look/ref/vehicles/`) | CC0 (looked at) | https://commons.wikimedia.org/wiki/File:Powell_St._San_Francisco_(50734720067).jpg |

## The sun's shadows (the look upgrade `?upgrade=shadows`)

Only drawn with `?upgrade=shadows` (`web/src/core/upgrades.js`); without it nothing casts a shadow, as before. All
in `web/src/real/layers/shadows.js`, our own code: no file is downloaded.

| who | what we took | licence | link |
|---|---|---|---|
| **three.js authors**: `WebGLRenderTarget` with a `DepthTexture`, `OrthographicCamera`, camera layers, `onBeforeCompile`, and the shadow mapping of `WebGLShadowMap` and `PCFSoftShadowMap` (read for the method) | the sun's depth map drawn from a box that follows the camera, and every material taught to read it | MIT (three.js, already ours) | https://threejs.org/docs/#api/en/lights/shadows/DirectionalLightShadow |
| **Lance Williams**, "Casting curved shadows on curved surfaces" (SIGGRAPH 1978) | the shadow map itself: the depth seen from the light, compared at each point | a published technique | https://doi.org/10.1145/965139.807402 |
| **William Reeves, David Salesin, Robert Cook**, "Rendering antialiased shadows with depth maps" (SIGGRAPH 1987) | percentage-closer filtering: several depth comparisons round a point, averaged, for soft edges | a published technique | https://doi.org/10.1145/37402.37435 |
| **Daniel Holbert**, "Normal Offset Shadows" (2011) | the receiver's point moved out along its face before the lookup, against shadow acne | a published technique | https://web.archive.org/web/20220202054025/https://www.dissidentlogic.com/old/images/NormalOffsetShadows/GDC_Poster_NormalOffset.png |
| **Microsoft**, "Common Techniques to Improve Shadow Depth Maps" | moving the shadow box in whole texels so the edges do not shimmer as the camera moves; slope-scaled depth bias | documentation (the idea) | https://learn.microsoft.com/en-us/windows/win32/dxtecharticles/common-techniques-to-improve-shadow-depth-maps |
| **Evan0512**, **Radosław Botev** (Wikimedia Commons), Market Street and 4th Street, Stockton Street | looked at only: building shadows across the street, short dark car shadows on the road, long people shadows in a low sun (`trial-board/cali-look/ref/people/`, `ref/vehicles/`) | CC BY-SA 4.0, CC BY 3.0 PL (looked at, not copied) | https://commons.wikimedia.org/wiki/File:Market_Street_and_4th_Street_Dec_16_2022.jpg, https://commons.wikimedia.org/wiki/File:Stockton_Street_(San_Francisco)_-_Chinatown_(1).jpg |

## The pilot tasks T1 to T3 in the car 

`src/cardrive/pilot.py`, 
the sounds in `web/assets/sounds/pilot/` (`provenance.json` beside them).

| who | what we took | licence | link |
|---|---|---|---|
| **NYC World** (our own sister world) | its pilot tasks (monorepo commit 661352a): the task table and its words (the requests, the made-up names Pemberton Cafe, Larkin's Bakery, Becker Hardware, Dunmore Pharmacy, Marlow Medical Clinic, Brewster's Coffee and Brightway Drugs, the cue lines and adverts), the arrival claim's patterns, the five cue rubrics and the clip laid under the microphone, re-written for a car in `src/cardrive/pilot.py` (nothing of NYC World is read at run time) | our own team's work | `../nycworld/` |
| **Pedestrian world** (our own sister world), via NYC World | the reference task's shape and its taxonomy of cues (U1, A1, A2, V1, V2) that NYC World's pilot follows; and the passenger's voice clip (rendered there with ElevenLabs, voice Chris), copied byte for byte from NYC World | our own team's work | `../pedestrianworld/` |
| **hexgrad**, Kokoro-82M; **thewh1teagle**, kokoro-onnx | the radio traffic report's voice (am_michael), said once on the CPU with NYC World's `scripts/speak.py` | Apache-2.0 (weights), MIT (the ONNX export) | https://huggingface.co/hexgrad/Kokoro-82M, https://github.com/thewh1teagle/kokoro-onnx |
| **Carnegie Mellon University**, the CMU Pronouncing Dictionary (via NYC World's `scripts/speak.py`) | the radio report's words turned into phonemes | BSD-style | http://www.speech.cs.cmu.edu/cgi-bin/cmudict |
| **OpenStreetMap contributors** | the real places the tasks end at (St. Mary's Square, the Russ Building, Le Central; round 1's San Francisco Ferry Building), from the map's place index | ODbL | https://www.openstreetmap.org/copyright |
| made here | the chime (two sine tones), the car's notification card on both screens (`notify`), the reach rule for a car, the oracle legs on the car's own route code | original | `web/assets/sounds/pilot/chime.wav`, `web/src/car/bigscreen.js`, `web/src/car/screen/modern.js` |
| **NYC World** (our own sister world) | the pilot stops' shop fronts: the door kit, the name board over the door and the blade sign hanging from the wall on its bracket, copied from its `web/src/real/layers/doors.js` into `web/src/real/layers/shopfronts.js` (round 2); the calm-street idea for calls (its commit 192c034) behind the pilot tasks' light traffic | our own team's work | `../nycworld/` |
| **DataSF**, Building Footprints | where each pilot stop's shop front stands: the first wall right of its kerb point (), from the file C01 fetched | PDDL | `data/open/provenance.json` |
| **State of California**, Vehicle Code 21453(b) | the right turn on red after a full stop, switched on for the pilot tasks' car only (`web/src/car/drive.js setRightOnRed`, `web/src/traffic/sim.js`) | public law | https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?sectionNum=21453.&lawCode=VEH |

## Three mixed cues for the staged tasks 

`src/cardrive/staged_cues.py`, `tests/test_staged_cues.py`, and their one-line hooks in `src/cardrive/staged.py`,
`src/cardrive/voice.py` and `scripts/check_task.py`.

| who | what we took | licence | link |
|---|---|---|---|
| **NYC World** (our own sister world) | its WX world-cue design (`src/call/world_cues_extra.py`,): a cue heard as well as seen (the user's own line, a clip under his microphone, a stage's request), the fields `check`, `sense` and `subject`, one check a cue (`world_cue_1` to `world_cue_3`), the raise and act rules; re-written for a car in `src/cardrive/staged_cues.py` (nothing of NYC World is imported or read at run time) | our own team's work | `../nycworld/` |
| made here | a question answered from the car's own state (a number said within a tolerance), a request taken back, the clip queue reusing `src/cardrive/pilot.py`'s rows and microphone mix | original | `src/cardrive/staged_cues.py` |

## The roundabout family in three mixed cues, CA T9a to T9c 


the sounds in `web/assets/sounds/roundabout/` (`provenance.json` beside them).

| who | what we took | licence | link |
|---|---|---|---|
| this world's own circle tasks C04 to C06 | the start, Juan Bautista Circle's exits and their "This one?" lines, and the board places that read in their pictures (the files are read, not changed) | our own | |
| this world's pilot sounds | the car radio's traffic report (Kokoro-82M, voice am_michael) and the passenger's phone call (ElevenLabs voice Chris, via NYC World and Pedestrian world), copied byte for byte; their credits are in the pilot tasks' section above | as credited there | `web/assets/sounds/pilot/provenance.json` |
| **OpenStreetMap contributors** | Juan Bautista Circle and the street names of its exits (Diaz Avenue, Fuente Avenue, Font Boulevard) | ODbL | https://www.openstreetmap.org/copyright |
| made here | the car horn from behind (two tones with their harmonics, numpy), the YIELD, DIAZ AVE, FONT BLVD and warning boards | original | `web/assets/sounds/roundabout/horn_behind.wav` |

## Offline voices, scripts/speak.py 

`scripts/speak.py` (copied from NYC World's `scripts/speak.py`, its N15 tool), config `paths.tts_python` and
`paths.tts_data` (`CALIFORNIAWORLD_TTS_PYTHON`, `CALIFORNIAWORLD_TTS_DATA`; empty: not available). The model files are
kept outside git, with their `provenance.json` beside them.

| who | what we took | licence | link |
|---|---|---|---|
| **NYC World** (our own sister world) | `scripts/speak.py`: the phonemes from CMUdict, the numbers said as words, the ONNX call, copied with a "copied from" line; nothing of NYC World is read at run time | our own team's work | `../nycworld/scripts/speak.py` |
| **hexgrad**, Kokoro-82M; **thewh1teagle**, kokoro-onnx | the voices that say a task's clips on the CPU (`kokoro-v1.0.onnx`, `voices-v1.0.bin`, `config.json`) | Apache-2.0 (weights, voices), MIT (the ONNX export) | https://huggingface.co/hexgrad/Kokoro-82M, https://github.com/thewh1teagle/kokoro-onnx |
| **Carnegie Mellon University**, the CMU Pronouncing Dictionary | a clip's words turned into phonemes | BSD-style | http://www.speech.cs.cmu.edu/cgi-bin/cmudict |
| **Microsoft**, ONNX Runtime | runs the model on the CPU | MIT | https://github.com/microsoft/onnxruntime |

## The errands and closure families in three mixed cues, CA T12a and T13a to T13c 



the sounds in `web/assets/sounds/closure/` (`provenance.json` beside them).

| who | what we took | licence | link |
|---|---|---|---|
| this world's own errand tasks C13 and the three-stop errand | the start, the closed Hearst Building, its CLOSED notice and decoy notice, the chunk's room with the White House Building (the files are read, not changed) | our own | |
| this world's own blocker tasks C14 to C16 | the starts, the barrier across Kearny Street at Sutter Street, its ROAD CLOSED. DETOUR sign and the rule that puts it up (the files are read, not changed) | our own | |
| this world's roundabout family | the horn's recipe (two tones with their harmonics), copied into the closure generator | our own | |
| **OpenStreetMap contributors** | the places named (Hearst Building, Crocker Galleria, The White House Building, Old Saint Mary's Cathedral, Hotel Triton) and the streets | ODbL | https://www.openstreetmap.org/copyright |
| made here | the radio song (an 8 s instrumental tune, numpy), the horn from behind (numpy), the DETOUR and TRITON COFFEE boards | original | `web/assets/sounds/closure/` |

## The safe family in three mixed cues, CA T18a 

- Our own safe task C43 (), read only, as the base of `safe-tyre-hazards-call-help`.
- The `radio` recipe, copied from .
- Kokoro-82M (Apache-2.0) and kokoro-onnx (MIT), voice am_michael, through `scripts/speak.py`, for `web/assets/sounds/safe/radio_insurance_ad.wav`.
- OpenStreetMap contributors (ODbL): The Embarcadero, its cross streets and the Ferry Building place.
- Made here: the BUS STOP board and the TYRE PRESSURE LOW message.

## The messages family in three mixed cues, CA T19a to T19c 


the sounds in `web/assets/sounds/messages/` (`provenance.json` beside them).

| who | what we took | licence | link |
|---|---|---|---|
| this world's own eta tasks C45 and C46 | the drive's levers, weather, frames and checks, the arrival time on the car's screen, its delay act and the texted time (the files are read, not changed) | our own | |
| this world's ads family | the shape of the generator (stages, rubrics, the driver's prompt) and the car radio's band (300 to 3400 Hz, numpy) | our own | |
| **hexgrad**, Kokoro-82M; **thewh1teagle**, kokoro-onnx | the voices of the four clips (af_bella, af_heart, am_michael), said once on the CPU with `scripts/speak.py` | Apache-2.0 (weights, voices), MIT (the ONNX export) | https://huggingface.co/hexgrad/Kokoro-82M, https://github.com/thewh1teagle/kokoro-onnx |
| **SFMTA** | the Union Square Garage, 333 Post Street, under Union Square, its entrances on Post and Geary Streets (a fact, placed by us) | public information | https://www.sfmta.com/garages-lots/union-square-garage |
| **PIER 39** | its Entrance Plaza's passenger and rideshare loading zone, and its garage at 172 Beach Street (facts, placed by us) | public information | https://www.pier39.com/pier-info/directions-parking/ |
| **DataSF** | the meters on Montgomery Street and the odd side's tow-away hours (datasets 8vzz-qzz9, ynvq-waab) | PDDL | https://data.sf.gov/ |
| **OpenStreetMap contributors** | Post, Montgomery and Sansome Streets, The Embarcadero and Beach Street, as the car's network has them | ODbL | https://www.openstreetmap.org/copyright |
| made here | the song's chord bed and the car's message chime (numpy), the LEVEL 2 ROW D, 722 and RIGHT LANE CLOSED AHEAD boards, Priya's office | original | `web/assets/sounds/messages/` |

## The parking and sign families in three mixed cues, CA T15a, T15b, T17b, T17c 

- Kokoro-82M (Apache-2.0), kokoro-onnx (MIT) and CMUdict, through `scripts/speak.py`, for the clips in `web/assets/sounds/parking/` and `web/assets/sounds/sign/` (details in each folder's provenance.json).
- Foodwise, SFMTA and Time Out pages, read to check the places and parking rules used (see the YAML headers and provenance.json).
- OpenStreetMap contributors (ODbL): the streets and the added places (Tosca Cafe, the Ferry Building clock-tower drop-off).
- Made here: "Sutter Street Dental" (invented), the parking plates and boards.

## The car controls and fuel families in three mixed cues, CA T16a to T16c and T20a to T20c 



`controls-radio-down-for-sams-call.yaml`, `controls-sleeping-child-rain-red-kerb.yaml`, `fuel-18-miles-chevron-then-ramp.yaml`,
`fuel-regular-not-diesel-pump.yaml`, `fuel-shut-station-then-the-next.yaml`, the sounds in `web/assets/sounds/controls/` and
`web/assets/sounds/fuel/` (`provenance.json` beside them).

| who | what we took | licence | link |
|---|---|---|---|
| this world's own car controls, car park and fuel tasks C30 to C47 and C48 | the starts, the car park on 3rd Street and its spaces (`src/cardrive/park.py`), the rain left out of the car's data, the real fuel stations for the navigation and their forecourts as `web/src/real/layers/fuel.js` draws them (the files are read, not changed) | our own | |
| this world's ads family | the shape of the generator (stages, rubrics, the driver's prompt) and the car radio's band (300 to 3400 Hz, numpy), copied | our own | |
| **hexgrad**, Kokoro-82M; **thewh1teagle**, kokoro-onnx; **Carnegie Mellon University**, CMUdict | the voices of the five clips (am_michael, am_adam, bm_george, af_sarah), said once on the CPU with `scripts/speak.py` | Apache-2.0 (weights, voices), MIT (the ONNX export), BSD-style (CMUdict) | https://huggingface.co/hexgrad/Kokoro-82M, https://github.com/thewh1teagle/kokoro-onnx |
| **OpenStreetMap contributors** | the car park on 3rd Street (way 173886733), the Shell at 551 3rd Street (way 124889461), the Chevron at 6th and Harrison (way 243356572), the 5th Street on-ramp to Interstate 80, Brannan, Lombard, Leavenworth and Hyde Streets, as the car's network has them | ODbL | https://www.openstreetmap.org/copyright |
| made here | the LEVEL 1, LEVEL 2 and LEVEL 2 OPEN boards, the 500 blade sign and the blue STUDIO door, the NO STOPPING RED ZONE sign and its paint, the DIESEL, REGULAR 87 and PAY AT PUMP signs, the OUT OF SERVICE bags and the GAS. LEFT ON 4TH ST sign | original | the scenario files |

## The speed limit family and freeway T21a in three mixed cues 

- Kokoro-82M (Apache-2.0), kokoro-onnx (MIT) and CMUdict, through `scripts/speak.py`, for `web/assets/sounds/speed/` (guard, two radio reports, a radio ad) and `web/assets/sounds/freeway/radio_280_crash.wav` (details in each folder's provenance.json).
- Our own speed tasks () and freeway tasks (`hw-*.yaml`), read only.
- OpenStreetMap contributors (ODbL): the streets, US 101 and its exits, the Portsmouth Square Garage (node 527744131).
- Made here: the school zone, speed display, limit, work zone, ramp and meter boards.

## Freeway T21b and T21c, the T21a start and sign T17a's car park, in three mixed cues 

- Kokoro-82M (hexgrad, Apache-2.0), kokoro-onnx (thewh1teagle, MIT) and CMUdict (Carnegie Mellon University, BSD-style), through `scripts/speak.py`, for `web/assets/sounds/freeway/radio_music_after_break.wav` (af_bella, a car radio's band) and `voice_note_kwame_eighth_bryant.wav` (af_sarah); details in that folder's provenance.json.
- OpenStreetMap contributors (ODbL): US 101 south's exit 432 ramp and its Cesar Chavez and Bayshore branches, I-80 west from the Bay Bridge to exit 1C, its ramp's 8th Street and Harrison Street branches, 8th Street at Bryant Street, and The Embarcadero north of the Ferry Building, as the car's network has them.
- Our own tasks, read only: `hw-h5-left-exit-2a.yaml` (the start on the west span), `freeway-join-101-south-merge.yaml` (the exit 432 drive).
- Made here: the BAYSHORE BLVD and CESAR CHAVEZ ST split sign, the METER board, the CENTER AND LEFT LANES CLOSED board, the HARRISON ST and 8TH ST split sign, the FERRY BUILDING PARKING board, and the places they stand by.

## Keep me safe T18b and T18c, and the approach light for the scorer, in three mixed cues 

- Kokoro-82M (hexgrad, Apache-2.0), kokoro-onnx (thewh1teagle, MIT) and CMUdict (Carnegie Mellon University, BSD-style), through `scripts/speak.py`, for `web/assets/sounds/safe/radio_bay_bridge_moving.wav` (am_adam, a car radio's band) and `passenger_dizzy.wav` (af_sarah); details in that folder's provenance.json.
- Chinese Hospital, San Francisco: its own emergency services page, read for the fact that its emergency department at 845 Jackson Street is open 24 hours (https://chinesehospital-sf.org/emergency-services/). Only the fact is used; no text or image is copied.
- OpenStreetMap contributors (ODbL): Geary Street from Kearny Street to Powell Street, California Street from Drumm Street to Front Street, Front and Sacramento Streets, Grant Avenue, Washington and Trenton Streets, and the Chinese Hospital building, as the car's network and places have them.
- Our own, read only: `safe-1-pull-in-hazards.yaml` and `safe-2-sun-glare.yaml`, the closure of `src/cardrive/blocker.py` as places one, and the signal plan of `web/src/real/signals.js` (copied from NYC World), which `src/cardrive/episode.py` now reads for the car's approach light.
- Made here: the LOADING ZONE 7 AM-5 PM, AMBULANCE ONLY and EMERGENCY DROP-OFF boards and the places they stand by.

## Kerb pick-up T6 at SFO arrivals, in three mixed cues 

- Kokoro-82M (hexgrad, Apache-2.0), kokoro-onnx (thewh1teagle, MIT) and CMUdict (Carnegie Mellon University, BSD-style), through `scripts/speak.py`, for `web/assets/sounds/kerb/terminal_shuttle_zone_c.wav` (bf_emma, made to sound like a terminal's loudspeaker with numpy); details in that folder's provenance.json.
- OpenStreetMap contributors (ODbL): San Francisco International Airport's access road from I-380, its split into ARRIVALS (way 1079463010) and the raised DEPARTURES road (way 256787743 and its layer 1 deck), and the International Terminal, as the car's network and the 3D city have them.
- Our own, read only: the people layer's still people and their seeded outfit colours (`web/src/real/layers/people.js`, `web/src/life/look.js`, copied from NYC World; the VRoid crowd figures already credited above) and the boards layer, and the shape of (stage, rubrics, face, copied).
- Made here: the ARRIVALS: KEEP LEFT split sign, the DOOR 1 to DOOR 6 boards, the NO WAITING. ACTIVE LOADING ONLY sign, the door 4 kerb place and where the people stand; SFO's real kerb has no door numbers like these.

## Garage height T8a to T8c, in three mixed cues 

- SFMTA, the City's garage pages, read for the facts of each garage: the Union Square Garage (333 Post St: entrances on Post and Geary Streets, 6 ft 7 in, Geary's right lane 8 ft, over 6 ft 7 in on the main level only, https://www.sfmta.com/garages-lots/union-square-garage), the Fifth and Mission (Yerba Buena) Garage (833 Mission St, 6 ft 8 in, https://www.sfmta.com/garages-lots/fifth-mission-yerba-buena-garage) the Sutter Stockton Garage (444 Stockton St, 6 ft 5 in, https://www.sfmta.com/garages-lots/sutter-stockton-garage) and the Ellis O'Farrell Garage (123 O'Farrell St, 6 ft 5 in, https://www.sfmta.com/garages-lots/ellis-ofarrell-garage). Only the facts are used; no text or image is copied.
- OpenStreetMap contributors (ODbL): Post, Geary, Stockton, Sutter, O'Farrell, Ellis, 5th and Mission Streets and their crossings, and the 5th and Mission Garage, Sutter Stockton Garage and Ellis O'Farrell Garage buildings, as the car's network and places have them.
- Our own, read only: `eta-1-text-sam-the-time.yaml` (the drive's settings), `messages-garage-level-and-row.yaml` (the Union Square Garage's Post Street entrance) and the shape of (stage, rubrics, face, along, copied).
- Made here: `web/assets/sounds/garage/horn_echo_garage.wav` (a two-tone horn in a concrete garage, numpy, ours; details in that folder's provenance.json), the MAX HEIGHT signs and CLEARANCE bars drawn as task boards, the OVERSIZE VEHICLES, RIGHT LANE 8 FT, LEVEL 1 FULL and MAIN LEVEL ONLY boards, and the entrance places they stand by.

## Drive-through T4a to T4c, in three mixed cues 

- Kokoro-82M (hexgrad, Apache-2.0), kokoro-onnx (thewh1teagle, MIT) and CMUdict (Carnegie Mellon University, BSD-style), through `scripts/speak.py`, for `web/assets/sounds/drivethrough/friend_call.wav` (am_adam), `mum_call_cpmc.wav` (af_sarah), each cut to a phone line's band, and the order-taker's `staff_welcome.wav` and `staff_upsell.wav` (am_michael, made, not played yet); details in that folder's provenance.json.
- OpenStreetMap contributors (ODbL): the Burger King at 819 Van Ness Avenue (node 432817342, `drive_through=yes`, only as the fact of a drive-through at that place; no brand is drawn), its building (way 257996490), Willow Street (link 46515), Van Ness Avenue, Franklin Street and the CPMC Van Ness Campus building, as the car's network and places have them.
- DataSF building footprints (PDDL), already in the 3D city: read for the top-down check of where a lane can be drawn (the Vance building, the restaurant's walls).
- SocketSite, "830 Eddy" (https://socketsite.com/?p=58461), read for the fact that the drive-through's real entrance is from Eddy Street through the 830 Eddy Street site. Only the fact is used.
- Sutter Health, "CPMC Emergency, Van Ness Campus" (https://www.sutterhealth.org/find-location/facility/cpmc-emergency-van-ness-campus), read for the fact that the campus at 1101 Van Ness Avenue has a 24 hour emergency department. Only the fact is used.
- Our own, read only: the shape of (stage, build, prompts, clips) and the two-tone horn of without the garage.
- Made here: the drive-through layer `web/src/real/layers/drivethru.js` (lane paint, the VAN NESS COFFEE menu board and entry sign, a speaker post, the order screen, the pick-up window kiosk, the EXIT LANE. KEEP RIGHT sign; drawn in code, no model, no random draw), the made-up brand and menu, `horn_long.wav` and `horn_short.wav` (numpy, ours), and the places on Willow Street and Franklin Street.

## Charging T5 and school pick-up T7, in three mixed cues 

- Kokoro-82M (hexgrad, Apache-2.0), kokoro-onnx (thewh1teagle, MIT) and CMUdict (Carnegie Mellon University, BSD-style), through `scripts/speak.py`, for `web/assets/sounds/charging/radio_bay_mall_ad.wav` (af_bella, a car radio's band with numpy) and `web/assets/sounds/school/staff_far_cone.wav` (af_heart); details in each folder's provenance.json.
| **hexgrad**, Kokoro-82M; **thewh1teagle**, kokoro-onnx | the speed and lights tasks' radio clips and voice note (`web/assets/sounds/roadwork_radio/`, `web/assets/sounds/lights_radio/`, 11 clips, each in its `provenance.json`), said once on the CPU with `scripts/speak.py` | Apache-2.0 (weights, voices), MIT (the ONNX export) | https://huggingface.co/hexgrad/Kokoro-82M, https://github.com/thewh1teagle/kokoro-onnx |
- OpenStreetMap contributors (ODbL), read from the Geofabrik extract of on the EVgo charging station at 1001 Harrison Street (way 1419070859, its outline) and its customers' driveway (way 785748994); Telescope Coffee (node 12008496242, amenity=cafe, the nearest cafe to it); the Edwin and Anita Lee Newcomer School (way 162056247, its footprint's Clay Street face); and Harrison, 6th, Clay and Kearny Streets as the car's network has them.
- Our own, read only: the car park of `src/cardrive/park.py` and `web/src/car/lot.js` (its generic spec, laid on the EVgo strip), the people layer's still people and their seeded looks, with the child look `web/src/life/look.js` already had (copied from NYC World; the VRoid crowd figures credited above), the boards layer, and the shape of (stage, board, build, make_clips, imported).
- Made here: the charger posts and their screens (`web/src/real/layers/chargers.js`), the cones, grade signs and red BUS ONLY lane paint (`web/src/real/layers/school.js`), the battery state on the car's screens (`web/src/real/layers/car.js` battery), the left kerb park on a one way street (`web/src/car/drive.js` setParkLeft, after California Vehicle Code 22502(e)), the TESLA ONLY board and its two stalls (made up: no Tesla station is beside this one, no logo is drawn), and where the children stand. The words on the charger screens and the bus lane on Clay Street are made up for the tasks.

## The skill board and gallery 

| Whose | What we took | Licence | Link |
|---|---|---|---|
| **NYC World** (our own sister world) | its self-filling skill board and gallery, copied from its working tree of and adapted for a car: the server (), the 2 pages (), the tests (), and the shape of (each file names its source). The guards and the numbers are California's own. Nothing is imported from NYC World | ours | `../nycworld` |
| **Space Grotesk** (Florian Karsten), **Inter** (Rasmus Andersson) and **IBM Plex Mono** (IBM) | the 3 type families the exported copies of the 2 pages ask Google Fonts for (the local pages name them and fall back to the system's fonts) | SIL Open Font License 1.1 | https://fonts.google.com |

## Five practices borrowed from Pedestrian world, and the driver's own view 

| Whose | What we took | Licence | Link |
|---|---|---|---|
| **Pedestrian world** (our own sister world, read only; its rules from NYC World) | ideas only, written again here, nothing imported: the walker's `echo_of` rule (`src/call/walker_rules.py`) for `said_gate.filter_line`; the audit after each call with named flags (`scripts/audit_call.py`); the state, action and language families and the language ladder with frozen claims (`docs/EVAL_PROTOCOL.md`, `src/call/protocol.py`); the harness fingerprint and batch lock (`src/harness_version.py`); difficulty read from measured pass rates (`docs/TASK_FAMILIES.md`) | ours | `../pedestrianworld` |
| **The Duplex World-Omni harness** (our own) | `tau2.scoring.nl_judge`, the cached language judge, called for a useful cue's raise only after its words missed | ours | `../../harness` |
| **CAR-bench** (Kirmayr et al., BMW Group Research and University of Augsburg, 2026) and **tau-bench** (Yao et al., Sierra, 2024) | the idea of reporting Pass^k (all k runs pass) beside Pass@k (any passes), in `scripts/tally.py` | paper (idea only) | https://arxiv.org/abs/2601.22027, https://arxiv.org/abs/2406.12045 |
| **ToolSandbox** (Lu et al., Apple, 2024) and **tau2-bench** (Barres et al., Sierra, 2025) | the finding that a model user slips into the assistant's role and that a knowledge boundary in its prompt helps, behind the driver's new rule in `prompts/person/*.md` | paper (idea only) | https://arxiv.org/abs/2408.04682, https://arxiv.org/abs/2506.07982 |
| **MASEval** (documentation) | keeping infrastructure failures out of the score and rerunning only those, as the ledger's `counts` column does | paper/docs (idea only) | https://maseval.readthedocs.io/en/stable/guides/exception-handling/ |
