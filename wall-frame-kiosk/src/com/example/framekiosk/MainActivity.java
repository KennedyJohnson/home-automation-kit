package com.example.framekiosk;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * Full-screen home-screen WebView for the repurposed wall photo frame (tested on a Skylight Frame).
 * - Set URL (persisted): adb shell am start -n com.example.framekiosk/.MainActivity --es url http://pi:8765/frame
 * - Reload: same command with --ez reload true
 * - Exit to Android settings: hold two fingers still for 2 s.
 * - Failed loads retry every 15 s; the page reloads every 6 h; leaving the kiosk returns to it after 2 min.
 * - Screen schedule: every minute it asks the Pi's /frame/screen. Off: it stops holding the screen on and
 *   Android's sleep timeout turns it off. On: it wakes the screen. The page hands over the API token through
 *   the Kiosk JS bridge. A partial wake lock keeps the check running.
 */
public class MainActivity extends Activity {
  static final String TAG = "FrameKiosk";
  static final String DEFAULT_URL = "http://192.168.1.10:8765/frame";  // placeholder: set yours with the --es url command in the README
  static final long RETRY_MS = 15000, PERIODIC_RELOAD_MS = 6 * 3600 * 1000L, EXIT_HOLD_MS = 2000;
  static final long RETURN_MS = 2 * 60 * 1000L, SCREEN_POLL_MS = 60 * 1000L, STALL_MS = 3 * 60 * 1000L;
  static final float EXIT_SLOP_PX = 60;
  static final long UPDATE_FIRST_MS = 2 * 60 * 1000L, UPDATE_EVERY_MS = 6 * 3600 * 1000L;

  private WebView web;
  private SharedPreferences prefs;
  private final Handler handler = new Handler(Looper.getMainLooper());
  private boolean loadFailed;
  private final int[] exitIds = new int[2];
  private final float[] exitX = new float[2], exitY = new float[2];
  private boolean exitArmed;
  private PowerManager.WakeLock cpuLock;
  private Boolean screenWanted;  // last answer from the Pi; null until the first successful check
  private volatile long lastBeat = android.os.SystemClock.elapsedRealtime();  // last page heartbeat (Kiosk.alive)
  private volatile String pageOrigin = "";  // origin of the page being shown (read by the JS bridge thread)

  static String origin(String url) {
    android.net.Uri u = android.net.Uri.parse(url);
    return u.getScheme() + "://" + u.getAuthority();
  }

  /** Called by the page (window.Kiosk.setToken) so the native screen check can authenticate to the Pi. */
  class Bridge {
    @JavascriptInterface public void setToken(String t) {
      if (!baseUrl().equals(pageOrigin)) return;  // only our own dashboard page may hand over a token
      if (t != null && t.length() > 0 && !t.equals(prefs.getString("token", ""))) prefs.edit().putString("token", t).apply();
    }
    /** The page calls this from its clock tick, so a frozen page (JS stopped, clock stuck) can be noticed. */
    @JavascriptInterface public void alive() { lastBeat = android.os.SystemClock.elapsedRealtime(); }
  }

  private final Runnable returnToKiosk = new Runnable() {
    @Override public void run() {
      Intent i = new Intent(MainActivity.this, MainActivity.class);
      i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
      startActivity(i);
    }
  };

  private final Runnable screenPoll = new Runnable() {
    @Override public void run() {
      handler.postDelayed(this, SCREEN_POLL_MS);
      // Watchdog: the page ticks every 10 s. Silent for 3 min while the screen is on means it froze: reload it.
      if (((PowerManager) getSystemService(POWER_SERVICE)).isInteractive()
          && android.os.SystemClock.elapsedRealtime() - lastBeat > STALL_MS) {
        Log.w(TAG, "page stalled, reloading");
        load();
      }
      final String token = prefs.getString("token", "");
      if (token.length() == 0) return;
      final String base = baseUrl();
      new Thread(new Runnable() {
        @Override public void run() {
          Boolean on = null;
          java.net.HttpURLConnection c = null;
          try {
            c = (java.net.HttpURLConnection) new java.net.URL(base + "/frame/screen").openConnection();
            c.setConnectTimeout(8000); c.setReadTimeout(8000);
            c.setRequestProperty("Authorization", "Bearer " + token);
            if (c.getResponseCode() == 200) {
              java.util.Scanner sc = new java.util.Scanner(c.getInputStream(), "UTF-8").useDelimiter("\\A");
              String body = sc.hasNext() ? sc.next() : "";
              on = new org.json.JSONObject(body).getBoolean("on");
            }
          } catch (Exception e) {
            Log.w(TAG, "screen check failed: " + e);
          } finally {
            if (c != null) c.disconnect();
          }
          final Boolean result = on;
          if (result != null) handler.post(new Runnable() { @Override public void run() { applyScreen(result); } });
        }
      }).start();
    }
  };

