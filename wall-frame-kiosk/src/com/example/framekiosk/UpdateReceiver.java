package com.example.framekiosk;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.util.Log;

/** Install results from Updater, and the restart after this app was replaced by an update. */
public class UpdateReceiver extends BroadcastReceiver {
  static final String ACTION_INSTALLED = "com.example.framekiosk.INSTALLED";

  @Override
  public void onReceive(Context ctx, Intent intent) {
    if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) {
      Log.i(Updater.TAG, "updated, restarting the dashboard");
      ctx.startActivity(new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
      return;
    }
    int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
    if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
      // Not a system app: Android asks on the frame's screen (tap Install).
      Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
      if (confirm != null) ctx.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    } else if (status != PackageInstaller.STATUS_SUCCESS) {
      Log.w(Updater.TAG, "update failed: " + intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
    }
  }
}
