package com.transactai.app;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.provider.Telephony.Sms;
import io.flutter.plugin.common.BinaryMessenger;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.StandardMethodCodec;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Run the same narrow query in the foreground and headless engines. */
public final class BankingInbox {
    private static final String CONSENT = "flutter.transactai_sms_opt_in_v1";

    private BankingInbox() {}

    static String consent(Context context) {
        if (context.checkSelfPermission(Manifest.permission.READ_SMS) != PackageManager.PERMISSION_GRANTED) {
            return null;
        }
        return context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                .getString(CONSENT, null);
    }

    public static void register(Context context, BinaryMessenger messenger) {
        Context app = context.getApplicationContext();
        MethodChannel channel = new MethodChannel(messenger, "transactai/bank_alerts",
                StandardMethodCodec.INSTANCE, messenger.makeBackgroundTaskQueue());
        channel.setMethodCallHandler((call, result) -> {
            if (!"recent".equals(call.method) && !"page".equals(call.method)
                    && !"pending".equals(call.method)) {
                result.notImplemented();
                return;
            }
            try {
                String owner = call.argument("owner");
                Number start = call.argument("start");
                List<List<Object>> alerts = new ArrayList<>();
                if (owner == null || owner.isEmpty() || start == null || start.longValue() <= 0 ||
                        start.longValue() > System.currentTimeMillis()) {
                    result.success(alerts);
                    return;
                }
                String grant = owner + "|" + start.longValue();
                if (!grant.equals(consent(app))) {
                    result.success(alerts);
                    return;
                }

                BankAlertQuery query = new BankAlertQuery(start.longValue(), System.currentTimeMillis());
                if ("page".equals(call.method)) {
                    Number date = call.argument("afterDate");
                    Number id = call.argument("afterId");
                    query.after(date.longValue(), id.longValue());
                } else if ("pending".equals(call.method)) {
                    query.pending(call.argument("ids"));
                }
                // Filter by consent time inside Android. Never query the sender,
                // contacts, read state, message threads or sent messages.
                try (Cursor rows = app.getContentResolver().query(Sms.Inbox.CONTENT_URI,
                        new String[]{Sms._ID, Sms.DATE, Sms.BODY}, query.where,
                        query.args.toArray(new String[0]), query.order)) {
                    if (rows == null) throw new IllegalStateException();
                    while (alerts.size() < BankAlertQuery.PAGE_SIZE && rows.moveToNext()) {
                        alerts.add(Arrays.<Object>asList(rows.getLong(0), rows.getLong(1),
                                BankAlertQuery.withoutCodes(rows.getString(2))));
                    }
                }
                if (!grant.equals(consent(app))) alerts.clear();
                result.success(alerts);
            } catch (RuntimeException unavailable) {
                result.error("inbox_unavailable", "Could not read bank alerts.", null);
            }
        });
    }
}
