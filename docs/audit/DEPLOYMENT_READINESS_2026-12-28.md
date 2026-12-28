# TransactAI deployment readiness audit

**28 December 2026 · Phase 11 · Android and AWS**

**Release decision — Hold public deployment and Google Play production.** The current build is suitable for isolated testing with synthetic transactions. The next useful milestone is a reproducible release candidate that shows complete history, distinguishes separate purchases from retries, and imports eligible messages reliably. A paid AWS rehearsal can follow without waiting for a personal phone.

| Destination | Decision | Evidence or condition |
| --- | --- | --- |
| Disposable Docker development | Pass | Two isolated rehearsals passed on PostgreSQL 14.25, including encrypted restore and container recreation. |
| AWS staging with synthetic data | Conditional | Local checks passed. Freeze the source, restrict staging access, select a region and account, review charges and verify the live stack. No AWS deployment was attempted. |
| Signed Android test distribution | Hold | The verified AAB and APK contain the private localhost address. A tester needs a new build against the staging API. |
| Real financial records and public Play release | Hold | Confirmed accounting and import problems, unsupported PostgreSQL, incomplete operational safeguards, unresolved store declarations and no current physical-device evidence. |

This is an audit. No product implementation, cloud resources, store listings or existing database contents were changed. Existing database encryption and migration status remain unknown. The recommendations below are engineering release criteria. Google Play requirements are identified separately.

## 1. Verification results

**212 of 212 selected checks passed.** The release selection has specific coverage. The additional audit scenarios below reveal behavior outside that selection.

| Evidence | Outcome |
| --- | --- |
| Python release suite | 198 passed in 91.42 seconds on disposable Docker PostgreSQL 14.25. Zero failures or skips. There were 48 warnings, including deprecated testing and web framework interfaces. |
| Flutter and Dart | 14 Flutter tests passed. Dart analysis of lib and test found no issues. The Dart HTTP probe ran on the computer. |
| HTTPS and accounts | Temporary TLS origin, certificate validation, readiness, classifier loading, hidden docs, privacy and deletion pages, unauthenticated summary denial, refresh rotation and replay rejection passed. |
| Ledger isolation | Two synthetic users retained separate ₹350.25 and ₹149.75 totals after container recreation. Duplicate delivery, categories, feedback and budgets passed. A third Dart client classified an Uber expense of ₹75.25 once after replay. |
| Storage and deletion | Fresh migrations and an encrypted archive restored to a separate recovery database. A separate synthetic audit account was deleted and its old access token returned HTTP 401. |
| Android artifact inspection | Existing APK and AAB verified against the existing upload certificate. ZIP and native library checks, three ABIs, 64-bit ELF alignment, APK 16 KB ZIP alignment and policy matching passed. APK targets API 36, disables cleartext and Android backup, and contains the SMS components. No new release was built. |
| AWS packaging | Local integrity checks passed. The packaged template passed cfn-lint 1.64.0 for Mumbai and Northern Virginia. The gateway and installer files match source. The Amplify ZIP contains only the two expected HTML pages. No AWS credentials were used. |
| Still unverified | AWS provisioning, external routing, real TLS certificate, actual SDK network traffic, Google Play approval, installation through Play, Android background delivery on hardware, sustained load and recovery after losing a host. |

The test count refers to the [Phase 11 selection](PHASE11_VERIFICATION.md), including the targeted refresh tests. The broader training, scheduler, ONNX and legacy authentication test files were outside that count. Earlier emulator results are historical evidence. The latest signed candidate has not passed an end-to-end hardware test.

## 2. Confirmed product problems

### 2.1 Monthly history can appear incomplete

**High priority · Flutter and API.** I inserted 36 synthetic ₹10 expenses for one account, five in October and 31 in November. The server correctly recorded all 36. The app requests only the latest 30, then builds the month picker and counts from that page. The summary request is separate and covers the full account.

| Period | Actual ledger | Rows available to the current dashboard filter |
| --- | --- | --- |
| October | 5 payments · ₹50 | 0 payments. October is absent from the picker. |
| November | 31 payments · ₹310 | 30 payments · ₹300 |
| Overall | 36 payments · ₹360 | 30 visible. The all-time summary correctly returned ₹360. |