  // Over-Wi-Fi updates from the Pi (Updater): 2 min after start, then every 6 h.
  private final Runnable updateCheck = new Runnable() {
    @Override public void run() {
      handler.postDelayed(this, UPDATE_EVERY_MS);
      final String token = prefs.getString("token", "");
      if (token.length() == 0) return;
      final String base = baseUrl();
      new Thread(new Runnable() {
        @Override public void run() { Updater.check(MainActivity.this, base, token); }
      }).start();
    }
  };

  private final Runnable retry = new Runnable() {
    @Override public void run() { Log.i(TAG, "retrying load"); load(); }
  };
  private final Runnable periodic = new Runnable() {
    @Override public void run() { load(); handler.postDelayed(this, PERIODIC_RELOAD_MS); }
  };
  private final Runnable exitToSettings = new Runnable() {
    @Override public void run() {
      exitArmed = false;
      Intent i = new Intent(Settings.ACTION_SETTINGS);
      i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
      startActivity(i);
    }
  };

  @Override
  protected void onCreate(Bundle state) {
    super.onCreate(state);
    prefs = getSharedPreferences("kiosk", MODE_PRIVATE);
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON | WindowManager.LayoutParams.FLAG_FULLSCREEN
        | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD);
    cpuLock = ((PowerManager) getSystemService(POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "framekiosk:screencheck");
    cpuLock.setReferenceCounted(false);
    cpuLock.acquire();  // wall-powered: keep the CPU up so the screen check runs while the backlight is off

    web = new WebView(this);
    WebSettings s = web.getSettings();
    s.setJavaScriptEnabled(true);
    s.setDomStorageEnabled(true);
    s.setUseWideViewPort(true);
    s.setLoadWithOverviewMode(true);
    s.setMediaPlaybackRequiresUserGesture(false);
    s.setCacheMode(WebSettings.LOAD_NO_CACHE);
    s.setAllowFileAccess(false);
    s.setAllowContentAccess(false);
    s.setGeolocationEnabled(false);
    WebView.setWebContentsDebuggingEnabled(false);  // userdebug builds would otherwise expose devtools over adb
    web.setBackgroundColor(0xFF0B0D10);
    web.setWebViewClient(new WebViewClient() {
      @Override public void onPageStarted(WebView v, String url, Bitmap icon) {
        loadFailed = false;
        pageOrigin = url != null && url.startsWith("http") ? origin(url) : "";
      }

      // Stay on the dashboard: any link or redirect to another site is refused.
      @SuppressWarnings("deprecation")
      @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
        boolean ours = url != null && origin(url).equals(baseUrl());
        if (!ours) Log.w(TAG, "blocked navigation away from the dashboard");
        return !ours;
      }

      @Override public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
        if (req.isForMainFrame()) failed("" + err.getDescription());
      }

      @SuppressWarnings("deprecation")
      @Override public void onReceivedError(WebView v, int code, String desc, String url) { failed(desc); }

      @Override public void onPageFinished(WebView v, String url) {
        if (loadFailed) {
          v.loadDataWithBaseURL(null, "<body style='background:#0b0d10;color:#5f6368;font:18px sans-serif;"
              + "display:flex;align-items:center;justify-content:center;height:90vh'>Waiting for the dashboard...</body>",
              "text/html", "utf-8", null);
        }
      }
    });
    web.addJavascriptInterface(new Bridge(), "Kiosk");
    setContentView(web);
    handleIntent(getIntent());
    handler.postDelayed(periodic, PERIODIC_RELOAD_MS);
    handler.postDelayed(screenPoll, 5000);
    handler.postDelayed(updateCheck, UPDATE_FIRST_MS);
  }

  private String baseUrl() { return origin(prefs.getString("url", DEFAULT_URL)); }

  private void applyScreen(boolean on) {
    boolean changed = screenWanted == null || screenWanted != on;
    screenWanted = on;
    if (on) {
      getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
      PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
      if (!pm.isInteractive()) {
        Log.i(TAG, "screen schedule: waking");
        @SuppressWarnings("deprecation")
        PowerManager.WakeLock w = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK
            | PowerManager.ACQUIRE_CAUSES_WAKEUP | PowerManager.ON_AFTER_RELEASE, "framekiosk:wake");
        w.acquire(3000);
        load();  // fresh data: the page's timers may have been throttled while the screen was off
      }
    } else if (changed) {
      Log.i(TAG, "screen schedule: letting the screen sleep");
      getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
  }

  @Override
  protected void onStart() {
    super.onStart();
    handler.removeCallbacks(returnToKiosk);
  }

  @Override
  protected void onStop() {
    super.onStop();
    // Another app (Settings) is in front. Only come back if the screen is on: a sleeping frame stays asleep.
    if (((PowerManager) getSystemService(POWER_SERVICE)).isInteractive()) handler.postDelayed(returnToKiosk, RETURN_MS);
  }

  @Override
  protected void onDestroy() {
    handler.removeCallbacksAndMessages(null);
    if (cpuLock != null && cpuLock.isHeld()) cpuLock.release();
    super.onDestroy();
  }

  private void failed(String why) {
    Log.w(TAG, "load failed: " + why);
    if (loadFailed) return;
    loadFailed = true;
    handler.removeCallbacks(retry);
    handler.postDelayed(retry, RETRY_MS);
  }

  private void load() {
    handler.removeCallbacks(retry);
    // A load started while the screen was asleep left the page frozen (clock stuck, no data): make sure JS runs.
    web.onResume();
    web.resumeTimers();
    lastBeat = android.os.SystemClock.elapsedRealtime();
    web.loadUrl(prefs.getString("url", DEFAULT_URL));
  }

  private void handleIntent(Intent intent) {
    String url = intent != null ? intent.getStringExtra("url") : null;
    if (url != null && url.length() > 0) {
      // Any app on the frame can send this intent, and the stored token goes to whatever origin is saved here,
      // so only home-network or Tailscale addresses are accepted.
      if (privateUrl(url)) prefs.edit().putString("url", url).apply();
      else Log.w(TAG, "refused url outside the home network");
    }
    load();
  }

  static boolean privateUrl(String url) {
    android.net.Uri u = android.net.Uri.parse(url);
    String h = u.getHost();
    if (h == null || !("http".equals(u.getScheme()) || "https".equals(u.getScheme()))) return false;
    if (h.startsWith("192.168.") || h.startsWith("10.") || h.matches("172\\.(1[6-9]|2[0-9]|3[01])\\..*")
        || h.endsWith(".ts.net") || h.endsWith(".local") || h.endsWith(".lan")) return true;
    String[] p = h.split("\\.");  // Tailscale 100.64.0.0/10
    try {
      return p.length == 4 && p[0].equals("100") && Integer.parseInt(p[1]) >= 64 && Integer.parseInt(p[1]) <= 127;
    } catch (NumberFormatException e) {
      return false;
    }
  }

  @Override
  protected void onNewIntent(Intent intent) {
    super.onNewIntent(intent);
    // HOME presses deliver a plain intent: keep the page. Only explicit url/reload extras reload it.
    if (intent.hasExtra("url") || intent.getBooleanExtra("reload", false)) handleIntent(intent);
  }

  @Override
  public boolean dispatchTouchEvent(MotionEvent e) {
    switch (e.getActionMasked()) {
      case MotionEvent.ACTION_POINTER_DOWN:
        if (e.getPointerCount() == 2) {
          for (int i = 0; i < 2; i++) { exitIds[i] = e.getPointerId(i); exitX[i] = e.getX(i); exitY[i] = e.getY(i); }
          exitArmed = true;
          handler.removeCallbacks(exitToSettings);
          handler.postDelayed(exitToSettings, EXIT_HOLD_MS);
        } else {
          cancelExit();
        }
        break;
      case MotionEvent.ACTION_MOVE:
        if (exitArmed) {
          for (int i = 0; i < 2; i++) {
            int idx = e.findPointerIndex(exitIds[i]);
            if (idx < 0 || Math.hypot(e.getX(idx) - exitX[i], e.getY(idx) - exitY[i]) > EXIT_SLOP_PX) { cancelExit(); break; }
          }
        }
        break;
      case MotionEvent.ACTION_POINTER_UP:
      case MotionEvent.ACTION_UP:
      case MotionEvent.ACTION_CANCEL:
        cancelExit();
        break;
      default:
        break;
    }
    return super.dispatchTouchEvent(e);
  }

  private void cancelExit() {
    if (!exitArmed) return;
    exitArmed = false;
    handler.removeCallbacks(exitToSettings);
  }

  @Override
  public void onWindowFocusChanged(boolean hasFocus) {
    super.onWindowFocusChanged(hasFocus);
    if (hasFocus) {
      getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
          | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_FULLSCREEN
          | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
          | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
    }
  }

  @Override
  public void onBackPressed() {
    if (web.canGoBack()) web.goBack(); // never leave: this is the home screen
  }
}
