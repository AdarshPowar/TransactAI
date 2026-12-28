# Phase 3 cleanup verification

On 22 December 2026 the Android API 34 emulator completed the two-account flow against FastAPI, the saved offline classifier and disposable Docker PostgreSQL 14.20. All 111 original regression cases passed. The passing test IDs match the [previous run](phase3-android-regression14.txt).

## Results

| Verification | Outcome | Evidence |
| --- | --- | --- |
| Original regression cases | 111 passed, zero failed or skipped | [PostgreSQL 14 log](phase3-cleanup-regression14.txt) |
| Merchant, timestamp and manual entry regressions | 12 passed | [Additional test log](phase3-cleanup-additional.txt) |
| Dart notification wording | 6 passed | [Dart checks](phase3-cleanup-notices.txt) |
| Android app, API and database | Passed with two test accounts and six owned rows | [API and SQL assertions](phase3-cleanup-android.txt) |
| ML dependencies | Package check, Trainer import and array conversion passed. The saved model loaded and classified the test messages. | [Runtime versions and checks](phase3-cleanup-runtime.txt) |

## Six findings

1. **Notification privacy.** Android showed three transaction notifications plus a system group summary per user. Active TransactAI entries fell to zero [after Alice signed out](phase3-cleanup/alice_logout.png), [when Bob signed in](phase3-cleanup/bob_before_sms.png), [after Bob signed out](phase3-cleanup/bob_logout.png) and [when Alice returned](phase3-cleanup/alice_after_bob.png). The [notification record](phase3-cleanup-tray.txt) includes the active counts and rendered wording. Android Messages controls its own alerts separately.
2. **Wording and decimals.** [Alice's notifications](phase3-cleanup/alice_notifications.png) showed ₹50000.00 credited, ₹350.25 spent at Swiggy and ₹25.10 refunded by Swiggy. [Bob's notifications](phase3-cleanup/bob_notifications.png) showed both distinct ₹149.75 purchases and a ₹12000.50 credit.
3. **Pending reviews.** The app filtered an OTP and a failed payment on the device. A payment request and an upcoming debit received an ignored response and disappeared from the feed. Only the ambiguous ₹150 and ₹250 alert remained [pending](phase3-cleanup/alice_feed.png).
4. **Receipt dates.** The database comparison matched all six saved timestamps to Android SMS receipt times, including milliseconds. Alice's 18 December messages were imported on 22 December. The backend preserves the receiving device's local calendar time, using its supplied offset for validation. Added tests cover month boundaries, invalid dates, manual categorization and retries. Clients that omit the field retain the previous server-time fallback. The change applies to new imports and leaves existing rows alone.
5. **Merchant extraction.** The [Alice dashboard](phase3-cleanup/alice.png) displayed Swiggy for the purchase and refund. The [Bob dashboard](phase3-cleanup/bob.png) displayed Zomato for both purchases. The database checks verified those names. Messages without a reliable payee can still return Unknown.
6. **Model runtime.** The project environment now uses NumPy 1.26.4 with PyTorch 2.3.1 and PyArrow 20.0.0. The initial PyArrow 26.0.1 required NumPy 2 during import despite a clean package check. The compatible pin resolved the failure. The root requirements file also had a malformed websockets version, now aligned with the tested 16.0 installation.

## Isolation, deduplication and totals

| User | Income | Spending | Refunds | Net | Saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Alice | ₹50,000.00 | ₹350.25 | ₹25.10 | ₹49,674.85 | 3 |
| Bob | ₹12,000.50 | ₹299.50 | ₹0.00 | ₹11,701.00 | 3 |

Each new account started with an expired access token to exercise the mobile refresh and retry flow. Both refreshed successfully. The original suite separately checks refresh token reuse and concurrency. A repeat alert for each user returned a duplicate result. Bob's two same-amount expenses had distinct references and both counted. Alice and Bob reused bank references across accounts without mixing rows. The seven unowned synthetic legacy rows stayed unchanged and outside both totals.

Bob started with an [empty dashboard](phase3-cleanup/bob_empty.png) and [empty feed](phase3-cleanup/bob_empty_feed.png). His [synced feed](phase3-cleanup/bob_sms.png) contained only his four messages. [Alice's returning dashboard](phase3-cleanup/alice_return.png) and [cold restart](phase3-cleanup/alice_restart.png) retained her original three entries. Her [returning feed](phase3-cleanup/alice_return_feed.png) used the account-switch cutoff, so older pending alerts were no longer visible.

## Scope and cleanup

The run used synthetic SMS on the dedicated TransactAI_Phase3_API34 emulator. The debug APK used newly compiled Flutter code, the Flutter plugin registrar, and the previous project debug build's unchanged native Android components and assets. The test signing certificate matched. A clean Gradle release build, physical handset delivery and production deployment remain unverified. This exercise checked model integration on the specified examples. It does not measure overall model accuracy.

[Static analysis](phase3-cleanup-dart.txt) reported no Dart errors, three unused-code warnings and 17 informational findings. The original pytest run emitted 34 warnings, mostly dependency deprecations.

The test fixtures restricted database access to disposable loopback Docker instances with temporary storage. No existing PostgreSQL database was used or migrated. Both accounts signed out. The API stopped, the reverse port was removed, Docker reported zero remaining labeled test containers and the emulator shut down. The test AVD retains the debug app and synthetic SMS.
