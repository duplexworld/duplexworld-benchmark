/* Halcyra: small page helpers. Every action also works without them. */
(function () {
  "use strict";
  function ready(fn) { if (document.readyState !== "loading") { fn(); } else { document.addEventListener("DOMContentLoaded", fn); } }
  ready(function () {
    // Round trip or one way: the Return date is only needed for a round trip.
    var one = document.getElementById("tt_one"), round = document.getElementById("tt_round"), ret = document.getElementById("f_return");
    function sync() { if (ret && one) { ret.closest(".field").classList.toggle("off", one.checked); } }
    if (one && round) { one.addEventListener("change", sync); round.addEventListener("change", sync); sync(); }
    // Hovering a hotel card lights up its pin on the map.
    Array.prototype.forEach.call(document.querySelectorAll(".hcard"), function (c, i) {
      var pins = document.querySelectorAll(".map g");
      var pin = pins[i + 1];
      if (!pin) { return; }
      c.addEventListener("mouseenter", function () { pin.classList.add("hot"); });
      c.addEventListener("mouseleave", function () { pin.classList.remove("hot"); });
    });
  });
})();