The second API page contained all six missing rows. This reproduces the data mismatch from the mobile request and source. The screen itself was not observed on a phone.

**Implement** server-side period filtering for transaction history, a complete list of available months, and a way to load subsequent pages. Use the existing monthly insights endpoint for monthly totals. Clearly label any all-time summary that remains visible. Use consistent local dates at month boundaries for SMS and manual entries. Keep Python Decimal calculations authoritative.

**Accept when** October shows 5 and ₹50, November shows 31 and ₹310, all 36 rows can be reached, and a second account still sees none of them. Repeat with income, refunds, equal timestamps and a month-boundary SMS.

Evidence — [Dashboard](../../frontend/transact_ai_mobile/lib/screens/dashboard_screen.dart) lines 39–93, 326–361 and 423–451, [mobile API](../../frontend/transact_ai_mobile/lib/services/api_service.dart) lines 226–228, [transactions and summary](../../backend/api/main.py) lines 279–351 and [monthly insights](../../backend/api/insights.py) lines 14–43.

### 2.2 Identical manual purchases can collapse into one

**High priority · Flutter and API.** I passed `Paid INR 150 at Swiggy` through the actual Dart projection twice as new manual inputs without a reference. Both produced the same event ID. The first API call saved the payment. The second returned the same row as a duplicate. Spending increased by ₹150. Two genuinely separate purchases would require ₹300. Replaying a single purchase should still produce ₹150.

**Implement** a new random event ID for each intentional manual entry. Keep it stable for retries, uncertain network outcomes and corrections to that entry. Preserve the existing reference-based behavior for bank messages. Give the user a clear way to record a second identical payment.

**Accept when** two separate manual saves add ₹300, a transport retry adds nothing, correcting one category changes only that entry, and repeated delivery of the same reference still saves once per user.

Evidence — [Classify screen](../../frontend/transact_ai_mobile/lib/screens/classify_screen.dart) lines 49–65 and 89–105, [SMS projection](../../frontend/transact_ai_mobile/lib/services/sms_projection.dart) lines 232–240 and [server identity logic](../../backend/core/ledger.py) from line 153.

### 2.3 Completed payments are sometimes discarded

**High priority · Android and Dart.** A targeted check ran 12 synthetic inputs through the mobile projection. These cases were chosen to expose edge conditions. They cannot estimate real-world accuracy.

| Input or change | Actual outcome |
| --- | --- |
| ₹150 Swiggy debit with an available balance of ₹900 | Correctly retained ₹150 and Swiggy. |
| Same debit with a generic reminder to never share a PIN | Entire payment discarded. |
| Completed ₹150 card charge followed by a payment due date | Entire payment discarded. |
| Completed Amazon debit followed by a generic OTP safety reminder | Entire payment discarded. The Android query also excludes messages containing OTP. |
| Salary, Uber with a thousands separator, refund and Metro payment | Produced the expected reduced descriptions. |
| Actual OTP and failed payment | Both excluded as intended. |
| Two unfamiliar ₹40 merchants | Both descriptions reduced to the amount and direction. Merchant detail was unavailable to the classifier. |

**Implement** local handling that distinguishes a genuine authentication message or unpaid reminder from a completed posting with a generic warning. Preserve the privacy boundary. Never forward OTPs, credentials, free-form warning text, balances or full bank references. Show ambiguous cases for private review when safe. Do not broaden collection to improve classification.

**Accept when** the three confirmed completed payments import once, actual OTP and failed or pending messages produce no API call, and tests inspect both the Android query and the final mobile request body. Review unfamiliar merchants without automatically transmitting unknown free text.

Evidence — [BankingInbox](../../frontend/transact_ai_mobile/android/app/src/main/java/com/transactai/app/BankingInbox.java) lines 55–65, [SMS service](../../frontend/transact_ai_mobile/lib/services/sms_service.dart) lines 40–70 and [projection](../../frontend/transact_ai_mobile/lib/services/sms_projection.dart) lines 146–241.

