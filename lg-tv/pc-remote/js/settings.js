/* Settings card: PC address, token and HDMI input, persisted by app.js. */
(function (root) {
  function trim(text) {
    return String(text == null ? "" : text).replace(/^\s+|\s+$/g, "");
  }

  function mountSettings(panel, onSave, onClose) {
    var hostInput = panel.querySelector("#host");
    var tokenInput = panel.querySelector("#token");
    var errorEl = panel.querySelector("#settings-error");
    var picks = panel.querySelector("#hdmi-picks");
    var buttons = [];
    var hdmi = 1;

    function highlight() {
      for (var i = 0; i < buttons.length; i++) {
        var isOn = Number(buttons[i].getAttribute("data-hdmi")) === hdmi;
        buttons[i].className = isOn ? "on" : "";
      }
    }

    for (var index = 1; index <= 4; index++) {
      (function (number) {
        var button = document.createElement("button");
        button.type = "button";
        button.textContent = "HDMI " + number;
        button.setAttribute("data-hdmi", String(number));
        button.addEventListener("click", function () {
          hdmi = number;
          highlight();
        });
        picks.appendChild(button);
        buttons.push(button);
      })(index);
    }

    function showError(text) {
      errorEl.textContent = text || "";
      errorEl.hidden = !text;
    }

    function save() {
      var host = trim(hostInput.value);
      var token = trim(tokenInput.value);
      if (!host) {
        showError("Enter the PC's IP address or host name.");
        hostInput.focus();
        return;
      }
      if (!token) {
        showError("Paste the token from the PC (~/.config/homeauto/mouse_token).");
        tokenInput.focus();
        return;
      }
      showError("");
      onSave({ host: host, token: token, hdmi: hdmi });
    }

    panel.querySelector("#save").addEventListener("click", save);
    panel.querySelector("#close").addEventListener("click", function () {
      if (onClose) onClose();
    });
    hostInput.addEventListener("keydown", function (ev) {
      if ((ev.keyCode || ev.which) === 13) {
        ev.preventDefault();
        save();
      }
    });
    tokenInput.addEventListener("keydown", function (ev) {
      if ((ev.keyCode || ev.which) === 13) {
        ev.preventDefault();
        save();
      }
    });

    return {
      fill: function (cfg) {
        cfg = cfg || {};
        var port = Number(cfg.hdmi);
        hdmi = port >= 1 && port <= 4 ? port : 1;
        hostInput.value = cfg.host || "";
        tokenInput.value = cfg.token || "";
        showError("");
        highlight();
      },
      selected: function () {
        return hdmi;
      }
    };
  }

  root.PCRemote = root.PCRemote || {};
  root.PCRemote.mountSettings = mountSettings;
})(window);
