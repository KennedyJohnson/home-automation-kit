/* PC Remote for LG webOS: shows the PC's HDMI input in an app and forwards the
   Magic Remote pointer to the phone-trackpad service on the PC. */
(function () {
  var STORAGE_KEY = "pcremote.cfg";
  var KEY_RED = 403;
  var KEY_GREEN = 404;
  var KEY_BACK = 461;
  var SIGNAL_WAIT_MS = 3000;

  var video = document.getElementById("hdmi");
  var overlay = document.getElementById("overlay");
  var statusEl = document.getElementById("status");
  var settingsEl = document.getElementById("settings");

  var cfg = loadConfig();
  var settingsOpen = false;
  var signalOk = null;
  var netState = "idle";
  var signalTimer = 0;
  var fadeTimer = 0;

  var bridge = window.PCRemote.createBridge({ onState: onNetState });
  var pointer = window.PCRemote.attachPointer(overlay, bridge, isActive);
  var settings = window.PCRemote.mountSettings(settingsEl, saveConfig, closeSettings);

  // -- config ------------------------------------------------------------------------------------

  function loadConfig() {
    var empty = { host: "", token: "", hdmi: 1 };
    var raw;
    try {
      raw = window.localStorage.getItem(STORAGE_KEY);
    } catch (e) {
      return empty;
    }
    if (!raw) return empty;
    try {
      var data = JSON.parse(raw);
      if (!data || typeof data !== "object") return empty;
      var port = Number(data.hdmi);
      return {
        host: typeof data.host === "string" ? data.host : "",
        token: typeof data.token === "string" ? data.token : "",
        hdmi: port >= 1 && port <= 4 ? port : 1
      };
    } catch (e) {
      return empty;
    }
  }

  function saveConfig(next) {
    cfg = next;
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch (e) {
      // A full or blocked storage still works for this session.
    }
    bridge.configure(cfg.host, cfg.token);
    netState = "idle";
    closeSettings();
    setHdmi(cfg.hdmi);
    render();
  }

  // -- HDMI picture ------------------------------------------------------------------------------

  function setHdmi(index) {
    video.innerHTML = "";
    var source = document.createElement("source");
    source.type = "service/webos-external";
    source.src = "ext://hdmi:" + index;
    video.appendChild(source);
    video.load();
    var played = video.play();
    if (played && played.catch) played.catch(function () {});
    startSignalCheck();
  }

  function startSignalCheck() {
    clearTimeout(signalTimer);
    signalOk = null;
    signalTimer = setTimeout(function () {
      signalTimer = 0;
      if (!video.videoWidth) {
        signalOk = false;
        render();
      }
    }, SIGNAL_WAIT_MS);
  }

  function onVideoReady() {
    if (video.videoWidth > 0) {
      clearTimeout(signalTimer);
      signalTimer = 0;
      signalOk = true;
      render();
    }
  }

  video.addEventListener("loadedmetadata", onVideoReady);
  video.addEventListener("playing", onVideoReady);
  video.addEventListener("resize", onVideoReady);

  // -- state and status banner -------------------------------------------------------------------

  function isActive() {
    return !settingsOpen && !!cfg.host && !!cfg.token;
  }

  function onNetState(state) {
    if (state === "online") {
      netState = "online";
    } else if (state === "offline") {
      netState = "offline";
    } else {
      netState = "idle";
    }
    render();
  }

  function render() {
    clearTimeout(fadeTimer);
    fadeTimer = 0;
    if (settingsOpen) {
      statusEl.hidden = true;
      return;
    }
    var text = "Connecting\u2026";
    var kind = "idle";
    if (netState === "offline") {
      text = "Couldn't reach the PC. Check the address and token in Settings (Red).";
      kind = "error";
    } else if (signalOk === false) {
      text = "No HDMI signal. Is the PC awake and on this HDMI input?";
      kind = "warn";
    } else if (netState === "online") {
      text = "Connected";
      kind = "ok";
    }
    statusEl.hidden = false;
    statusEl.textContent = text;
    statusEl.className = "status " + kind;
    if (kind === "ok") {
      fadeTimer = setTimeout(function () {
        statusEl.className = "status ok fade";
      }, 2500);
    }
  }

  // -- settings ----------------------------------------------------------------------------------

  function openSettings() {
    pointer.release();
    settingsOpen = true;
    settings.fill(cfg);
    settingsEl.hidden = false;
    render();
  }

  function closeSettings() {
    settingsOpen = false;
    settingsEl.hidden = true;
    render();
  }

  document.addEventListener("keydown", function (ev) {
    var code = ev.keyCode || ev.which || 0;
    if (code === KEY_RED) {
      if (!settingsOpen) {
        ev.preventDefault();
        openSettings();
      }
      return;
    }
    if (code === KEY_GREEN) {
      if (!settingsOpen) {
        ev.preventDefault();
        pointer.rightClick();
      }
      return;
    }
    if (code === KEY_BACK && settingsOpen) {
      ev.preventDefault();
      closeSettings();
    }
  }, false);

  // -- start -------------------------------------------------------------------------------------

  bridge.configure(cfg.host, cfg.token);
  settings.fill(cfg);
  setHdmi(cfg.hdmi);
  if (!cfg.host || !cfg.token) {
    openSettings();
  } else {
    render();
  }
})();
