# Phase 3 Android verification

The installed Flutter app passed the two-account ledger check on a shared Android 14 emulator. **Shared-device privacy still needs work.** Android continued to show Bob's TransactAI notifications after he signed out and Alice signed in.

## Test setup

- The dedicated Android 14 Google APIs x86_64 emulator is named `TransactAI_Phase3_API34`. The installed Flutter debug app uses `http://127.0.0.1:18473` through an ADB reverse connection. It cannot use the temporary service after teardown.
- The build used a temporary app copy with Gradle 8.14's binary distribution and a reduced Gradle heap. The app source was unchanged. The APK SHA-256 was `B3776F904323117F56260615B1B31D707E1F7E48064DAC1169A4061F90400AA6`.
- Synthetic SMS messages were delivered through the emulator modem and verified in the Android SMS provider. The test exercised the app's notification and SMS permission dialogs, secure session storage, account switching, sync, SMS feed, classification, dashboard and spending insights.
- The backend used the project's local classifier and Python ledger functions. The guarded test harness created a disposable Docker PostgreSQL 14.20 database, applied the baseline and migrations 001 and 002, and checked individual rows and authenticated API results. All seven unowned fixture transactions remained unchanged. No existing application database was used.

## Observed results

| Account | Inbox messages | Stored entries | Income | Expenses | Refunds | Net |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Alice](phase3-android/alice.png) | 7 | 3 | ₹50,000.00 | ₹350.25 | ₹25.10 | ₹49,674.85 |
| [Bob](phase3-android/bob_dashboard.png) | 4 | 3 | ₹12,000.50 | ₹299.50 | ₹0.00 | ₹11,701.00 |

- **Authentication passed.** Both signup requests returned 201. The fixture issued an expired initial access token to each account. Each app session completed one successful refresh and retried its protected requests. Sign-out and Alice's subsequent sign-in succeeded. The separate API check verified rejection of the old refresh token.
- **Extraction passed.** The SMS containing account suffix 1234, debit ₹350.25, reference 630000000001 and available balance ₹65,000 produced a ₹350.25 expense. Indian digit grouping and amounts with paise were preserved. An OTP and failed payment were ignored. [An ambiguous SMS with ₹150 and ₹250](phase3-android/alice_review.png) was held for review.
- **Income and refunds passed.** The refund shared the original payment's bank reference and remained a separate refund. [Alice's spending insights](phase3-android/alice_insights.png) counted one expense. [Bob's spending insights](phase3-android/bob_insights.png) counted two.
- **Duplicates passed.** Each account received two versions of a payment alert. Only one entry per bank reference was saved. [Bob's inbox](phase3-android/bob_sms.png) included another ₹149.75 purchase with a different reference, which correctly counted separately. Resync, [a cold restart](phase3-android/alice_restart.png) and [manual resubmission](phase3-android/duplicate.png) added no transactions.
- **Ledger isolation passed.** Bob started with [zero transactions](phase3-android/bob_empty.png) and an [empty feed](phase3-android/bob_empty_feed.png) despite the seven earlier SMS messages. Both owners could use the same references. [Alice's returning session](phase3-android/alice_return.png) showed her original three entries and totals, and her [feed](phase3-android/alice_return_feed.png) excluded Bob's messages. The new inbox cutoff also excluded Alice's earlier alerts from the returning feed. Her ledger history remained available.

## Remaining issues

1. **Prioritize notification privacy.** Bob's salary and purchase amounts were visible in the app's Android notifications [after sign-out](phase3-android/after_logout.png) and [after Alice signed in](phase3-android/alice_notifications.png). Clear TransactAI notifications on logout and account changes. Retest the notification panel with both users. The Android Messages app displays its own SMS notifications independently.
2. **Correct notification wording.** Salary and refund notifications used “spent at You” despite their correct titles and ledger types. Format the notification body using the server's transaction type and two decimal places.
3. **Separate ignored alerts from pending reviews.** The [SMS feed](phase3-android/alice_feed.png) counted the OTP and failed payment as pending alongside the genuinely ambiguous alert. None entered the ledger.
4. **Preserve the transaction date when importing older SMS.** Alice's messages appeared in the inbox with an earlier date than her dashboard entries. The ledger currently records the import time. Delayed imports can move expenses into the wrong day or month. The tested Swiggy and Zomato expenses also displayed an unknown receiver.
5. **Resolve the NumPy compatibility warning.** The saved classifier loaded and returned results, but model startup warned about a NumPy 1.x extension under NumPy 2.5.5. The emulator's System UI briefly stopped responding during startup and recovered. Physical handset delivery and production deployment remain unverified.

## Evidence and cleanup

The [native app and PostgreSQL run](phase3-android-live.txt), [separate API check](phase3-android-api-preflight.txt) and [111 regression checks](phase3-android-regression14.txt) passed. The native test's automated assertions cover the HTTP and database results. The screenshots document the UI checks and the notification issue.

The accounts were signed out, the reverse connection was removed and the test API was stopped. The emulator was shut down with the app and synthetic inbox retained. Docker reported zero remaining containers carrying the test label.
