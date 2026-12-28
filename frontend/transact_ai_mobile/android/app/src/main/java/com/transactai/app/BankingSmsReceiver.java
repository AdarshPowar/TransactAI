package com.transactai.app;

import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.provider.Telephony;

/** SMS is a wake-up signal only. No message, account or credential enters the job queue. */
public final class BankingSmsReceiver extends BroadcastReceiver {
    private static final int JOB_ID = 18474;

    @Override public void onReceive(Context context, Intent intent) {
        if (!Telephony.Sms.Intents.SMS_RECEIVED_ACTION.equals(intent.getAction()) ||
                BankingInbox.consent(context) == null) {
            return;
        }
        // One coalesced inbox scan per burst. Give the default SMS app time to write the inbox.
        JobInfo job = new JobInfo.Builder(JOB_ID, new ComponentName(context, BankingSmsJob.class))
                .setMinimumLatency(2500)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                // Limit routine batching. The worker requests a retry if the
                // deadline arrives before the API is reachable.
                .setOverrideDeadline(20000)
                .setBackoffCriteria(30000, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .build();
        context.getSystemService(JobScheduler.class).schedule(job);
    }
}
