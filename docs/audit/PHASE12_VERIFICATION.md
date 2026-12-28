# Phase 12 verification

## Decision

The five Phase 12 audit cases passed with synthetic data. The next step is an Android device run. The existing database, stored transactions and deployment artifacts were left unchanged. No database migration or public deployment was performed.

| Checks | Previous | New | Passed |
| --- | ---: | ---: | ---: |
| Python regression selection, including the live mobile probes | 198 | 6 | 204 |
| Flutter tests | 14 | 6 | 20 |
| **Total** | **212** | **12** | **224** |

The final run had no failures or skips. Python emitted 53 deprecation warnings in 115.20 seconds. Dart analysis of `lib` and `test` found no issues. The two Java inbox classes compiled with JDK 21 against Android API 36 and the Flutter embedding. These compilation and analysis checks are separate from the 224.

## Evidence by audit finding

| Finding | Change and verified result |
| --- | --- |
| Missing older transactions | The dashboard asks for periods across the whole account. **Load more transactions** uses a timestamp and UUID ordering with an owner-checked cursor. A failed page can be retried without dropping visible rows. The 36-payment test reached all original IDs even after an intervening insertion. A second account had no visible rows or months and could not reuse the cursor. |
| Wrong period totals | The month picker changes the history query and the Python Decimal summary together. October showed 5 expenses totaling ₹50, November showed 31 totaling ₹310 and all time showed ₹360. A separate December and January case tested opposite UTC offsets, salary, refunds and net cash flow. |
| Identical payments | A manual draft retains a random ID and the original local timestamp across retries and category corrections. **New entry** starts a separate draft. Retrying a ₹150 purchase kept spending at ₹150. Two intentional purchases totaled ₹300. A repeated correction moved only one to Dining and left one feedback record. Bank reference digests still identify repeated deliveries. |
| Valid SMS discarded | The three completed ₹150 alerts with a PIN warning, a due-date footer or an OTP safety reminder passed. The HTTP body test checked the reduced description, event ID and receipt time. Actual OTPs, failed, pending, negated and ambiguous examples were excluded. Unrecognized expense merchants stay pending for review. |
| Long offline backlog | An ascending scan uses receipt time and inbox row ID. It saves progress under the user and consent start, stops at a transient failure and checks permission and consent again before resuming. The latest 100-row feed is independent of the scan. Older pending items can be read by row ID. Preferences store identifiers and progress without storing message bodies. |

### Recovery rehearsal

The Flutter sync code sent synthetic projected messages to a live loopback API backed by Docker PostgreSQL 14.25. The test dropped the response **after payment 73 committed**. The saved checkpoint remained at row 72. Recreating the Flutter client and preferences from persisted test values and scanning again produced 151 classification requests, 150 unique transactions, **₹22,500** spent and five distinct pages of 30. The second account saw zero. The category predictor was fixed to Food so the test could measure delivery and accounting independently of model accuracy.

The Android query check compiled the production Java selection and ran it over an in-memory SQLite fixture representing Android's inbox. It verified the consent cutoff, future-date exclusion, tied timestamps, review lookup and OTP screening. This fixture only modeled the phone's SMS provider. Application database tests ran with the Docker PostgreSQL fixture, random credentials and keys, a loopback port, an identity check and temporary in-memory storage. The fixture removed the container and temporary storage. An independent Docker check found zero remaining containers with the test label.

## What remains unverified

- ADB listed no phone or emulator. Verify Android permission prompts, carrier delivery, provider timing, OS job rescheduling, process death, battery restrictions and notifications on Android. The automated restart recreated client state in a test process.
- No new APK, app bundle, production image or AWS release was published. Install an updated app against the matching API before testing these changes. The previous packages do not include Phase 12.
- This change does not automatically reconstruct previously merged purchases. The offline checkpoint covers automatic SMS import. Manual retry identity is retained while the draft is open.
- The server still reads the authenticated owner's encrypted history to apply date filters. Measure latency on larger accounts before sizing production infrastructure. See the [deployment audit](DEPLOYMENT_READINESS_2026-12-28.md) for the separate release work.

## Reproduce

Run the [Phase 10 regression selection](PHASE10_VERIFICATION.md) with the Phase 11 AWS tests and the two Phase 12 files below. Use Docker Desktop's Linux engine with PostgreSQL 14.25, the project Python environment, a resolved Flutter SDK and a JDK on PATH. Set `PHASE2_DART` to the SDK’s `dart.exe` and `PHASE2_DART_PACKAGES` to the absolute path of `frontend/transact_ai_mobile/.dart_tool/package_config.json`. The Flutter integration probe is launched by pytest against a new loopback server.

```powershell
.venv\Scripts\python.exe -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase12_mobile.py backend/tests/test_phase12_history.py backend/tests/test_phase11_aws.py backend/tests/test_phase10_backup.py backend/tests/test_phase9_encryption.py backend/tests/test_phase8_privacy.py backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py backend/tests/test_phase5_merchants.py
Push-Location frontend\transact_ai_mobile
flutter test --no-pub --reporter expanded
dart analyze lib test
Pop-Location
```

[History and duplicate tests](../../backend/tests/test_phase12_history.py) · [Native query and live API tests](../../backend/tests/test_phase12_mobile.py) · [Flutter checks](../../frontend/transact_ai_mobile/test/phase12_test.dart) · [PostgreSQL recovery probe](../../frontend/transact_ai_mobile/test/probes/phase12_postgres.dart)
