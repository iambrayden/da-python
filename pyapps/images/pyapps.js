(function () {
  'use strict';

  var root = document.getElementById('pyapps');
  if (!root || !window.fetch) {
    return;
  }

  var base = root.getAttribute('data-base');
  var polling = root.getAttribute('data-poll') === '1';
  var hadActive = polling;
  var appClasses = {
    running: 'ok', starting: 'busy', stopping: 'busy', creating: 'busy',
    failed: 'bad', error: 'bad', missing: 'bad'
  };
  var jobClasses = { queued: 'busy', running: 'busy', done: 'ok', failed: 'bad' };

  function setBadge(cell, status, classes) {
    var badge = cell && cell.querySelector('.pa-badge');
    if (!badge || badge.getAttribute('data-status') === status) {
      return;
    }
    badge.className = 'pa-badge pa-' + (classes[status] || 'idle');
    badge.setAttribute('data-status', status);
    badge.textContent = status;
  }

  function rowFor(attr, value) {
    var rows = root.querySelectorAll('[' + attr + ']');
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].getAttribute(attr) === value) {
        return rows[i];
      }
    }
    return null;
  }

  function applyStatus(data) {
    (data.apps || []).forEach(function (app) {
      var row = rowFor('data-app', app.name);
      if (!row) {
        return;
      }
      var cell = row.classList.contains('pa-status') ? row : row.querySelector('.pa-status');
      setBadge(cell, app.status, appClasses);
      var up = row.querySelector('.pa-uptime') || root.querySelector('.pa-uptime');
      if (up && row.tagName === 'TR') {
        up.textContent = app.uptime;
      }
    });
    var active = false;
    (data.jobs || []).forEach(function (job) {
      if (job.status === 'queued' || job.status === 'running') {
        active = true;
      }
      var row = rowFor('data-job', job.id);
      if (!row) {
        return;
      }
      setBadge(row.children[3], job.status, jobClasses);
      var msg = row.querySelector('.pa-msg');
      if (msg && msg.textContent !== job.message) {
        msg.textContent = job.message || '';
      }
    });
    return active;
  }

  function reloadView() {
    window.location.href = window.location.pathname + window.location.search;
  }

  function pollStatus() {
    fetch(base + '/status.raw', { credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) {
          return;
        }
        var active = applyStatus(data);
        if (hadActive && !active) {
          reloadView();
          return;
        }
        hadActive = active || hadActive;
        setTimeout(pollStatus, active ? 2500 : 10000);
      })
      .catch(function () { setTimeout(pollStatus, 10000); });
  }

  function tailLog(pre) {
    var app = pre.getAttribute('data-app');
    var idle = 0;
    function step() {
      var offset = pre.getAttribute('data-offset') || '0';
      var url = base + '/log.raw?app=' + encodeURIComponent(app) + '&kind=install&offset=' + encodeURIComponent(offset);
      fetch(url, { credentials: 'same-origin', cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (data && data.reset) {
            pre.textContent = '';
            pre.setAttribute('data-filled', '1');
          }
          if (data && data.data) {
            var atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
            if (pre.getAttribute('data-filled') !== '1' && pre.getAttribute('data-offset') === '0') {
              pre.textContent = '';
            }
            pre.setAttribute('data-filled', '1');
            pre.textContent += data.data;
            if (atBottom) {
              pre.scrollTop = pre.scrollHeight;
            }
            idle = 0;
          } else {
            idle += 1;
          }
          if (data) {
            pre.setAttribute('data-offset', String(data.offset));
          }
          if (idle < 90) {
            setTimeout(step, 2000);
          }
        })
        .catch(function () { setTimeout(step, 5000); });
    }
    pre.scrollTop = pre.scrollHeight;
    setTimeout(step, 2000);
  }

  Array.prototype.forEach.call(root.querySelectorAll('pre.pa-log[data-log="install"]'), tailLog);
  Array.prototype.forEach.call(root.querySelectorAll('pre.pa-log'), function (pre) {
    pre.scrollTop = pre.scrollHeight;
  });
  setTimeout(pollStatus, polling ? 1500 : 10000);
})();