### 2.4 A long offline backlog can hide older alerts

**High priority · Android.** Source review found a newest-first limit of 100 matching inbox rows. The Dart side skips processed IDs after that limit is applied. Repeating the same query can keep returning those 100 and leave older, eligible rows unreachable. This is a code-based finding and needs a device test.

**Implement** bounded paging using receipt time and inbox row ID, a durable per-account checkpoint and retry handling for interrupted scans. Stop immediately when consent expires. Preserve the consent start time and user boundary on every page.

**Accept when** 150 eligible messages after consent are processed exactly once after offline recovery. Include equal timestamps, a process restart, permission withdrawal, excluded OTP messages and a change of account. Verify no pre-consent reads or cross-account imports.

Evidence — [Inbox limit](../../frontend/transact_ai_mobile/android/app/src/main/java/com/transactai/app/BankingInbox.java) lines 18 and 58–63, [sync loop](../../frontend/transact_ai_mobile/lib/services/sms_sync.dart) lines 126–198.

## 3. Remaining feature and security work

| Area | Current evidence | Implementation and acceptance |
| --- | --- | --- |
| Categories and corrections | The low-confidence result offers a category picker. The saved result card offers no equivalent edit action. The server supports corrections for matching events. | Add an owner-scoped edit action for a saved transaction using its stable row identity. Verify old and new category totals change, one correction is kept, and the entry is never duplicated. |
| Budgets | Set, status and reset endpoints exist. No corresponding Flutter budget screen or API calls were found. The draft Play listing advertises monthly budgets. | Connect month, category, limit, spent and remaining values to the API. Test updates, reset, overspending and user isolation. Alternatively remove the unsupported promise from the launch listing. |
| Manual entry | Users can classify supported payment text. Unrecognized wording can fail before the server can offer a category. | Provide a structured amount, date, direction and category form, especially for users declining SMS. Validate on the server and preserve distinct manual event IDs. |
| App lock | The optional four-digit app PIN is saved directly in ordinary SharedPreferences. Tokens use Flutter secure storage. Startup checks the PIN, while resume handling refreshes data without an observed inactivity lock. | Replace plaintext PIN storage with device-backed protection, remove old plaintext values during migration, add retry limits and a defined inactivity policy. Separate UI unlocking from consented background work. Verify a locked device cannot display sensitive app content unexpectedly. |
| Recovery and account ownership | The active login wiring supplies no password-reset callback. Registration collects phone and email. No completed ownership-verification flow was found in the active API. | Implement a verified recovery channel, expiring single-use resets and session invalidation. Provide a recovery path for account deletion when the password is lost. Verify any identifier used for recovery. Reconsider collecting phone numbers if unnecessary. |
| API controls | The deployment template has general throttling. Separate prediction and diagnostic routes are registered alongside the ledger API. | Review each production route and restrict unnecessary inference or diagnostic access. Add account-aware request limits for sign-in, signup, recovery and expensive operations. Verify limits and generic user-facing errors in staging. |
| Scale and latency | History sorts matching rows in Python before slicing. Summary scans an owner's rows for totals and again for the latest item. The phone times out requests after 15 seconds. | Measure large ledgers on the chosen host. Bound page sizes and memory, avoid repeated decryption scans and keep protected fields encrypted. Test concurrent imports and reads against an agreed latency target within the mobile timeout. |
| SDK inventory | Firebase Core and Auth remain dependencies. Active sessions use backend JWTs. An unused Dart service alone cannot establish native SDK traffic. | Remove unnecessary SDKs or document actual behavior. Inspect a release build on first open, before consent, after refusal, during import and after logout. Align disclosures with observed transfers. |

