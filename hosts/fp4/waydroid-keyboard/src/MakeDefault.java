package org.croshome.keyboard;

import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.provider.Settings;

/** Selects {@link HostKeyboard} at boot: Android selects its own keyboard. */
public class MakeDefault extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String id = new ComponentName(context, HostKeyboard.class).flattenToShortString();
        ContentResolver resolver = context.getContentResolver();
        String enabled =
                Settings.Secure.getString(resolver, Settings.Secure.ENABLED_INPUT_METHODS);
        if (enabled == null || enabled.isEmpty()) {
            enabled = id;
        } else if (!(":" + enabled + ":").contains(":" + id + ":")) {
            enabled = enabled + ":" + id;
        }
        Settings.Secure.putString(resolver, Settings.Secure.ENABLED_INPUT_METHODS, enabled);
        Settings.Secure.putString(resolver, Settings.Secure.DEFAULT_INPUT_METHOD, id);
    }
}
