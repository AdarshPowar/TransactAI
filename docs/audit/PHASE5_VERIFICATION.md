# Phase 5 verification

The Android 14 emulator passed the background delivery checks against a loopback API using the saved PyTorch model and disposable Docker PostgreSQL 14.20. The [regression run](phase5-regression14.txt) passed 157 checks, including 23 new merchant and inference checks. The [live API probe](phase5-device14.txt) passed separately.

## Classification

The existing DistilBERT weights are unchanged. A supervised merchant layer learned category counts for 124 payees from 1,762 completed synthetic payments. It uses exact normalized names, a minimum of seven supporting examples and a smoothed score of at least 0.88. The score measures label consistency in the training rows. Calibration on new bank messages remains untested.

A separate rule handles Uber Eats as food. Ride aliases map to the learned transport payee. The layer applies only to expenses. Other messages continue through the existing classifier. Python still determines the amount, direction, deduplication and totals.

| Synthetic set | Baseline | Hybrid |
| --- | ---: | ---: |
| 36 targeted examples | 19/36 (52.8%) | 36/36 (100%) |
| Transport within those examples | 0/8 | 8/8 |
| Two additional payment templates | 202/1,739 (11.6%) | 1,574/1,739 (90.5%) |
| Transport within the additional templates | 0/204 | 192/204 |

See [per-category results](phase5-evaluation.txt) and the [36 examples](../../backend/tests/fixtures/phase5_sms.json). Both runs used the saved classifier with optional sentence embeddings disabled. Evaluation treats the base label `travel` as equivalent to `transport`. The larger sample includes all eligible expenses with a reliable amount from two templates excluded from merchant fitting. It comes from the same synthetic corpus and shares merchants with training. No independent bank SMS dataset was available. The hybrid still missed 165 of 1,739 cases, including 47 bill payments. These figures do not establish live-user accuracy.

## Android results

| Check | Observed result |
| --- | --- |
| App minimized | The launcher stayed visible. The ₹275.50 Uber debit was saved as transport and produced an expense notification. The SMS also contained a much larger balance. |
| Process absent | After Home and `am kill`, the PID was empty. The salary SMS started a new app process, saved ₹8,500 as income and posted a salary notification before the app reopened. |
| Burst and replay | A repeated Uber debit, an OTP, a failed payment and an Uber Eats payment produced one new row. The ₹129.75 Uber Eats expense was classified as food. |
| Logout and account switch | A Swiggy alert while signed out produced no upload. The second account started with zero transactions and no first-account notifications. Its ₹180.25 Uber India debit used the same reference as the first account's ride and saved separately. |
| API interruption | An initial trial took about 80 seconds because Android batched the job. The receiver now requests a 20-second deadline. On the final debug build the test disconnected only the API forwarding port and repeated the process-absent check. Android recorded one failed run. After the port returned, automatic retry recorded ₹198.25 at Uber Trip exactly once and posted a notification with the launcher visible. |

The [Android observations](phase5-android.txt) and [API and ledger log](phase5-device14.txt) show seven authenticated classification requests and six saved transactions. No dashboard sync was used to trigger those saves. Each SMS wakes a protected receiver. Android schedules an inbox scan, which uses the current session or restores it in a headless Flutter engine. Only the inbox boundary already established for that owner is used in the background. The app also scans on resume. See Android's [SMS broadcast documentation](https://developer.android.com/reference/android/provider/Telephony.Sms.Intents#SMS_RECEIVED_ACTION) and [job deadline behavior](https://developer.android.com/reference/android/app/job/JobInfo.Builder#setOverrideDeadline(long)). Actual delivery time still depends on Android scheduling.

| Account | Rows | Expenses | Income | Net | Screenshots |
| --- | ---: | ---: | ---: | ---: | --- |
| Alice | 3 | ₹405.25 | ₹8,500.00 | ₹8,094.75 | [Start](phase5-android/alice-start.png) · [Dashboard](phase5-android/alice-dashboard.png) · [Inbox](phase5-android/alice-inbox.png) |
| Bob | 3 | ₹474.00 | ₹0.00 | −₹474.00 | [Start](phase5-android/bob-start.png) · [Dashboard](phase5-android/bob-dashboard.png) |

## Environment and limits

- The project fixture created loopback-only PostgreSQL 14 clusters with temporary storage, random credentials, schema migrations and an identity check. A temporary relay connected the tests to Docker Desktop's Linux engine because its Windows client and port forwarding hung. No project database URL, persistent volume or local PostgreSQL installation was used. The temporary AVD, relay, builds and clusters were removed. The final check found zero labeled test containers.
- Low disk space interrupted the original emulator run. The older Phase 3 AVD failed to boot with a corrupt Android roles file. It was left without a data wipe. A fresh API 34 test AVD used separate user storage and pre-granted SMS and notification permissions.
- The test used an incremental debug APK. Current Dart sources and Android job classes were compiled, the manifest was linked, and the build was signed and verified with the debug key. It reused the matching Flutter engine and plugins from the earlier debug build. A clean Flutter/Gradle release build, permission onboarding, force-stop, reboot, physical phone battery restrictions and ONNX runtime behavior remain unverified.
- [Dart analysis](phase5-dart.txt) reported zero errors, three existing warnings and 16 informational notices. The inbox scan currently covers the latest 100 SMS. Older items may be missed after long offline periods.

## Reproduction

Run from the repository root with the project Python environment, saved classifier and existing synthetic CSV. The merchant count file is included for inference. The training command regenerates it. The evaluation commands never access a database.

```powershell
python backend/train_merchants.py
python backend/evaluate_phase5.py --baseline
python backend/evaluate_phase5.py
python backend/evaluate_phase5.py --additional --baseline
python backend/evaluate_phase5.py --additional
```

With a working Docker CLI and the mobile Dart test prerequisites configured, run the scoped regression suite with the guarded fixture.

```powershell
python -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py backend/tests/test_phase5_merchants.py
```
