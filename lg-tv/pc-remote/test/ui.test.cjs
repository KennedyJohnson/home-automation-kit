#!/usr/bin/env node
/*
 * Headless UI test for the PC Remote TV app. No TV and no PC service needed: `fetch` is mocked,
 * the ext:// HDMI source is expected to fail in Chromium, and that must not break anything.
 *
 * Run from the repo root:
 *   node lg-tv/pc-remote/test/ui.test.cjs
 *
 * Playwright is not a dependency. Install it once (`npm i -g playwright`) or use the copy from
 * `npm root -g`; the script finds either.
 */
const http = require("http");
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const APP_DIR = path.resolve(__dirname, "..");
const TOKEN = "a".repeat(32);
const HOST = "127.0.0.1:8791";
const STORAGE_KEY = "pcremote.cfg";
const failures = [];
const logs = [];

function chromiumModule() {
  try {
    return require("playwright").chromium;
  } catch (e) {
    const { execSync } = require("child_process");
    const root = execSync("npm root -g").toString().trim();
    try {
      return require(path.join(root, "playwright")).chromium;
    } catch (e2) {
      throw new Error("playwright not found. Install it once with: npm i -g playwright");
    }
  }
}

function contentTypes(file) {
  return {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png"
  }[path.extname(file)] || "application/octet-stream";
}

function serveApp() {
  const server = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split("?")[0]);
    const file = path.join(APP_DIR, url === "/" ? "index.html" : url);
    if (!file.startsWith(APP_DIR + path.sep)) {
      res.statusCode = 403;
      return res.end("forbidden");
    }
    fs.readFile(file, (err, data) => {
      if (err) {
        res.statusCode = 404;
        return res.end("not found");
      }
      res.setHeader("Content-Type", contentTypes(file));
      res.end(data);
    });
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve(server));
  });
}

async function check(name, fn) {
  try {
    await fn();
    console.log("ok   " + name);
  } catch (err) {
    failures.push(name + ": " + err.message);
    console.log("FAIL " + name + "\n     " + err.message);
  }
}

function expectBody(call) {
  return JSON.parse(call.body || "{}");
}

function callsOf(page) {
  return page.evaluate(() => window.__calls);
}

async function waitForCall(page, needle) {
  await page.waitForFunction(
    (part) => (window.__calls || []).some((call) => call.url.indexOf(part) >= 0),
    needle,
    { timeout: 5000 }
  );
}

async function openConfigured(browser, base, flags) {
  flags = flags || {};
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  const page = await context.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") logs.push("console: " + msg.text());
  });
  page.on("pageerror", (err) => logs.push("pageerror: " + err.message));
  await page.addInitScript(() => {
    window.__calls = [];
    window.__fail = false;
    window.__hang = false;
    window.__delay = 0;
    window.fetch = function (url, opts) {
      opts = opts || {};
      (window.__calls = window.__calls || []).push({
        url: String(url),
        method: opts.method || "GET",
        headers: opts.headers || {},
        body: opts.body || null
      });
      if (window.__fail) return Promise.reject(new TypeError("network down"));
      if (window.__hang) return new Promise(function () {});
      const response = { ok: true, status: 200, json: function () { return Promise.resolve({ ok: true }); } };
      if (window.__delay) {
        return new Promise(function (resolve) {
          setTimeout(function () { resolve(response); }, window.__delay);
        });
      }
      return Promise.resolve(response);
    };
  });
  await page.goto(base + "/index.html");
  const config = JSON.stringify({ host: HOST, token: TOKEN, hdmi: 2 });
  await page.evaluate(
    (args) => window.localStorage.setItem(args[0], args[1]),
    [STORAGE_KEY, config]
  );
  if (flags.fail || flags.hang) {
    await page.addInitScript((f) => {
      if (f.fail) window.__fail = true;
      if (f.hang) window.__hang = true;
    }, { fail: !!flags.fail, hang: !!flags.hang });
  }
  await page.reload();
  return { context, page };
}

