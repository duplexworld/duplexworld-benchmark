// C07, the car's figures: a generic mid-size sedan (no real make), each figure a rounded typical value of the common
// mid-size sedans' published specifications, with its source in docs/research/car.md ("Dimensions"). Metres, seconds,
// radians unless named otherwise. x along the car (front +x), y up, z to its right; the origin is the body's middle on
// the ground.
export const CAR = Object.freeze({
  // (docs/research/car.md section 5: the Camry 2025, Accord 2024 and Sonata's published figures, rounded)
  length: 4.90, width: 1.85, height: 1.45, wheelbase: 2.83, trackFront: 1.59, trackRear: 1.61, groundClearance: 0.135,
  // tyres 215/55R17: 17 in rims (0.216 m radius) and a 55 percent sidewall of 215 mm (0.118 m): 0.334 m
  wheelRadius: 0.334, rimRadius: 0.216, tyreWidth: 0.215,
  // 14:1 steering, 35 degrees at the road wheels at full lock; a 0.37 m steering wheel (ours)
  steeringRatio: 14, maxSteer: 35 * Math.PI / 180, steeringWheelDiameter: 0.37,
  // the driver: eye 1.12 m over the road (FHWA's measured mean, 1978), in the left seat, 0.38 m left of the middle
  // (C10: 0.27 m further back than C07's, a little behind the B pillar's front as a reclined seat puts it, so the whole
  // windscreen lies within one picture from it, docs/research/car.md section 14)
  eye: { x: -0.45, y: 1.12, z: -0.38 },
  // the cabin's layout from the eye: the dashboard's face 0.58 m ahead, the steering wheel's middle 0.42 m ahead and
  // 0.36 m below (ours, to a sedan's usual seating)
  dashX: 0.4, wheelAhead: 0.42, wheelBelow: 0.36,
  // the shape's lines (ours, to those figures; C09: the windscreen's foot and top moved forward, a bonnet of 1.1 m from
  // its edge to the glass and a windscreen 28 degrees off the horizontal, a current saloon's (docs/research/car.md
  // section 13), where C07's 1.7 m bonnet and the glass's top over the driver's head read as a car of the 1980s)
  frontAxle: 1.47, hoodHeight: 0.84, beltline: 0.98, deckHeight: 1.0, cowlX: 1.15, deckX: -1.47,
  roofFrontX: 0.28, roofRearX: -0.92, bPillarX: -0.32, frontDoorX: 0.9, rearDoorX: -1.18, mirrorX: 0.98, screenRake: 1.08, rearViewY: 1.27,
  paint: "#a3342c", // (a deep red, so the driven car stands out from the traffic's muted colours)
  // what it has (petrol, automatic), for the cluster: a 55 l tank, 7.4 l per 100 km (section 5 and 11)
  fuelLitres: 55, fuelPer100km: 7.4, headlampHeight: 0.70,
});

// the windscreen as the cabin draws it (its drops and mist, src/car/cabin.js) and as the wipers sweep it (the drawn
// arms, src/car/body.js, and the drops they clear, src/car/systems.js): one geometry for all three. Its width across
// the car, its length up the rake from the cowl to the roof; the wipers' pivots at its foot (fractions across it, from
// the left), their arms' lengths and the arc they sweep up from parked, pointing to the passenger's side, over to the
// driver's (ours: a left-hand-drive car's tandem pair, 0.74 m and 0.66 m from pivot to blade tip, about 125 degrees,
// the driver's arm past the glass straight ahead of the eye at the top of its stroke)
export const GLASS = Object.freeze({
  width: CAR.width * 0.84, length: Math.hypot(CAR.cowlX - CAR.roofFrontX, CAR.height - CAR.beltline),
  // (arms 0.92 and 0.86 m, so the blades wipe about 79 percent of the glass up to near its top, as a
  // saloon's do (FMVSS 104's areas); the old 0.74 and 0.66 left the top third, where the dashcam reads overhead signs,
  // never wiped)
  wipers: Object.freeze({ pivots: [0.24, 0.7], arms: [0.92, 0.86], arcRad: 2.2, below: 0.02 }),
});
