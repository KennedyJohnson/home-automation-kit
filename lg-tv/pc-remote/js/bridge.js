/* HTTP client for the mouse service on the PC.
   Requests are sent one at a time, in order, so a click never overtakes the move before it.
   Pointer positions are absolute (0..1 inside the TV display); a newer position replaces one
   still waiting in the queue. The token travels in the Authorization header only: never in
   a URL, never logged. Each request has a deadline so a dropped connection cannot wedge the
   queue, and the bridge probes /api/ping at start and while offline until it reaches the PC. */
(function (root) {
  var DEFAULT_PORT = 8791;
  var REQUEST_TIMEOUT_MS = 3000;
  var RETRY_MS = 3000;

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

  function clamp01(n) {
    return n < 0 ? 0 : (n > 1 ? 1 : n);
  }

  function createBridge(options) {
    options = options || {};
    var onState = options.onState || function () {};
    var base = "";
    var token = "";
    var queue = [];
    var busy = false;
    var probing = false;
    var probeTimer = 0;
    var successCount = 0;

    function cancelProbe() {
      if (probeTimer) {
        clearTimeout(probeTimer);
        probeTimer = 0;
      }
    }

    function scheduleProbe() {
      if (probeTimer || !base || !token) return;
      probeTimer = setTimeout(function () {
        probeTimer = 0;
        probe();
      }, RETRY_MS);
    }

    function configure(host, nextToken) {
      var clean = withPort(cleanHost(host));
      var nextBase = clean ? "http://" + clean : "";
      var nextToken = trim(nextToken);
      if (nextBase !== base || nextToken !== token) queue.length = 0;  // never replay old moves
      base = nextBase;
      token = nextToken;
      cancelProbe();
      if (base && token) {
        report("idle");
        probe();
      }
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

    // fetch with a hard deadline; done(ok) runs exactly once, even if fetch never settles.
    function request(path, options, done) {
      var finished = false;
      var timer = 0;
      var controller = root.AbortController ? new root.AbortController() : null;

      function finish(ok) {
        if (finished) return;
        finished = true;
        if (timer) {
          clearTimeout(timer);
          timer = 0;
        }
        done(ok);
      }

      options.method = options.method || "POST";
      options.headers = {
        "Authorization": "Bearer " + token
      };
      if (options.body !== undefined) {
        options.headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(options.body);
      }
      options.mode = "cors";
      options.cache = "no-store";
      options.credentials = "omit";
      if (controller) options.signal = controller.signal;
      timer = setTimeout(function () {
        timer = 0;
        if (controller) {
          try { controller.abort(); } catch (e) { /* ignore */ }
        }
        finish(false);
      }, REQUEST_TIMEOUT_MS);
      root.fetch(base + path, options).then(function (response) {
        finish(!!(response && response.ok));
      }, function () {
        finish(false);
      });
    }

    function probe() {
      if (probing || busy) return;
      if (!base || !token) return;
      probing = true;
      var seen = successCount;
      request("/api/ping", { method: "GET" }, function (ok) {
        probing = false;
        if (ok) {
          successCount++;
          cancelProbe();
          report("online");
        } else if (successCount === seen) {
          report("offline");
          scheduleProbe();
        }
      });
    }

    function pump() {
      if (busy || !queue.length) return;
      if (!ready()) return;
      var item = queue.shift();
      busy = true;
      request(item.path, { body: item.body }, function (ok) {
        busy = false;
        if (ok) {
          successCount++;
          cancelProbe();
          report("online");
        } else {
          queue.length = 0;  // a rejected token, timeout or error: do not replay later
          report("offline");
          scheduleProbe();
        }
        pump();
      });
    }

    return {
      configure: configure,
      ping: probe,
      abs: function (x, y) {
        if (!isNumber(x) || !isNumber(y)) return false;
        if (!ready()) return false;
        x = clamp01(x);
        y = clamp01(y);
        var tail = queue.length ? queue[queue.length - 1] : null;
        if (tail && tail.abs) {
          tail.body.x = x;   // only the latest position matters
          tail.body.y = y;
        } else {
          queue.push({ path: "/api/abs", abs: true, body: { x: x, y: y } });
        }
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
})(window);
