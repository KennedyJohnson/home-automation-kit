/* HTTP client for the mouse service on the PC.
   Requests are sent one at a time, in order, so a click never overtakes the move before it.
   Pointer positions are absolute (0..1 inside the TV display); a newer position replaces one
   still waiting in the queue. The token travels in the Authorization header only: never in
   a URL, never logged. */
(function (root) {
  var DEFAULT_PORT = 8791;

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

    function pump() {
      if (busy || !queue.length) return;
      if (!ready()) return;
      var item = queue.shift();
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

    return {
      configure: configure,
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
