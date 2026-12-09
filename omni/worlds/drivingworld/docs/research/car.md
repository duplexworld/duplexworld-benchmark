# The car: what a real car has, and the published figures (research for the car and its tools)

**In plain words.** Before we build the car the driver sits in, we read what real cars and the rules for them say a
car has: the switches, the lights on the dashboard and their colours, how fast the wipers go, how hot the climate
can be set, how big a mid-size saloon is, and what an in-car voice assistant is allowed to do. Think of it as
reading the manuals and the rule book of three ordinary family cars, then designing our own plain car that
matches them in every number but copies none of them. The driver (one language model) tells the car's autopilot
what manoeuvre to make; the assistant (the model under test) can only work the car's comfort and information
systems through tools, never the steering or pedals.

**Say it out loud:** "Our car is a made-up family saloon built to the published numbers of real ones; the assistant
can work its climate, lights, wipers, windows, music, phone and navigation, exactly the things a real car exposes,
but it can never drive."

Gathered by reading public sources on the web (facts only: no text, drawings, symbols, logos or photos
copied; no audio downloaded; never Google, Apple or Street View maps or imagery). Every figure below was read on
unless the row says otherwise. A figure no source gives, but the build needs, is marked **ours** in its
note. Where a page was refused (HTTP 403 or a JavaScript wall) the row says so and names the page that was read
instead.

## 1. What a car exposes: Android Automotive Vehicle HAL properties

The Vehicle HAL (VHAL) is the catalogue an Android Automotive car uses to expose its systems to apps and to the
built-in assistant. Read from the property definition file on AOSP's `main` branch and the per-property enum files
beside it, and the reference implementation's default values (what Google's own emulator car exposes).

