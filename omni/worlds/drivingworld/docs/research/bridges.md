# The Bay Area's bridges: the published figures

**In plain words.** Every height, length and count the 3D city's real bridges are built to, each with where it was
published. The Bay Bridge's west half is two 1936 suspension bridges set nose to nose on a concrete island in the
channel; then a tunnel through Yerba Buena Island; then the 2013 east span, one white tower holding a single cable
looped like a sling under its west end, and a concrete viaduct (the skyway) sloping down to Oakland. The San
Mateo-Hayward and Dumbarton bridges are long low causeways that climb into a steel hump over their shipping channels.
The old drawbridges of China Basin, Islais Creek and the Oakland estuary, and a handful of old concrete arches, are
built as they stand, their leaves shut.

**Say it out loud:** "Every bridge in the 3D Bay Area is built to its published measurements, and this page says
where each number came from."

Gathered by reading public sources on the web (facts only: no text, drawings or photos copied; never
Google, Apple or Street View). Read by `src/city3d/facts.py`: each row whose first cell is an id in backticks is one
figure; the build takes its `use` value (metres, a count, a colour, a coordinate) and the tests take their expected
values from it. Where two sources disagree the row says which is used and why. A figure no source gives, but the
build needs, is marked **ours** in its note.

## Datums: the water and the heights

