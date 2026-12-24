/* Keep webOS from starting its screensaver (the "Are you still there?" prompt)
   while the PC picture is on screen. The TV asks registered apps before it
   starts the screensaver; we decline while this page is visible. */
(function (root) {
  var CLIENT = "com.homeautomationkit.pcremote";
  var REGISTER = "luna://com.webos.service.tvpower/power/registerScreenSaverRequest";
  var RESPOND = "luna://com.webos.service.tvpower/power/responseScreenSaverRequest";

  function guard() {
    if (typeof root.WebOSServiceBridge !== "function") return;
    try {
      var bridge = new root.WebOSServiceBridge();
      bridge.onservicecallback = function (msg) {
        var data;
        try {
          data = JSON.parse(msg);
        } catch (e) {
          return;
        }
        if (!data || data.state !== "Active" || !data.timestamp) return;
        try {
          bridge.call(RESPOND, JSON.stringify({
            clientName: CLIENT,
            ack: !!document.hidden,
            timestamp: data.timestamp
          }));
        } catch (e) {}
      };
      bridge.call(REGISTER, JSON.stringify({
        subscribe: true,
        clientName: CLIENT
      }));
    } catch (e) {}
  }

  if (typeof root.WebOSServiceBridge === "function") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", guard);
    } else {
      guard();
    }
  }
})(window);
