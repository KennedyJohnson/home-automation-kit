/* HTTP client for the phone-trackpad API on the PC.
   The token travels in the Authorization header only: never in a URL, never logged. */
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

  function createBridge(options) {
    options = options || {};
    var onState = options.onState || function () {};
    var base = "";
    var token = "";
    var seq = 0;

    function configure(host, nextToken) {
      var clean = withPort(cleanHost(host));
      base = clean ? "http://" + clean : "";
      token = trim(nextToken);
    }

    function post(path, body) {
      if (!base || !token) {
        onState("noconfig");
        return false;
      }
      var mine = ++seq;
      fetch(base + path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + token
        },
        body: JSON.stringify(body),
        mode: "cors",
        cache: "no-store",
        credentials: "omit"
      }).then(function (response) {
        if (mine !== seq) return;  // a newer request already reported its state
        onState(response && response.ok ? "online" : "offline");
      }, function () {
        if (mine !== seq) return;
        onState("offline");
      });
      return true;
    }

    return {
      configure: configure,
      move: function (dx, dy) {
        return post("/api/move", { dx: dx, dy: dy });
      },
      click: function (button) {
        return post("/api/click", { button: button || "left" });
      },
      scroll: function (dy) {
        return post("/api/scroll", { dy: dy });
      }
    };
  }

  root.PCRemote = root.PCRemote || {};
  root.PCRemote.createBridge = createBridge;
})(window);