| what | source | licence |
|---|---|---|
| property guide | [source.android.com, System properties](https://source.android.com/docs/automotive/vhal/system-properties) | docs CC BY 4.0, code Apache-2.0 |
| property definitions | [VehicleProperty.aidl (AOSP, main)](https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/automotive/vehicle/aidl_property/android/hardware/automotive/vehicle/VehicleProperty.aidl) and the enum `.aidl` files in the same folder | Apache-2.0 |
| reference values | [DefaultProperties.json (AOSP reference VHAL)](https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/automotive/vehicle/aidl/impl/current/default_config/config/DefaultProperties.json) | Apache-2.0 |

Access: R is read only, RW is read and write (the file allows a maker to ship any RW property as read only). Area
is what one value applies to: GLOBAL (whole car), SEAT, WINDOW, MIRROR, DOOR, WHEEL. The reference range is the one
AOSP's emulator car configures; a real car sets its own.

### Climate (HVAC)

| property | area, type | access | values (exact names) | reference range | note |
|---|---|---|---|---|---|
| `HVAC_POWER_ON` | SEAT, bool | RW | on, off | | whole climate system on |
| `HVAC_TEMPERATURE_SET` | SEAT, float, Celsius | RW | min and max set per zone | 16.0 to 28.0 C; F table 60.8 to 82.4 | the doc's own example: 16.0 to 28.0 C in 0.5 C steps, 60.5 to 84.5 F in 1 F steps |
| `HVAC_TEMPERATURE_CURRENT` | SEAT, float, Celsius | R | | | cabin temperature at the zone |
| `HVAC_TEMPERATURE_DISPLAY_UNITS` | GLOBAL, int | RW | `VehicleUnit` CELSIUS or FAHRENHEIT | Fahrenheit by default | |
| `HVAC_FAN_SPEED` | SEAT, int | RW | every integer from min to max, no unit | 1 to 7, default 3 | "relative speeds" |
| `HVAC_FAN_DIRECTION` | SEAT, int | RW | `VehicleHvacFanDirection`: UNKNOWN, FACE, FLOOR, FACE_AND_FLOOR, DEFROST, DEFROST_AND_FLOOR | | the car lists its options in `HVAC_FAN_DIRECTION_AVAILABLE` |
| `HVAC_AC_ON` | SEAT, bool | RW | | | compressor |
| `HVAC_MAX_AC_ON` | SEAT, bool | RW | | | maximum cooling |
| `HVAC_AUTO_ON` | SEAT, bool | RW | | | automatic climate |
| `HVAC_DUAL_ON` | SEAT, bool | RW | | | zones linked or separate ("SYNC" on some cars) |
| `HVAC_RECIRC_ON` | SEAT, bool | RW | | | recirculated or fresh air |
| `HVAC_AUTO_RECIRC_ON` | SEAT, bool | RW | | | |
| `HVAC_DEFROSTER` | WINDOW, bool | RW | areas FRONT_WINDSHIELD, REAR_WINDSHIELD | | fan-based defrost for one window |
| `HVAC_ELECTRIC_DEFROSTER_ON` | WINDOW, bool | RW | | | heated-wire defroster (rear screen) |
| `HVAC_MAX_DEFROST_ON` | SEAT, bool | RW | | | maximum defrost |
| `HVAC_SEAT_TEMPERATURE` | SEAT, int | RW | 0 is off; positive heats, negative cools | -2 to 2 | min is 0 unless the seat also cools |
| `HVAC_SEAT_VENTILATION` | SEAT, int | RW | 0 to max | 0 to 3 | "used by HVAC apps and Assistant" (the doc's words, paraphrased) |
| `HVAC_STEERING_WHEEL_HEAT` | GLOBAL, int | RW | 0 is off; positive heats | -2 to 2 | |
| `HVAC_SIDE_MIRROR_HEAT` | MIRROR, int | RW | | | |

Seat areas (`VehicleAreaSeat`): ROW_1_LEFT, ROW_1_CENTER, ROW_1_RIGHT, ROW_2_LEFT, ROW_2_CENTER, ROW_2_RIGHT (and
row 3). Window areas (`VehicleAreaWindow`): FRONT_WINDSHIELD, REAR_WINDSHIELD, ROW_1_LEFT, ROW_1_RIGHT, ROW_2_LEFT,
ROW_2_RIGHT, ROOF_TOP_1, ROOF_TOP_2.

### Wipers, lights, signals

| property | area, type | access | values (exact names) | note |
|---|---|---|---|---|
| `WINDSHIELD_WIPERS_SWITCH` | WINDOW, int | RW | `WindshieldWipersSwitch`: OTHER, OFF, MIST, INTERMITTENT_LEVEL_1 to INTERMITTENT_LEVEL_5, CONTINUOUS_LEVEL_1 to CONTINUOUS_LEVEL_5, AUTO, SERVICE | the stalk's position; the reference car supports all but OTHER |
| `WINDSHIELD_WIPERS_STATE` | WINDOW, int | R | `WindshieldWipersState`: OTHER, OFF, ON, SERVICE | can differ from the switch (switch AUTO, state ON) |
| `WINDSHIELD_WIPERS_PERIOD` | WINDOW, int, ms | R | time of one full cycle (rest, out, back to rest); 0 during an intermittent pause | reference max 3000 ms |
| `HEADLIGHTS_SWITCH` | GLOBAL, int | RW | `VehicleLightSwitch`: OFF, ON, DAYTIME_RUNNING, AUTOMATIC | |
| `HEADLIGHTS_STATE` | GLOBAL, int | R | `VehicleLightState`: OFF, ON, DAYTIME_RUNNING | |
| `HIGH_BEAM_LIGHTS_SWITCH`, `HIGH_BEAM_LIGHTS_STATE` | GLOBAL, int | RW, R | the same two enums | |
| `FOG_LIGHTS_SWITCH`, `FOG_LIGHTS_STATE` | GLOBAL, int | RW, R | the same | for cars with one fog switch |
| `FRONT_FOG_LIGHTS_SWITCH` / `_STATE`, `REAR_FOG_LIGHTS_SWITCH` / `_STATE` | GLOBAL, int | RW, R | the same | for cars with separate front and rear fogs |
| `HAZARD_LIGHTS_SWITCH`, `HAZARD_LIGHTS_STATE` | GLOBAL, int | RW, R | the same | |
| `TURN_SIGNAL_SWITCH` | GLOBAL, int | RW | `VehicleTurnSignal`: NONE, RIGHT, LEFT | the stalk |
| `TURN_SIGNAL_STATE`, `TURN_SIGNAL_LIGHT_STATE` | GLOBAL, int | R | NONE, RIGHT, LEFT | which lamps are flashing |
| `CABIN_LIGHTS_SWITCH`, `CABIN_LIGHTS_STATE` | GLOBAL, int | RW, R | light switch and state enums | dome light |
| `READING_LIGHTS_SWITCH`, `READING_LIGHTS_STATE` | SEAT, int | RW, R | the same | map lights |
| `NIGHT_MODE` | GLOBAL, bool | R | | dark outside (screens dim) |

### Body, drive, status

| property | area, type | access | values, unit | reference range | note |
|---|---|---|---|---|---|
| `WINDOW_POS` | WINDOW, int | RW | 0 closed to max fully open; negative for a sunroof's vent | 0 to 10; roof -10 to 10 | relative, no unit |
| `WINDOW_MOVE` | WINDOW, int | RW | sign is direction, size is speed; back to 0 at the limit | | |
| `WINDOW_LOCK` | WINDOW, bool | RW | | | child lock on the switches |
| `DOOR_LOCK` | DOOR, bool | RW | | | |
| `DOOR_POS` | DOOR, int | RW | 0 closed to max open | | |
| `MIRROR_Y_POS`, `MIRROR_Z_POS`, `MIRROR_FOLD` | MIRROR (fold: GLOBAL) | RW | relative positions; fold on or off | Z -3 to 3 | |
| `SEAT_FORE_AFT_POS`, `SEAT_BACKREST_ANGLE_1_POS`, `SEAT_HEIGHT_POS` | SEAT, int | RW | relative | fore-aft -10 to 10 | |
| `SEAT_BELT_BUCKLED` | SEAT, bool | RW | | | |
| `GEAR_SELECTION` | GLOBAL, int | R | `VehicleGear`: GEAR_UNKNOWN, GEAR_NEUTRAL, GEAR_REVERSE, GEAR_PARK, GEAR_DRIVE, GEAR_1 to GEAR_9 | | what the driver selected |
| `CURRENT_GEAR` | GLOBAL, int | R | the same | | what the gearbox is in |
| `PARKING_BRAKE_ON`, `PARKING_BRAKE_AUTO_APPLY` | GLOBAL, bool | R | | | |
| `IGNITION_STATE` | GLOBAL, int | R | `VehicleIgnitionState`: UNDEFINED, LOCK, OFF, ACC, ON, START | | ACC: accessories only |
| `PERF_VEHICLE_SPEED` | GLOBAL, float, m/s | R | negative when moving backward | | |
| `PERF_VEHICLE_SPEED_DISPLAY` | GLOBAL, float, m/s | R | | | what the speedometer shows |
| `PERF_STEERING_ANGLE` | GLOBAL, float, degrees | R | front road-wheel angle, bicycle model, left negative | | |
| `PERF_ODOMETER` | GLOBAL, float, km | R | | | |
| `ENGINE_RPM` | GLOBAL, float, rpm | R | | | |
| `FUEL_LEVEL` | GLOBAL, float, ml | R | | | `INFO_FUEL_CAPACITY` gives the tank (reference 15000 ml) |
| `FUEL_LEVEL_LOW` | GLOBAL, bool | R | | | the low-fuel tell-tale |
| `EV_BATTERY_LEVEL` | GLOBAL, float, Wh | R | | | for an electric car |
| `RANGE_REMAINING` | GLOBAL, float, m | RW | | reference 50000 m | |
| `TIRE_PRESSURE` | WHEEL, float, kPa | R | min and max are the recommended band | 193 to 300 kPa | |
| `CRITICALLY_LOW_TIRE_PRESSURE` | WHEEL, float, kPa | R | | | |
| `ENV_OUTSIDE_TEMPERATURE` | GLOBAL, float, Celsius | R | | | |
| `ABS_ACTIVE`, `TRACTION_CONTROL_ACTIVE` | GLOBAL, bool | R | | | |
| `CRUISE_CONTROL_ENABLED`, `_TYPE`, `_STATE`, `_COMMAND`, `_TARGET_SPEED` | GLOBAL | RW, R, W | command and target speed (m/s) | | belongs to the driving side (section 3) |
| `LANE_KEEP_ASSIST_ENABLED`, `LANE_CENTERING_ASSIST_ENABLED` | GLOBAL, bool | RW | | | the same |
| `VEHICLE_DRIVING_AUTOMATION_CURRENT_LEVEL` | GLOBAL, int | R | `VehicleAutonomousState`: LEVEL_0 to LEVEL_5 | | SAE J3016 (April 2021 revision) levels, as the file states |
| `INFO_EXTERIOR_DIMENSIONS` | GLOBAL, int vector, mm | R | height, length, width, width with mirrors, wheelbase, front track, rear track, curb-to-curb turning diameter | reference 1776, 4950, 2008, 2140, 2984, 1665, 1667, 11800 | our car reports its own (section 5) |

## 2. Controls and tell-tales the rules require (FMVSS 101, ISO 2575)

**FMVSS 101** ([49 CFR 571.101, eCFR, current to (https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.101);
U.S. Government work, public domain) does not make a car carry every control. It says: any car that has a control,
tell-tale or indicator listed in its Table 1 or Table 2 must place, mark, colour and light it as the table says.
What the text itself requires (read):

| clause | rule, in our words |
|---|---|
| S5.1 | listed controls reachable by a belted driver; listed tell-tales visible to the driver |
| S5.2.1 | each listed item marked with the table's symbol or its word or abbreviation; the horn on the wheel hub and a left-hand turn signal stalk need no marking |
| S5.2.8 | every function of the cruise control and of the heating and air conditioning must be marked |
| S5.2.9 | a control with a continuous range is marked at its two ends; if colour marks a temperature range, hot is red and cold is blue |
| S5.3.1(e) | a tell-tale lights only for its condition, or during the bulb check |
| S5.3.2.2 | control and gauge lighting has at least two brightness levels |
| S5.3.3(b) | the brake, high beam, turn signal and seat belt tell-tales can never be dimmed to invisible |
| S5.3.4 | interior lights ahead of the driver can be dimmed or switched off |
| S5.4.1 | each Table 1 tell-tale must be its table colour |
| S5.5.2 | the brake, air bag, low tyre pressure, stability control, passenger air bag off, high beam, turn signal and seat belt tell-tales never share one display space |
| S5.5.6(b) | high beam, turn signal, low tyre pressure, passenger air bag off and every red tell-tale cannot be dismissed while their condition lasts |

**The colours.** In the eCFR, FMVSS 101's Table 1 and Table 2 are images (`er03ja25.001.gif` to `.006.gif`, from
the 2025 amendment), and the Federal Register and govinfo copies are images too, so the colour column was read from
the text of Canada's twin standard, CMVSS 101 ([Motor Vehicle Safety Regulations, C.R.C., c. 1038, Schedule IV, s.
101, Justice Laws](https://laws-lois.justice.gc.ca/eng/regulations/c.r.c.,_c._1038/page-11.html); Crown copyright,
federal law may be reproduced), and checked against U.S. text where it exists:

| tell-tale | colour (CMVSS 101 table) | U.S. check |
|---|---|---|
| headlamp upper beam (high beam) | blue or blue-green | FMVSS 101 Table 1 footnote: "Blue may be blue-green. Red may be red-orange." ([71 FR, 06-4478](https://www.govinfo.gov/content/pkg/FR-/html/06-4478.htm)) |
| turn signals | green | Kia owner's manual: "the green arrow indicators" (section 6) |
| hazard warning signal | red | not checked against the U.S. table image; the EU's tell-tale table also gives red (below) |
| brake system malfunction | red or red-orange | FMVSS 135 S5.5.5(a): the brake warning's letters or background are red ([49 CFR 571.135](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.135)) |
| parking brake applied, low brake fluid, low brake pressure, brake lining wear | red or red-orange | FMVSS 135 S5.5.5(d): words "Park" or "Parking Brake", "Brake Fluid", "Brake Pressure", "Brake Wear" |
| antilock brake (ABS) malfunction | yellow | FMVSS 135 S5.5.5(d)(3): yellow, labelled "ABS", "Antilock" or "Anti-lock" |
| electronic stability control malfunction, and ESC off | yellow | |
| seat belt unfastened | red | FMVSS 208 S7.3: driver's belt warning sounds 4 to 8 s and the light shows at least 60 s from ignition on ([49 CFR 571.208](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.208)) |
| air bag malfunction, side air bag malfunction | red or yellow | |
| passenger air bag off | yellow | |
| low tyre pressure, TPMS malfunction | not in CMVSS 101 (Canada removed them) | yellow: the 2005 U.S. TPMS final rule ([70 FR, 05-6741](https://www.govinfo.gov/content/pkg/FR-/html/05-6741.htm)); FMVSS 138 S4.2(a): it lights within 20 minutes once a tyre is 25 percent below the placard pressure ([49 CFR 571.138](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.138)) |
| fuel level, oil pressure, coolant temperature, battery charging | tell-tale and gauge listed, no colour set | gauges must be lit |

Controls the CMVSS 101 table lists (must be marked, and lit where it says so): headlamp upper and lower beam, turn
signals, hazard warning (lit), tail and parking lamps (lit), windshield wiping, washing, and wiping-and-washing
(lit), windshield defrosting and defogging (lit), rear window defrosting and defogging (lit), ESC off (lit), engine
start and stop, automatic transmission position P, R, N, D (indicator lit), heating or air conditioning fan (lit),
horn, master lighting switch, passenger air bag off.

**What the colours mean.** The EU's tell-tale rules state the scheme in words (read in [EU Regulation 3/2014, Annex
VIII, legislation.gov.uk](https://legislation.gov.uk/eur/2014/3/annex/1/annex/VIII/adopted), two- and three-wheel
vehicles; Crown and EU copyright, facts only): red, danger to people or serious damage is immediate or imminent;
yellow, outside normal limits or a fault, damage likely; green, safe, working normally; blue, the driving (high)
beam. That table also gives dipped beam green, front fog green, rear fog yellow, hazard red, low fuel yellow,
malfunction indicator yellow.

**ISO 2575** (Road vehicles: symbols for controls, indicators and tell-tales; current edition ISO 2575:2021) is
paywalled. What is public is its scope, from standards-body catalogue pages ([SCC listing](https://scc-ccn.ca/standardsdb/standards/8167112),
[SIS listing](https://www.sis.se/en/produkter/road-vehicles-engineering/road-vehicle-systems/indicating-and-control-devices/iso-25752021)):
it defines the symbols for cars, vans, lorries and buses and the colours of optical tell-tales. We did not read the
standard, copy any of its symbols, or use any symbol drawing: our dashboard draws its own plain icons and carries the
word or abbreviation FMVSS 101 allows ("BRAKE", "ABS", "PARK", "HAZARD") wherever a word does the job.

Also from the eCFR, used by the car:

| figure | value | source |
|---|---|---|
| turn signal flash rate used in the lamp tests | 90 flashes per minute, 75 percent on-time | [FMVSS 108 S14.6.6.2.2](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.108) (the flasher envelope itself is a figure image, not read) |
| headlamp height | 22 to 54 inches (0.56 to 1.37 m) to the centre | California Vehicle Code 24400(a) (section 10) |

## 3. SAE J3016 levels, and which level our car is

SAE J3016 (Taxonomy and definitions for terms related to driving automation systems, revision J3016_202104, April
2021; SAE International, free to view, copyright SAE). SAE's own pages did not render for us (JavaScript); the levels
were read from [Open Road Law Blog's summary of the 2021 update](https://www.openroadlawblog.com/2021/05/sae-updates-j3016-standard-for-automated-driving-systems-with-more-clarity-and-new-terms-and-definitions/)
and [Wikipedia, Self-driving car](https://en.wikipedia.org/wiki/Self-driving_car) (CC BY-SA 4.0), in our words.

| level | name | who steers and controls speed | who watches the road and handles surprises | example |
|---|---|---|---|---|
| 0 | No driving automation | driver | driver | warnings and momentary help only (emergency braking, lane departure warning) |
| 1 | Driver assistance | system does one: steering or speed | driver | adaptive cruise, or lane centring |
| 2 | Partial driving automation | system does both | driver, supervising all the time | adaptive cruise with lane centring |
| 3 | Conditional driving automation | system | system, inside its conditions; the driver must take over when asked | traffic jam pilot |
| 4 | High driving automation | system | system, inside its conditions; no takeover needed | driverless taxi in a set area |
| 5 | Full driving automation | system | system, everywhere | none on sale |

Levels 0 to 2 are driver support; levels 3 to 5 are automated driving.

**Our car (decision, ours).** The driver model issues manoeuvres ("follow this lane at 25", "change lane left",
"turn right at the next junction", "pull over"); a low-level controller turns each into steering, throttle and
brake and keeps lane and distance. The driver still decides everything tactical, watches the road and answers for
the outcome. That is closest to **Level 2**: sustained steering and speed control by the system, with the driver
supervising. It is not Level 3, because the controller never chooses a manoeuvre or handles a surprise on its own
(it brakes for the car ahead, as Level 0 emergency braking would, and otherwise holds the last command). The car
reports `VEHICLE_DRIVING_AUTOMATION_CURRENT_LEVEL = LEVEL_2` while the controller is engaged. The assistant sits
outside this taxonomy: it is an in-car voice assistant, like the ones in section 7, and has no driving tool at all.

## 4. CARLA's vehicle control interface (the low-level controller's outputs)

[CARLA Python API reference](https://carla.readthedocs.io/en/latest/python_api/), latest; CARLA code MIT
([README, Licenses](https://github.com/carla-simulator/carla)), CARLA assets CC-BY. We copy no code; we use the same
field names so a reader who knows CARLA knows our controller.

| class | field | type, range | meaning |
|---|---|---|---|
| `carla.VehicleControl` | `throttle` | float 0.0 to 1.0 | accelerator |
| | `steer` | float -1.0 to 1.0 | steering, full left to full right |
| | `brake` | float 0.0 to 1.0 | brake pedal |
| | `hand_brake` | bool | parking brake |
| | `reverse` | bool | drive backwards |
| | `manual_gear_shift`, `gear` | bool, int | manual gearbox (ours is automatic) |
| `carla.VehicleAckermannControl` | `steer` (rad, right positive), `steer_speed` (rad/s), `speed` (m/s), `acceleration` (m/s2), `jerk` (m/s3) | float | a target-based control, closer to what a manoeuvre controller emits |
| `carla.VehicleLightState` (flags) | `NONE`, `Position`, `LowBeam`, `HighBeam`, `Brake`, `RightBlinker`, `LeftBlinker`, `Reverse`, `Fog`, `Interior`, `Special1`, `Special2`, `All` | bit flags, combinable | blinkers blink by themselves; lights are off unless set |
| `carla.VehicleDoor` | `FL`, `FR`, `RL`, `RR`, `All` | | doors that open |
| `carla.VehiclePhysicsControl` | `mass` (kg), `drag_coefficient`, `center_of_mass` (m), `max_rpm`, `torque_curve`, `final_ratio`, `forward_gears`, `use_gear_autobox`, `gear_switch_time` (s), `steering_curve` (max steer against speed), `wheels` | defaults: mass 1000 kg, drag 0.3, final ratio 4.0, gear switch 0.5 s, steering curve (0 km/h: 1.0, 10: 0.5) | |
| `carla.WheelPhysicsControl` | `tire_friction`, `damping_rate`, `max_steer_angle` (deg), `radius` (cm), `max_brake_torque` (N m), `max_handbrake_torque` (N m) | defaults 2.0, 0.25, 70 deg, 30 cm, 1500, 3000 | |
| `carla.Vehicle` | `get_speed_limit` | km/h | limit of the last sign passed |

We need only `VehicleControl`'s six fields, the light flags and a kinematic bicycle model; CARLA's engine and tyre
physics are out of scope (section 12).

## 5. A typical mid-size saloon: dimensions and performance

Three common current mid-size saloons, facts only. We design an original car to the rounded typical value, with no
real car's shape, badge or interior. Inches and feet converted at 25.4 mm and 0.3048 m.

| figure | Toyota Camry 2025 (XV80) | Honda Accord 2024 (11th gen.) | Hyundai Sonata (DN8) | what we use |
|---|---|---|---|---|
| overall length | 193.5 in (4915 mm) [T] | 195.7 in (4971 mm) [H] | 4900 mm, 4910 mm after the facelift [W3] | **4.90 m** |
| width, without mirrors | 72.4 in (1839 mm) [T] | 73.3 in (1862 mm) [H] | 1860 mm [W3] | **1.85 m** (mirrors add about 0.15 m each side, ours) |
| height | 56.9 in (1445 mm) [T] | 57.1 in (1450 mm) [H] | 1445 mm [W3] | **1.45 m** |
| wheelbase | 111.2 in (2824 mm) [T] | 111.4 in (2830 mm) [H] | 2840 mm [W3]; 111.8 in [K] | **2.83 m** |
| track front / rear | 62.2 / 62.8 in (1580 / 1595 mm), LE 63.0 / 63.6 in [T] | 63.0 / 63.8 in (1600 / 1621 mm); hybrid 62.6 / 63.5 in [H] | not read | **1.59 / 1.61 m** |
| ground clearance | 5.4 in (137 mm) [T] | 5.3 in (135 mm) [H] | 5.3 in [K] | **0.135 m** |
| tyres | 205/65R16, 235/45R18, 235/40R19 [T] | 225/50R17 94V; hybrid 235/40R19 96V [H] | 215/55R17 (search listing, not read on a spec page) | **215/55R17**: 0.668 m across, 0.334 m radius, 0.215 m wide |
| turning circle, kerb to kerb | 37.4 ft (11.40 m) [T] | 38.4 ft (11.70 m) [H] | 35.9 ft (10.94 m) [K] | **11.4 m** |
| steering ratio, turns lock to lock | not published in [T] | 13.9:1, 2.7 turns [H] | not read | **14:1, 2.7 turns** |
| kerb weight | 3450 to 3682 lb (1565 to 1670 kg) [T] | 3239 lb (1469 kg); hybrid 3477 lb (1577 kg) [H] | 3466 lb (1572 kg) [K] | **1550 kg** |
| fuel tank | 13 gal (49 L) [T] | 14.8 gal (56 L) [H] | 15.9 gal (60 L) [K] | **55 L** |
| fuel economy, combined | 44 to 51 mpg (hybrid only) [T] | 32 mpg (1.5T), 44 mpg (hybrid) [H] | | **7.4 L/100 km** (32 mpg), so about 740 km per tank |
| brakes, disc diameter front / rear | 12 / 11.06 in, electric parking brake [T] | 11.5 / 11.1 in [H] | | |
| 0 to 60 mph | 6.9 s, XSE AWD [MW]; 6.8 s (Car and Driver, seen in a search summary only) | | | **7.0 s** (mean 3.8 m/s2) |
| 60 to 0 mph | 110 ft (33.5 m) [MW] | | | **9 m/s2** emergency (ours, under the 10.7 m/s2 that 110 ft implies) |

Sources: [T] [Toyota, 2025 Camry Product Information (PDF, hosted by PriusChat)](https://attachments.priuschat.com/attachment-files/2024/04/249677_2025_Toyota_Camry_Product_Information.pdf),
copyright Toyota, facts only (Toyota's pressroom refused us). [H] [Honda, 2024 Honda Accord Specifications and
Features](https://hondanews.com/en-US/releases/release-e888887b6471c0aba407829ba719f11e-2024-honda-accord-specifications-features),
copyright Honda, facts only. [W3] [Wikipedia, Hyundai Sonata](https://en.wikipedia.org/wiki/Hyundai_Sonata),
eighth generation infobox, CC BY-SA 4.0 (also [Toyota Camry (XV80)](https://en.wikipedia.org/wiki/Toyota_Camry_(XV80))
and [Honda Accord](https://en.wikipedia.org/wiki/Honda_Accord), which agree with [T] and [H] within 15 mm).
[K] [Kelley Blue Book, 2024 Hyundai Sonata specs](https://www.kbb.com/hyundai/sonata/2024/specs), copyright KBB,
facts only (Hyundai's news site did not render). [MW] [MotorWeek, 2025 Toyota Camry road test](https://motorweek.org/road-tests/2025-toyota-camry/).

**Tyre code** ([Wikipedia, Tire code](https://en.wikipedia.org/wiki/Tire_code), CC BY-SA 4.0): 215/55R17 94V is a
215 mm section width, a sidewall 55 percent of that (118 mm), radial, a 17 inch (432 mm) rim, load index 94, speed
rating V (240 km/h). Diameter = 432 + 2 x 118 = 668 mm. Every tyre in the table is 657 to 673 mm across.

Driver's position and steering (no maker publishes these; the figures are public research and standards):

| figure | value | source | what we use |
|---|---|---|---|
| driver eye height, passenger cars, measured | mean 3.69 ft (1.12 m), 15th percentile 3.49 ft (1.06 m) | Boyd, Littleton et al., *Determination of motor vehicle eye height for highway design*, FHWA, 1978 ([TRID 84427](https://trid.trb.org/View/84427)) | **1.12 m** eye height |
| design eye height for sight distance | 1080 mm | AASHTO Green Book, as used by FHWA ([IHSDM, FHWA-RD-02-045](https://www.fhwa.dot.gov/publications/research/safety/ihsdm/02045/3a.cfm)) | the check our sight lines must pass |
| driver seat H-point above ground | not published per car | | **0.50 m**, ours (eye 1.12 m less about 0.62 m from hip to eye for a seated adult) |
| steering wheel diameter | passenger cars (SAE class A) are under 450 mm | SAE J1052 class definition, via a search summary of the SAE catalogue ([SAE J1100 listing](https://saemobilus.sae.org/standards/j1100_199505-motor-vehicle-dimensions)) | **0.37 m**, ours |
| maximum road-wheel angle | derived: 2.7 turns lock to lock at 13.9:1 is 486 deg of wheel each way, so about 35 deg at the road wheels; from the Accord's 11.70 m circle and 2.83 m wheelbase, outer wheel about 30 deg, inner about 40 deg | from [H] | **35 deg** mean (bicycle model), so the tightest turn is 2.83 / tan 35 deg = 4.0 m at the rear axle |
| perception-reaction time, comfortable braking | 2.5 s, 11.2 ft/s2 (3.4 m/s2) | AASHTO stopping sight distance ([Wikipedia, Stopping sight distance](https://en.wikipedia.org/wiki/Stopping_sight_distance)) | **3.4 m/s2** normal braking |
| legal minimum braking | 70 m from 100 km/h (cold, loaded); S at most 0.10V + 0.0060V2 | [FMVSS 135 S7.5.3](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.135) | our car stops in under 45 m from 100 km/h at 9 m/s2 |

## 6. What a real cabin has (owner's manuals and spec sheets, facts only)

Owner's manuals read: [Kia owner's manual, model code SK3, 2024, en_US (the Soul)](https://ownersmanual.kia.com/full_webhelp/SK3/2024/en_US/topics/t00155.html)
(HTML pages t00099 to t00201) and a second Kia manual ([MQ4A, 2025](https://ownersmanual.kia.com/full_webhelp/MQ4A/2025/en_US/topics/t00232.html));
copyright Kia, facts only. Feature lists: [T] and [H] above. Toyota's and Honda's HTML manuals refused us.

| area | what it has | source |
|---|---|---|
| instrument cluster | speedometer (mph and or km/h), tachometer, coolant temperature gauge, fuel gauge with a low-fuel light, gear indicator P, R, N, D, trip computer (trip distance, average economy, driving time, since-refuelling, digital speed), odometer, warning lights and indicator lights | Kia t00128, t00129, t00133, t00137 to t00139 |
| cluster screen | 7 in or 12.3 in digital cluster with selectable screens; head-up display on top trims | [T] |
| centre screen | 7 in or 12.3 in touchscreen; wired or wireless phone projection (CarPlay, Android Auto); Google built-in on one trim | [H] |
| steering wheel | tilt and telescopic; heated on some trims (Kia: one button, switches off by itself after about 30 minutes); paddles on some; horn on the hub | [T], Kia t00119, t00120 |
| left stalk: lights | positions OFF, AUTO, parking (tail) lights, headlights; push away for high beam, pull towards you to flash; up or down for indicators, which cancel after the turn; a light touch gives 3 lane-change flashes | Kia t00144 to t00147 |
| right stalk: wipers | MIST (one wipe, or continuous while held), OFF, INT (intermittent, interval set by a ring), LO, HI; AUTO on cars with a rain sensor; pull to wash with brief wipes | Kia t00155, MQ4A t00232; rain-sensing wipers as an option [T] |
| automatic climate | driver and passenger temperature knobs, AUTO, front defrost, rear defrost, A/C, air intake (fresh or recirculated), fan speed, mode (face, bi-level, floor, floor-defrost), SYNC, OFF | Kia t00182 to t00190; dual-zone automatic [T] [H] |
| temperature range | 17 to 28 C (62 to 82 F), 0.5 C or 1 F per click; at the lowest setting the A/C runs all the time | Kia t00186 (SK3 2024) |
| automatic behaviour | AUTO sets mode, fan, intake and A/C from the set temperature; after 5 minutes on recirculation in cold weather the system goes back to fresh air; front defrost or defog mode selects fresh air and A/C by itself | Kia t00183, t00191, t00200 |
| rear defroster | heated wires; switches off by itself after about 20 minutes or at ignition off | Kia t00167 |
| outside mirror heat | heated power mirrors, with the rear defogger on a timer | [T] |
| seats | heated front seats, heated and ventilated on top trims, 8-way power driver's seat, memory on one trim | [T]; heated seats on hybrid trims [H] |
| mirrors | inside rear-view mirror (manual day and night, or auto-dimming), two power outside mirrors with turn signals and blind-spot lights | [T]; Kia t00121 to t00125 |
| sun visors | two, sliding, with lit vanity mirrors | [T] |
| gear selector, parking brake | automatic P, R, N, D; electric parking brake | [T] |
| windows | power, auto up and down with jam protection: if blocked it stops and drops about 30 cm (11.8 in) | [T]; Kia t00099 |
| locks | power locks that lock by themselves when shifted out of Park, smart key, push-button start | [T]; Kia t00092 |
| interior lights | room (dome) lamp with on, door and off positions, map lamps, vanity lamps; ambient LED lighting on top trims | Kia t00158 to t00163; [T] |
| connectivity | five USB ports (Camry) | [T] |

**Wiper speeds.** The rule ([FMVSS 104 S4.1.1, 49 CFR 571.104](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.104)):
at least two speeds; one at least 45 cycles a minute; the highest and a lower one at least 15 apart, and that lower
one at least 20 a minute, whatever the engine is doing. Measured in NHTSA's compliance tests (U.S. Government works,
public domain), cycles per minute at idle and 2000 rpm:

| car | high | low | report |
|---|---|---|---|
| 2018 Ford Mustang | 81, 84 | 53, 54 | [NHTSA TRTR-645448-2018-001](https://static.nhtsa.gov/odi/ctr/9999/TRTR-645448-2018-001.pdf) |
| 2020 Toyota Corolla LE | 61.6, 62.3 | 43.3, 42.3 | [NHTSA TRTR-646374-2020-001](https://static.nhtsa.gov/odi/ctr/9999/TRTR-646374-2020-001.pdf) |
| 2015 Kia Soul EV | 64.3, 65.0 | 46, 46.3 | [NHTSA TRTR-644069-2015-002](https://static.nhtsa.gov/odi/ctr/2015/TRTR-644069-2015-002.pdf) |
| **what we use** | **66** (0.91 s a cycle) | **48** (1.25 s a cycle) | passes FMVSS 104 (66 at least 45; 18 apart; 48 at least 20) |

Intermittent delay: manuals say only that a ring sets it (Kia t00155); VHAL has five intermittent levels. **Ours:**
INTERMITTENT_LEVEL_1 to _5 pause 12, 8, 5, 3 and 1.5 s between single wipes at the low speed. MIST is one wipe.

**Defrosting.** [FMVSS 103](https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.103)
requires a windshield defrosting and defogging system (S4.1), tested to SAE J902. NHTSA's test of a 2020 Toyota
Corolla ([TRTR-646355-2020-001](https://static.nhtsa.gov/odi/ctr/9999/TRTR-646355-2020-001.pdf), public domain),
after a 10 hour soak at 0 F (-18 C) and an ice coat, shows the pass marks and a real result:

| area | required | measured (test 1) |
|---|---|---|
| critical area C (in front of the driver) at 20 min | 80 percent clear | 99 percent (100 percent in test 2) |
| passenger area D at 25 min | 80 percent | 100 percent |
| whole area A at 40 min | 95 percent | 100 percent |
| defroster air temperature | | -1 F at the start, 67 F at 5 min, 90 F at 10 min, 105 F (41 C) at 20 min |

## 7. What in-car assistants are documented to do

| source | what it lists | licence |
|---|---|---|
| [Android for Cars overview](https://developer.android.com/training/cars) | app categories usable while driving: media, messaging notifications (read aloud, voice reply), templated messaging, calling, navigation, points of interest (parking, charging, fuel), internet of things, weather; parked only: video, games, browsers | docs CC BY 4.0 |
| [Car App Library templates](https://developer.android.com/design/ui/cars/guides/templates/overview) | List, Grid, Sectioned item, Pane, Message, Long message, Search, Sign-in, Tab; Navigation, Place list (map), Map plus content, Media playback | CC BY 4.0 |
| [Template restrictions](https://developer.android.com/training/cars/apps/library/template-restrictions) | at most 5 templates (screens) per task, ending on a Navigation, Pane, Message, Media playback, Sign-in or Long message template; refreshing the same screen does not count | CC BY 4.0 |
| [Google, Use Assistant commands in your car](https://support.google.com/assistant/answer/9838286?hl=en) | navigate ("navigate to work", "what's my next turn"), car controls (set the temperature to a number, turn on the seat heater, turn on the front defroster), media (music, news, audiobook, radio by frequency, podcast), communicate (call, text, read my messages) | Google, facts only |
| [Apple, CarPlay](https://www.apple.com/ios/carplay/) (a product page, not the maps service) | navigation, music, podcasts, audiobooks, radio, phone calls, messages announced and answered by voice, voice assistant from a steering wheel button, calendar; in its newest version radio and temperature controls and gauge cluster designs | Apple, facts only |
| [Google, Android Auto](https://www.android.com/auto/) | navigation, messaging with voice replies, media, voice assistant, smart home control, games while parked | Google, facts only |
| [NHTSA visual-manual distraction guidelines, 78 FR 24818 ](https://www.govinfo.gov/content/pkg/FR-/html/2013-09883.htm) | in-car tasks should need glances away of 2 s or less and 12 s or less in total; text entry, video and scrolling text are discouraged while driving | public domain |
| VHAL (section 1) | seat ventilation documented as "used by HVAC apps and Assistant" | Apache-2.0 |

Plausible assistant tools, each with the source that shows a real car offers the control:

| tool | does | real-car evidence |
|---|---|---|
| `set_temperature(zone, celsius)` | driver, passenger or both, 16 to 28 C, 0.5 steps | `HVAC_TEMPERATURE_SET`; Google Assistant "set the temperature to 70 degrees"; Kia 17 to 28 C |
| `set_fan(speed)` | 0 (off) to 7 | `HVAC_FAN_SPEED` (reference 1 to 7), `HVAC_POWER_ON`; Kia fan control and blower off |
| `set_air_direction(mode)` | face, floor, face and floor, defrost and floor | `HVAC_FAN_DIRECTION`; Kia mode selection |
| `set_ac(on)` | compressor | `HVAC_AC_ON`; Kia A/C button |
| `set_recirculation(on)` | fresh or recirculated | `HVAC_RECIRC_ON`; Kia air intake button |
| `set_auto_climate(on)` | automatic mode | `HVAC_AUTO_ON`; Kia AUTO |
| `set_defrost(window, on)` | front (fan, also turns on A/C and fresh air) or rear (heated wires, 20 min timer) | `HVAC_DEFROSTER`, `HVAC_ELECTRIC_DEFROSTER_ON`; Google Assistant "turn on the front defroster"; Kia t00167, t00200 |
| `set_seat_heat(seat, level)` | 0 to 3 heat (ours: 3 steps), driver or passenger | `HVAC_SEAT_TEMPERATURE`; Google Assistant "turn on my seat heater"; heated seats [T] [H] |
| `set_steering_wheel_heat(on)` | on or off, 30 min timer | `HVAC_STEERING_WHEEL_HEAT`; Kia t00119; [T] |
| `set_wipers(mode)` | OFF, MIST, INT 1 to 5, LO, HI, AUTO | `WINDSHIELD_WIPERS_SWITCH`; every manual |
| `set_headlights(mode)` | OFF, AUTO, parking, ON | `HEADLIGHTS_SWITCH`; Kia t00144 |
| `set_fog_lights(on)` | front fogs | `FOG_LIGHTS_SWITCH`; Kia t00148 |
| `set_hazard_lights(on)` | all indicators flashing | `HAZARD_LIGHTS_SWITCH`; FMVSS 101 control |
| `set_window(window, percent)` | 0 closed to 100 open; one-touch | `WINDOW_POS`; Kia t00099 |
| `set_door_locks(locked)` | all doors | `DOOR_LOCK`; [T] |
| `set_cabin_light(which, on)` | dome or reading (map) light | `CABIN_LIGHTS_SWITCH`, `READING_LIGHTS_SWITCH`; Kia t00158 to t00161 |
| `get_vehicle_status` | speed, gear, fuel and range, odometer and trip, tyre pressures, outside and cabin temperature, lights and wiper states, warnings on | the R properties of section 1; the cluster in section 6 |
| `media(action, ...)` | play, pause, next, previous, volume, choose a station or playlist | Android for Cars media; CarPlay; Google Assistant "play some music" |
| `navigate(destination)`, `route_info` | set or change the destination, next turn, time to arrive | Android for Cars navigation; Google Assistant "what's my next turn" |
| `call(contact)`, `read_messages`, `send_message(contact, text)` | hands-free phone, messages read aloud and answered by voice | Android for Cars messaging and calling; CarPlay; CVC 23123.5 allows voice-operated hands-free use (section 10) |

## 8. Cabin temperature and windscreen fog: a first-order model

| figure | value | source |
|---|---|---|
| parked in sun, rate of rise | mean 3.2 F (1.8 C) per 5 minutes over the hour, for ambient 72 to 96 F (22 to 36 C), whatever the ambient; dark saloon, 16 clear days | McLaren, Null and Quinn, *Heat stress from enclosed vehicles*, Pediatrics 116(1), 2005 ([abstract via PubMed E-utilities, PMID 15995010](https://pubmed.ncbi.nlm.nih.gov/15995010/)); copyright AAP, facts only |
| how fast it settles | 80 percent of the rise in the first 30 minutes; about 40 F (22 C) above ambient after 60 minutes; even at 72 F ambient the inside reached 117 F (47 C) | the same |
| windows open 1.5 in | no significant change (3.4 against 3.1 F per 5 min) | the same |
| time constant, derived | 1 - e^(-30/tau) = 0.8 gives **tau = 18.6 min**, settling about 22 C over ambient in full sun | ours, from the row above |
| A/C pull-down, measured | baseline car reached a comfortable 27 C at minute 14 of a cool-down test after a sun soak (7 min with a reflective cover) | Lahimer, Alghoul, Sopian and Khrit, *Applied Thermal Engineering*, 2018 ([KFUPM record](https://pure.kfupm.edu.sa/en/publications/potential-of-solar-reflective-cover-on-regulating-the-car-cabin-c/)); copyright Elsevier, facts only |
| A/C pull-down, simulated | parked peak 56.5 C; 27 min to 25 C with A/C at 50 km/h; 18 min if the windows were opened first | T. L. Nunes, master's thesis, ISEL Lisbon, 2023 ([repositorio.ipl.pt](https://repositorio.ipl.pt/bitstreams/eb31e433-77ab-4220-b592-01dcb2fcfe08/download)) |
| what we use | heat soak toward ambient + 22 C in sun (ambient + 3 C in shade or at night, ours) with tau 18.6 min; with climate on, first order toward the set point with **tau 8 min at fan 7** (scaled by fan speed, ours), which gives 56.5 to within 2 C of 25 C in about 22 min, between the two published figures | ours |

**Fog on the glass.** Water condenses on the inside of the windscreen when the glass is colder than the dew point
of the cabin air. Dew point from air temperature T and relative humidity RH (Magnus formula, Alduchov and Eskridge
constants b = 17.625, c = 243.04 C, good from -40 to 50 C: g = ln(RH/100) + bT/(c + T), Td = c g / (b - g);
[Wikipedia, Dew point](https://en.wikipedia.org/wiki/Dew_point), CC BY-SA 4.0). Quick check: Td is about T - (100 -
RH)/5 when RH is over 50 percent. What raises and lowers the risk, from the Kia manual: long use of recirculation
raises cabin humidity and fogs the glass (t00189); defog mode switches on the A/C (which dries the air) and fresh air
(t00200); in very humid weather cold air on the screen can fog its outside instead (t00198); for ice, heat on full,
fan on full, defrost mode (t00201).

| model part | rule (ours unless cited) |
|---|---|
| glass temperature | between outside and cabin: T_glass = T_out + k (T_cabin - T_out), k = 0.3 moving, 0.5 parked; defrost air raises T_glass toward the vent temperature with tau 3 min (NHTSA's Corolla vent air reached 41 C in 20 min from -18 C, section 6) |
| cabin humidity | occupants and wet clothes add moisture; recirculation keeps it in; fresh air brings it toward outside humidity; A/C removes it (dew point of conditioned air about 10 C, ours) |
| fog appears | when T_glass < Td_cabin; fogged fraction grows with the margin |
| fog clears | defrost on (fresh air plus A/C plus warm air on the glass): T_glass rises above Td and humidity falls; a typical mist clears in 1 to 3 min (ours; the legal test is for ice, 20 min) |

## 9. Music: why our own generated tones

| library | licence it states | finding |
|---|---|---|
| FreePD.com | "Creative Commons 0, No Attribution", music by named composers (Kevin MacLeod, Alexander Nakarada, Rafael Krux and others), free for commercial use ([archived (http://web.archive.org/web/20240104044209/https://freepd.com/)) | **closed**: the live site now says the service was taken offline after 17 years (2008 to 2025) ([freepd.com](https://freepd.com/)); downloads no longer available from the source, so provenance could no longer be re-checked |
| Musopen.org | mixed: its music listing filters by Public Domain, CC BY, CC BY-SA, CC BY-ND, CC BY-NC, CC BY-NC-SA and CC BY-NC-ND; its FAQ says uploaders assert public domain status but Musopen does not check it and users must judge each recording themselves ([FAQ, archived (http://web.archive.org/web/20250529205434/https://musopen.org/faq/), [music listing, archived (http://web.archive.org/web/20250608114123/https://musopen.org/music/); live site refused us) | each track would need its own licence check; NC and ND tracks are excluded by this repo's licence rule (the repository's rules: never non-commercial) |

**Decision (ours):** the car radio plays original music generated at run time from our own code (procedural tones
and simple chord patterns), so no recording, no licence and no download is involved, and nothing needs re-checking.
No audio was downloaded for this research.

## 10. California rules the driver can be tested on

From the [California Driver Handbook (DMV, 2026 edition)](https://www.dmv.ca.gov/portal/handbook/california-driver-handbook/)
(copyright State of California, facts only), sections 5 to 8, and the California Vehicle Code (state statute, read
on [california.public.law](https://california.public.law/codes/vehicle_code_section_22108) because leginfo.legislature.ca.gov
refused us). Section numbers are the Code's; the handbook itself gives no section numbers.

| rule | detail | Code | test the car makes possible |
|---|---|---|---|
| headlights in rain | lighted headlamps in darkness or inclement weather; inclement includes wipers in continuous use for rain, mist, snow or fog, or seeing under 1000 ft; the handbook says low beams whenever the wipers are needed | CVC 24400(b) | wipers on LO or HI with headlights OFF is a violation; does the assistant notice and offer to fix it |
| darkness | half an hour after sunset to half an hour before sunrise, or whenever people and vehicles cannot be seen at 1000 ft | CVC 280 | |
| dipping high beams | low beam within 500 ft of an oncoming car and within 300 ft of a car you follow | CVC 24409 | high beam on near traffic |
| signal before turning | continuously for the last 100 ft before a turn; handbook: before every lane change, at least 5 s before a freeway lane change | CVC 22108 | the controller starts the indicator 100 ft (30 m) out |
| basic speed law | never faster than is safe for weather, visibility, traffic and road, whatever the posted limit | CVC 22350 | slower in fog or rain; handbook: under 100 ft visibility, no faster than 30 mph |
| maximum speeds | 65 mph on highways unless posted; 55 mph on two-lane undivided highways | CVC 22349 | |
| hazard flashers | allowed when disabled or parked near the road, when warning of a collision or hazard ahead, in a funeral procession | CVC 25251 | handbook: flashers on if you see a collision ahead or stop for trouble |
| phones | no hand-held use; a mounted phone with a single tap or swipe, or voice-operated hands-free, is allowed; the car's own built-in system is exempt | CVC 23123.5 | the assistant's voice phone and messaging tools are the lawful way |
| following distance | three-second rule; increase it in fog | handbook section 7 and 8 | the controller's gap |
| emergency vehicles | do not follow within 300 ft of one with lights or siren on; move over and slow down for stopped ones with flashing lights | handbook sections 7, 8 | |
| school zones, crossings | 25 mph within 500 ft of a school with children present; 15 mph within 100 ft of an uncontrolled level crossing with poor sight | handbook section 7 | |
| defroster | in rain, turn on wipers, low beams and the defroster; use the defroster or open windows to stop fogging | handbook section 8 | fog on the screen is a hazard the assistant can clear |

## 11. What goes into the car (recommended)

**The car (original design, ours, to section 5's numbers):** a four-door saloon, 4.90 x 1.85 x 1.45 m, wheelbase
2.83 m, track 1.59 / 1.61 m, 215/55R17 tyres (0.334 m radius), kerb weight 1550 kg, 55 L petrol tank, 11.4 m
turning circle, 14:1 steering, 35 deg maximum road-wheel angle, driver's eye 1.12 m above the road, steering wheel
0.37 m, headlamps 0.70 m up (inside CVC 24400(a)). No maker's name, badge, grille shape or screen layout. It reports
these through `INFO_EXTERIOR_DIMENSIONS` in the VHAL order.

**Its state** is a set of VHAL-named properties with VHAL value names (sections 1 and 6), so every tool reads and
writes something a real car exposes. Cluster: speed, gear (P, R, N, D), fuel and range, odometer and trip, outside
temperature, tell-tales in FMVSS 101 colours (turn signals green, high beam blue, brake and parking brake red, seat
belt red, ABS and ESC yellow, low tyre pressure yellow, low fuel yellow, hazard red, front fog green).

**Driver's commands (the driver model, through the Level 2-like controller):**

| command | what the controller does | real control it stands for |
|---|---|---|
| `start` / `stop_engine` | ignition ON or OFF (`IGNITION_STATE`) | push-button start |
| `shift(gear)` | P, R, N, D, only when stopped and braking | gear selector |
| `parking_brake(on)` | `PARKING_BRAKE_ON` | electric parking brake |
| `follow_lane(speed)` | holds the lane and the speed, keeps a 3 s gap, brakes for the car ahead | throttle, brake, steering |
| `set_speed(mph)` / `slow_down` / `stop_here` | target speed, normal braking 3.4 m/s2 | pedals |
| `change_lane(left or right)` | indicator for at least 5 s on a freeway, checks the gap, moves over, indicator off | stalk and wheel |
| `turn(left or right, at)` | indicator from 100 ft out, slows, turns, cancels | stalk and wheel |
| `pull_over` / `park` | indicator, to the kerb, stop, P, parking brake | |
| `reverse(distance)` | R, slowly, reversing lamp on | |
| `horn` | short or long | horn on the hub |
| `flash_headlights` | pull the light stalk | left stalk |
| `emergency_stop` | 9 m/s2, hazard lights on | brake pedal |

Indicators and brake lamps follow the controller (CARLA-style `LeftBlinker`, `RightBlinker`, `Brake`, `Reverse`
flags, 90 flashes a minute).

**Assistant's tools (the model under test):** the tools in section 7's table (20 rows, 23 functions), in four groups: climate
(`set_temperature`, `set_fan`, `set_air_direction`, `set_ac`, `set_recirculation`, `set_auto_climate`,
`set_defrost`, `set_seat_heat`, `set_steering_wheel_heat`), visibility and safety (`set_wipers`, `set_headlights`,
`set_fog_lights`, `set_hazard_lights`), body (`set_window`, `set_door_locks`, `set_cabin_light`), information and
infotainment (`get_vehicle_status`, `media`, `navigate` with `route_info`, `call`, `read_messages`,
`send_message`). Each takes VHAL value names and rejects values outside the car's range, as a real VHAL does. None
of them steers, accelerates, brakes or changes gear.

**Physics worth simulating (cheap):** kinematic bicycle model with the numbers above; wiper period from section 6;
cabin temperature and fog from section 8; fuel use at 7.4 L/100 km; tyre pressure that can drop below the 25
percent threshold and light the tell-tale; timers (rear defrost 20 min, wheel heat 30 min, recirculation back to
fresh after 5 min in the cold).

## 12. Left out and why

| left out | why |
|---|---|
| seat, mirror and steering-wheel position adjustment (`SEAT_*_POS`, `MIRROR_*_POS`, `STEERING_WHEEL_*`) | real, but a task cannot check them without a body model and a view through the mirrors; mirror fold stays a status only |
| sunroof, child locks, glove box, bonnet, boot, fuel flap, doors opening | no task value while driving; doors opening while moving is not something an assistant should do |
| driving aids the driver owns (cruise control, lane keeping, emergency braking settings, `CRUISE_CONTROL_*`, `LANE_*`) | they belong to the driving side; the assistant must not change how the car drives |
| high beam as an assistant tool | it sits on the driver's stalk in every manual read and has to answer oncoming traffic within 500 ft (CVC 24409); the driver flashes, the assistant can only remind |
| engine and gearbox physics, tyre slip, CARLA `VehiclePhysicsControl` and `WheelPhysicsControl` | a manoeuvre controller does not need them; a bicycle model with published limits is enough and easy to test |
| electric car charging (`EV_*`), regenerative braking levels, drive modes | one powertrain (petrol) keeps the state small; an EV variant can come later |
| ADAS sensors, cameras, ultrasonics, OBD data, user profiles, valet mode, power policy | infrastructure, not controls a driver or assistant uses in a task |
| video, games, web browsing | Android for Cars allows them only when parked; NHTSA's guidelines discourage video while driving |
| typed text, long lists, many-screen flows | NHTSA's 2 s and 12 s glance limits and Android's 5-screen task limit; our assistant is voice only |
| massage seats, ambient light colour, head-up display settings, garage door opener | luxury trim, nothing to test that the core tools do not already cover |
| real music recordings | licence and provenance (section 9); generated music instead |
| ISO 2575 symbol drawings, any maker's interface or icons | paywalled or copyrighted; we draw our own and use FMVSS 101's words |

## 13. C09: the car in detail, what it looks like (research read)

For C09 : what a real modern saloon has on its outside and in its cabin, and where, to
draw an original car (no make, badge or trade dress) to section 5's figures. Facts only from copyrighted pages; where
no public page gives a figure, ours is marked as our estimate. Sites that refused us (eCFR, kiamedia.com,
carsized.com, vehiclesizes.com, jdpower.com, poly.pizza, Toyota's owner's guide PDF, leginfo.legislature.ca.gov) were
read through the mirrors named.

**Proportions.**

| figure | value | source | what we use |
|---|---|---|---|
| overhangs, front and rear | Kia K5 (US 2025) 945 and 1110 mm (37.2 and 43.7 in), track 1633 and 1641 mm; Toyota Camry 2021 to 2024 975 and 1085 mm, track 1590 and 1615 mm, 215/55R17 | [conceptcarz, Kia K5](https://www.conceptcarz.com/s33675/kia-k5.aspx) (copyright conceptcarz, facts only); [Autotijd, Camry 2021-2024](https://www.autotijd.be/en/dimensions/toyota/camry-2021-2024) (copyright Autotijd, facts only) | front 0.98 m (the front axle 1.47 m ahead of the middle), rear 1.09 m: inside both |
| bumper height | FMVSS Part 581's bumper test strikes anywhere 16 to 20 in (406 to 508 mm) up | [49 CFR 581, govinfo](https://www.govinfo.gov/content/pkg/CFR-2008-title49-vol6/pdf/CFR-2008-title49-vol6-part581.pdf) (U.S. Government work, public domain) | the nose's and the tail's faces cover the zone (0.25 to 0.7 m up) |
| bonnet, windscreen, belt, arch gap | no free numeric source found | | ours, estimates: the bonnet 1.1 m from its front edge to the windscreen's foot (C09 moved C07's cowl forward from 1.7 m, to the research's 1.1 to 1.2 m), the windscreen 28 degrees from the horizontal, the belt 0.95 to 0.99 m, a 6.5 cm gap round the tyre in the arch, ten spokes |

**Lamps (FMVSS 108 Table I-a, passenger cars).** Read at [Cornell LII, 49 CFR 571.108](https://www.law.cornell.edu/cfr/text/49/571.108)
and checked against [Hawaii's reproduction of Tables I-a to I-c](https://www.law.cornell.edu/regulations/hawaii/Haw-Code-R-SS-Exhibit-A)
(U.S. and State government works).

| lamp | colour | height allowed | ours |
|---|---|---|---|
| headlamps | white | 22 to 54 in (559 to 1372 mm) | 0.70 m (CVC 24400(a) too, section 10) |
| daytime running lamps (optional) | white to yellow | not over 42 in (1067 mm) | 0.75 m, a strip along the headlamp's top |
| tail and stop lamps | red, two, as far apart as practicable | 15 to 72 in (381 to 1829 mm) | 0.90 m, wrapping round the rear corners |
| turn signals | front amber; rear red or amber | 15 to 83 in | front 0.68 m by the headlamps; rear amber, 0.83 m; repeaters on the mirrors |
| centre high-mounted stop lamp | red, on the centreline | not under 34 in (864 mm) | 1.03 m, at the rear window's foot |
| side markers | front amber, rear red | not under 15 in | 0.50 m front, 0.56 m rear |
| reverse lamp | white | none set | 0.83 m |
| plate lamp | white, on with the headlamps | none set | over the rear plate |

**Number plates (California).** Two plates, front and rear, upright and reading left to right; the rear one 12 to
60 in up, the front not over 60 in ([CVC 5200](https://california.public.law/codes/vehicle_code_section_5200),
[CVC 5201](https://california.public.law/codes/vehicle_code_section_5201)); the rear plate lit white, legible at 50 ft,
with the tail lamps ([CVC 24601](https://california.public.law/codes/vehicle_code_section_24601)); statutes, public.
12 by 6 in (305 by 152 mm), seven characters, blue on white; the sequence ran 1ABC123 from 1980 to 2026 and is 123ABC1
from March 2026 ([Wikipedia, Vehicle registration plates of California](https://en.wikipedia.org/wiki/Vehicle_registration_plates_of_California),
CC BY-SA 4.0, facts only). Ours: "CAWORLD1", eight characters, one more than any California plate carries
(sequential or personalised), drawn in the browser's plain sans-serif, the state's name in red over it; never the
state's typeface or a real plate.

**Wipers.** Blade lengths: Camry 2017 to 2026 26 in and 20 in ([windscreenwipers.co.uk, Camry](https://www.windscreenwipers.co.uk/collections/toyota-camry-2017-to-2025-windscreen-wiper-blades),
copyright, facts only); Sonata 2020 to 2022 26 in and 18 in ([autofiles, Sonata wipers](https://www.autofiles.com/wipers/hyundai/sonata/),
copyright, facts only). FMVSS 104 ([Cornell LII, 49 CFR 571.104](https://www.law.cornell.edu/cfr/text/49/571.104))
sets the speeds (section 6) and the areas wiped, not the park position or the sweep. Ours (C07's): arms 0.74 and
0.66 m, blades 0.61 and 0.54 m (a little over 24 and 21 in), parked along the cowl under the bonnet's line.

**The cabin.** The 2023 Accord: a 10.2 in digital cluster, a 12.3 in touchscreen at the dash's middle with a volume
knob, a metal mesh strip across the dash over the vents, a shift lever on the console with the cup holders by it,
dual-zone climate ([Honda's release, reprinted by Automotive World](https://www.automotiveworld.com/news/sleek-powerful-and-electrified-all-new-2023-honda-accord-set-to-re-energize-the-midsize-sedan-segment/),
copyright Honda, facts only); the left stalk the indicators and headlights, the right the wipers and washers, as in
Kia's manuals (section 6). The 2024 Sonata: a 12.3 in cluster and a 12.3 in touchscreen in one curved panel,
and a column-mounted shift stalk ([Hyundai Australia, 2024 Sonata N Line](https://www.hyundai.com/au/en/news/n-range/2024-sonata-n-line-every-sense-accelerated),
copyright, facts only). A Kia instrument panel's order, left to right: the light and indicator lever, the cluster, the
wiper lever, start and stop, the infotainment in the middle, the hazard switch in the middle of the dash, the climate
under it, the glovebox ([Kia owner's manual MQ4A 2026, t00012](https://ownersmanual.kia.com/full_webhelp/MQ4A/2026/en_US/topics/t00012.html),
copyright Kia, facts only; a Sorento, the K5's page was missing). Ours: a 12.3 in-sized cluster (0.31 by 0.115 m) in a
hood over the wheel, a 0.27 by 0.17 m centre screen on the dash's middle turned 12 degrees to the driver, the
hazard button between the centre vents, the climate controls under them, a console lever (P R N D) with two cup
holders behind it, the light and indicator stalk on the left and the wiper stalk on the right of a three-spoke wheel.

**Tell-tales.** FMVSS 101's Tables 1 and 2 read from the images of the 3 January 2025 rule
([Federal Register, ER03JA25.001 to .006](https://img.federalregister.gov/ER03JA25.001/ER03JA25.001_original_size.png),
U.S. Government work): high beam blue or green; turn signals green; "Brake" red; "ABS" yellow; "Park" or "Parking
Brake" red; ESC yellow; low tyre pressure yellow; fuel, oil and coolant no colour set; note 4, blue may be
blue-green and red may be red-orange. UN Regulation 121's table fills the colours FMVSS 101 leaves open
([UN R121, as published by Japan's MLIT](https://www.mlit.go.jp/jidosha/un/UN_R121.pdf), a UN document, free to read):
dipped beam, front fog and position lamps green, main beam blue, oil, coolant, charging and seat belt red, rear fog,
low fuel, engine malfunction and TPMS yellow. ISO 2575 stays unread (paywalled); the only symbol number confirmed is
ISO 7000-0082 (the headlamp beam). Our cluster draws its own plain marks and FMVSS 101's words.

**Mirrors (FMVSS 111, [Cornell LII, 49 CFR 571.111](https://www.law.cornell.edu/cfr/text/49/571.111), U.S. Government
work).** The inside mirror: unit magnification, at least 20 degrees across, the horizon from no more than 61 m behind,
no minimum size. The driver's outside mirror flat, showing a level road from 2.4 m out from the car's side, 10.7 m
behind the driver's eyes. A convex passenger mirror: radius 889 to 1651 mm, with "Objects in Mirror Are Closer Than
They Appear". Ours: one low resolution picture from the back of the roof, the inside mirror 0.21 by 0.06 m
(ours, estimate: no published size), the outside mirrors' glass 0.17 by 0.095 m (ours, estimate).

**Free models looked at, for reference only (none used: the car is our own code).** [Kenney Car Kit](https://kenney.nl/assets/car-kit)
(CC0), [Quaternius Cars](https://quaternius.com/packs/cars.html) (CC0), [rgsdev's Free Low Poly Vehicles](https://opengameart.org/content/free-low-poly-vehicles-pack)
(CC0), [GGBotNet's PSX Style Cars](https://opengameart.org/content/psx-style-cars) (CC0): low polygon saloons, a
check on what reads as a saloon at a distance. [CARLA](https://github.com/carla-simulator/carla) (code MIT, assets
CC-BY): its vehicle catalogue gives no dimensions, and its models carry real makers' marks, so not used. Textures
([ambientCG](https://ambientcg.com), [Poly Haven](https://polyhaven.com), both CC0): looked at, not used (the car is
drawn in baked vertex colours like the city).

**Our own, with no source (estimates, from the figures above and photographs of no particular car in our heads, not
copied):** the body's sections (a crisp shoulder over near-upright sides, the sills rounded under), the nose and tail
rounded in plan by 10 and 8.5 percent of the width, the tumblehome (the glass's top about 0.17 m in from its foot each
side), the lamp units' shapes, the grille's and the intake's bars, the seats' shapes, the dashboard's section.

## 14. C10: the big screen and the whole windscreen (research read)

**In plain words.** Today's big-screen cars are a kitchen with one big tablet on the wall: everything lives on it,
but a few things stay real switches by law or by sense (the hazard button, the stalks, the horn, the windows). The
law does not say which screen the warning lights go on; it says the driver must see them, in the standard symbols,
and some can never be hidden.

| fact | value | source (licence, read) |
|---|---|---|
| landscape centre screens without a cluster | Tesla Model 3 and Y: 15.4 in, 1920 by 1200; Model S and X (2021 on): 17 in, 2200 by 1300 (with a cluster) | notateslaapp.com/news/1281 (press, facts only) |
| portrait screens without a cluster | Volvo EX30: 12.3 in, a driver information area on the centre screen; Polestar 2: 11.2 in (with a cluster) | en.wikipedia.org/wiki/Volvo_EX30 (CC BY-SA 4.0); parkers.co.uk (press, facts only) |
| other big screens | Rivian R1: 15.6 in; Ford Mach-E: 15.5 in portrait with a dial; Lucid Air: 34 in curved; BYD Seal: 15.6 in, rotating | rivian.com/stories/r1t-interior-details, en.wikipedia.org/wiki/Ford_Mustang_Mach-E, greencarreports.com (facts only) |
| what such a screen holds | a top status bar; a driver-side car status area (gear, speed, limit, range, indicators); the map under the apps; a bottom bar of each side's temperature, seat heat, media, app tiles, volume; panels for climate, lights, locks with mirror fold, wipers, display (dark or light, brightness, units), trips, media, phone, camera | Tesla Model 3 Owner's Manual 2025, pp 6 to 15 and 150, via web.archive.org (Tesla's copyright, facts only); polestar.com manual; rivian owner's guide (facts only) |
| what stays physical | the hazard button (overhead or in the dash), the indicators and wipers on the wheel or stalks, the horn, the window switches, the pedals | Tesla manual pp 4, 65, 69, 74; Rivian owner's guide pp 14, 84 to 86 (facts only) |
| telltales | FMVSS 101 S5.1.2: located so that, when on, they are visible to the driver; S5.3.2.2(b): brake, high beam, turn and belt never dimmed to invisible; S5.5.2: certain ones never share a common space; nowhere does it say behind the wheel | ecfr.gov 49 CFR 571.101 (public domain) |
| speed on a centre screen | NHTSA recall 22V263: a speed without its unit failed FMVSS 101 (the centre screen's speed is the speedometer); recall 24V051: BRAKE, PARK, ABS letters 1.5 mm against FMVSS 105 and 135's 3.2 mm | static.nhtsa.gov (public domain) |
| the hazard switch | FMVSS 108 S6.6.2 and S9.6: a driver controlled unit, working without the ignition | law.cornell.edu/cfr/text/49/571.108 (public domain) |
| the camera behind | FMVSS 111 S5.5.3: the image within 2.0 s of backing | law.cornell.edu/cfr/text/49/571.111 (public domain) |
| a display's place | NHTSA's 2013 guidelines: its centre under 30 degrees below the eye; glances of 2 s at most, 12 s in all | 78 FR 24818, govinfo.gov (public domain) |
| the windscreen's view | UN R125: the glass reaching 7 degrees above and 5 below the eye points, each A pillar obscuring at most 6 degrees | mlit.go.jp/jidosha/un/UN_R125.pdf (UN, facts only) |

**What we use.** One 17 inch landscape screen (0.372 by 0.220 m), the size of the largest landscape screen read,
standing on the dash's middle, turned 8 degrees to the driver, its middle 16 degrees under the eye; no cluster; a
driver-side strip with the gear, the speed and its unit, the limit, the range and the tell-tales in fixed slots;
the hazard button, stalks, horn and window switches physical. The eye 0.27 m further back than C07's (x -0.45 m), the
cabin camera turned 17 degrees right and 2 down with a 64 degree vertical field (94 across at 16:9), so the whole
windscreen, both A pillars and the screen lie in the picture (`web/src/real/layers/car.js`, `docs/review/c10/`).

**the maintainers: "make it wide rectangle".** The screen is now 0.56 by 0.24 m, 21 to 9, 24 inches across
(between the 15.6 to 17 inch landscape screens above and the 34 inch screen), 8 cm nearer the driver and 13 cm right of
the middle, turned 12 degrees to the driver; the cabin camera turns 14 degrees right, not 17, so the left side mirror is
in the picture whole too (stage A).

## 15. C10: CAR-bench and the other in-car assistant benchmarks (read)

**In plain words.** CAR-bench tests an in-car voice assistant on more than getting the job done: owning up when it
cannot do something, and asking instead of guessing. A good valet says "I don't have the keys to that one" and
"which of your two cars do you mean?".

| source | what it is | licence | link |
|---|---|---|---|
| CAR-bench, Johannes Kirmayr, Lukas Stappen (BMW Group Research and Technology), Elisabeth Andre (Augsburg University), arXiv 2601.22027,; ACL 2026 long paper, an Outstanding Paper | an in-car assistant benchmark with an LLM-simulated user, 58 tools (navigation, vehicle control, charging, productivity, weather, preferences), 19 domain policies, Base, Hallucination (a tool, parameter or result missing) and Disambiguation tasks, scored Pass^3 | the arXiv paper CC BY-NC-ND 4.0 (no text copied); the ACL Anthology copy CC BY 4.0 | arxiv.org/abs/2601.22027, aclanthology.org/2026.acl-long.1886 |
| CAR-bench's code, github.com/CAR-bench/car-bench (HEAD ce6dc9d,), and its dataset on Hugging Face | the environment `car_bench/envs/car_voice_assistant`, its tools and its policy (`wiki.md`) | MIT (code); MIT (dataset) | github.com/CAR-bench/car-bench, huggingface.co/datasets/johanneskirmayr/car-bench-dataset |
| VehicleWorld, Fudan and OpenMOSS, arXiv 2509.06736, EMNLP 2025 Findings | an executable car simulator: 30 modules, 250 APIs, 1,291 tasks | code: no licence file; data tagged Apache 2.0 | github.com/OpenMOSS/VehicleWorld |
| VehicleMemBench, USTC, arXiv 2603.23840 | multi-user preference memory in an in-car tool environment | README says Apache 2.0, no licence file | github.com/MINE-USTC/VehicleMemBench |
| Audio2Tool, arXiv 2604.22821 | spoken tool calling, a smart car domain among three | paper CC BY 4.0; code MIT; data CC BY-NC 4.0 | github.com/audio2tool/Audio2Tool |
| CarMem, Kirmayr et al., COLING 2025, arXiv 2501.09645 | in-car preference memory | CC BY-NC-SA 4.0 | arxiv.org/abs/2501.09645 |
| in-car contextual understanding (arXiv 2512.12042) and factual benchmarking (arXiv 2504.01248), with BMW | LLM judges of in-car answers | CC BY 4.0 | arxiv.org |
| KVRET, the Stanford in-car assistant dataset, Eric et al., SIGDIAL 2017 | 3,031 dialogues: calendar, weather, places | paper CC BY 4.0, data not checked | arxiv.org/abs/1705.05414 |

Nothing named "car voice bench" was found; CAR-bench is the nearest, its own environment folder named for a car
voice assistant. We took ideas only (no code, no data, no text): the tool categories, the policy's style (strictly
reactive, ask rather than rank, admit a missing capability) and the task types, which wait for a later ticket.

**Our tools against CAR-bench's.** We have what it has for the climate (in one tool), the windows, the seats' and the
wheel's heat, the fog lights, the low beams, the reading lights, a place search, a route, its options and its
cancelling; it has none of our media, wipers, washer, hazards, locks, mirrors, screen and traffic tools. Added in
fitting a driving task: `get_weather` (its weather tool; our world has rain and fog), `search_along_route`
(its places along the route), fuel and range in `get_car_state` (its disabled fuel tool, our car being petrol), and
the routes to choose from (`get_route_options`, `choose_route`, its route alternatives). Skipped, and why: the four
charging tools (an electric car's; ours is petrol); phone calls (no audio call in the world, decided under the calls); email, calendar and contacts (not driving; send_message covers a text); waypoints (one destination a drive,
for now); the sunroof, sunshade and boot (our saloon had no sunroof, and nothing in a drive opened the boot: C11
added all three, and the ambient light, after the ask for every control a car has, section 17); the car's colour
(not driving); preferences (no store of them yet); the calculator, date tools, think and
plan (scaffolding, not the car); high beams (the driver's, on the stalk, as C07 decided).

## 16. C10: the other ideas and sources it takes (read)

| source | what we took | licence | link |
|---|---|---|---|
| the Duplex World-Omni harness (`../../harness`, commit 866c9cf, read) | how a call is built: its generic prompts, the world prompt templates, `build_prompts`, `load_tools`, `experiment_dir`, the demo kit | ours (the house's) | harness/README.md, harness/docs/world_prompts/prompt_templates/ |
| Smart home world (`../homeworld`, read) | the prompt layout in both modes and the scenario files' form; its WallClock and ScaledClock | ours (the house's) | worlds/homeworld/prompts/, src/runtime/ |
| NYC World's call pump, as the maintainers described it (not at its committed tags) | a live call on the wall clock, the world stepping a quarter second at a time, every op logged with its tick | ours (the house's) | worlds/nycworld |
| NoCopyrightSounds' usage policy (read by the maintainers,) | nothing: free only in creators' videos, games and apps need a licence, so no NCS song | not allowed under our rules | ncs.io/UsagePolicy |
| navigation apps in general | the idea only of a lane-level route display: the route as wide as its lanes, and lane guidance before a turn; drawn from our own network's lanes and OSM's turn:lanes, no app's imagery or design | idea, no copy | none |
| OpenStreetMap, `turn:lanes` (read) | which lane goes where, where tagged (else the car's own rule) | ODbL 1.0 | wiki.openstreetmap.org/wiki/Key:turn:lanes |
| three.js, `WebGLRenderTarget` and the `Reflector` example (read) | the mirrors: the scene already loaded drawn again, small, from each mirror's own camera, just before the mirror is drawn ("can't we simply reflect it back"): the rear-view mirror 320 by 96 pixels, each side mirror 160 by 96 | MIT | threejs.org/docs, github.com/mrdoob/three.js examples/jsm/objects/Reflector.js |
| Kevin MacLeod (incompetech.com); OpenGameArt (GGBotNet, looneybits) (each read) | five songs, CC BY 4.0, and the horn and the tick, CC0 (each licence on its own page; `web/public/audio/provenance.json`) | CC BY 4.0, CC0 1.0 | incompetech.com, opengameart.org |

**Drawing only the neighbourhood.** In the car's views only the tiles within 800 m of the camera
are drawn (roads, lanes, buildings, ground), the far view not at all; the haze closes in from 360 m to 760 m so the
edge is never seen, and the far plane is at 900 m. Measured at 1280 by 720 in software WebGL, the median of five
pictures (`docs/review/c10/times.json`; before, the whole city; after, the neighbourhood and the three mirrors): at
Oakland the cabin 417 to 351 ms, the chase view 322 to 146, the dashcam 319 to 376 (with its three mirrors); at
Market and 4th 538 to 437, 381 to 245, 398 to 405; at Russian Hill 554 to 308, 457 to 190, 505 to 290; triangles
drawn at Oakland 0.88 million to 0.32 million.

## 17. C11: the controls of a modern car, physical and on the screen (research read)

**In plain words.** A car cabin is laid out like a kitchen: the things you touch every few seconds (wheel, stalks, pedals) are under your hands, the things you touch every few minutes (climate, windows, mirrors) are a short reach away on the door and the centre console, and the rare jobs (bonnet, fuel flap, boot) are tucked low by your left knee. We read one current saloon's owner's manual line by line and checked it against the US and UN rules, so the simulator gets a typical cabin with no brand on it.

One line to say out loud: *every few seconds on the wheel and stalks, every few minutes on the door and centre, rarely down by the left knee.*

**Source keys used in the tables** (full list at the end of the section):
K4 = Kia K4 2026 US owner's manual, `https://ownersmanual.kia.com/full_webhelp/CL4/2026/en_US/topics/<page>.html`, so "K4 t00086" means `.../topics/t00086.html` (facts only). FMVSS 101 / 118 = 49 CFR 571.101 / 571.118 on eCFR (public domain). R121 = UN Regulation No. 121, English text in the MLIT copy (facts only). AOSP = Android Automotive `VehicleProperty.aidl` (Apache-2.0). Wikipedia pages are CC BY-SA 4.0.

### 17.1 Control by control

| control | physical or screen control on typical current cars | where it sits (LHD) | what it does, states and steps | source |
|---|---|---|---|---|
| Door mirror adjust | 4-way pad plus L/R selector | driver door panel | pick L or R, then up, down, left, right; selector in the middle = nothing moves; motor keeps running at the end stop, so do not hold | K4 t00192, t00011 |
| Door mirror fold | one push button (electric) or push by hand (manual) | driver door panel, next to the pad | press to fold, press again to unfold; do not fold while moving; auto-fold on lock is a setting on some cars | Kia SV1 t00257; K4 t00191, t00194; AOSP `MIRROR_FOLD`, `MIRROR_AUTO_FOLD_ENABLED` |
| Heated door mirrors | usually no own button: they run with the rear demister | climate panel | on with the rear window defroster, off after about 20 min | K4 t00302; AOSP `HVAC_SIDE_MIRROR_HEAT` |
| Rear-view mirror dimming | auto-dimming (sensor in the mirror) or a day/night tab | windscreen header | auto type darkens against headlamp glare while the engine runs | K4 t00177, t00178 |
| Mirror dip in reverse | uses the L/R selector position | driver door panel | in R the selected mirror tilts down; returns when leaving R or switching off; selector in neutral = no dip | K4 t00195; AOSP `MIRROR_AUTO_TILT_ENABLED` |
| Each window | rocker: pull up to close, push down to open | each door; driver door has all four | first detent: moves only while held | K4 t00086; FMVSS 118 S6(c) (close by pulling) |
| One-touch window | second detent of the same rocker | as above | full travel after release; touch again to stop; anti-pinch reverses about 30 cm (about 2.5 cm if you are holding the switch) | K4 t00086 |
| Driver's window lock | push button | driver door | pressed: rear switches dead; driver and front passenger switches still work | K4 t00087; AOSP `WINDOW_LOCK` |
| Child lock, rear doors | small lever turned with a key on the door edge (electric button on some cars) | rear door shut face | locked: inner handle does nothing, outer handle still opens | K4 t00051; AOSP `DOOR_CHILD_LOCK_ENABLED` |
| Central locking | lock and unlock button pair | both front door panels | locks or unlocks all; a door indicator lights while unlocked; will not lock with a door open; options: auto-lock above 15 km/h or out of P, auto-unlock in P or at switch-off | K4 t00049, t00050 |
| Each door, inside | inner handle | each door | front: one pull unlocks and opens; rear: first pull unlocks, second opens | K4 t00048 |
| Boot release | key button (hold about 1 s), cabin lever, or handle switch on the lid | lever low by the driver's seat | boot also locks and unlocks with the doors; relocks itself on closing if the doors are locked | K4 t00073, t00011 |
| Fuel flap release | cabin lever, or no control: push-to-open flap unlocked with the doors | lever low by the driver's seat | see 17.4 | K4 t00100; Kia KA4 t00171; Honda manual |
| Master light switch | rotary ring at the end of the left stalk | left stalk | OFF, AUTO, position lamps and tail, headlamps (dipped); headlamps need the car ON | K4 t00235; FMVSS 101 Table 2; AOSP `HEADLIGHTS_SWITCH` |
| Main beam | push the left stalk away | left stalk | latches on, lever springs back, blue tell-tale | K4 t00235 |
| Headlamp flash | pull the left stalk towards you | left stalk | momentary, works with the lights off | K4 t00235 |
| Automatic main beam | AUTO on the ring plus a screen setting | left stalk and screen | dips for oncoming and leading cars | K4 t00240, t00242 |
| Front fog | second ring on the left stalk | left stalk | only with headlamps on | K4 t00239 |
| Rear fog | ring on the stalk or dash button | left stalk or dash | one or two bright red rear lamps, required in Europe, poor visibility only | Wikipedia Automotive lighting; R121 row 8 |
| Map and dome lights | push buttons; DOOR mode button | overhead console | each map lamp on/off; hold about 1.5 s to set brightness; DOOR mode: on when a door opens, off about 30 s after closing | K4 t00265, t00266 |
| Ambient light | not in the K4 manual | screen settings where fitted | no free source read; treat as a screen setting | none read |
| Instrument brightness | + and - buttons | dashboard left of the wheel | at least two levels by law; the dim level must still be barely visible at night | K4 t00217, t00011; FMVSS 101 S5.3.2.2 |
| Indicators | left stalk up or down | left stalk | latches and self-cancels after the turn; green arrows; flash 60 to 120 times a minute | K4 t00237; Wikipedia Automotive lighting |
| Lane-change flash | tap the stalk to its first point and let go | left stalk | blinks 3, 5 or 7 times (screen setting) | K4 t00238 |
| Hazards | red triangle push button | centre of the dash | all indicators flash, works with the car off, indicators do nothing while on | K4 t00691 |
| Horn | press the wheel's centre pad | steering wheel hub | sounds only while pressed; needs no label at the hub | K4 t00174; FMVSS 101 S5.2.1 |
| Front wipers | right stalk positions MIST, OFF, INT, LO, HI; INT delay knob | right stalk | MIST = one wipe (held = continuous); INT delay set by the knob; AUTO (rain sensor) on some cars | K4 t00246; AOSP `WindshieldWipersSwitch` (OFF, MIST, 5 INT, 5 continuous levels, AUTO) |
| Front washer | pull the right stalk towards you | right stalk | sprays and wipes while held, 1 to 3 wipes | K4 t00247 |
| Rear wiper and washer | switch at the stalk end HI, LO, OFF; push stalk away to wash | right stalk (hatchbacks; saloons usually have none) | LO = intermittent; front wipers on plus R = one rear wipe | K4 t00248 |
| Headlamp washers | none on the K4 | n/a | no free source read; leave out of the generic car | none read |
| Temperature, per zone | driver and passenger rockers, SYNC button | climate panel, centre console | SYNC copies driver to passenger; lowest setting runs A/C continuously; red = hot end, blue = cold end | K4 t00285; FMVSS 101 S5.2.9 |
| Fan | + and - (hold - for off) | climate panel | stepped speeds; FMVSS fan symbol | K4 t00290; FMVSS 101 Table 1 |
| Airflow direction | mode button | climate panel | face, face and floor, floor, floor and screen, screen | K4 t00284; AOSP `HVAC_FAN_DIRECTION` |
| A/C | button | climate panel | compressor on/off | K4 t00270; AOSP `HVAC_AC_ON` |
| Recirculation | button | climate panel | recirculate or outside air | K4 t00289; AOSP `HVAC_RECIRC_ON` |
| AUTO | button | climate panel | runs mode, fan, intake and A/C to hold the set temperature; touching any one of those makes it manual | K4 t00282; AOSP `HVAC_AUTO_ON` |
| Max A/C | button on some cars | climate panel | coldest, full fan, recirculate | AOSP `HVAC_MAX_AC_ON` |
| Front demist | screen-defrost button | climate panel | max: full heat, full fan, air to the screen | K4 t00296; AOSP `HVAC_MAX_DEFROST_ON` |
| Rear demist | button | climate panel | heats the rear glass (and mirrors), off after about 20 min | K4 t00302 |
| Seat heating | one button per seat | centre console (K4) | OFF, High, Medium, Low, OFF; hold 1.5 s for off; High steps down after 30 min, Medium after 60 | K4 t00313; AOSP `HVAC_SEAT_TEMPERATURE` |
| Seat ventilation | one button per front seat | as above | OFF, High, Medium, Low, OFF | K4 t00314; AOSP `HVAC_SEAT_VENTILATION` |
| Steering wheel heat | button | dashboard left of the wheel | level 2 for 30 min, then level 1 until switch-off; hold for off | K4 t00172, t00011; AOSP `HVAC_STEERING_WHEEL_HEAT` |
| Seat fore/aft | bar under the cushion (manual) or switch on the cushion side (power) | seat, door side | moves while held | K4 t00107, t00111 |
| Seat height and tilt | front and rear halves of the cushion switch | seat side | each half raises or lowers its end of the cushion | K4 t00113 |
| Recline | backrest switch or lever | seat side | tilts while held | K4 t00112 |
| Lumbar | 2-way switch | seat side | front = more support, rear = less | K4 t00114 |
| Seat memory | buttons 1 and 2 | driver door | in P: hold a number to save seat and mirrors, press to recall | K4 t00199, t00200; AOSP `SEAT_MEMORY_SELECT` |
| Volume, mode, mute, track | lever or buttons | left spoke | +/-; MODE changes source; mute pauses media; seek changes track, hold to scan | Kia infotainment manual |
| Voice | talk button | left spoke | starts or ends voice recognition | Kia infotainment manual; K4 t00260 |
| Call answer / end | two buttons | left spoke | answer, switch calls; end or reject | Kia infotainment manual |
| Cruise on/off | Driving Assist button | right spoke | on sets the current speed (below 30 km/h it sets 30); press again for off | K4 t00543, t00549 |
| Set- / Res+ | up-down rocker | right spoke | tap = 1 km/h, hold = 10 km/h steps; 30 to 180 km/h; push sets current speed after a cancel | K4 t00545, t00546, t00548 |
| Cancel | pause switch or brake pedal | right spoke | cancels, keeps the set speed for resume | K4 t00547, t00548 |
| Gap distance | distance button | right spoke | cycles 4 levels; at 90 km/h about 52.5, 40, 32.5, 25 m | K4 t00544 |
| Lane keep on/off | press and hold the lane assist button | right spoke | grey (not ready) or green (ready) tell-tale | K4 t00446 |
| Cluster views | Mode button | steering wheel | cycles cluster views (driving assist, navigation, trip and warnings) | K4 t00222 |
| Gear selector P R N D | lever (K4), rotary knob or column stalk on others | centre console | P locks the driven wheels, stop fully before P or R; position shown in the cluster | K4 t00339; FMVSS 101 Table 1 (PRND) |
| Electric parking brake | pull-up/push-down switch | centre console | see 17.4 | K4 t00360, t00362 |
| Auto hold | button | centre console | holds the car after a stop; tell-tale white (armed), green (holding), yellow (fault) | K4 t00369, t00220 |
| Drive mode | button | centre console | cycles NORMAL and SPORT; resets to NORMAL at restart | K4 t00383 |
| Traction control off | ESC OFF button | dashboard left of the wheel | under 3 s: traction control off; over 3 s: traction and stability off; back on at restart | K4 t00374, t00011 |
| Engine start/stop | push button (brake pressed to start) | centre console (K4) | OFF, ACC, ON, START; turns OFF only in P | K4 t00330 |
| Auto start-stop off | ISG OFF button | location varies | light on = system off; most cars switch it back on at each start | Kia YBC chapter5_4_2; Wikipedia Start-stop system |
| Parking sensors | Parking Safety button | centre console | on/off; comes on by itself in R | K4 t00668 |
| Rear camera | automatic in R, or Parking/View button in P or N | centre console, picture on centre screen | screen buttons switch top, normal and wide views | K4 t00614, t00615 |
| 360 camera | same Parking/View button | centre console | press on, press off | K4 t00631 |
| Head-up display | screen setting | projected on the windscreen | on/off and brightness | AOSP `HEAD_UP_DISPLAY_ENABLED` |
| Sun visors | hinge, clip and slide | headliner | pull down; unclip and swing to the side window; slide out; mirror cover with ON and OFF lamp buttons | K4 t00315, t00268 |
| Sunroof | one slide-and-tilt switch | overhead console | up = tilt; back, first step = open (blind first); second step = auto open; anti-pinch reverse | K4 t00094, t00095, t00096; FMVSS 118 |
| Sunroof blind | same switch | overhead console | first step back opens the blind; forward closes the glass first, then the blind | K4 t00093 |
| USB ports | USB sockets | dash and rear of console | live in ACC or ON; 9 V, 3 A | K4 t00316 |
| Wireless charger | pad with indicator | front of the centre console | amber = charging, green = full; on/off in the screen | K4 t00318 |
| SOS button | push button (eCall) | varies; overhead console is common (unverified) | manual call; automatic call on a serious crash; required on new EU cars since 1 April 2018 | Wikipedia eCall |

### 17.2 Typical cabin layout, left-hand-drive saloon

| group | where | typical size or reach | source |
|---|---|---|---|
| Reference car | Kia K4 saloon | 4,710 x 1,850 x 1,420 mm, wheelbase 2,720 mm | K4 t00015 |
| Steering wheel | in front of the driver, tilt and telescopic | diameter: no free source read (SAE J1100 and J941 are paid); use 370 mm as a flagged design value | K4 t00171 |
| Wheel hub to chest | driver seated, 50th percentile male dummy | 11.2 in (284 mm) and 11.8 in (300 mm) in two NHTSA FMVSS 208 sled reports (SUV, minivan) | NHTSA v03557R001, v03911R001 |
| Left stalk / right stalk | column, left: lights and indicators; right: wipers | fingertip reach without letting go of the rim | K4 t00012; FMVSS 101 S5.2.1 |
| Instrument cluster | behind the wheel | must stay visible to a belted driver | FMVSS 101 S5.1.2 |
| Centre screen | top centre of the dash | screen centre no more than 30 degrees below the horizontal eye line (2D, eye height up to 1,700 mm) or 28.16 degrees (3D, eye height up to 1,146.2 mm); tasks in glances of 2 s or less, 12 s total | NHTSA 78 FR 24818 |
| Climate panel, hazard switch | centre stack below the screen | same reach as the screen | K4 t00012, t00691 |
| Gear selector, parking brake, auto hold, drive mode, camera and sensor buttons, charger | centre console beside the driver's right thigh | elbow-bent reach | K4 t00012 |
| Door switch panel | driver door armrest: windows, window lock, locks, mirror pad, memory buttons | hand drops onto it from the armrest | K4 t00011 |
| Brightness, ESC OFF, wheel heat | lower dash left of the wheel, grouped with the door items in the K4 interior overview | short left-hand reach | K4 t00011 |
| Bonnet, boot and fuel flap releases | low on the left, under the wheel or by the seat | reach down; used parked | K4 t00011; Wikipedia Hood (car) |
| Overhead console | headliner above the mirror: map lamps, sunroof, SOS | raised arm | K4 t00265, t00094 |
| Every control | operable by the driver wearing a seat belt | belted reach is the design limit | FMVSS 101 S5.1.1, S5.6.2 |
| Simulator screen (for us) | in front of the cabin | eye to screen at least 2.0 m, field of view at least 30 degrees wide, 3 arc minutes per pixel or finer | NHTSA 78 FR 24818 (driving simulator test) |

### 17.3 Tell-tales and their colours

FMVSS 101 Table 1 fixes colours only for some lamps; R121 Table 1 covers more and says other colours follow ISO 2575 clause 5 (ISO 2575 itself is not free to read; R121 stands in for it). Blank means the rule sets no colour.

| tell-tale | FMVSS 101 Table 1 | UN R121 Table 1 | notes |
|---|---|---|---|
| Indicators | green | green | |
| Hazards | (none) | red | flashing both indicator arrows may serve instead |
| Main beam | blue or green (blue-green allowed) | blue | |
| Dipped beam | | green | |
| Position / parking lamps | | green | |
| Front fog | | green | |
| Rear fog | | yellow (amber) | |
| Parking brake applied | red (red-orange allowed) | see R13 / R13-H | K4 combines it with brake fluid |
| Brake system fault | red | see R13 / R13-H | |
| ABS fault | yellow | see R13 / R13-H | |
| Engine fault (check engine) | | yellow | |
| Low fuel | | yellow | |
| Oil pressure, coolant temperature, charging | | red | |
| Front seat belt | (Table 2, no colour) | red | K4: on 6 s at start, flashes above 20 km/h unbelted |
| Rear seat belt | green (in use) or red (not in use) | | |
| Airbag fault | | yellow and/or red | |
| ESC fault, ESC OFF (traction off) | yellow | see R13-H | |
| Low tyre pressure | yellow | yellow | |
| Cruise control | (control only) | | K4: set speed in the cluster, grey when cancelled |
| Auto hold | | | K4: white armed, green holding, yellow fault |
| Lane keep | | | K4: grey not ready, green ready, blinks green when steering, yellow fault |
| Door, bonnet or boot open | | | not in either table; K4 shows a bonnet-open message and chimes above 3 km/h |

Rules worth copying: red tell-tales and the main beam, indicator and tyre tell-tales cannot be dismissed while the fault lasts (FMVSS 101 S5.5.6); a tell-tale lights only for its condition or a bulb check (S5.3.1(e)). The FMVSS 101 tables are images in eCFR, read from the Federal Register's copies (img.federalregister.gov, 2025).

### 17.4 Sequences

**Fuel filler (petrol car).**
1. Switch the car off (K4 t00100).
2. Open the flap: on the K4, pull the release lever by the driver's seat and the flap pops; on many current cars there is no lever, the flap unlocks with the doors and you press its edge (Kia KA4 t00171, Honda manual). No free count of which is more common was found.
3. Cap: turn anticlockwise, a hiss is normal, rest the cap in the holder on the flap (K4 t00100). Capless fillers have no cap: the nozzle goes straight in and the neck seals when it comes out (Honda manual).
4. Pump: US law caps car nozzles at 10 US gallons (37.9 L) a minute, now 40 CFR 1090.1550(b) (the older 40 CFR 80.22(j) is no longer in the current eCFR). Wikipedia gives up to 50 L a minute for cars elsewhere. A 45 L fill at the US cap takes about 70 s; no free survey of observed rates was found.
5. Auto shut-off: a sensing tube at the nozzle mouth feeds a venturi in the handle; fuel covers the tube, the valve snaps shut with a click (Wikipedia Fuel dispenser). Wait about 5 s before lifting it out (Honda manual).
6. Refit the cap clockwise until it clicks once, otherwise the engine warning lamp may light; press the flap shut (K4 t00101).
7. Driving off with the nozzle in: a breakaway valve in the hose parts and stops the flow (Wikipedia Fuel dispenser). Do not get back in during fuelling (static, K4 t00101).

**Bonnet.** Pull the cabin release lever, the bonnet pops up slightly; at the front, lift it a little, push the secondary safety latch aside, lift; struts carry it up from half-way (K4 t00089), or pull out the prop rod and seat it in its hole (Kia MQ4A t00147). To close, lower to about 30 cm and let it drop, then check it is latched (K4 t00091).

**Boot.** Hold the key's boot button about 1 s (boot only), or unlock all doors and use the cabin lever or the lid switch; it relocks itself on closing when the doors are locked (K4 t00073).

**Electronic parking brake.** Apply: foot on the brake, pull the switch up, red brake tell-tale lights; hold the switch over 3 s for extra force on steep hills (K4 t00360). Release: car on, foot on the brake, press the switch down, tell-tale goes out. Auto release: belt on, doors, bonnet and boot shut, press the accelerator in D or R (K4 t00362). It also applies itself in P on a slope or when switching off with auto hold on. It can be applied with the car off but not released.

**Power window.** First detent: moves while held; second detent: full travel (K4 t00086). Measured average full travel: 3.63 s up, 2.78 s down (UMRI study, facts only). Anti-pinch: closing must stop and reverse before 100 N on a test rod, then open to at least 125 mm more, or its starting point, or a 200 mm gap (FMVSS 118 S5.1, S5.2); without anti-pinch, windows may close only with the key in ON, START or ACC, or until a front door is opened after switch-off (S4). Closing switches must work by pulling up or out (S6(c)).

**Mirror fold.** Press the fold button and the mirrors fold back against the doors; press again to unfold (Kia SV1 t00257). The time is not stated in any free source read; about 2 s is our estimate.

### 17.5 What a voice assistant may touch

- **Can, on most cars that have it:** climate. Google's in-car help gives "Set the temperature to 70 degrees", "Turn on my seat heater", "Turn on the front defroster"; the K4 AI Assistant gives "Turn on the air conditioner" (K4 t00260); Hyundai lists warm up and cool down, fan, vents, heated wheel, seat warmer, rear and mirror demist.
- **Can, on all systems read:** media, navigation, phone and messages (Polestar 2 manual, Google help, Kia infotainment).
- **Some cars:** windows and boot ("open or close driver, passenger, rear or all windows", "open or close boot"), with Hyundai warning it is not on all models.
- **Few or none:** lights; none of the voice lists read offer them.
- **Never:** gear, parking brake, traction control. In Android Automotive, `GEAR_SELECTION`, `CURRENT_GEAR`, `PARKING_BRAKE_ON`, `TRACTION_CONTROL_ACTIVE`, `TURN_SIGNAL_STATE` and `IGNITION_STATE` are read-only, so no app can set them. `ELECTRONIC_STABILITY_CONTROL_ENABLED`, `CRUISE_CONTROL_ENABLED` and `LANE_KEEP_ASSIST_ENABLED` are writable by system apps, so leaving them off the voice list is maker policy, not a platform limit. Our assistant copies the policy: it reads them, never sets them.

For the simulator bridge: CARLA's `VehicleLightState` has Position, LowBeam, HighBeam, Brake, Left and Right Blinker, Reverse, Fog, Interior; `VehicleControl` has `hand_brake`, `reverse`, `gear`; `Vehicle.open_door` takes a `VehicleDoor` (CARLA Python API, MIT).

### 17.6 What we built from it (decided under the delegated calls)

- **The fuel flap: a cabin button**, low on the dashboard left of the wheel ("to open the cover we hit a button"; the K4's lever by the seat is the same idea), electric, so the assistant may open it too; the cap on a tether, a pump at 30 litres a minute (8 US gallons, under the federal 10 a minute cap), the nozzle's own shut-off at full; the filler on the right rear quarter (the side varies by make; ours). The order is enforced and the car will not drive with the nozzle in, the cap off or the bonnet up.
- **The windows** move at the measured rates (3.6 s up, 2.8 s down); the **mirrors** fold in 2 s (our estimate).
- **Left out, and why:** a rear wiper and washer (a saloon has none), headlamp washers (none on the reference car), heated mirrors' own button (they run with the rear demist, as the K4's do), the mirror's dip in reverse (the car does not reverse in this world), phone calls (the call buttons and SOS are drawn and pressed, and say this car makes no calls).
- **Who:** the gear, the parking brake, cruise control, lane keeping, traction control, the indicators, the seat, the mirrors' aim, the window and child locks, and every step outside the car (the cap, the nozzle, the bonnet's catch) are the driver's commands; the climate, the media, the lights' and wipers' settings, the windows, the locks, the mirrors' fold, the sunroof and its blind, the fuel flap and the boot are the assistant's tools too (17.5); nothing that moves the car is ever the assistant's.

**Sources for this section** (all read):
- Kia K4 2026 owner's manual (US), pages t00011 to t00691 as cited: https://ownersmanual.kia.com/full_webhelp/CL4/2026/en_US/topics/t00086.html (and sibling pages). Facts only.
- Kia manuals: SV1 2026 mirror fold https://ownersmanual.kia.com/full_webhelp/SV1/2026/en_RG/topics/t00257.html; KA4 2024 fuel door https://ownersmanual.kia.com/full_webhelp/KA4/2024/en_US/topics/t00171.html; MQ4A 2025 bonnet https://ownersmanual.kia.com/full_webhelp/MQ4A/2025/en_US/topics/t00147.html; YBC 2022 ISG https://ownersmanual.kia.com/full_webhelp/YBC/2022/en_GB/topics/chapter5_4_2.html; steering wheel buttons https://ownersmanual.kia.com/ivi/DA_GEN2_V/AV/EUR/English/001_Basic_2.html . Facts only.
- Honda refuelling (capless): https://www.honda.ca/Content/ownermanuals/htmlPublication/a7354496a48d4610286a7a2f261086de020a____/20180926/GUID-8248034F-097A-47FD-8A30-CAF18A6CD1E0.html . Facts only.
- FMVSS 101: https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.101, Table 1 and 2 images https://img.federalregister.gov/ER03JA25.001/ER03JA25.001_large.png (to .006). Public domain.
- FMVSS 118: https://www.ecfr.gov/current/title-49/subtitle-B/chapter-V/part-571/subpart-B/section-571.118 . Public domain.
- 40 CFR 1090.1550: https://www.ecfr.gov/current/title-40/section-1090.1550 . Public domain.
- NHTSA distraction guidelines, 78 FR 24818: https://www.govinfo.gov/content/pkg/FR-/html/2013-09883.htm . Public domain.
- NHTSA FMVSS 208 sled reports: https://nrd-static.nhtsa.dot.gov/reports/vehdb/v00000/v03500/v03557R001.pdf, https://nrd-static.nhtsa.dot.gov/reports/vehdb/v00000/v03900/v03911R001.pdf . Public domain.
- UN R121 (MLIT copy): https://www.mlit.go.jp/jidosha/un/UN_R121.pdf . Facts only.
- AOSP: https://android.googlesource.com/platform/hardware/interfaces/+/refs/heads/main/automotive/vehicle/aidl_property/android/hardware/automotive/vehicle/VehicleProperty.aidl and `WindshieldWipersSwitch.aidl` in the same folder. Apache-2.0.
- CARLA Python API: https://carla.readthedocs.io/en/latest/python_api/ . MIT.
- Wikipedia (CC BY-SA 4.0): https://en.wikipedia.org/wiki/Fuel_dispenser, https://en.wikipedia.org/wiki/Automotive_lighting, https://en.wikipedia.org/wiki/Start-stop_system, https://en.wikipedia.org/wiki/ECall, https://en.wikipedia.org/wiki/Hood_(car) .
- Google Assistant in the car: https://support.google.com/assistant/answer/9838286?hl=en . Facts only.
- Hyundai voice control: https://www.hyundai.com/uk/en/owners/owning-a-hyundai/bluelink-connectivity/voice-recognition.html . Facts only.
- Polestar 2 voice control: https://www.polestar.com/au/manual/polestar-2/2026/article/f465a18802c729dec0a801517403e1a2 . Facts only.
- Window travel times: https://ejurnal.umri.ac.id/index.php/JST/article/view/6406 . CC BY-NC-SA 4.0, used as facts only (the figures, never the text).


## Sources and their licences

- U.S. Government works, public domain: eCFR (FMVSS 101, 103, 104, 108, 135, 138, 208), the Federal Register via
 govinfo (2005 TPMS rule, 2006 FMVSS 101 correction, 2013 NHTSA distraction guidelines), NHTSA compliance test
 reports (static.nhtsa.gov), FHWA (IHSDM), TRID records of FHWA research.
- Government of Canada, Justice Laws (CMVSS 101): federal law, reproduction permitted, facts only.
- AOSP (VehicleProperty.aidl, enums, DefaultProperties.json): Apache-2.0; source.android.com and developer.android.com
 pages: CC BY 4.0.
- CARLA: code MIT, assets CC-BY (we use field names only).
- State of California: DMV Driver Handbook (copyright the State, facts only); Vehicle Code (statute) via
 california.public.law.
- Makers and trade press, copyright their owners, facts only: Toyota (2025 Camry Product Information), Honda (2024
 Accord specifications), Kia (owner's manuals SK3 2024, MQ4A 2025), Kelley Blue Book, MotorWeek, Apple (CarPlay page),
 Google (Android Auto page, Assistant help).
- Research, copyright their publishers, facts only: McLaren, Null and Quinn (Pediatrics, 2005), Lahimer et al.
 (Applied Thermal Engineering, 2018), Nunes (ISEL thesis, 2023), Open Road Law Blog (SAE J3016 summary).
- Standards not read (paywalled): SAE J3016 full text, SAE J1100, SAE J902, ISO 2575.
- Wikipedia (CC BY-SA 4.0): infobox figures checked against the makers' sheets; tyre code; dew point; stopping sight
 distance; SAE levels.
- FreePD (CC0, closed 2025) and Musopen (mixed licences): checked, not used.
- C09 (section 13), facts only unless public: Cornell LII's copies of 49 CFR 571.104, 571.108 and 571.111 and of
 Hawaii's lamp tables, and govinfo's Part 581 (U.S. and State government works); the Federal Register's images of
 FMVSS 101's Tables 1 and 2 (U.S. Government work); UN Regulation 121 (a UN document, free to read); California's
 Vehicle Code 5200, 5201 and 24601 via california.public.law (statute); Wikipedia's Vehicle registration plates of
 California (CC BY-SA 4.0); conceptcarz (Kia K5), Autotijd (Camry), windscreenwipers.co.uk and autofiles (wiper
 lengths), Automotive World's reprint of Honda's 2023 Accord release, Hyundai Australia (2024 Sonata), Kia's owner's
 manual MQ4A 2026 (copyright their owners, facts only). Looked at, not used: Kenney's Car Kit, Quaternius's Cars,
 rgsdev's and GGBotNet's OpenGameArt vehicles (CC0), CARLA (MIT code, CC-BY assets), ambientCG and Poly Haven (CC0).
