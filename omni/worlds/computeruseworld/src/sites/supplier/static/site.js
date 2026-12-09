/* Tarnwick Supply: small page helpers. Every action also works without this script. */
(function () {
  // quote request: "Add another line" copies the last line with empty fields
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-add-line]');
    if (!b) return;
    ev.preventDefault();
    var body = document.querySelector(b.getAttribute('data-add-line'));
    if (!body) return;
    var rows = body.querySelectorAll('tr');
    var last = rows[rows.length - 1];
    var n = rows.length + 1;
    var copy = last.cloneNode(true);
    copy.querySelectorAll('input').forEach(function (inp) {
      inp.value = '';
      inp.id = inp.id.replace(/\d+$/, String(n));
      inp.name = inp.name.replace(/\d+$/, String(n));
    });
    copy.querySelectorAll('label').forEach(function (l) {
      l.htmlFor = l.htmlFor.replace(/\d+$/, String(n));
      l.textContent = l.textContent.replace(/\d+$/, String(n));
    });
    var c = copy.querySelector('.line-no'); if (c) c.textContent = String(n);
    body.appendChild(copy);
    var cnt = document.querySelector('input[name=line_count]'); if (cnt) cnt.value = String(n);
  });
  // sort and per-page selects in a toolbar submit their form when changed
  document.querySelectorAll('select[data-autosubmit]').forEach(function (s) {
    s.addEventListener('change', function () { if (s.form) s.form.submit(); });
  });
  // print buttons
  document.querySelectorAll('[data-print]').forEach(function (b) {
    b.addEventListener('click', function (ev) { ev.preventDefault(); window.print(); });
  });
})();
