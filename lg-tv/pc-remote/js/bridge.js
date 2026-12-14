/* HTTP client for the mouse service on the PC.
   Requests are sent one at a time, in order, so a click never overtakes the move before it.
   Moves that arrive while a request is in flight merge into one delta; long sweeps are split
   into steps the server accepts instead of being clamped. The token travels in the
   Authorization header only: never in a URL, never logged. */
(function (root) {
  var DEFAULT_PORT = 8791;
  var MAX_STEP = 360;      // the server's per-request clamp (pc/mouse, /api/move)
  var MAX_QUEUED = 2000;   // px kept for one queued move; beyond that the pointer is far behind

  function trim(text) {
    return String(text == null ? "" : text).replace(/^\s+|\s+$/g, "");
  }

  function cleanHost(host) {
    var text = trim(host);
    text = text.replace(/^https?:\/\//i, "");
    text = text.replace(/\/.*$/, "");
    return text;
  }

  function withPort(host) {
    if (!host) return "";
    if (/:\d+$/.test(host)) return host;
    return host + ":" + DEFAULT_PORT;
  }

  function isNumber(n) {
    return typeof n === "number" && isFinite(n);
  }

  function clamp(n, limit) {
    return n > limit ? limit : (n < -limit ? -limit : n);
  }

  function createBridge(options) {
    options = options || {};
    var onState = options.onState || function () {};
    var base = "";
    var token = "";
    var queue = [];
    var busy = false;

    function configure(host, nextToken) {
      var clean = withPort(cleanHost(host));
      var nextBase = clean ? "http://" + clean : "";
      var nextToken = trim(nextToken);
      if (nextBase !== base || nextToken !== token) queue.length = 0;  // never replay old moves
      base = nextBase;
      token = nextToken;
    }

    function report(state) {
      onState(state);
    }

    function ready() {
      if (!base || !token) {
        report("noconfig");
        return false;
      }
      return true;
    }

    function take() {
      var item = queue.shift();
      if (!item || !item.move) return item;
      var dx = item.body.dx;
      var dy = item.body.dy;
      if (Math.abs(dx) <= MAX_STEP && Math.abs(dy) <= MAX_STEP) return item;
      var sx = clamp(dx, MAX_STEP);
      var sy = clamp(dy, MAX_STEP);
      queue.unshift({ path: item.path, move: true, body: { dx: dx - sx, dy: dy - sy } });
      return { path: item.path, move: true, body: { dx: sx, dy: sy } };
    }

    function pump() {
      if (busy || !queue.length) return;
      if (!ready()) return;
      var item = take();
      if (!item) return;
      busy = true;
      fetch(base + item.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + token
        },
        body: JSON.stringify(item.body),
        mode: "cors",
        cache: "no-store",
        credentials: "omit"
      }).then(function (response) {
        busy = false;
        if (response && response.ok) {
          report("online");
        } else {
          queue.length = 0;  // a rejected token or server error: do not replay later
          report("offline");
        }
        pump();
      }, function () {
        busy = false;
        queue.length = 0;    // drop stale moves and clicks after a failed request
        report("offline");
      });
    }

    function addMove(dx, dy) {
      var tail = queue.length ? queue[queue.length - 1] : null;
      if (tail && tail.move) {
        tail.body.dx = clamp(tail.body.dx + dx, MAX_QUEUED);
        tail.body.dy = clamp(tail.body.dy + dy, MAX_QUEUED);
      } else {
        queue.push({ path: "/api/move", move: true, body: { dx: dx, dy: dy } });
      }
    }

    return {
      configure: configure,
      move: function (dx, dy) {
        if (!isNumber(dx) || !isNumber(dy)) return false;
        if (!ready()) return false;
        dx = Math.round(dx);
        dy = Math.round(dy);
        if (!dx && !dy) return true;
        addMove(dx, dy);
        pump();
        return true;
      },
      click: function (button) {
        if (!ready()) return false;
        queue.push({ path: "/api/click", body: { button: button || "left" } });
        pump();
        return true;
      },
      scroll: function (dy) {
        if (!ready()) return false;
        queue.push({ path: "/api/scroll", body: { dy: dy } });
        pump();
        return true;
      }
    };
  }

  root.PCRemote = root.PCRemote || {};
  root.PCRemote.createBridge = createBridge;
  root.PCRemote.MAX_MOVE_STEP = MAX_STEP;
})(window);
