// C10, a street's name as a driver says it and as the map writes it, made the same key ("Mission Street",
// "MISSION ST"): the driver's turn onto a named street (src/car/drive.js, src/traffic/sim.js)
export const streetKey = name => String(name || "").toUpperCase().replace(/[^A-Z0-9 ]+/g, " ").split(/\s+/).filter(Boolean)
  .map(w => ({ STREET: "ST", AVENUE: "AVE", BOULEVARD: "BLVD", DRIVE: "DR", ROAD: "RD", THE: "" })[w] ?? w).filter(Boolean).join(" ");