Code evidence — [Category result UI](../../frontend/transact_ai_mobile/lib/screens/classify_screen.dart) lines 260–305, [budgets API](../../backend/api/budget.py), [store draft](../PHASE10_PLAY_RELEASE.md), [PIN code](../../frontend/transact_ai_mobile/lib/services/pin_service.dart) lines 7–23, [session storage](../../frontend/transact_ai_mobile/lib/services/app_api.dart), [app lifecycle](../../frontend/transact_ai_mobile/lib/main.dart) lines 93–118, 195–221 and 274–294, [authentication](../../backend/api/routers/auth.py), [inference routes](../../backend/api/predict.py), [ledger](../../backend/api/ledger.py) lines 128–177 and [Flutter dependencies](../../frontend/transact_ai_mobile/pubspec.yaml).

For local protection, review the [Android Keystore documentation](https://developer.android.com/privacy-and-security/keystore). This assessment covers implementation and release behavior, without a penetration test or formal security certification.

## 4. ML, data collection and encryption

**Money and direction.** Python parses and validates the projected description, determines the transaction type and computes totals using Decimal. The classifier proposes categories. The Android client first decides whether an alert qualifies and which amount and description to transmit. Python cannot recover a message that the phone discarded.

**Model quality.** The current deployment loaded the classifier. The live local Dart probe classified the ₹75.25 Uber ride as transport and ignored the replay. The earlier [Phase 5 evaluation](PHASE5_VERIFICATION.md) recorded 36/36 targeted synthetic cases and 1,574/1,739 on two additional templates. Those templates shared merchants with training, and 165 predictions were wrong. This historical 90.5% result does not establish accuracy on new banks or the current privacy-minimized mobile input.

**Before making accuracy claims**, evaluate the complete path with consented, redacted examples and unseen banks, senders and merchants. Report transaction detection, exact amount, direction, duplicate false matches, category accuracy by class and review rate separately. Include refunds, withdrawals, transfers, Indian number formatting, ambiguous currency values, OTPs and failed payments. Keep a held-out evaluation set and record the model version.

**What is protected.** The audited schema encrypts sensitive profile, transaction, feedback and budget fields. Passwords and refresh credentials are hashed. Identifiers, relationships, timing metadata, budget periods and protected lookup indexes are still available to the database. The server can decrypt the protected fields to operate the app. The current mobile import path reduces messages before upload. The current ledger path withholds raw SMS bodies. On-device inbox contents, notification previews and any historical data require separate treatment.

**What remains unknown.** No existing database was inspected or converted. Encryption of older records, prior backups and deployed systems cannot be inferred from these tests. The staged Windows vault is separate from the planned AWS credentials.

Evidence — [Storage design](PHASE9_ENCRYPTION.md), [encryption code](../../backend/api/vault.py), [privacy tests](../../backend/tests/test_phase8_privacy.py), [mobile projection](../../frontend/transact_ai_mobile/lib/services/sms_projection.dart) and [API classification](../../backend/api/main.py) lines 176–218.

## 5. AWS deployment and operations

**A purchased domain is optional.** API Gateway supplies the Android HTTPS origin. Amplify Hosting serves the public HTML and redirects the deletion link. The private archive contains the Docker image, model and installer for EC2. Only the web ZIP belongs in Amplify. [API Gateway endpoint documentation](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-publish.html) and [Amplify Hosting domains](https://docs.aws.amazon.com/amplify/hosting/userguide/custom-domains.html).

| Priority | Work remaining | Release evidence required |
| --- | --- | --- |
| Before staging | Capture the complete reviewed source and its dependencies in version control. At audit start, 48 tracked files were modified and 179 files were untracked. Important untracked files include migrations, key management, SMS sync, build scripts and the AWS templates. | Build from a clean checkout, record revision, dependency versions, model and artifact hashes. Exclude secrets and local database contents. Confirm the build works without a warmed local Docker cache. |
| Before staging | Select an authorized AWS account, region and private artifact bucket. Review IAM, costs and how the staging API will be restricted. The template creates an internet-facing endpoint. | Use synthetic data only. Verify the public URL, authentication, IAM, Secrets Manager, origin health, deletion redirect and external TLS from another network. Confirm the API and database host ports are inaccessible directly. |
| Before real data | Replace the pinned PostgreSQL 14.25 deployment with a supported major version. PostgreSQL 14 reached end of support on 12 November 2026. | Rehearse fresh installation, version migration, backup and restore, rotation, rollback and application grants on a separate cluster. Update the Compose pin, test fixture, backup image checks and version guards together. Keep existing data untouched until a separately authorized cutover. |
| Before real data | Provision scheduled encrypted backups and recovery outside the host. The current helper is operator-run, capped at 128 MiB compressed and requires independent key custody. | Define acceptable data loss and recovery time, monitor backup age and size, restore to a clean replacement host, reconcile deletions, rotate sessions and prove the app can read restored data. Simulate loss of the original machine. |
| Before real data | Create a controlled update and rollback procedure. The template boots a fresh single EC2 host and uses a Docker volume on encrypted root storage. Retaining a disk does not automatically attach its data to a replacement host. | Prove a release upgrade and rollback without losing ledger rows. Document disk recovery, key recovery and downtime. Decide whether single-host availability is acceptable. |
| Before real data | Add operational alerts, privacy-safe logs and an incident response owner. The private hop from API Gateway to the origin uses HTTP. | Alert on readiness failures, elevated errors and latency, disk and memory pressure, missed backups and SMS import failures. Ensure logs exclude credentials and message contents. Enable origin TLS or explicitly review the private-hop boundary. |

The database support finding comes from the [PostgreSQL version policy](https://www.postgresql.org/support/versioning/). AWS documents the default HTTP behavior of [private integrations](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-private.html).

Local evidence — [AWS template](../../deploy/aws/stack.yaml), [installer](../../deploy/aws/install.sh), [Docker overlay](../../deploy/aws/compose.yml), [launcher](../../scripts/launch_aws.py), [backup utility](../../scripts/pg_backup.py), [recovery guide](../PHASE10_RECOVERY.md) and [AWS launch guide](../PHASE11_AWS.md).

## 6. Android and Google Play

**The existing signed files are local test builds.** Both contain `https://localhost:18443` and a private development CA. On a normal phone localhost refers to the phone itself. The temporary PC backend was removed after testing. Even if installation succeeds, these artifacts do not point to a permanent cloud API. The earlier Play Protect message cannot be diagnosed from the package signature alone.

**If your own phone is unavailable**, build against the verified staging URL and distribute through [Google Play internal testing](https://support.google.com/googleplay/android-developer/answer/9845334?hl=en) to a trusted tester with a dedicated Android device. Keep Play Protect enabled. Use synthetic transactions and a clean test inbox. Do not use a tester's personal banking inbox for routine QA. A device lab can help with installation and UI coverage. Verify that a chosen test setup actually supports the SMS path before counting it as evidence.

| Gate | Check |
| --- | --- |
| Final artifact | Sign a new AAB with the existing upload key and the verified API origin. Confirm no development CA or localhost URL remains. Verify the certificate, version code, native libraries and installed Play-generated APKs. Check independent upload-key recovery. |
| Target Android version | The inspected APK targets API 36. Repeat against the shipping build and recheck the applicable requirement at submission. [Google Play target API requirements](https://support.google.com/googleplay/android-developer/answer/11926878?hl=en). |
| Restricted SMS access | Submit the permissions declaration with evidence that SMS-based money management is a core feature. Show disclosure, denial, manual entry, opt-in, background import and revocation. Eligibility is subject to review. If declined, prepare a build without the restricted permissions. [SMS policy](https://support.google.com/googleplay/android-developer/answer/10208820?hl=en). |
| Public policy and deletion | Replace the draft's future store-listing reference with a working privacy contact. Confirm hosting, retention, deletion and backup handling. Verify both public URLs over an external network. Complete deletion in a browser after uninstalling the app. [User Data policy](https://support.google.com/googleplay/android-developer/answer/10144311?hl=en) and [deletion guidance](https://support.google.com/googleplay/android-developer/answer/13327111?hl=en). |
| Console declarations | Reconcile real SDK behavior, optional SMS collection and financial records with the [Data safety form](https://support.google.com/googleplay/android-developer/answer/10787469?hl=en). Complete the [Financial features declaration](https://support.google.com/googleplay/android-developer/answer/13849271?hl=en), app access instructions, content rating and accurate listing assets. |
| Testing eligibility | If this is a personal developer account created after 13 November 2023, check the closed-test requirement of at least 12 continuously opted-in testers for 14 days before applying for production access. Account type and eligibility were not verified. [Google Play testing requirements](https://support.google.com/googleplay/android-developer/answer/14151465?hl=en). |

### Physical-device acceptance checklist

Each item below remains open on the final release candidate. Record device, Android version, build number, API environment, actual result and redacted evidence.

1. **Install and update.** Install through the intended track, cold start, authenticate over mobile data, update and relaunch. Confirm configuration works without USB forwarding or a PC.
2. **Permission choices.** Decline SMS, use manual entry, opt in later and revoke during sync. Verify no pre-consent message or post-revocation upload reaches the service.
3. **Real Android delivery.** Deliver controlled test SMS with the app foregrounded, backgrounded, screen locked and after reboot. Capture provider and battery restrictions separately. Check notification privacy and duplicate suppression.
4. **Ledger correctness.** Verify income, expenses, refunds, transfers, withdrawals, duplicate alerts, unusual formats, missing references, OTPs and failed payments. Reconcile the month and all-time views independently.
5. **Recovery and isolation.** Interrupt connectivity, resume after a large backlog and force a token refresh. Sign out, switch to another account on the same phone and check old transactions, review items, notifications, consent and unlock state are absent.
6. **Deletion.** Delete a synthetic account in-app and a separate account from the website. Test stale sessions on another device, local cleanup and preservation of a second user's data.

## 7. Recommended implementation order

| Order | Deliverable | Can start without your phone? |
| --- | --- | --- |
| 1 | Save a reproducible source baseline. Add failing tests for the 36-row history case, identical manual purchases and completed payments with warning text. | Yes |
| 2 | Correct history, date boundaries, event identity, SMS filtering and backlog handling. Add corrections and align the store listing with the actual budget functionality. | Yes. Finish hardware validation later. |
| 3 | Harden local app locking and account recovery. Review SDKs, request limits and privacy text. Rehearse a supported PostgreSQL version and clean-host recovery. | Yes |
| 4 | Rebuild the private AWS package, deploy restricted staging with synthetic data, verify the public API and publish the privacy and deletion resources. | Yes, with authorized AWS access and budget. |
| 5 | Produce a public-origin signed candidate, exercise it through a test track and finish the physical-device checklist. | A trusted tester can supply the hardware. |
| 6 | Complete Play declarations, confirm operational monitoring and rollback, then make a staged rollout decision. | Requires the prior evidence and any applicable Play approvals. |

**Release acceptance** means the accounting cases reconcile, the final Android build works on real hardware, the deployed service and independent recovery have been tested, and the applicable Play approvals are complete. A passing automated suite alone does not close these items.

## 8. Audit trail

The audit used the working tree at Git HEAD `532a392` with local changes. The following are fingerprints of the inspected files. Keep the private backend archive out of public hosting.

| Item | SHA-256 |
| --- | --- |
| Private backend archive | `ad39602b5c3ac1163544d52ac9325d09089df57c90c3a2d094927e31ac02e200` |
| Amplify ZIP | `2174f47021c73abec9a11c426610d1f11e554ef6c201444d2421e298e584c675` |
| CloudFormation template | `e161994cff8f7ed93e96ac94b0a03e493e4bdb6f33773ec0fc340bf6382a3930` |
| Local APK | `13E688B56F83A97A312C3099AC4DA0005C0E5593FC23711001B7DD12622DA3C1` |
| Local AAB | `BA03C092138134E2BCB83678FD2E1113364D62BBA64193FB46C8CDD99D6535AC` |

The automated selection is documented in [Phase 10 verification](PHASE10_VERIFICATION.md) and [Phase 11 verification](PHASE11_VERIFICATION.md). The audit also ran the [disposable AWS origin rehearsal](../../scripts/verify_phase11.py), [Android artifact verification](../../scripts/verify_android_release.py) and local AWS package plan. The additional history, manual-entry and parser studies were one-off synthetic probes. They should become permanent regression tests.
