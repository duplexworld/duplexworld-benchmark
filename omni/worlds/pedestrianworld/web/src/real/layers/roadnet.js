// the real-roadnet layer: the real Midtown's road network (src/real/roadnet.js, from the build's network.json),
// which the moving traffic drives, the signals time and the network view draws. It draws nothing itself. A closure on
// the walk network (real-walk's close) closes the links it crosses too, so cars stop before it and route round it.
//
//Actions: net the network, linkAt(x, z, r?) { link, lane, along, name } nearest a point, closed the closed links'
// ids, zebraAt(x, z, over?) the zebra slot under a point, zebrasAt(x, z, over?) every one there.
//report: links, junctions, zebras, signalled, roundabout, exits, closed, counts (the build's).
import { loadJson } from "../data.js";
import { realRoadNetwork } from "../roadnet.js";

export const realRoadnetLayer = {
  id: "real-roadnet",
  needs: ["real-walk"],
  label: "Road network",
  async build({ layers }) {
    const doc = await loadJson("network.json");
    const net = realRoadNetwork(doc);
    let seen = null, closed = [];
    function syncClosures() {
      const list = layers.get("real-walk")?.actions?.closures?.() || [];
      const key = JSON.stringify(list);
      if (key === seen) return;
      seen = key;
      closed = net.close(list.map(c => c.strip));
    }
    syncClosures();
    return {
      actions: {
        net: () => net,
        linkAt(x, z, r = 6) {
          const h = net.linkAt(+x, +z, +r);
          return h ? { link: h.edge.id, lane: h.lane, along: +h.s.toFixed(1), name: h.edge.name, use: h.edge.laneUse[h.lane] } : null;
        },
        closed: () => { syncClosures(); return [...closed]; },
        zebraAt: (x, z, over = 0) => net.zebraAt(+x, +z, +over),
        zebrasAt: (x, z, over = 0) => net.zebrasAt(+x, +z, +over),
      },
      report: () => ({ links: net.edges.length, junctions: net.nodes.length, zebras: net.zebras.length - 1,
        signalled: net.nodes.filter(n => n.control === "signal").length,
        roundabout: net.nodes.filter(n => n.control === "roundabout").length,
        exits: net.edges.filter(e => e.exit).length, closed: closed.length, counts: doc.counts }),
      update() { syncClosures(); },
      dispose() {},
    };
  },
};