The 3D city's heights are metres over NAVD88 (USGS 3DEP), where the bay reads 0 m. Navigation clearances (U.S.
Coast Pilot 7, NOAA's charts) are over mean high water (MHW); the 1930s Bay Bridge reports give elevations over mean
lower low water (MLLW). NOAA's tide stations give both over NAVD88 (CO-OPS datums, epoch 1983-2001,
`https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/<id>/datums.json?units=metric`, read):

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `tide.mhw_sf` | mean high water over NAVD88, San Francisco (station 9414290) | 3.416 - 1.804 | m | 1.612 | [NOAA CO-OPS, station 9414290 datums](https://tidesandcurrents.noaa.gov/datums.html?id=9414290) | NOAA via the Bay Bridge research: MHW 5.23 ft over MLLW | the Bay Bridge, China Basin and Islais Creek |
| `tide.mllw_sf` | mean lower low water over NAVD88, San Francisco | 1.822 - 1.804 | m | 0.018 | NOAA CO-OPS 9414290 | | the 1930s reports' datum is this much over the 3D city's |
| `tide.mhw_alameda` | mean high water over NAVD88, Alameda (station 9414750) | 2.838 - 1.086 | m | 1.752 | [NOAA CO-OPS, station 9414750 datums](https://tidesandcurrents.noaa.gov/datums.html?id=9414750) | | the Oakland estuary and Bay Farm Island bridges |
| `tide.mhw_redwood` | mean high water over NAVD88, Redwood City (station 9414523) | 4.361 - 2.414 | m | 1.947 | [NOAA CO-OPS, station 9414523 datums](https://tidesandcurrents.noaa.gov/datums.html?id=9414523) | | |
| `tide.mhw_smh` | mean high water over NAVD88 at the San Mateo-Hayward Bridge | between Alameda and Redwood City | m | 1.85 | derived from `tide.mhw_alameda` and `tide.mhw_redwood` | | ours: the mean of the two nearest stations with NAVD88 (the San Mateo Bridge station 9414458 publishes none) |
| `tide.mhw_dum` | mean high water over NAVD88 at the Dumbarton Bridge | Redwood City's | m | 1.947 | `tide.mhw_redwood` | | ours: the nearest station with NAVD88 (station 9414509 at the bridge publishes none) |

## Which bridges, and why

Every bridge of the region that is a landmark or on a public register and that the frozen map (`map2d`) has.
Caltrans' historical significance categories: 1 listed on the National Register of Historic Places, 2 eligible, 5
not eligible ([Caltrans, Historical Significance, Local Agency Bridges, March 2019](https://dot.ca.gov/-/media/dot-media/programs/maintenance/documents/f0009165-hs-local-a11y.pdf);
its [map service](https://geodata.dot.ca.gov/arcgis/rest/services/CHhqenvi/DEA_Bridge_Historical_Significance/FeatureServer),
data of 8 May 2020, for the state's own bridges).

| bridge | why it is in | in the map as | built as |
|---|---|---|---|
| San Francisco-Oakland Bay Bridge, west spans (1936) | Caltrans category 2; [HAER CA-32](https://tile.loc.gov/storage-services/master/pnp/habshaer/ca/ca1300/ca1352/data/ca1352data.pdf); [National Register nomination 00000525 (2001)](https://npgallery.nps.gov/NRHP/GetAsset/NRHP/00000525_text) | I-80's upper (westbound) and lower (eastbound) decks | stage 2 |
| Yerba Buena Island tunnel and viaducts | the same record; the island's transition structure is 2013 to 2016 | I-80's tunnel and the island's ramps | stage 2 |
| Bay Bridge east span: self-anchored suspension span and skyway (2013) | the region's landmark crossing | I-80's two side-by-side decks | stage 2 |
| San Mateo-Hayward Bridge (1967, widened 2002) | the longest bridge in the region; Caltrans lists it (category 5) | State Route 92's two directions | stage 3 |
| Dumbarton Bridge (1982) | one of the bay's three crossings | State Route 84's two directions | stage 3 |
| Dumbarton rail bridge (1910) | stands, derelict, its swing span fixed open | not in the map (no rail line there) | not built |
| Lefty O'Doul (Third Street) Bridge (1933), Strauss heel-trunnion bascule | San Francisco Landmark No. 194 ([ordinance 322-89](https://sfplanninggis.org/docs/landmarks_and_districts/LM194.pdf)); Caltrans category 2 (34C0025) | Third Street over Mission Creek | stage 4 |
| Fourth Street (Peter R. Maloney) Bridge (1917), Strauss overhead-counterweight bascule | Caltrans category 2 (34C0027), eligible 1985 ([Federal Register 03-6641](https://www.federalregister.gov/d/03-6641)); the state's oldest working bascule | Fourth Street over Mission Creek | stage 4 |
| Third Street Bridge over Islais Creek (Levon Hagop Nishkian Bridge, 1950), two-leaf bascule | Caltrans category 2 (34C0024), eligible 2005 | Third Street over Islais Creek | stage 4 |
| Park Street Bridge (1935), two-leaf bascule | Caltrans category 2 (33C0027), eligible 1999 | Park Street over the Tidal Canal | stage 4 |
| High Street Bridge (1939), two-leaf bascule | Caltrans category 2 (33C0026), eligible 1999 | High Street over the Tidal Canal | stage 4 |
| Fruitvale Avenue (Miller-Sweeney) Bridge (1973), single-leaf bascule | Caltrans category 2 (33C0147) | Fruitvale Avenue over the Tidal Canal | stage 4 |
| Bay Farm Island Bridge (1953), single-leaf bascule | a working drawbridge on State Route 61; Caltrans category 5 (not historic), built for completeness | Otis Drive over San Leandro Bay's channel | stage 4 |
| Leimert Bridge (1926), open-spandrel concrete arch | Oakland Landmark (1980, [city page](https://web.archive.org/web/20250512142750/https://www.oaklandca.gov/projects/leimert-bridge-seismic-retrofit)); Caltrans category 2 (33C0215) | Leimert Boulevard over Sausal Creek | stage 4 |
| Alvord Lake Bridge (1889), the first reinforced concrete bridge in the United States | [HAER CA-33](https://tile.loc.gov/storage-services/master/pnp/habshaer/ca/ca0900/ca0929/data/ca0929data.pdf); contributing to the [Golden Gate Park National Register district (04001137)](https://npgallery.nps.gov/pdfhost/docs/NRHP/Text/04001137.pdf); ASCE landmark 1969 | Kezar Drive over a footpath | stage 4 |
| Crystal Springs Road over San Mateo Creek (1901), concrete arch | Caltrans category 2 (35C0042) | Crystal Springs Road, Hillsborough | stage 4 |
| Mountain Home Road over Bear Creek (1900), concrete arch | Caltrans category 2 (35C0122) | Mountain Home Road, Woodside | stage 4 |
| Kings Mountain Road over West Union Creek (1905), concrete arch | Caltrans category 2 (35C0123) | Kings Mountain Road, Woodside | stage 4 |

Left out: the Fruitvale Avenue railroad lift bridge (1951, Army Corps of Engineers; the map has no rail line on it);
Stow Lake's Roman and Rustic bridges (footpaths, not in the map); Penitencia Creek Road (37C0237) and State Route 9
over Saratoga Creek (37 0074), category 2 arches the map does not mark as bridges; Half Moon Bay's Main Street arch
(category 1, outside the region, west of the ridge); the Golden Gate Bridge (outside the region, the spec). The
other category 1 and 2 bridges of the four counties are girder, slab or truss bridges and underpasses with nothing
distinctive above the road, so they stand in the 3D city as C04 drew them, decks at their map heights: in the region,
the Presidio's Doyle Drive approaches and underpasses (State Route 1 at John F. Kennedy Drive and Kobbe Avenue, the
toll plaza underpass), the Lincoln Way separation and Point Lobos Avenue's bridge (San Francisco), the Hegenberger Road overhead (Oakland), Grove Way
over San Lorenzo Creek (Hayward), State Route 84 over Alameda Creek (Fremont) and the San Jose underpass (category 1,
a railroad structure); outside it, the Niles Canyon underpasses (Rosewarne's and Farwell), the two Pescadero Creek
bridges and Frazier Lake Road (the coast and the hills). The Bay Bridge's own Yerba Buena
viaducts and I-80's lower deck approach (category 2) are part of the Bay Bridge's build above.

## Where the towers and piers stand

The frozen map keeps no OSM tower, pier or support features for these bridges. So each bridge's towers and piers
stand where its **published span lengths** put them along its deck's line (the map's road, or the midline of its two
directions), measured from **one reference point**, a published coordinate projected onto that line: NOAA's
electronic navigational charts (ENC, public domain) for the Bay Bridge's centre anchorage and the east span's tower,
and for the San Mateo-Hayward and Dumbarton channels. The other charted piers check the placing (the tests and the
spec's notes say by how much).

## The San Francisco-Oakland Bay Bridge: the west spans (1936)

Two suspension bridges end to end, each with a 2,310 ft main span between two towers and 1,160 ft side spans, joined
at the centre anchorage (pier W4). Pier W1 is the land transition pier on the San Francisco shore (a cable saddle,
the suspended deck's west end), W2 and W3 the first bridge's towers, W5 and W6 the second's; the cables anchor in the
San Francisco anchorage on Rincon Hill, in W4 and in Yerba Buena Island. The side spans next to W4 are measured from
the towers to W4's faces (NOAA's charted piers are 380 m apart there, 1,160 ft plus half of W4's 197 ft). The
upper deck carries five lanes westbound to San Francisco, the lower five eastbound (one-way since 1963).

The deck's height: the Coast Pilot gives the clearance under the steel at each pier and mid span (below); the 1935
progress report gives the roadways' elevations at the anchorages and W4. At W4 the lower roadway (+234 ft MLLW) is
8.77 ft over the clearance there (220 ft over MHW, 225.23 ft over MLLW), and the upper roadway (+260 ft) 26 ft over
the lower: so at each charted point the lower roadway is MHW + the clearance + 2.67 m, the upper 7.92 m higher,
straight grades between the points. Checked: from the San Francisco anchorage (+155 ft) to W2 that is a 3 percent
grade, as Mensch writes.

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `bb.w.main_span` | main spans (W2-W3, W5-W6) | 2,310 | ft | 704.09 | [HAER CA-32, written data, p. 15](https://tile.loc.gov/storage-services/master/pnp/habshaer/ca/ca1300/ca1352/data/ca1352data.pdf) | [Annual Progress Report 1934, ch. II](https://archive.org/details/annualprogressre1934unse) | agree; NOAA's charted piers 720 m and 701 m apart |
| `bb.w.side_span` | side spans (W1-W2, W3-W4, W4-W5, W6-Yerba Buena) | 1,160 | ft | 353.57 | HAER CA-32, p. 15 | Annual Progress Report 1934 | agree; next to W4, to W4's face |
| `bb.w.w4_length` | centre anchorage W4 along the bridge (its caisson) | 197 | ft | 60.05 | Annual Progress Report 1934 | [California Highways and Public Works 1934-36](https://archive.org/details/californiahighwa193436calirich): 197 ft long, 92 ft wide | agree |
| `bb.w.w4_width` | W4 across the bridge, above +25 ft | 86 | ft | 26.21 | Annual Progress Report 1934 (192 by 86 ft) | | |
| `bb.w.w4_top` | top of W4 | +281 ft 9 in MLLW | ft | 85.90 | Annual Progress Report 1934 | HAER: nearly 300 ft above the water | over NAVD88 (MLLW + 0.018 m) |
| `bb.w.sf_setback` | the San Francisco anchorage back from W1 | 865 | ft | 263.65 | [E. C. Mensch, SFOBB: a technical description, 1936, p. 9](https://archive.org/details/sanfranciscooakl00mens) | derived from HAER's UTM points | agree within 15 ft |
| `bb.w.sf_anchorage_length` | the San Francisco anchorage block, along | 184.5 | ft | 56.24 | Annual Progress Report 1935 | | one source |
| `bb.w.sf_anchorage_width` | the same, across | 108 | ft | 32.92 | Annual Progress Report 1935 | | |
| `bb.w.sf_anchorage_height` | the same, over the street | 148 | ft | 45.11 | Annual Progress Report 1935 | | |
| `bb.w.towers` | towers | 4 | count | 4 | HAER CA-32 | Annual Progress Report 1935 | W2, W3, W5, W6 |
| `bb.w.saddle_outer` | top of the saddles, W2 and W6 | +460 | ft MLLW | 140.23 | Annual Progress Report 1935, tower table | HAER: 458 ft tall | the cables' high points |
| `bb.w.saddle_inner` | top of the saddles, W3 and W5 | +504 | ft MLLW | 153.64 | Annual Progress Report 1935 | HAER: 502 ft tall | |
| `bb.w.top_outer` | overall height of W2 and W6, with ornament and beacon, over the water | 474.35 | ft | 144.60 | California Highways and Public Works 1934-36 | Mensch p. 9 | the towers' tops; over low water |
| `bb.w.top_inner` | overall height of W3 and W5, with ornament and beacon | 519 | ft | 158.21 | Mensch p. 9 | Caltrans Key Facts, 519 ft ([baybridgeinfo.org, archived](https://web.archive.org/web/2016/http://baybridgeinfo.org/)) | Caltrans' Facts at a Glance and Wikipedia say 526 ft, which no other source reconciles: not used |
| `bb.w.base_plate` | the towers' base plates (top of their piers) | +40 | ft MLLW | 12.21 | HAER CA-32, p. 19 | Annual Progress Report 1934 (tower piers built to +40 ft) | agree |
| `bb.w.leg_gap_base` | the legs, centre to centre at the base | 85 | ft | 25.91 | Mensch p. 21 | HAER: about 83 ft | the legs lean in (battered), Mensch's used |
| `bb.w.leg_gap_top` | the legs, centre to centre at the cables | 66 | ft | 20.12 | Mensch p. 21 | Annual Progress Report 1936 (66 ft at the tower tops) | agree |
| `bb.w.leg_across` | a leg's size at the base, across the bridge | 24 | ft | 7.32 | Mensch (24 by 37 ft) | HAER: about 30 by 20 ft | Mensch's used; which side is across is ours |
| `bb.w.leg_along` | a leg's size at the base, along the bridge | 37 | ft | 11.28 | Mensch | | |
| `bb.w.panels_below` | X-braced panels between the bottom strut and the deck strut | 2 | count | 2 | HAER CA-32, p. 19-20 | HAER, design history (two diagonal panels below the deck, three above) | |
| `bb.w.panels_above` | X-braced panels above the deck strut, under the top strut | 3 | count | 3 | HAER CA-32, p. 19-20 | | |
| `bb.w.clear_w2` | vertical clearance at W2 (Coast Pilot pier A), over MHW | 174 | ft | 53.04 | [U.S. Coast Pilot 7, ch. 7, table 206, ed. 11 Oct 2026](https://nauticalcharts.noaa.gov/publications/coast-pilot/files/cp7/CPB7_C07_WEB.pdf) | [NOAA ENC Direct](https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_harbour/MapServer), cells US5OAKEH and US5OAKFH | agree |
| `bb.w.clear_mid_w2w3` | the same, mid span W2-W3 | 204 | ft | 62.18 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_w3` | the same, at W3 | 217 | ft | 66.14 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_mid_w3w4` | the same, mid span W3-W4 | 220 | ft | 67.06 | Coast Pilot 7 | NOAA ENC | the 220 ft of the infoboxes is here, not at the main spans' middles |
| `bb.w.clear_w4` | the same, at W4 | 220 | ft | 67.06 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_mid_w4w5` | the same, mid span W4-W5 | 220 | ft | 67.06 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_w5` | the same, at W5 | 218 | ft | 66.45 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_mid_w5w6` | the same, mid span W5-W6 | 204 | ft | 62.18 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.clear_w6` | the same, at W6 | 175 | ft | 53.34 | Coast Pilot 7 | NOAA ENC | |
| `bb.w.lower_over_steel` | the lower roadway over the steel's underside | 234 - 225.23 | ft | 2.673 | derived: W4's lower roadway (+234 ft MLLW, Annual Progress Report 1935, p. 13) less its clearance (220 ft over MHW, 5.23 ft over MLLW) | | derived |
| `bb.w.deck_gap` | the upper roadway over the lower | 260 - 234 | ft | 7.92 | derived: W4's roadways, Annual Progress Report 1935 | Mensch p. 51: 20 ft clear between the decks | derived; C04's estimate was 9.5 m; also used in the tunnel (ours: no separation is published there) |
| `bb.w.upper_sf` | the upper roadway at the San Francisco anchorage | +155 | ft MLLW | 47.26 | Annual Progress Report 1935, p. 27 | Mensch: a 3 percent grade on the approaches | one source; the check above |
| `bb.w.upper_w4` | the upper roadway at W4 | +260 | ft MLLW | 79.27 | Annual Progress Report 1935, p. 27 | | |
| `bb.w.upper_ybi` | the upper roadway at the Yerba Buena anchorage | +175 | ft MLLW | 53.36 | Annual Progress Report 1935, p. 27 | | |
| `bb.w.cables` | main cables, each bridge | 2 | count | 2 | Annual Progress Report 1936 | HAER | |
| `bb.w.cable_d` | cable diameter, compacted | 28.75 to 28.84 | in | 0.73 | Annual Progress Report 1936, p. 17 (28.84 in) | Mensch (28 3/4 in); Caltrans Facts at a Glance (28.75 in) | HAER's 26 in is an outlier |
| `bb.w.cable_wires` | wires a cable (37 strands of 472) | 17,464 | count | 17464 | Annual Progress Report 1936 | Mensch; Caltrans | |
| `bb.w.sag` | main span sag | 231 | ft | 70.41 | Mensch p. 10 | derived check: the saddles' mean (482 ft) less the deck's (about 244 ft) leaves about 240 ft | one direct source; sag ratio about 1 to 10 |
| `bb.w.cable_spacing` | cables, centre to centre across | 66 | ft | 20.12 | Mensch p. 51 | Annual Progress Report 1936 | agree |
| `bb.w.suspender_spacing` | suspenders at each truss panel point | 30 | ft | 9.14 | Mensch p. 10 | Annual Progress Report 1936 (30 ft panels) | agree |
| `bb.w.cable_bands` | cable bands with suspenders, in all | 612 | count | 612 | HAER CA-32, p. 22 | derived: about 608 at 30 ft | each four 2.25 in rope legs |
| `bb.w.ybi_tunnels` | the Yerba Buena anchorage's two anchorage tunnels, each | 170 | ft | 51.8 | HAER CA-32, p. 21 | Annual Progress Report 1935 | the cables run into the island through them |
| `bb.w.ybi_slope` | their slope | 37 | deg | 37 | HAER CA-32, p. 21 | | |
| `bb.w.suspender_d` | suspender rope | 2.25 | in | 0.057 | HAER CA-32, p. 22 | California Highways and Public Works 1934-36 | four to a band; drawn as `bb.w.suspender_drawn` |
| `bb.w.suspender_drawn` | a suspender as drawn (its four ropes together) | 0.25 (ours) | m | 0.25 | none found | | ours: wide enough to show from the deck |
| `bb.w.truss_depth` | stiffening truss, chord to chord | 30 | ft | 9.14 | Annual Progress Report 1936, p. 23 | HAER: 35 ft deep (overall) | 30 ft between chords used |
| `bb.w.truss_width` | the trusses, centre to centre | 66 | ft | 20.12 | Annual Progress Report 1936 | HAER: 66 ft wide | agree |
| `bb.w.truss_panel` | the truss's panel (a Warren with verticals) | 30 | ft | 9.14 | Annual Progress Report 1936 | Mensch | |
| `bb.w.upper_width` | the upper roadway, between curbs | 58 | ft | 17.68 | Annual Progress Report 1935 | Mensch p. 51 | |
| `bb.w.lanes` | lanes on each deck | 5 | count | 5 | Caltrans Facts at a Glance | HAER p. 13 | |
| `bb.w.colour` | colour | aluminium (silver-grey) top coat | | #a7acaf | Mensch p. 51 (red lead, then aluminium) | HAER (silver, a compromise) | no paint number or hex is published: the grey ours |
| `bb.w.w4_lat` | W4, NOAA ENC pier C, latitude (WGS84) | 37.79821 | deg | 37.79821 | NOAA ENC Direct, layer 149 (pier footprint's centre) | HAER CA-32 UTM point, within 12 m after the datum shift | the reference point of the west spans |
| `bb.w.w4_lon` | the same, longitude | -122.37785 | deg | -122.37785 | NOAA ENC | | |
| `bb.w.w2_lat` | W2 (ENC pier A), latitude | 37.79063 | deg | 37.79063 | NOAA ENC | | a check only (footprints with their fenders: about 15 m) |
| `bb.w.w2_lon` | the same, longitude | -122.38591 | deg | -122.38591 | NOAA ENC | | |
| `bb.w.w3_lat` | W3 (ENC pier B), latitude | 37.79560 | deg | 37.79560 | NOAA ENC | | a check |
| `bb.w.w3_lon` | the same, longitude | -122.38064 | deg | -122.38064 | NOAA ENC | | |
| `bb.w.w5_lat` | W5 (ENC pier D), latitude | 37.80082 | deg | 37.80082 | NOAA ENC | | a check |
| `bb.w.w5_lon` | the same, longitude | -122.37506 | deg | -122.37506 | NOAA ENC | | |
| `bb.w.w6_lat` | W6 (ENC pier E), latitude | 37.80562 | deg | 37.80562 | NOAA ENC | | a check |
| `bb.w.w6_lon` | the same, longitude | -122.36987 | deg | -122.36987 | NOAA ENC | | |

## The Yerba Buena Island tunnel and its viaducts

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `ybi.tunnel_length` | the tunnel's length | 540 | ft | 164.6 | Mensch p. 53 | Annual Progress Report 1934; HAER p. 23 | agree; the map's tunnel lines are 170 and 176 m (their portals) |
| `ybi.tunnel_width` | its width, outside the bore | 76 | ft | 23.16 | Caltrans Key Facts (archived) | Mensch p. 53 | agree |
| `ybi.tunnel_height` | its height | 58 | ft | 17.68 | Caltrans Key Facts | Mensch p. 53 | agree |
| `ybi.tunnel_rise` | its arch: rise on vertical walls | 21 | ft | 6.40 | HAER p. 23 (a segmental arch of 21 ft rise on walls 35 ft high) | | |
| `ybi.tunnel_walls` | its walls | 35 | ft | 10.67 | HAER p. 23 | | |
| `ybi.decks` | its decks | upper westbound on a frame, lower eastbound a slab on the ground | | | HAER p. 23, 31 | | the separation is not published: `bb.w.deck_gap` used |
| `ybi.transition` | the Yerba Buena Island transition structure (2013 to 2016), the tunnel to the east span | 461 | m | 461 | [Maroney, Caltrans, SMIP12 (2012)](https://www.conservation.ca.gov/cgs/documents/program-smi/seminar/smip12/P9_Paper_Maroney.pdf) | [Maroney et al., SMIP04 (2004)](https://www.conservation.ca.gov/cgs/documents/program-smi/seminar/smip04/Paper7_Maroney.pdf): about 467 m | concrete boxes on single columns; turns the side-by-side decks into stacked ones |

## The Bay Bridge's east span: the self-anchored suspension span (2013)

Piers west to east: W2 (on Yerba Buena Island), the 180 m back span, the tower T1, the 385 m main span (east of the
tower), E2, and a 49 m cantilever to the skyway's hinge. One cable, anchored in the east end of the deck, runs over
the tower, loops round the west end at W2 and comes back over the tower to the east end. The suspenders splay out to
the outside of the two decks, 72 m apart across the bridge.

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `bb.e.back_span` | back span W2-T1 | 180 | m | 180 | [Nader and Maroney, STRUCTURE, Oct 2007 (archived)](https://web.archive.org/web/20240708003347id_/http://www.structuremag.org/wp-content/uploads/2014/09/F-SFOB-NaderMaroney-Oct071.pdf) | Maroney 2004 and 2012 | agree |
| `bb.e.main_span` | main span T1-E2 | 385 | m | 385 | STRUCTURE 2007 | Maroney 2004 and 2012; T.Y. Lin International (1,263 ft) | agree |
| `bb.e.length` | the span's length, end to end | 2,047 | ft | 623.9 | T.Y. Lin International, project page (archived) | Caltrans press release 14pr095 (archived); Maroney 2012: 623 m | |
| `bb.e.cantilever` | the cantilever past E2 to the skyway | 49 | m | 49 | STRUCTURE 2007 | [Dowdell et al., 11CCEE](https://www.eng.buffalo.edu/~bruneau/11CCEE%20Dowdell%20et%20al.pdf): about 50 m | agree |
| `bb.e.tower_height` | the tower's height | 525 | ft | 160 | Caltrans tower fact sheets (baybridgeinfo.org, archived) | STRUCTURE 2007; Maroney 2004 | agree; over the water |
| `bb.e.tower_form` | the tower | four tapered pentagonal steel shafts joined by shear-link beams | | | STRUCTURE 2007 | Caltrans topping-off fact sheet | the deck does not touch it |
| `bb.e.saddle_top` | the cable's apex at the saddle | about 509 | ft | 155.1 | derived: the grillage to 495 ft and the saddle 13.7 ft tall (Caltrans fact sheets) | | derived |
| `bb.e.cable_d` | the one main cable's diameter | 0.78 | m | 0.78 | STRUCTURE 2007 | Caltrans fact sheets: 2.6 ft | agree |
| `bb.e.cable_wires` | its wires (137 strands of 127) | 17,399 | count | 17399 | Caltrans first-cable fact sheet | [SAS Design Criteria 2002](https://files.mtc.ca.gov/A354_report/A354/Appendix_H_Other_Documents/H11%20-%20SAS%20Design%20Criteria.pdf) | |
| `bb.e.suspender_spacing` | suspenders along the bridge | 10 | m | 10 | STRUCTURE 2007 | | |
| `bb.e.suspender_across` | suspenders across the bridge, apart (on the decks' outer edges) | 72 | m | 72 | STRUCTURE 2007 | | |
| `bb.e.no_suspenders` | the main span's east end without suspenders | 35 | m | 35 | STRUCTURE 2007 | | |
| `bb.e.bands` | cable bands (two suspenders each) | 100 | count | 100 | [Bay Crossings, Nov 2012](https://www.baycrossings.com/bridge-update-november-2012/) | [MTC news, 16 Aug 2012](https://mtc.ca.gov/node/1041): 200 suspender cables | Caltrans' 2012 sheet says 114: the two agreeing used |
| `bb.e.deck_box` | each deck, a box girder with a 25 m deck of five lanes | 25 | m | 25 | Maroney 2004 | STRUCTURE 2007 | |
| `bb.e.box_depth` | the boxes' depth (their crossbeams' depth) | 5.5 | m | 5.5 | Maroney 2004 (crossbeams 10 m wide, 5.5 m deep, every 30 m) | | the boxes' own depth is not published: the crossbeams' used |
| `bb.e.crossbeam_spacing` | the crossbeams between the boxes, apart | 30 | m | 30 | Maroney 2004 | | |
| `bb.e.crossbeam_width` | a crossbeam's width along the bridge | 10 | m | 10 | Maroney 2004 | | |
| `bb.e.width` | the whole deck, out to out | 258.33 | ft | 78.74 | Caltrans press release 14pr095 | [MTC Fast Facts](https://files.mtc.ca.gov/library/pub/non/47654_26.pdf) | agree |
| `bb.e.path` | the bike and foot path, on the eastbound deck's south side | 15.5 | ft | 4.72 | Caltrans bike path page (archived) | STRUCTURE 2007: 4.5 m | the as-built figure used |
| `bb.e.clear_main` | navigation clearance, the main span (Coast Pilot G-H, T1-E2), over MHW | 136 | ft | 41.45 | Coast Pilot 7, ch. 7 | NOAA ENC (VERCLR 41.4 m) | agree; taken at the main span's middle |
| `bb.e.t1_lat` | T1, NOAA ENC "Pylon/Tower G", latitude | 37.81536 | deg | 37.81536 | NOAA ENC Direct, layer 149 | | the reference point of the east span |
| `bb.e.t1_lon` | the same, longitude | -122.35843 | deg | -122.35843 | NOAA ENC | | |
| `bb.e.e2_lat` | E2 (ENC pier H), latitude | 37.81728 | deg | 37.81728 | NOAA ENC | | a check |
| `bb.e.e2_lon` | the same, longitude | -122.35494 | deg | -122.35494 | NOAA ENC | | |
| `bb.e.colour` | colour | "Bay Bridge White" | | #eeede6 | MTC Fast Facts | Bay Crossings (brilliant white) | no paint number or hex is published: the white ours |
| `bb.e.sag` | the cable's sag in the main span, under its chord | not published | | 38.5 | none found | | ours: a tenth of the main span; the back span's from the same tension (sag goes with the span squared) |
| `bb.e.tower_across` | the tower's legs, apart across the bridge | not published | | 14 | none found | | ours: the tower stands in the gap between the decks (78.74 m less two 27 m decks leaves about 24 m) |
| `bb.e.tower_along` | the tower's legs, apart along the bridge | not published | | 11 | none found | | ours |

## The skyway, and the touchdown in Oakland

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `bb.s.length` | the skyway's length | 2,085 | m | 2085 | Maroney 2012 | [ASBI](https://asbi-assoc.org/project/san-francisco-oakland-bay-bridge-new-east-span-skyway-san-francisco-and-oakland-california/): 6,900 ft; [Bridge Design and Engineering](https://www.bridgeweb.com/Skyway-to-heaven/501): 2.1 km | Maroney's used |
| `bb.s.spans` | spans a deck | 14 | count | 14 | Bridge Design and Engineering | Flatiron (archived): 28 piers in all | |
| `bb.s.span` | the typical span | 160 | m | 160 | Bridge Design and Engineering | T.Y. Lin (524 ft); ASBI (525 ft) | agree; the range 120 to 160 m, so the 14 are evened over the length (derived) |
| `bb.s.depth_mid` | the girders' depth at mid span | 5.5 | m | 5.5 | Maroney 2004 | | |
| `bb.s.depth_pier` | the girders' depth at the piers | 9 | m | 9 | Maroney 2004 | | |
| `bb.s.width` | each girder's width | 90 | ft | 27.43 | Caltrans skyway fact sheet (archived) | Flatiron; ASBI | agree |
| `bb.s.clear_hi` | clearance over MHW, span H-I (the first past E2) | 125 | ft | 38.10 | Coast Pilot 7 | NOAA ENC | |
| `bb.s.clear_ij` | the same, span I-J | 118 | ft | 35.97 | Coast Pilot 7 | NOAA ENC | |
| `bb.s.grade` | the skyway's grade | 2 | percent | 0.02 | ASBI (a steady 2 percent) | | east of span I-J, down to Oakland |
| `bb.s.touchdown` | the Oakland touchdown | 330 | m | 330 | Maroney 2012 | Maroney 2004 | |
| `bb.s.colour` | colour | unpainted precast concrete | | #bcb8ae | Caltrans skyway fact sheet | | the grey ours |
| `bb.length` | the whole bridge with its approaches | 8.4 | mi | 13518 | Caltrans Key Facts | MTC Fast Facts | |
| `bb.east_length` | the east span in all (transition, span, skyway, touchdown) | 3.5 | km | 3500 | Maroney 2012 | MTC Fast Facts (2.2 mi) | 461 + 623 + 2,085 + 330 = 3,499 m |

## The San Mateo-Hayward Bridge (State Route 92)

**In plain words.** A seven-mile low concrete causeway across the South Bay that climbs, near its San Mateo (west) end,
into a mile and a half of steel box girders over the shipping channel, 135 ft clear over high water.

Caltrans bridge 35 0054. The high-rise is at the west end (Coast Pilot 7, NOAA's charts, PCI Journal 1999 and California
Highways and Public Works 1963 agree; PCI Journal 2005 says the east end, which the others contradict, so it is not
used).

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `smh.length` | total structure length | 36,069 | ft | 10993.8 | [FHWA National Bridge Inventory 2025, California, record 35 0054, item 49](https://www.fhwa.dot.gov/bridge/nbi/2025/delimited/CA25.txt) | [MTC, San Mateo-Hayward Bridge](https://mtc.ca.gov/operations/programs-projects/bridges/san-mateo-hayward-bridge): 1.9 + 5.1 mi = 7.0 mi | abutment to abutment; used |
| `smh.highrise_length` | high-rise length (station 4+23.31 to 97+01.61) | 9,278.3 | ft | 2828.0 | [PCI Journal 1999, Iverson et al., seismic retrofit, fig. 3](https://www.pci.org/PCI_Docs/Publications/PCI%20Journal/1999/Nov-Dec/Precast%20Segmental%20Seismic%20Retrofit%20for%20the%20San%20Mateo%20-%20Hayward%20Bridge.pdf) | MTC: 1.9 mi (3,058 m, with its transitions) | the stations' difference; used |
| `smh.west_approach` | the west concrete approach, 4 spans | 400 | ft | 121.9 | PCI Journal 1999 | | its abutment is a building with shops and offices |
| `smh.main_span` | main (channel) span | 750 | ft | 228.6 | [California Highways and Public Works, Sep-Oct 1964](https://libraryarchives.metro.net/DPGTL/Californiahighways/) | National Bridge Inventory item 48, 228.6 m; STRUCTURE magazine 2015 | all agree |
| `smh.anchor_span` | the span each side of the main span | 375 | ft | 114.3 | California Highways and Public Works 1964 | [STRUCTURE magazine, Oct 2015, Maggenti and Brown](https://www.structuremag.org/article/accelerated-bridge-construction-to-rehabilitate-aging-highway-structures/) | agree |
| `smh.side_spans` | spans next to those, each side | 7 | count | 7 | STRUCTURE magazine 2015 (14 spans of 292 ft) | California Highways and Public Works 1964 | agree |
| `smh.side_span` | their length | 292 | ft | 89.0 | STRUCTURE magazine 2015 | California Highways and Public Works 1964 | agree; these carry the orthotropic deck |
| `smh.outer_span` | the outer high-rise spans (steel with a concrete deck) | 208 published, 184.5 used | ft | 56.24 | California Highways and Public Works 1964 (spans of 292 and 208 ft) | Wikipedia (lead only, citing the San Mateo Times 1965): 9 of 208 ft west, 10 of 186 to 208 ft east | the sources disagree with the published totals: nine 208 ft spans each side break the 37 spans and 9,278.3 ft; used: the high-rise's length less the 17 middle spans, evened over 10 spans each side, 184.5 ft (derived) |
| `smh.spans` | high-rise spans | 37 | count | 37 | PCI Journal 1999, text and fig. 3 | National Bridge Inventory item 45 | agree |
| `smh.clearance` | vertical clearance over the channel, above mean high water | 135 | ft | 41.1 | [U.S. Coast Pilot 7, ch. 7, para. 279, ed. 11 Oct 2026](https://nauticalcharts.noaa.gov/publications/coast-pilot/files/cp7/CPB7_C07_WEB.pdf) | [NOAA ENC Direct](https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_harbour/MapServer) VERCLR 41.1 m; National Bridge Inventory item 39 | all agree; to the girders' underside |
| `smh.horizontal` | horizontal clearance between the fenders | 660 | ft | 201.1 | NOAA ENC HORCLR | National Bridge Inventory item 40: 500 ft (the dredged channel) | the opening used |
| `smh.grade` | grade of the climb either side of the crest | 3 | percent | 0.03 | PCI Journal 1999, fig. 3 | | one source |
| `smh.channel_lat` | the channel span's centre (its racon), latitude | 37 35 01.3 N | deg | 37.58370 | NOAA ENC, "San Mateo-Hayward Bridge Racon M" (WGS84) | Coast Pilot 7 (the racon at mid span) | public domain chart data |
| `smh.channel_lon` | the same, longitude | 122 15 05.9 W | deg | -122.25163 | NOAA ENC | | |
| `smh.west_lat` | the west abutment, latitude | 37 34 24.79 N | deg | 37.57355 | National Bridge Inventory items 16, 17 | NOAA ENC (the bridge's west end within 25 m) | |
| `smh.west_lon` | the west abutment, longitude | 122 15 44.45 W | deg | -122.26235 | National Bridge Inventory | | |
| `smh.girders` | high-rise girders | twin welded steel box girders, an orthotropic steel deck in the middle, a lightweight concrete deck on the boxes for about half a mile at each end | | | PCI Journal 1999 | STRUCTURE magazine 2015; National Bridge Inventory item 43 | agree |
| `smh.deck_width` | high-rise deck width, out to out | 25.9 | m | 25.9 | National Bridge Inventory item 52 | | curb to curb 22.5 m (item 51) |
| `smh.lanes` | lanes | 3 each way | count | 3 | MTC | National Bridge Inventory: 6 lanes, a barrier median | agree |
| `smh.trestle_span_1967` | the 1967 trestle (now eastbound): span | 30 | ft | 9.14 | California Highways and Public Works, Jan-Feb 1963 | PCI Journal 1999 (standard spans of 30 ft) | agree |
| `smh.trestle_piles_1967` | its piles a bent: two caps of three 24 in hollow prestressed piles, 9 ft apart across | 6 | count | 6 | California Highways and Public Works 1963 | | one source |
| `smh.pile_d_1967` | its piles' diameter | 24 | in | 0.61 | California Highways and Public Works 1963 | | |
| `smh.trestle_width_1967` | its deck width (4 units of 14 ft 7 in) | 58 ft 4 in | ft | 17.78 | California Highways and Public Works 1963 | | |
| `smh.trestle_span_2002` | the 2002 trestle (westbound, north of the 1967 one): typical span | 93.0 | ft | 28.35 | [PCI Journal 2005, Asnaashari, Grafton and Johnnie, table 2](https://www.pci.org/PCI_Docs/Publications/PCI%20Journal/2005/January-February/Precast%20Concrete%20Design-Construction%20of%20San%20Mateo-Hayward%20Bridge%20Widening%20Project.pdf) | the paper's text: about 90 ft | the table used; north from California Highways and Public Works 1963 (the widening provided for on the north side) and right-hand traffic |
| `smh.trestle_piles_2002` | its piles a bent: three 42 in hollow precast prestressed piles | 3 | count | 3 | PCI Journal 2005 | | |
| `smh.pile_d_2002` | its piles' diameter | 42 | in | 1.07 | PCI Journal 2005 | | |
| `smh.trestle_width_2002` | its deck width | 58.5 | ft | 17.83 | PCI Journal 2005, table 2 | the text: 60 ft | the table used |
| `smh.trestle_depth_2002` | its superstructure depth with the cap | 4.5 | ft | 1.37 | PCI Journal 2005 | | |
| `smh.trestle_deck` | the trestles' deck over the water | not published | | 6.0 | none found | | ours: C04's 6 m over the water kept; the climb to the high-rise at the published 3 percent |
| `smh.girder_depth` | the high-rise box girders' depth | not published | | 4.0 | none found | | ours, about a fiftieth of the 750 ft span; the clearance is to the underside, so the deck is this much higher |
| `smh.opened` | opened | 31 Oct 1967; widened 2003 (the westbound trestle opened Nov 2002) | | | MTC (opened 1967, widened 2003) | Caltrans, Mangus, WBES 2009 (31 Oct 1967); PCI Journal 2005 (the new trestle, 2002) | |

## The Dumbarton Bridge (State Route 84, 1982)

**In plain words.** A mile and a half of bridge across the far South Bay, low concrete trestles at both ends rising on
150 ft concrete spans to steel box girders over the channel in the middle, 85 ft clear over high water.

Caltrans bridge 35 0038. Its spans, west to east, from Caltrans' general elevation (Masroor, Quiogue and Mitchell,
WBES 2013): the west trestle 20 of 30 ft, 14 of 150 ft and two short spans (100 and 50 ft, illegible on the drawing),
then the main crossing of 15 spans, 175 + 5 x 200 + 230 + 340 + 230 + 5 x 200 + 175 ft (the slide says 14; its own
dimensions add to 15, as the National Bridge Inventory's item 45), then 13 of 150 ft, one of 50 ft and the east
trestle 20 of 30 ft: 2,850 + 3,150 + 2,600 = 8,600 ft, the published length.

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `dum.length` | total length | 8,600 | ft | 2621.3 | [Caltrans, Masroor et al., Seismic Retrofit of the Dumbarton Toll Bridge, WBES 2013](https://wsdot.wa.gov/eesc/bridge/WBES/2013/Session4/4C_2_Masroor.pdf) | National Bridge Inventory 2025 record 35 0038 item 49: 2,621.3 m; MTC 1.6 mi | agree |
| `dum.west_approach` | the west approach with its trestle | 2,850 | ft | 868.7 | Caltrans 2013 | | |
| `dum.main_length` | the main channel crossing, 15 spans | 3,150 | ft | 960.1 | Caltrans 2013 | National Bridge Inventory item 45: 15 main spans | |
| `dum.east_approach` | the east approach with its trestle | 2,600 | ft | 792.5 | Caltrans 2013 | | the three add to the length |
| `dum.west_short` | the two short spans between the west trestle and the first 150 ft span | 100 + 50 | ft | 45.72 | Caltrans 2013 (the labels illegible) | | derived: the west approach less its trestle and its 14 spans of 150 ft |
| `dum.east_short` | the short span between the east approach's 150 ft spans and its trestle | 50 | ft | 15.24 | Caltrans 2013 | | |
| `dum.trestle_span` | trestle spans, 20 each end | 30 | ft | 9.14 | Caltrans 2013 | [MTC, Toll Bridge Program report Q3 2014](https://files.mtc.ca.gov/library/pub/25171_2014_3.pdf) | concrete slab on 7 square 20 in pile extensions a bent |
| `dum.pile_d` | the trestles' square pile extensions | 20 | in | 0.51 | Caltrans 2013 | | |
| `dum.trestle_piles` | the trestles' pile extensions a bent | 7 | count | 7 | Caltrans 2013 | | |
| `dum.trestle_spans` | trestle spans each end | 20 | count | 20 | Caltrans 2013 | | |
| `dum.approach_span` | approach spans (precast concrete delta girders) | 150 | ft | 45.72 | Caltrans 2013 | MTC 2014 | agree |
| `dum.channel_span` | the channel span | 340 | ft | 103.6 | [MTC, Dumbarton Bridge](https://mtc.ca.gov/operations/programs-projects/bridges/dumbarton-bridge) | National Bridge Inventory item 48: 103.6 m; Caltrans 2013; NOAA ENC channel piers 103.7 m apart | all agree |
| `dum.next_span` | the spans either side of it | 230 | ft | 70.1 | Caltrans 2013 | | then 5 of 200 ft and one of 175 ft each side |
| `dum.mid_span` | the five spans beyond, each side | 200 | ft | 61.0 | Caltrans 2013 | | |
| `dum.end_span` | the main crossing's end spans | 175 | ft | 53.3 | Caltrans 2013 | | |
| `dum.channel_from_west` | the channel's centre from the west end | 4,425 | ft | 1348.7 | derived from Caltrans' spans | NOAA ENC: 1,124 m from the charted structure's west end over the water | derived |
| `dum.clearance` | vertical clearance, above mean high water | 85 | ft | 25.9 | [U.S. Coast Pilot 7, ch. 7, para. 285](https://nauticalcharts.noaa.gov/publications/coast-pilot/files/cp7/CPB7_C07_WEB.pdf) | NOAA ENC VERCLR 25.9 m; National Bridge Inventory item 39; MTC | all agree |
| `dum.horizontal` | horizontal clearance | 221 | ft | 67.3 | NOAA ENC HORCLR | National Bridge Inventory item 40: 200 ft | the opening used |
| `dum.west_lat` | the west end, latitude | 37 29 56.94 N | deg | 37.49915 | National Bridge Inventory items 16, 17 | NOAA ENC (within 35 m) | |
| `dum.west_lon` | the west end, longitude | 122 07 42.18 W | deg | -122.12838 | National Bridge Inventory | | |
| `dum.channel_lat` | the channel's centre, latitude (midway between the channel piers 23 and 24) | 37 30 21.2 N | deg | 37.50589 | NOAA ENC bridge pier areas | | derived from the chart's two piers |
| `dum.channel_lon` | the same, longitude | 122 07 06.4 W | deg | -122.11844 | NOAA ENC | | |
| `dum.girders` | main girders | two steel box girders with a composite concrete deck | | | Caltrans 2013 | MTC; National Bridge Inventory | agree |
| `dum.piers` | piers | two-column V-shaped hollow reinforced concrete bents with a cap beam | | | Caltrans 2013 | MTC | |
| `dum.deck_width` | deck width, out to out | 25.9 | m | 25.9 | National Bridge Inventory item 52 | | roadway 21.3 m; a 2.4 m walkway |
| `dum.path` | the two-way bike and foot path, south side | 8 | ft | 2.44 | [MTC, the Bay Trail's bridges](https://mtc.ca.gov/operations/regional-trails-parks/san-francisco-bay-trail/explore-trail/bridges-bay-trail) | MTC 2014 | agree |
| `dum.lanes` | lanes | 3 each way | count | 3 | MTC | National Bridge Inventory | |
| `dum.trestle_deck` | the trestles' deck over the water | not published | | 6.0 | none found | | ours, as San Mateo's |
| `dum.girder_depth` | the main girders' depth | not published | | 3.0 | none found | | ours, about a thirty-fifth of the 340 ft span |
| `dum.opened` | opened | Oct 1982 | | | MTC | Caltrans 2013 | |
| `dum.rail_bridge` | the 1910 Dumbarton rail bridge | stands, derelict, its 310 ft swing span fixed open | | | Coast Pilot 7, para. 285 (maintained in the open position) | NOAA ENC (railway bridge, permanently open) | not in the frozen map (no rail line there), so not built |

Neither bridge's paint or concrete colour is published (NOAA's charts leave the colour empty): both are drawn in the
colours their materials have, unpainted concrete grey and the steel girders a light grey (ours).

## The historic movable bridges (their leaves shut)

A movable bridge's deck is drawn at mean high water plus its published closed clearance plus its floor's depth under
the road (ours: 1.5 m, no source gives it), except Islais Creek, whose road height is published.

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `mv.floor` | a movable leaf's floor under the road (the clearance is to its underside) | not published | | 1.5 | none found | | ours |
| `lefty.leaf` | Lefty O'Doul Bridge: its leaf (main span) | 143 | ft | 43.59 | [San Francisco Landmark No. 194, case report](https://sfplanninggis.org/docs/landmarks_and_districts/LM194.pdf) | [FHWA National Bridge Inventory 2024](https://www.fhwa.dot.gov/bridge/nbi/2024/delimited/CA24.txt): max span 43.4 m | the landmark report's used |
| `lefty.length` | its total length | 295 | ft | 89.9 | [SF Planning, case 2015-009647COA](https://commissions.sfplanning.org/hpcpackets/2015-009647COA.pdf) | National Bridge Inventory: 89.9 m | agree |
| `lefty.opening` | its clear opening between the fenders | 104 | ft | 31.70 | Landmark No. 194 | National Bridge Inventory: 31.4 m | agree |
| `lefty.clearance` | its clearance shut, over MHW | 3 | ft | 0.91 | [Federal Register 2017-24593](https://www.federalregister.gov/d/2017-24593) | [Federal Register 2018-01556](https://www.federalregister.gov/d/2018-01556) | earlier notices said 7 ft; the latest two agree |
| `lefty.height` | its highest point (the counterweight's frame) over the road | 54.5 | ft | 16.61 | Landmark No. 194 | | one source |
| `lefty.width` | its width overall | 80 | ft | 24.38 | SF Planning 2015 | National Bridge Inventory deck: 22.0 m | with the walkways |
| `lefty.headroom` | headroom under its overhead truss | 18.7 | ft | 5.69 | National Bridge Inventory | | |
| `lefty.counterweight` | its counterweight | concrete, above the deck at the north (heel) end | | | Landmark No. 194 | SF Planning 2015 | its size is not published: ours, the road's width by 12 m by 7 m |
| `lefty.colour` | its colour | not published | | #6e7f86 | none found | | ours, a steel grey-blue |
| `fourth.leaf` | Fourth Street Bridge: its leaf | 94 | ft | 28.65 | [Caltrans 2003 evaluation, 34C0027](https://historicbridges.org/california/4th/34C0027.pdf) | National Bridge Inventory: max span 29.0 m | agree |
| `fourth.length` | its total length | 191.3 | ft | 58.3 | National Bridge Inventory | | |
| `fourth.opening` | its clear opening | 74.1 | ft | 22.6 | National Bridge Inventory | | |
| `fourth.clearance` | its clearance shut, over MHW | about 1 | ft | 0.30 | Coast Pilot 7, para. 259 (the lower of the China Basin bridges) | National Bridge Inventory: 0.1 m | inferred: Third Street's is 3 ft |
| `fourth.width` | its deck width | 44.3 | ft | 13.5 | National Bridge Inventory | | |
| `fourth.headroom` | headroom under its overhead counterweight's frame | 18.2 | ft | 5.56 | National Bridge Inventory | | |
| `fourth.counterweight` | its counterweight | 1.4 million lb above the deck as built; since 2006 a 100,000 lb block above and the rest in a pit below | lb | | [HMdb, the bridge's marker (archived)](https://web.archive.org/web/20210303210016/https://www.hmdb.org/m.asp?m=162761) | Federal Register 03-6641 (a new counterweight and its pit) | the block above drawn; its size ours |
| `fourth.colour` | its colour | not published | | #6e7f86 | none found | | ours |
| `islais.trunnions` | Islais Creek Bridge: between the trunnions | about 114 | ft | 34.75 | [SF Public Works, Islais Creek Bridge Draft EA, 2025](https://sfpublicworks.org/sites/default/files/NEPA%20%E2%80%93%20Draft%20EA%20Publication/Islais%20Creek%20Bridge%20Draft%20EA%20and%20Section%204f_2025-02-24.pdf) | National Bridge Inventory: max span 32.0 m | the EA's used; two leaves |
| `islais.length` | its total length | 160.8 | ft | 49.0 | National Bridge Inventory | | |
| `islais.width` | its width | about 100 | ft | 30.48 | SF Public Works 2025 | National Bridge Inventory deck: 24.4 m | |
| `islais.road` | its road's top at the centre, over NAVD88 | 15.48 | ft | 4.72 | SF Public Works 2025 | | the only published deck height of these |
| `islais.clearance` | its clearance shut, over MHW | 4 | ft | 1.22 | [Federal Register E8-16896](https://www.federalregister.gov/d/E8-16896) | [Federal Register 2011-27129](https://www.federalregister.gov/d/2011-27129) | Coast Pilot says 5 ft |
| `islais.colour` | its colour | not published | | #7b8487 | none found | | ours |
| `park.leaf` | Park Street Bridge: each of its two leaves | 120 | ft | 36.58 | [Alameda County Public Works, Park Street Bridge (archived 2016)](https://web.archive.org/web/20161107103200/https://www.acgov.org/pwa/about/maintenance/bridges/bridge_park.htm) | [Federal Register 2012-16779](https://www.federalregister.gov/d/2012-16779) (120 ft clear with one leaf up) | |
| `park.trunnions` | between its trunnions | 288.1 | ft | 87.8 | National Bridge Inventory | [Caltrans 2003 evaluation, 33C0027](https://historicbridges.org/california/alamedapark/33C0027.pdf): 290 ft | agree; each leaf drawn from its trunnion to the middle |
| `park.length` | its total length | 433.1 | ft | 132.0 | National Bridge Inventory | | |
| `park.opening` | its clear opening | 241 | ft | 73.46 | [Federal Register E9-4811](https://www.federalregister.gov/d/E9-4811) | [Federal Register 2015-10373](https://www.federalregister.gov/d/2015-10373) | agree |
| `park.clearance` | its clearance shut, over MHW | 15 | ft | 4.57 | Federal Register E9-4811 | Federal Register 2012-16779 and 2015-10373; Coast Pilot 7 | agree |
| `park.width` | its width overall | 57 | ft | 17.37 | Alameda County Public Works | | |
| `park.colour` | its colour | dark green (the 1998 repaint) | | #2f4a3a | Alameda County Public Works | | the shade ours |
| `high.trunnions` | High Street Bridge: between its trunnions | 296 | ft | 90.2 | National Bridge Inventory | [Caltrans 2003 evaluation, 33C0026](https://historicbridges.org/california/alamedahigh/33C0026.pdf) | agree; two leaves, each to the middle |
| `high.length` | its total length | 505.2 | ft | 154.0 | National Bridge Inventory | | |
| `high.opening` | its clear opening | 244 | ft | 74.37 | [Federal Register E9-10241](https://www.federalregister.gov/d/E9-10241) | [Federal Register 2015-05231](https://www.federalregister.gov/d/2015-05231) | the Coast Guard's used |
| `high.clearance` | its clearance shut, over MHW | 16 | ft | 4.88 | Federal Register E9-10241 | Federal Register 2015-05231 | agree |
| `high.width` | its width overall | 37 | ft | 11.28 | Alameda County Public Works (archived 2016) | | |
| `high.colour` | its colour | not published | | #6f7a76 | none found | | ours |
| `miller.leaf` | Fruitvale Avenue (Miller-Sweeney) Bridge: its leaf | 128.0 | ft | 39.0 | National Bridge Inventory | | |
| `miller.length` | its total length | 395.0 | ft | 120.4 | National Bridge Inventory | | |
| `miller.opening` | its channel opening | 96 | ft | 29.26 | Alameda County Public Works (archived 2016) | National Bridge Inventory: 29.0 m | agree |
| `miller.clearance` | its clearance shut, over MHW | 15 | ft | 4.57 | [Federal Register 2011-32260](https://www.federalregister.gov/d/2011-32260) | [Federal Register 2012-3102](https://www.federalregister.gov/d/2012-3102) | agree |
| `miller.width` | its deck width | 64.3 | ft | 19.6 | National Bridge Inventory | | |
| `miller.colour` | its colour | not published | | #7d8588 | none found | | ours |
| `bayfarm.leaf` | Bay Farm Island Bridge: its movable span | about 125 | ft | 38.1 | Alameda County Public Works (archived 2016) | National Bridge Inventory: max span 31.9 m (between supports) | |
| `bayfarm.length` | its total length | 963 ft 6 in | ft | 293.67 | Alameda County Public Works | National Bridge Inventory: 293.5 m | agree |
| `bayfarm.opening` | its clear opening | 92 ft 4 in | ft | 28.14 | Alameda County Public Works | National Bridge Inventory: 28.3 m | agree |
| `bayfarm.clearance` | its clearance shut, over MHW | 20 | ft | 6.10 | [Federal Register 2017-27386](https://www.federalregister.gov/d/2017-27386) | [Federal Register 2018-09432](https://www.federalregister.gov/d/2018-09432); Coast Pilot 7 | agree |
| `bayfarm.width` | its width overall | 70 ft 6 in | ft | 21.49 | Alameda County Public Works | National Bridge Inventory deck: 19.9 m | |
| `bayfarm.colour` | its colour | not published | | #7d8588 | none found | | ours |

Every leaf is drawn shut, its counterweight where the sources put it: above the road on its heel's frame for the two
Strauss bridges of China Basin, out of sight in a pit under the road for the others (drawn as the pier that holds it,
with its operator's house).

## The historic arches

| id | figure | value | unit | use | source | second source | note |
|---|---|---|---|---|---|---|---|
| `leimert.span` | Leimert Bridge: its arch's span | 172.9 | ft | 52.7 | National Bridge Inventory 2024 (33C0215) | Wikipedia: 170 ft (lead only) | |
| `leimert.length` | its total length | 357 | ft | 108.8 | [City of Oakland (archived 2025)](https://web.archive.org/web/20250512142750/https://www.oaklandca.gov/projects/leimert-bridge-seismic-retrofit) | National Bridge Inventory: 108.8 m | agree |
| `leimert.height` | its height over the creek | 117 | ft | 35.66 | [Biggs Cardosa, the retrofit's engineers](https://biggscardosa.com/leimert-boulevard-bridge-over-sausal-creek-oakland-ca/) | Wikipedia (lead only) | |
| `leimert.width` | its deck width | 34.4 | ft | 10.5 | National Bridge Inventory | | roadway 7.3 m |
| `leimert.approach_spans` | its approach spans | 8 | count | 8 | National Bridge Inventory | | four each side (ours) |
| `leimert.rise` | its arch's rise | not published | | 26 | none found | | ours: the springings 30 m under the deck, a little over the creek |
| `leimert.spring_below` | its springings under the deck | not published | | 30 | none found | | ours: the arch's crown 4 m under the deck, its spandrel columns between |
| `alvord.span` | Alvord Lake Bridge: its arch's span | 20 | ft | 6.10 | HAER CA-33 | the Golden Gate Park National Register form; PCAD (6.1 m) | ASCE says 29 ft |
| `alvord.length` | its vault's length (the road's width over it) | 64 | ft | 19.51 | ASCE | PCAD (19.52 m) | agree |
| `alvord.rise` | its rise | not published | | 2.5 | none found | | ours |
| `alvord.colour` | its finish | concrete scored to look like sandstone | | #c9b48f | the Golden Gate Park National Register form | | the shade ours |
| `crystal.span` | Crystal Springs Road over San Mateo Creek: its arch's span | 41.0 | ft | 12.5 | National Bridge Inventory 2024 (35C0042) | Caltrans concrete arch report 2004 | |
| `crystal.width` | its deck width | 25.9 | ft | 7.9 | National Bridge Inventory | | |
| `bear.span` | Mountain Home Road over Bear Creek: its arch's span | 34.1 | ft | 10.4 | National Bridge Inventory 2024 (35C0122) | Caltrans 2004 | |
| `bear.width` | its deck width | 21.0 | ft | 6.4 | National Bridge Inventory | | |
| `wunion.span` | Kings Mountain Road over West Union Creek: its arch's span | 22.0 | ft | 6.7 | National Bridge Inventory 2024 (35C0123) | Caltrans 2004 | |
| `wunion.width` | its deck width | 22.0 | ft | 6.7 | National Bridge Inventory | | |
| `arch.rise` | a small arch's rise over its span | not published | | 0.25 | none found | | ours: a quarter of the span, the three small arches |
| `arch.colour` | the concrete arches' colour | bare concrete | | #bdb6a6 | City of Oakland (Leimert's wraps keep its look) | | the shade ours |

## Sources by short name

A row that names its source in short has its link here (the tests check every row has one).

| short name | the source | link |
|---|---|---|
| ASBI | American Segmental Bridge Institute, the east span's skyway | https://asbi-assoc.org/project/san-francisco-oakland-bay-bridge-new-east-span-skyway-san-francisco-and-oakland-california/ |
| ASCE | American Society of Civil Engineers, Alvord Lake Bridge (a national historic civil engineering landmark) | https://www.asce.org/about-civil-engineering/history-and-heritage/historic-landmarks/alvord-lake-bridge |
| Alameda County Public Works | its estuary bridges' pages, archived 2016 (bridge_park, bridge_high, bridge_millersweeney, bridge_bayfarm) | https://web.archive.org/web/20161107103200/https://www.acgov.org/pwa/about/maintenance/bridges/bridge_park.htm |
| Annual Progress Report | California Department of Public Works, San Francisco-Oakland Bay Bridge, Annual Progress Reports 1934, 1935, 1936 | https://archive.org/details/annualprogressre1934unse |
| Bridge Design and Engineering | "Skyway to heaven" | https://www.bridgeweb.com/Skyway-to-heaven/501 |
| California Highways and Public Works | the Department of Public Works' journal: 1934-36, and 1962 to 1965 | https://archive.org/details/californiahighwa193436calirich, https://libraryarchives.metro.net/DPGTL/Californiahighways/ |
| Caltrans 2013 | Masroor, Quiogue and Mitchell, Seismic Retrofit of the Dumbarton Toll Bridge, WBES 2013 | https://wsdot.wa.gov/eesc/bridge/WBES/2013/Session4/4C_2_Masroor.pdf |
| Caltrans | the Bay Bridge's Key Facts, Facts at a Glance, FAQ, bike path page, press release 14pr095 and fact sheets (tower, topping-off, saddle, first cable, skyway), baybridgeinfo.org, archived | https://web.archive.org/web/2016/http://baybridgeinfo.org/ |
| City of Oakland | the Leimert Boulevard Bridge's seismic retrofit page, archived 2025 | https://web.archive.org/web/20250512142750/https://www.oaklandca.gov/projects/leimert-bridge-seismic-retrofit |
| Coast Pilot 7 | NOAA, U.S. Coast Pilot 7, chapter 7, edition of 11 Oct 2026 | https://nauticalcharts.noaa.gov/publications/coast-pilot/files/cp7/CPB7_C07_WEB.pdf |
| Federal Register | the Coast Guard's drawbridge notices, by their document numbers | https://www.federalregister.gov |
| HAER | Historic American Engineering Record: CA-32 (the Bay Bridge), CA-33 (Alvord Lake Bridge) | https://tile.loc.gov/storage-services/master/pnp/habshaer/ca/ca1300/ca1352/data/ca1352data.pdf, https://tile.loc.gov/storage-services/master/pnp/habshaer/ca/ca0900/ca0929/data/ca0929data.pdf |
| Landmark No. 194 | San Francisco Landmark No. 194, the Third Street Bridge, its case report | https://sfplanninggis.org/docs/landmarks_and_districts/LM194.pdf |
| MTC | Metropolitan Transportation Commission: the bridges' pages, Fast Facts | https://mtc.ca.gov/operations/programs-projects/bridges, https://files.mtc.ca.gov/library/pub/non/47654_26.pdf |
| Maroney | Maroney et al., SMIP04 (2004); Maroney, SMIP12 (2012) | https://www.conservation.ca.gov/cgs/documents/program-smi/seminar/smip04/Paper7_Maroney.pdf, https://www.conservation.ca.gov/cgs/documents/program-smi/seminar/smip12/P9_Paper_Maroney.pdf |
| Mensch | E. C. Mensch, The San Francisco-Oakland Bay Bridge: a technical description in ordinary language (1936) | https://archive.org/details/sanfranciscooakl00mens |
| NOAA CO-OPS | NOAA's tide stations' datums | https://tidesandcurrents.noaa.gov/datums.html?id=9414290 |
| NOAA ENC | NOAA's electronic navigational charts, ENC Direct to GIS | https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_harbour/MapServer |
| National Bridge Inventory | FHWA, National Bridge Inventory 2024 and 2025, California | https://www.fhwa.dot.gov/bridge/nbi/2025/delimited/CA25.txt, https://www.fhwa.dot.gov/bridge/nbi/2024/delimited/CA24.txt |
| PCI Journal | Iverson et al. (1999), the San Mateo-Hayward retrofit; Asnaashari, Grafton and Johnnie (2005), its widening | https://www.pci.org/PCI_Docs/Publications/PCI%20Journal/1999/Nov-Dec/Precast%20Segmental%20Seismic%20Retrofit%20for%20the%20San%20Mateo%20-%20Hayward%20Bridge.pdf, https://www.pci.org/PCI_Docs/Publications/PCI%20Journal/2005/January-February/Precast%20Concrete%20Design-Construction%20of%20San%20Mateo-Hayward%20Bridge%20Widening%20Project.pdf |
| SF Planning | San Francisco Planning, case 2015-009647COA | https://commissions.sfplanning.org/hpcpackets/2015-009647COA.pdf |
| SF Public Works | the Islais Creek Bridge's draft environmental assessment, 2025 | https://sfpublicworks.org/sites/default/files/NEPA%20%E2%80%93%20Draft%20EA%20Publication/Islais%20Creek%20Bridge%20Draft%20EA%20and%20Section%204f_2025-02-24.pdf |
| STRUCTURE | STRUCTURE magazine: Nader and Maroney (2007, archived); Maggenti and Brown (2015) | https://web.archive.org/web/20240708003347id_/http://www.structuremag.org/wp-content/uploads/2014/09/F-SFOB-NaderMaroney-Oct071.pdf, https://www.structuremag.org/article/accelerated-bridge-construction-to-rehabilitate-aging-highway-structures/ |
| T.Y. Lin International | the designer's east span project page, archived (read through the Wayback Machine; its address was not kept) | https://web.archive.org |
| the Golden Gate Park National Register form | National Register of Historic Places, Golden Gate Park, 04001137 | https://npgallery.nps.gov/pdfhost/docs/NRHP/Text/04001137.pdf |

## What could not be confirmed, and what is used instead

- **Paint colours.** No paint number or hex is published for the west spans' aluminium grey, the east span's "Bay
 Bridge White", the skyway's concrete or any movable bridge but Park Street's dark green: the colours are ours,
 in the shade the sources name.
- **The Bay Bridge.** The towers' 526 ft in Caltrans' Facts at a Glance is not reconciled with the 1936 reports'
 474 and 519 ft: the reports are used. The deck heights between the charted points are straight grades (the
 Coast Pilot's nine points); the roadways' heights over the steel are derived at W4 (above). The main span's sag
 (231 ft) has one direct source. The tunnel's deck separation is not published (the west spans' 26 ft used). The
 east span's deck heights at T1, W2 and E2, its cable's apex and sag, the boxes' depth and their gap are not
 published: the main span's clearance and the crossbeams' depth set its deck, the sag and the tower's legs are
 ours (above). The skyway's 14 spans are evened over its length.
- **San Mateo-Hayward and Dumbarton.** No girder depth, trestle deck height or paint colour is published; the
 Dumbarton's climb is not published (straight grades from its trestles' ends to its crest are derived); the San
 Mateo-Hayward's outer high-rise spans are evened over the high-rise's published length (37 spans, 9,278.3 ft).
 The National Bridge Inventory's coordinate of the Dumbarton's west end is 195 m from where the published spans,
 measured from NOAA's charted channel piers, put it (and where the map's road begins): not used.
- **The movable bridges.** No source places a movable span along its bridge or says which end a single leaf's
 heel is at (but Lefty O'Doul's, the north); structure depths and counterweight sizes are not published (ours). Fourth Street's closed clearance is inferred from the Coast Pilot.
- **The arches.** No rise is published for any of them (ours).
- **Not found:** HAER records for the estuary, China Basin and Islais Creek bridges, Leimert, San Mateo-Hayward and
 Dumbarton; Coast Guard bridge permits (navcen.uscg.gov refused); Structurae (refused).

## Sources and their licences

- U.S. Government works, public domain: NOAA (U.S. Coast Pilot 7; the ENC charts through ENC Direct; CO-OPS tide
 datums), the National Park Service (HAER CA-32 and CA-33 on loc.gov; the National Register forms 00000525 and
 04001137), FHWA's National Bridge Inventory (2024 and 2025), the Federal Register's Coast Guard notices.
- The State of California: Caltrans (its historical significance lists and map service, its 2004 historic bridge
 inventory updates, its 2003 evaluation sheets, fact sheets and press releases on baybridgeinfo.org, archived; its
 papers at the WBES and SMIP seminars), the Department of Public Works' Annual Progress Reports 1934 to 1936 and
 California Highways and Public Works (archive.org), the SAS Design Criteria (hosted by MTC): Caltrans' site terms,
 facts only.
- MTC and the Bay Area Toll Authority (bridge pages, Fast Facts, Toll Bridge Program reports): MTC's site terms,
 facts only.
- Cities and counties: San Francisco Planning (Landmark No. 194, case 2015-009647COA), SF Public Works (the Islais
 Creek EA), the City of Oakland, Alameda County Public Works (archived): their site terms, facts only.
- Papers and trade press, copyright their publishers, facts only: E. C. Mensch (1936), PCI Journal (1999, 2005),
 STRUCTURE magazine (2007, 2015), Dowdell et al. (11CCEE), the 15th WCEE paper on the Fruitvale railroad bridge,
 T.Y. Lin International, ASBI, Flatiron, Bridge Design and Engineering, Bay Crossings, Biggs Cardosa, HMdb, PCAD,
 HistoricBridges.org (as host of Caltrans' sheets), ASCE.
- Wikipedia (CC BY-SA 4.0): leads to the sources above only, never a figure used alone.
