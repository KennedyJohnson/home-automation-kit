/* Magic Remote pointer -> relative moves, clicks, long-press right click and wheel.
   The remote reports where it points on screen; the PC gets the difference between samples, so
   it works with any compositor (no absolute-pointer device or display geometry needed).
   Moves are coalesced to the latest position and sent at most once per animation frame. */
(function (root) {
  var LONG_MS = 550;
  var SLOP = 24;
  var SPEED_X = 1920;   // PC pixels for a full sweep across the picture (1:1 on a 1920x1080 display)
  var SPEED_Y = 1080;
  var WHEEL_STEP = 100; // wheel delta per notch (Chromium reports 100 or 120 per tick)

  function attachPointer(overlay, bridge, isActive) {
    var pending = null;
    var raf = 0;
    var pressTimer = null;
    var pressX = 0;
    var pressY = 0;
    var didRight = false;
    var swallow = false;
    var last = null;
    var restX = 0;
    var restY = 0;
    var wheelRest = 0;

    function size() {
      var box = overlay.getBoundingClientRect();
      if (box && box.width > 0 && box.height > 0) return box;
      // A collapsed overlay (some webOS builds without a sized layout) still covers the screen.
      return {
        left: 0,
        top: 0,
        width: root.innerWidth || 1920,
        height: root.innerHeight || 1080
      };
    }

    function cancelFrame() {
      if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
      pending = null;
    }

    function reset() {
      last = null;
      restX = 0;
      restY = 0;
    }

    function flushMove() {
      if (!pending) return;
      var at = pending;
      pending = null;
      if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
      if (!last) {           // the first sample only anchors, so the pointer never jumps
        last = at;
        return;
      }
      restX += (at.x - last.x) * SPEED_X;
      restY += (at.y - last.y) * SPEED_Y;
      last = at;
      var dx = Math.round(restX);
      var dy = Math.round(restY);
      restX -= dx;
      restY -= dy;
      if (dx || dy) bridge.move(dx, dy);   // the bridge splits big steps and queues them in order
    }

    function clearPressTimer() {
      if (pressTimer) {
        clearTimeout(pressTimer);
        pressTimer = null;
      }
    }

    function onMove(ev) {
      if (!isActive()) {
        reset();
        return;
      }
      var box = size();
      var x = (ev.clientX || 0) - box.left;
      var y = (ev.clientY || 0) - box.top;
      pending = root.PCRemote.normalize(x, y, box.width, box.height);
      if (pressTimer) {
        var dx = (ev.clientX || 0) - pressX;
        var dy = (ev.clientY || 0) - pressY;
        if (dx * dx + dy * dy > SLOP * SLOP) clearPressTimer();  // it is a drag, not a long press
      }
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = 0;
        if (!isActive()) {
          pending = null;
          reset();
          return;
        }
        flushMove();
      });
    }

    function onDown(ev) {
      if (!isActive()) {
        swallow = true;
        return;
      }
      if (ev.button === 2) {
        flushMove();
        bridge.click("right");
        swallow = true;  // the matching mouseup must not become a left click
        return;
      }
      if (ev.button !== 0) return;
      flushMove();
      didRight = false;
      pressX = ev.clientX || 0;
      pressY = ev.clientY || 0;
      clearPressTimer();
      pressTimer = setTimeout(function () {
        pressTimer = null;
        if (!isActive()) return;
        didRight = true;
        bridge.click("right");
      }, LONG_MS);
    }

    function onUp(ev) {
      if (swallow) {
        swallow = false;
        return;
      }
      if (!isActive()) return;
      if (ev.button !== 0) return;
      clearPressTimer();
      if (didRight) {
        didRight = false;
        return;
      }
      flushMove();
      bridge.click("left");
    }

    function onWheel(ev) {
      if (!isActive()) return;
      if (ev.preventDefault) ev.preventDefault();
      var dy = ev.deltaY || 0;
      if (!dy && ev.wheelDelta) dy = -ev.wheelDelta;
      wheelRest += dy;
      var step = Math.trunc(wheelRest / WHEEL_STEP);
      if (!step) return;
      wheelRest -= step * WHEEL_STEP;
      if (step > 8) step = 8;
      if (step < -8) step = -8;
      bridge.scroll(step);
    }

    function onContext(ev) {
      if (!isActive()) return;
      if (ev.preventDefault) ev.preventDefault();  // no browser menu over the PC picture
    }

    document.addEventListener("mousemove", onMove, true);
    document.addEventListener("mousedown", onDown, true);
    document.addEventListener("mouseup", onUp, true);
    document.addEventListener("wheel", onWheel, { capture: true, passive: false });
    document.addEventListener("contextmenu", onContext, true);

    return {
      release: function () {
        clearPressTimer();
        cancelFrame();
        reset();
      },
      rightClick: function () {
        if (!isActive()) return;
        flushMove();
        bridge.click("right");
      }
    };
  }

  root.PCRemote = root.PCRemote || {};
  root.PCRemote.attachPointer = attachPointer;
})(window);
