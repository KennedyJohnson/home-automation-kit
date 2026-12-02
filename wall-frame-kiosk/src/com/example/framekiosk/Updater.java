package com.example.framekiosk;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * Over-Wi-Fi updates. The Pi serves the newest build at /frame/kiosk.json ({"version_code", "sha256"}) and
 * /frame/kiosk.apk, both behind the frame token. A newer build is downloaded, checked against the sha256 and handed
 * to PackageInstaller. Installed as a system app (/system/priv-app, see make-system-app.sh) the app holds
 * INSTALL_PACKAGES and the update goes in silently; otherwise Android shows its Install screen (UpdateReceiver).
 * Android itself refuses any APK not signed with this app's key.
 */
final class Updater {
  static final String TAG = "FrameKiosk";

  /** Blocking: call from a background thread. */
  static void check(Context ctx, String base, String token) {
    try {
      String json = new String(get(base + "/frame/kiosk.json", token), "UTF-8");
      org.json.JSONObject j = new org.json.JSONObject(json);
      int latest = j.getInt("version_code");
      int mine = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionCode;
      if (latest <= mine) return;
      Log.i(TAG, "update: " + mine + " -> " + latest);
      File apk = new File(ctx.getCacheDir(), "update.apk");
      download(base + "/frame/kiosk.apk", token, apk);
      if (!sha256(apk).equalsIgnoreCase(j.getString("sha256"))) {
        Log.w(TAG, "update: checksum mismatch, skipped");
        apk.delete();
        return;
      }
      install(ctx, apk);
    } catch (java.io.FileNotFoundException e) {
      // 404: the Pi has no kiosk build to offer
    } catch (Exception e) {
      Log.w(TAG, "update check failed: " + e);
    }
  }

  private static HttpURLConnection open(String url, String token) throws Exception {
    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
    c.setConnectTimeout(10000);
    c.setReadTimeout(60000);
    c.setRequestProperty("Authorization", "Bearer " + token);
    return c;
  }

  private static byte[] get(String url, String token) throws Exception {
    HttpURLConnection c = open(url, token);
    try {
      InputStream in = c.getInputStream();
      java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
      copy(in, out);
      return out.toByteArray();
    } finally {
      c.disconnect();
    }
  }

  private static void download(String url, String token, File to) throws Exception {
    HttpURLConnection c = open(url, token);
    try {
      InputStream in = c.getInputStream();
      OutputStream out = new FileOutputStream(to);
      try { copy(in, out); } finally { out.close(); }
    } finally {
      c.disconnect();
    }
  }

  private static void copy(InputStream in, OutputStream out) throws Exception {
    byte[] buf = new byte[16384];
    for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
  }

  private static String sha256(File f) throws Exception {
    MessageDigest md = MessageDigest.getInstance("SHA-256");
    InputStream in = new FileInputStream(f);
    try {
      byte[] buf = new byte[16384];
      for (int n; (n = in.read(buf)) > 0; ) md.update(buf, 0, n);
    } finally {
      in.close();
    }
    StringBuilder sb = new StringBuilder();
    for (byte b : md.digest()) sb.append(String.format("%02x", b));
    return sb.toString();
  }

  private static void install(Context ctx, File apk) throws Exception {
    PackageInstaller pi = ctx.getPackageManager().getPackageInstaller();
    PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
    params.setAppPackageName(ctx.getPackageName());
    int id = pi.createSession(params);
    PackageInstaller.Session s = pi.openSession(id);
    try {
      OutputStream out = s.openWrite("kiosk.apk", 0, apk.length());
      InputStream in = new FileInputStream(apk);
      try { copy(in, out); s.fsync(out); } finally { in.close(); out.close(); }
      Intent done = new Intent(ctx, UpdateReceiver.class).setAction(UpdateReceiver.ACTION_INSTALLED);
      PendingIntent pi2 = PendingIntent.getBroadcast(ctx, id, done, PendingIntent.FLAG_UPDATE_CURRENT);
      s.commit(pi2.getIntentSender());
      Log.i(TAG, "update: install committed");
    } finally {
      s.close();
    }
  }
}
