# Phase 10 verification

**27 December 2026 — 201 automated checks passed, zero failed, zero skipped.** Production image, HTTPS, encrypted restore and signed Android package checks also passed. Those integration drills are separate from the 201. Google Play deployment is still pending.

## Test boundary

Docker Desktop started successfully on the local Linux engine, version 28.4.0. All test databases were fresh Docker PostgreSQL 14 instances. The recovery drill used PostgreSQL 14.20, a private Compose network, memory-backed storage, a temporary CA, throwaway credentials and an ephemeral loopback HTTPS port. No application command targeted the existing database. No existing database was queried, migrated, backed up or restored. Its encryption status is unknown.

Both recovery runs removed their projects. Final Docker checks found no temporary regression containers, recovery containers or recovery volumes. Built test images remain available. No persistent API was started for these packages.

## Results

| Scope | Result |
| --- | --- |
| Python suite | 187 passed in 109.65 seconds with 48 warnings. Includes all 172 prior regression checks and 15 new backup tests. |
| Flutter | 14 passed. Dart analysis of lib and test reported no issues. |
| Docker | Both build contexts produced images with the pinned cryptography dependency. The Compose backend ran the production configuration and classifier. The root image also passed an offline dependency and policy smoke check. |
| HTTPS | Verified localhost certificate and TLS 1.3. Health, readiness, disabled training, hidden docs, no-store, anonymous rejection, privacy and deletion pages passed. |
| API and Dart | Two synthetic accounts rotated refresh tokens, rejected replay, classified payments and deduplicated repeats. Their respective totals were 350.25 and 149.75. Categories, corrections, feedback, budgets and logout passed. A third Dart client restored a session and counted one 75.25 Uber expense despite a replay. |
| Key management | A new six-file, current-user DPAPI vault was staged outside the repository. No deployment points to it. A separate temporary vault was initialized, checked and exported for each rehearsal. The API ran as UID 10001 without the owner password or backup key. PostgreSQL had no application keyring mount. |
| Backup integrity | A damaged archive, wrong archive key and wrong data key failed before database creation. Unit checks covered truncation, appended bytes, key reuse, unsafe Docker targets, oversize, concurrent key change, failed writes and overwrite prevention. |
| Recovery | Restored into a fresh database within the disposable PostgreSQL container. Encrypted row counts and ordered ciphertext digests matched for users, transactions, budgets and both feedback tables. Refresh records were absent. Reprovisioning, readiness, both new logins, their separate totals and budgets passed. Both old token types failed with a fresh JWT secret. |
| Signed Android release | APK and AAB matched the existing upload certificate. ZIP checks, local origin and public CA bytes, bundled privacy policy, matching native libraries across three ABIs, 64-bit ELF alignment and APK 16 KB ZIP alignment passed. APK target 36, package ID, app label, SMS components, permissions, disabled backup, disabled cleartext and non-debuggable status passed. |
| Hardware | ADB returned no devices. There was no physical-device or emulator run in this phase. |

## Problems encountered

- The first Docker build failed on a PyTorch download after a timeout and DNS failure. The two Dockerfiles now install encryption dependencies after the pinned CPU runtime layer. The successful builds reused the cached inference dependencies. A fully uncached build on another host is unverified.
- The initial sandbox run denied Windows hard-link creation. Archive publication now uses a same-directory, non-overwriting rename on Windows. All 15 unit tests and the final full restore drill passed.
- The AAB signature verified with the expected self-signed upload certificate. Jarsigner warned about certificate trust, timestamping and ZIP metadata. Flutter warned about future Kotlin Gradle plugin compatibility, and Java reported obsolete Java 8 settings. These are follow-up items before toolchain upgrades.

## Local outputs

These use `https://localhost:18443` and the existing local CA. They cannot reach a public service. The recovery test used its own TLS endpoint and the host Dart client.

| File under frontend/transact_ai_mobile/build/app/outputs | SHA-256 |
| --- | --- |
| bundle/release/transactai-local-https-phase10.aab | `BA03C092138134E2BCB83678FD2E1113364D62BBA64193FB46C8CDD99D6535AC` |
| flutter-apk/transactai-local-https-phase10.apk | `13E688B56F83A97A312C3099AC4DA0005C0E5593FC23711001B7DD12622DA3C1` |

## Repeat the checks

Use the project virtual environment, local Docker Desktop, PowerShell 7, Android SDK and Flutter with its locked packages. From the repository root set `PYTHON_DOTENV_DISABLED=1`, `PHASE2_DART` to the Dart executable and `PHASE2_DART_PACKAGES` to the mobile package configuration. For the test selection run the following commands.

```powershell
python -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase10_backup.py backend/tests/test_phase9_encryption.py backend/tests/test_phase8_privacy.py backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py backend/tests/test_phase5_merchants.py
python scripts/verify_phase10.py --build
Push-Location frontend\transact_ai_mobile
flutter test --no-pub
dart analyze lib test
Pop-Location
.\scripts\AndroidRelease.ps1 -Action BuildLocal -Offline -LocalLabel phase10
.\scripts\AndroidRelease.ps1 -Action BuildLocal -Offline -LocalLabel phase10 -Apk
$outputs = 'frontend\transact_ai_mobile\build\app\outputs'
python scripts/verify_android_release.py --origin https://localhost:18443 --local-ca "$env:LOCALAPPDATA\TransactAI\https\localhost-ca.crt" --bundle "$outputs\bundle\release\transactai-local-https-phase10.aab" --apk "$outputs\flutter-apk\transactai-local-https-phase10.apk" --build-tools "$env:ANDROID_HOME\build-tools\36.1.0"
```

## Remaining gates

Follow the [recovery guide](../PHASE10_RECOVERY.md) for independent key escrow, off-site backup scheduling, retention, deletion reconciliation and cross-machine recovery. The archive utility accepts custom dumps up to 128 MiB. Legacy migration remains a separate authorized operation. Follow the [Play release checklist and draft listing](../PHASE10_PLAY_RELEASE.md) for the public HTTPS origin, policy contact, financial and data disclosures, SMS review, hardware tests and public build. Nothing was published.