async function pressKey(page, code) {
  await page.evaluate((keyCode) => {
    const ev = new KeyboardEvent("keydown", { key: "webos", bubbles: true });
    Object.defineProperty(ev, "keyCode", { get: function () { return keyCode; } });
    Object.defineProperty(ev, "which", { get: function () { return keyCode; } });
    document.dispatchEvent(ev);
  }, code);
}

async function run() {
  const chromium = chromiumModule();
  const server = await serveApp();
  const base = "http://127.0.0.1:" + server.address().port;
  const browser = await chromium.launch();

  try {
    // -- static checks -------------------------------------------------------------------------
    const jsFiles = ["js/normalize.js", "js/screensaver.js", "js/bridge.js", "js/pointer.js", "js/settings.js", "js/app.js"];
    const appinfo = JSON.parse(fs.readFileSync(path.join(APP_DIR, "appinfo.json"), "utf8"));
    await check("appinfo is a 1920x1080 GIP web app with network permission", () => {
      assert.strictEqual(appinfo.type, "web");
      assert.strictEqual(appinfo.resolution, "1920x1080");
      assert.strictEqual(appinfo.supportGIP, true);
      assert.strictEqual(appinfo.bgColor, "#000000");
      assert.ok(appinfo.requiredPermissions.indexOf("network.connection") >= 0);
      assert.ok(appinfo.requiredPermissions.indexOf("network.client") >= 0);
    });
    await check("scripts stay Chrome 79 safe and set no token in a URL", () => {
      jsFiles.forEach((name) => {
        const text = fs.readFileSync(path.join(APP_DIR, name), "utf8");
        assert.ok(text.indexOf("?.") < 0, name + " uses optional chaining");
        assert.ok(text.indexOf("??") < 0, name + " uses nullish coalescing");
        assert.ok(!/token=/.test(text), name + " puts a token in a URL");
      });
      const css = fs.readFileSync(path.join(APP_DIR, "css/app.css"), "utf8");
      assert.ok(!/\binset\s*:/.test(css), "CSS uses inset, which Chrome 79 lacks");
    });
    await check("icons are PNGs at webOS sizes", () => {
      const small = fs.readFileSync(path.join(APP_DIR, "icon.png"));
      const large = fs.readFileSync(path.join(APP_DIR, "largeIcon.png"));
      assert.ok(small.slice(1, 4).toString() === "PNG");
      assert.ok(large.slice(1, 4).toString() === "PNG");
      assert.strictEqual(small.readUInt32BE(16), 80);
      assert.strictEqual(large.readUInt32BE(16), 130);
    });

    await check("declines webOS screen saver requests while visible", async () => {
      const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
      const page = await context.newPage();
      await page.addInitScript(() => {
        window.__luna = [];
        window.WebOSServiceBridge = function () {
          this.call = function (uri, payload) {
            window.__luna.push({ uri: uri, payload: JSON.parse(payload) });
            if (uri.indexOf("registerScreenSaverRequest") >= 0) {
              window.__screensaverBridge = this;
            }
          };
        };
        window.fetch = function () {
          return Promise.resolve({ ok: true, status: 200 });
        };
      });
      await page.goto(base + "/index.html");
      await page.waitForFunction(() =>
        (window.__luna || []).some((c) => c.uri.indexOf("registerScreenSaverRequest") >= 0)
      );
      const register = await page.evaluate(() =>
        window.__luna.filter((c) => c.uri.indexOf("registerScreenSaverRequest") >= 0)[0]
      );
      assert.strictEqual(register.payload.subscribe, true);
      await page.evaluate(() => {
        window.__screensaverBridge.onservicecallback(JSON.stringify({ returnValue: true, state: "Active", timestamp: "123" }));
      });
      const response = await page.evaluate(() =>
        window.__luna.filter((c) => c.uri.indexOf("responseScreenSaverRequest") >= 0)[0]
      );
      assert.ok(response, "no responseScreenSaverRequest call");
      assert.strictEqual(response.payload.ack, false);
      assert.strictEqual(response.payload.timestamp, "123");
      await context.close();
    });

    // -- first run: settings panel -------------------------------------------------------------
    {
      const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
      const page = await context.newPage();
      page.on("console", (msg) => {
        if (msg.type() === "error") logs.push("console: " + msg.text());
      });
      page.on("pageerror", (err) => logs.push("pageerror: " + err.message));
      await page.addInitScript(() => {
        window.__calls = [];
        window.__fail = false;
        window.fetch = function (url, opts) {
          opts = opts || {};
          window.__calls.push({ url: String(url), method: opts.method || "GET", headers: opts.headers || {}, body: opts.body || null });
          return Promise.resolve({ ok: true, status: 200 });
        };
      });
      await page.goto(base + "/index.html");

      await check("first run opens Settings with nothing stored", async () => {
        assert.strictEqual(await page.isVisible("#settings"), true);
        assert.strictEqual(await page.inputValue("#host"), "");
        assert.strictEqual(await page.inputValue("#token"), "");
      });
      const box = await page.evaluate(() => {
        const el = document.querySelector(".card").getBoundingClientRect();
        return { width: el.width, height: el.height };
      });
      await check("settings card fits a 1920x1080 screen", () => {
        assert.ok(box.width > 400 && box.width <= 1920, "card width " + box.width);
        assert.ok(box.height > 300 && box.height <= 1080, "card height " + box.height);
      });

      await page.fill("#host", HOST);
      await page.fill("#token", TOKEN);
      await page.click('#hdmi-picks button[data-hdmi="3"]');
      await page.click("#save");

      await check("saving hides Settings and stores host, token and HDMI port", async () => {
        assert.strictEqual(await page.isVisible("#settings"), false);
        const saved = JSON.parse(await page.evaluate((key) => window.localStorage.getItem(key), STORAGE_KEY));
        assert.deepStrictEqual(saved, { host: HOST, token: TOKEN, hdmi: 3 });
        const source = await page.evaluate(() => {
          const el = document.querySelector("#hdmi source");
          return { src: el.getAttribute("src"), type: el.getAttribute("type") };
        });
        assert.deepStrictEqual(source, { src: "ext://hdmi:3", type: "service/webos-external" });
      });

      await check("HDMI video and pointer overlay fill 1920x1080", async () => {
        const size = await page.evaluate(() => {
          const video = document.getElementById("hdmi").getBoundingClientRect();
          const overlay = document.getElementById("overlay").getBoundingClientRect();
          return { video: [video.width, video.height], overlay: [overlay.width, overlay.height] };
        });
        assert.deepStrictEqual(size, { video: [1920, 1080], overlay: [1920, 1080] });
      });

      await check("token is masked and never in a request URL", async () => {
        assert.strictEqual(await page.getAttribute("#token", "type"), "password");
        const calls = await callsOf(page);
        calls.forEach((call) => assert.ok(call.url.indexOf(TOKEN) < 0, "token leaked into " + call.url));
      });

      await context.close();
    }

    // -- pointer, clicks, scroll ---------------------------------------------------------------
    {
      const { context, page } = await openConfigured(browser, base);
      await waitForCall(page, "/api/ping");
      await check("opening the app probes /api/ping with the token", async () => {
        const pings = (await callsOf(page)).filter((call) => call.url.indexOf("/api/ping") >= 0);
        assert.ok(pings.length >= 1, "no /api/ping call");
        assert.strictEqual(pings[0].method, "GET");
        assert.strictEqual(pings[0].url, "http://" + HOST + "/api/ping");
        assert.strictEqual(pings[0].headers.Authorization, "Bearer " + TOKEN);
        assert.ok(pings[0].url.indexOf(TOKEN) < 0, "token leaked into ping URL");
      });

      await page.mouse.move(480, 270);
      await waitForCall(page, "/api/abs");
      let calls = await callsOf(page);
      const moves = calls.filter((call) => call.url.indexOf("/api/abs") >= 0);
      await check("mousemove sends normalized coords to /api/abs", () => {
        assert.ok(moves.length >= 1, "no /api/abs call");
        const body = expectBody(moves[moves.length - 1]);
        assert.ok(Math.abs(body.x - 0.25) < 0.01, "x " + body.x);
        assert.ok(Math.abs(body.y - 0.25) < 0.01, "y " + body.y);
        assert.strictEqual(moves[moves.length - 1].url, "http://" + HOST + "/api/abs");
        assert.strictEqual(moves[moves.length - 1].method, "POST");
      });

      await check("the token travels in the Authorization header", () => {
        const body = expectBody(moves[moves.length - 1]);
        assert.ok(body.x !== undefined);
        assert.strictEqual(moves[moves.length - 1].headers.Authorization, "Bearer " + TOKEN);
        assert.strictEqual(moves[moves.length - 1].headers["Content-Type"], "application/json");
        assert.ok(moves[moves.length - 1].url.indexOf("://" + HOST) > 0);
      });

      await page.waitForTimeout(80);
      const before = (await callsOf(page)).length;
      await page.evaluate(() => {
        const box = document.getElementById("overlay").getBoundingClientRect();
        for (let i = 1; i <= 30; i++) {
          const ev = new MouseEvent("mousemove", {
            clientX: box.left + (box.width * i) / 30,
            clientY: box.top + box.height / 2,
            bubbles: true
          });
          document.dispatchEvent(ev);
        }
      });
      await page.waitForTimeout(300);
      const coalesced = (await callsOf(page)).slice(before).filter((call) => call.url.indexOf("/api/abs") >= 0);
      await check("a pointer sweep coalesces to one /api/abs per animation frame", () => {
        assert.strictEqual(coalesced.length, 1, "sent " + coalesced.length + " positions for 30 events");
        const body = expectBody(coalesced[0]);
        assert.ok(body.x > 0.9, "latest position wins, got x " + body.x);
        assert.ok(Math.abs(body.y - 0.5) < 0.01, "y " + body.y);
      });

      // A click must not overtake the position queued before it.
      await page.mouse.move(100, 100);
      await page.waitForTimeout(80);
      const mark = (await callsOf(page)).length;
      await page.evaluate(() => { window.__delay = 80; });
      await page.evaluate(() => {
        const box = document.getElementById("overlay").getBoundingClientRect();
        const at = (type, x, y) => document.dispatchEvent(new MouseEvent(type, { clientX: box.left + x, clientY: box.top + y, button: 0, bubbles: true }));
        at("mousemove", 140, 100);
        at("mousedown", 140, 100);
        at("mouseup", 140, 100);
      });
      await page.waitForTimeout(30);
      const early = (await callsOf(page)).slice(mark).filter((call) => call.url.indexOf("/api/") >= 0);
      await page.waitForTimeout(350);
      const ordered = (await callsOf(page)).slice(mark).filter((call) => call.url.indexOf("/api/") >= 0);
      await check("requests go out one at a time, position then click", () => {
        assert.strictEqual(early.length, 1, "second request started before the first finished: " + early.length);
        assert.ok(early[0].url.indexOf("/api/abs") >= 0, "first was " + early[0].url);
        assert.ok(Math.abs(expectBody(early[0]).x - 140 / 1920) < 0.01, "x " + expectBody(early[0]).x);
        assert.ok(ordered.length >= 2, "no click sent: " + ordered.map((c) => c.url).join(","));
        assert.ok(ordered[1].url.indexOf("/api/click") >= 0, "second was " + ordered[1].url);
        assert.strictEqual(expectBody(ordered[1]).button, "left");
      });
      await page.evaluate(() => { window.__delay = 0; });

      const leftBefore = (await callsOf(page)).filter((call) => call.url.indexOf("/api/click") >= 0 && expectBody(call).button === "left").length;
      await page.mouse.click(960, 540);
      await page.waitForTimeout(200);
      calls = await callsOf(page);
      const leftClicks = calls.filter((call) => call.url.indexOf("/api/click") >= 0 && expectBody(call).button === "left");
      await check("click sends a left click", () => {
        assert.strictEqual(leftClicks.length, leftBefore + 1, "left clicks " + leftClicks.length);
      });

      await page.mouse.move(1200, 700);
      await page.mouse.down();
      await page.waitForTimeout(700);
      await page.mouse.up();
      await page.waitForTimeout(200);
      calls = await callsOf(page);
      const rightClicks = calls.filter((call) => call.url.indexOf("/api/click") >= 0 && expectBody(call).button === "right");
      await check("long press sends a right click and no left click", () => {
        assert.strictEqual(rightClicks.length, 1, "right clicks " + rightClicks.length);
        const afterLeft = calls.filter((call) => call.url.indexOf("/api/click") >= 0 && expectBody(call).button === "left").length;
        assert.strictEqual(afterLeft, leftBefore + 1, "long press also left-clicked");
      });

      await pressKey(page, 404); // Green
      await page.waitForTimeout(200);
      calls = await callsOf(page);
      await check("Green sends a right click", () => {
        const green = calls.filter((call) => call.url.indexOf("/api/click") >= 0 && expectBody(call).button === "right");
        assert.strictEqual(green.length, 2, "right clicks " + green.length);
      });

      await page.mouse.wheel(0, 120);
      await page.waitForTimeout(200);
      calls = await callsOf(page);
      const scrolls = calls.filter((call) => call.url.indexOf("/api/scroll") >= 0);
      await check("wheel sends a scroll", () => {
        assert.strictEqual(scrolls.length, 1, "scroll calls " + scrolls.length);
        assert.deepStrictEqual(expectBody(scrolls[0]), { dy: 1 });
      });

      await page.waitForTimeout(3200);
      await check("a failed ext:// video does not break the UI", async () => {
        assert.strictEqual(await page.isVisible("#overlay"), true);
        assert.strictEqual(await page.evaluate(() => document.getElementById("hdmi").videoWidth), 0);
        assert.ok((await page.textContent("#status")).indexOf("No HDMI signal") >= 0);
      });

      await context.close();
    }

    // -- offline state and retry ---------------------------------------------------------------
    {
      const { context, page } = await openConfigured(browser, base);
      await page.evaluate(() => { window.__fail = true; });
      await page.mouse.move(150, 150);   // one sample to anchor
      await page.mouse.move(300, 300);
      await page.waitForFunction(() => document.getElementById("status").textContent.indexOf("Couldn't reach") >= 0, null, { timeout: 5000 });
      await check("a failed request shows the offline banner", async () => {
        const text = await page.textContent("#status");
        assert.ok(text.indexOf("Couldn't reach the PC") >= 0, text);
        assert.ok((await page.getAttribute("#status", "class")).indexOf("error") >= 0);
      });

      await page.evaluate(() => { window.__fail = false; });
      await page.mouse.move(310, 310);
      await page.mouse.move(340, 340);
      await page.waitForFunction(
        () => document.getElementById("status").textContent.indexOf("Couldn't reach") < 0,
        null,
        { timeout: 5000 }
      );
      await check("the next input retries and clears the offline banner", async () => {
        const text = await page.textContent("#status");
        assert.ok(text.indexOf("Couldn't reach") < 0, text);
      });
      await context.close();
    }

    // -- startup offline and stalled requests --------------------------------------------------
    {
      const { context, page } = await openConfigured(browser, base, { fail: true });
      await page.waitForFunction(
        () => document.getElementById("status").textContent.indexOf("Couldn't reach") >= 0,
        null,
        { timeout: 5000 }
      );
      await check("a PC that is unreachable at startup shows the offline banner quickly", async () => {
        const text = await page.textContent("#status");
        assert.ok(text.indexOf("Couldn't reach the PC") >= 0, text);
        const pings = (await callsOf(page)).filter((call) => call.url.indexOf("/api/ping") >= 0);
        assert.ok(pings.length >= 1, "no startup ping");
      });
      await page.evaluate(() => { window.__fail = false; });
      await page.waitForFunction(
        () => document.getElementById("status").textContent.indexOf("Couldn't reach") < 0,
        null,
        { timeout: 5000 }
      );
      await check("the app reconnects on its own when the PC comes back", async () => {
        const text = await page.textContent("#status");
        assert.ok(text === "Connected" || text.indexOf("No HDMI signal") >= 0, text);
        const pings = (await callsOf(page)).filter((call) => call.url.indexOf("/api/ping") >= 0);
        assert.ok(pings.length >= 2, "no retry ping: " + pings.length);
      });
      await context.close();
    }
    {
      const { context, page } = await openConfigured(browser, base);
      await waitForCall(page, "/api/ping");
      await page.evaluate(() => { window.__hang = true; });
      await page.mouse.move(200, 200);
      await page.mouse.move(300, 300);
      await page.waitForFunction(
        () => document.getElementById("status").textContent.indexOf("Couldn't reach") >= 0,
        null,
        { timeout: 5000 }
      );
      await check("a stalled request times out instead of hanging the queue", async () => {
        assert.ok((await page.textContent("#status")).indexOf("Couldn't reach") >= 0);
      });
      await page.evaluate(() => { window.__hang = false; });
      await page.mouse.move(320, 320);
      await page.mouse.move(340, 340);
      await page.waitForFunction(
        () => document.getElementById("status").textContent.indexOf("Couldn't reach") < 0,
        null,
        { timeout: 5000 }
      );
      await check("input works again after a timed-out request", async () => {
        assert.ok((await page.textContent("#status")).indexOf("Couldn't reach") < 0);
      });
      await context.close();
    }

    // -- persistence, Red / Back, HDMI change --------------------------------------------------
    {
      const { context, page } = await openConfigured(browser, base);
      await page.reload();
      await check("a saved setup skips Settings after a reload", async () => {
        assert.strictEqual(await page.isVisible("#settings"), false);
      });

      await pressKey(page, 403); // Red
      await page.waitForTimeout(150);
      await check("Red opens Settings with the saved values", async () => {
        assert.strictEqual(await page.isVisible("#settings"), true);
        assert.strictEqual(await page.inputValue("#host"), HOST);
        assert.strictEqual(await page.inputValue("#token"), TOKEN);
        assert.ok((await page.getAttribute('#hdmi-picks button[data-hdmi="2"]', "class")).indexOf("on") >= 0);
      });

      await page.click('#hdmi-picks button[data-hdmi="4"]');
      await page.click("#save");
      await page.waitForTimeout(150);
      await check("Save keeps the old host and token and changes the HDMI input", async () => {
        const saved = JSON.parse(await page.evaluate((key) => window.localStorage.getItem(key), STORAGE_KEY));
        assert.deepStrictEqual(saved, { host: HOST, token: TOKEN, hdmi: 4 });
        assert.strictEqual(await page.getAttribute("#hdmi source", "src"), "ext://hdmi:4");
        assert.strictEqual(await page.isVisible("#settings"), false);
      });

      await pressKey(page, 403);
      await page.waitForTimeout(100);
      await pressKey(page, 461); // Back
      await page.waitForTimeout(150);
      await check("Back closes Settings", async () => {
        assert.strictEqual(await page.isVisible("#settings"), false);
      });
      await context.close();
    }

    await check("no console errors or page errors on any page", () => {
      assert.deepStrictEqual(logs, [], logs.join("\n"));
    });
  } finally {
    await browser.close();
    server.close();
  }

  if (failures.length) {
    console.error("\n" + failures.length + " check(s) failed:");
    failures.forEach((text) => console.error(" - " + text));
    process.exit(1);
  }
  console.log("\nall checks passed");
}

run().catch((err) => {
  console.error("test crashed: " + err.stack);
  process.exit(1);
});
