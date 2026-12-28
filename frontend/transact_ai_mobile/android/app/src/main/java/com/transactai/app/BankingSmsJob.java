package com.transactai.app;

import android.app.job.JobParameters;
import android.app.job.JobService;
import android.os.Handler;
import android.os.Looper;

import io.flutter.FlutterInjector;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.embedding.engine.dart.DartExecutor;
import io.flutter.embedding.engine.loader.FlutterLoader;
import io.flutter.plugin.common.MethodChannel;

/** Runs the same authenticated Dart sync as the app, without displaying an Activity. */
public final class BankingSmsJob extends JobService {
    private final Handler handler = new Handler(Looper.getMainLooper());
    private JobParameters active;
    private FlutterEngine worker;

    @Override public boolean onStartJob(JobParameters params) {
        active = params;
        FlutterLoader loader = FlutterInjector.instance().flutterLoader();
        loader.startInitialization(getApplicationContext());
        loader.ensureInitializationCompleteAsync(getApplicationContext(), null, handler, () -> {
            if (active != params) return;
            try {
                worker = new FlutterEngine(getApplicationContext());
                BankingInbox.register(getApplicationContext(), worker.getDartExecutor());
                MethodChannel channel = new MethodChannel(worker.getDartExecutor(), "transactai/sms_worker");
                channel.setMethodCallHandler((call, result) -> {
                    if (!"finished".equals(call.method)) {
                        result.notImplemented();
                        return;
                    }
                    result.success(null);
                    handler.post(() -> finish(params, Boolean.TRUE.equals(call.arguments)));
                });
                worker.getDartExecutor().executeDartEntrypoint(
                    new DartExecutor.DartEntrypoint(loader.findAppBundlePath(), "smsWorkerMain"));
            } catch (RuntimeException failure) {
                finish(params, true);
            }
        });
        handler.postDelayed(() -> finish(params, true), 90000);
        return true;
    }

    private void finish(JobParameters params, boolean retry) {
        if (active != params) return;
        release();
        jobFinished(params, retry);
    }

    @Override public boolean onStopJob(JobParameters params) {
        if (active == params) release();
        return true;
    }

    private void release() {
        handler.removeCallbacksAndMessages(null);
        active = null;
        if (worker != null) {
            worker.destroy();
            worker = null;
        }
    }
}
