/* Quoralis CRM: small page helpers. Every action also works without this script (the deal page's Stage field). */
(function () {
  // pipeline board: drag a deal card onto another stage column
  var dragged = null;
  document.querySelectorAll('.dcard[draggable]').forEach(function (c) {
    c.addEventListener('dragstart', function (ev) { dragged = c; ev.dataTransfer.setData('text/plain', c.getAttribute('data-id')); });
  });
  document.querySelectorAll('.col[data-stage]').forEach(function (col) {
    col.addEventListener('dragover', function (ev) { ev.preventDefault(); col.classList.add('drop'); });
    col.addEventListener('dragleave', function () { col.classList.remove('drop'); });
    col.addEventListener('drop', function (ev) {
      ev.preventDefault(); col.classList.remove('drop');
      var id = ev.dataTransfer.getData('text/plain');
      if (!id) return;
      var f = document.createElement('form');
      f.method = 'post'; f.action = '/deals/' + id + '/stage';
      [['stage', col.getAttribute('data-stage')], ['next', location.pathname + location.search]].forEach(function (kv) {
        var i = document.createElement('input'); i.type = 'hidden'; i.name = kv[0]; i.value = kv[1]; f.appendChild(i);
      });
      document.body.appendChild(f); f.submit();
    });
  });
  document.querySelectorAll('select[data-autosubmit]').forEach(function (s) {
    s.addEventListener('change', function () { if (s.form) s.form.submit(); });
  });
  // data export: poll the job's status and update the bar in place; the Download button appears when it is ready
  var job = document.querySelector('[data-export-status]');
  if (job && window.fetch) {
    var poll = function () {
      fetch(job.getAttribute('data-export-status'), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (p) {
        job.querySelector('[data-exp-status]').textContent = p.status;
        job.querySelector('[data-exp-msg]').textContent = p.message;
        job.querySelector('[data-exp-bar]').style.width = p.percent + '%';
        job.querySelector('[role=progressbar]').setAttribute('aria-valuenow', p.percent);
        if (p.status === 'Queued' || p.status === 'Preparing') { setTimeout(poll, 2000); return; }
        var acts = job.querySelector('[data-exp-actions]');
        while (acts.firstChild) acts.removeChild(acts.firstChild);
        if (p.download) {
          var a = document.createElement('a'); a.className = 'btn primary'; a.href = p.download; a.textContent = 'Download ' + p.filename;
          acts.appendChild(a);
        }
      }).catch(function () { setTimeout(poll, 4000); });
    };
    var st = job.querySelector('[data-exp-status]').textContent;
    if (st === 'Queued' || st === 'Preparing') setTimeout(poll, 2000);
  }
  // the top bar's "Export N running": say "ready" when the job is done, wherever the user is
  var bar = document.querySelector('[data-exp-running]');
  if (bar && window.fetch) {
    var pollBar = function () {
      fetch(bar.getAttribute('data-exp-running'), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (p) {
        if (p.status === 'Queued' || p.status === 'Preparing') { setTimeout(pollBar, 3000); return; }
        if (p.status === 'Ready') { bar.textContent = 'Export ' + p.id + ' ready'; bar.classList.add('primary'); }
        else if (bar.parentNode) { bar.parentNode.removeChild(bar); }
      }).catch(function () { setTimeout(pollBar, 6000); });
    };
    setTimeout(pollBar, 3000);
  }
  document.querySelectorAll('[data-print]').forEach(function (b) {
    b.addEventListener('click', function (ev) { ev.preventDefault(); window.print(); });
  });
})();
