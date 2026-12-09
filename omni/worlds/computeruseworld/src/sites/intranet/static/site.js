/* Fernlow Commons: small page helpers. Nothing here is needed to use a page; every action also works without it. */
(function () {
  "use strict";
  function ready(fn) { if (document.readyState !== "loading") { fn(); } else { document.addEventListener("DOMContentLoaded", fn); } }
  ready(function () {
    // Expense line: show what the mileage comes to as the miles are typed.
    var miles = document.getElementById("f_miles");
    var cat = document.getElementById("f_category");
    if (miles && cat) {
      var note = document.createElement("div");
      note.className = "hint mileage-preview";
      miles.parentNode.appendChild(note);
      var update = function () {
        var m = parseFloat(miles.value);
        if (cat.value === "MILE" && m > 0) {
          note.textContent = "Comes to $" + (Math.round(m * 67) / 100).toFixed(2) + " at 67 cents a mile.";
        } else {
          note.textContent = "";
        }
      };
      miles.addEventListener("input", update);
      cat.addEventListener("change", update);
      update();
    }
    // Remove-line and cancel buttons show that they were pressed.
    Array.prototype.forEach.call(document.querySelectorAll("button.btn-danger"), function (b) {
      b.addEventListener("click", function () { b.classList.add("busy"); });
    });
    // Highlight the room-day "now" line every minute.
    var now = document.querySelector(".now");
    if (now) { setInterval(function () { now.style.opacity = now.style.opacity === "0.5" ? "1" : "0.5"; }, 30000); }
  });
})();
