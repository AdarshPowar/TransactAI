# Phase 6 verification

**Passed** — Docker Desktop, the original Android 14 emulator, all 157 regression checks and a clean Flutter release build. The bundle uses a disposable signing identity and an isolated hostname. It is only for verification.

## Docker Desktop and PostgreSQL

Docker Desktop was stopped and the Windows Linux-engine named pipe was missing. Starting Docker Desktop restored the Windows CLI connection. The engine reported version 28.4.0 and had the `postgres:14` image locally. Docker automatically resumed previously configured containers, including the existing TransactAI services. The verification commands did not open a connection to the existing database, run project Compose, change database configuration or operate on any existing PostgreSQL volume.

The [regression run](phase6-regression14.txt) collected and passed all 157 checks in 216.72 seconds. There were zero skips, zero failures and 38 warnings. The standard Windows CLI and loopback port forwarding worked throughout. The test fixture checked the temporary database identity and PostgreSQL version 14.20, ran migrations against disposable storage and removed its own container. No Phase 5 WSL relay was needed. The passing tests include the Dart HTTP client, two-user isolation, refresh-token rotation and rejection of reused tokens, ledger accuracy, duplicate prevention, merchant categories, migrations and deployment checks.

## Android emulator

The existing `TransactAI_Phase3_API34` device crashed in Android's system process because both the roles XML and Android's reserve copy were corrupt. A read-only run reproduced the crash and demonstrated the repair. On the original AVD, the repair checked that the same files were still corrupt, saved both under their original names with the `.phase6bak` suffix and let Android regenerate them. Both replacements had valid XML headers. Android role assignments were rebuilt from defaults. The original user-data disk was retained.

A second boot without snapshots returned `sys.boot_completed=1` on Android 14, with the default messaging role assigned to Google Messages, the existing TransactAI installation present, ADB running under its normal shell user and no system-process or roles-file crash. The emulator was shut down after the check. The test did not replace the installed app or run a new SMS scenario.

To run this AVD with the same low-disk options, use PowerShell.

```powershell
& "$HOME\AppData\Local\Android\Sdk\emulator\emulator.exe" -avd TransactAI_Phase3_API34 -no-snapshot -no-snapstorage -feature -QuickbootFileBacked
```

## Flutter build environment

The project now has a full Flutter 3.44.0 SDK under `%USERPROFILE%\develop\flutter-3.44.0` with Dart 3.12.0. The checkout matched the official Windows release manifest revision `559ffa3f75e7402d65a8def9c28389a9b2e6fe42`. The build used JDK 21, Android SDK 36 and Gradle 8.14. The wrapper uses the smaller binary distribution and checks its published SHA-256. Gradle now uses a 2 GB heap, two workers and in-process Kotlin compilation to limit peak memory usage. The app manifest declares the biometric permission once.

Flutter initially tried to create Windows desktop plugin symlinks. Setting `FLUTTER_WINDOWS=false` for the Android build process resolved that issue without changing Windows Developer Mode. Flutter resolved dependencies against the existing lockfile. Windows desktop support was outside this check.

## Clean release verification

The first Gradle attempt exhausted disk space while merging native libraries. Reversible Windows NTFS compression was applied to the Android 14 SDK system image, NDK executable files and DLLs, the new Flutter SDK cache and the largest installed PyTorch DLLs and libraries in `backend/.venv`. The system image and selected PyTorch files matched their pre-compression hashes. No training data, model weights, database files or Docker volumes were removed.

A clean retry produced an AAB. Flutter's post-build validation then reported missing debug symbols because the Android SDK lacked `apkanalyzer`. The Google command-line tools archive was checked against the Android SDK repository metadata and installed as revision 24.0. Running the analyzer directly confirmed both symbol files for each of the three architectures.

The final run started with `flutter clean` and `flutter pub get --enforce-lockfile`. The full production-mode compilation and bundle task completed successfully in 454.1 seconds. The [build and certificate log](phase6-release.txt) records the compiled output. The Gradle output was renamed to `transactai-phase6-verification-only.aab` in `frontend/transact_ai_mobile/build/app/outputs/bundle/release/` to distinguish it from a store upload. It is a generated file and a future clean will remove it.

| Verification | Result |
| --- | --- |
| Signed bundle | 54,182,282 bytes, 51.7 MiB. Jarsigner verified the signature. The signer's SHA-256 matched the temporary key's exported certificate. |
| Bundle SHA-256 | `DF469F768D8C06966188A1FC76BF49464AFF93B546D454AD39D2C6B019290DC5` |
| Native code | ARMv7, ARM64 and x86-64 all contained the Flutter engine and compiled app code. Android SDK Analyzer recognized the six separate native symbol files. |
| Contents | ZIP integrity passed. Flutter assets, Android bytecode and both SMS classes were present. No private key files or debug Dart kernel were packaged. |
| Android release manifest | `com.transactai.app`, debugging disabled, cleartext disabled, protected SMS receiver and job service, required SMS and network permissions present. |

**Release limits.** All temporary private keys were removed. Jarsigner warned that the test certificate was self-signed, short-lived and lacked a trusted chain and timestamp. The app points to `https://phase6.invalid` for isolation. No owner upload key, live endpoint, store upload or physical device test was used. The original emulator's installed app was preserved. The release bundle itself was inspected, without replacing the installed debug app. Build warnings included the future built-in Kotlin migration, deprecated APIs and Java 8 source and target settings. The 157 passing tests reported 38 warnings.

## Local reproduction

These PowerShell settings match the Android-only environment on this machine. Run from the repository root. For a distributable build, configure the registered upload key and the intended HTTPS API origin as described in the [deployment guide](../PHASE4_DEPLOYMENT.md). The verification key was temporary and is unavailable for future signing.

```powershell
$env:FLUTTER_ROOT = "$HOME\develop\flutter-3.44.0"
$env:ANDROID_HOME = "$HOME\AppData\Local\Android\Sdk"
$env:JAVA_HOME = "$HOME\.jdks\openjdk-21"
$env:Path = "$env:FLUTTER_ROOT\bin;$env:JAVA_HOME\bin;$env:ANDROID_HOME\platform-tools;$env:Path"
$env:FLUTTER_WINDOWS = "false"
$env:PHASE2_DART = "$env:FLUTTER_ROOT\bin\cache\dart-sdk\bin\dart.exe"
Push-Location frontend\transact_ai_mobile
flutter.bat clean
flutter.bat pub get --enforce-lockfile
Pop-Location
docker desktop status
docker version --format '{{.Server.Version}}'
.venv\Scripts\python.exe -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py backend/tests/test_phase5_merchants.py -v --tb=short
```

The release verification ran `flutter.bat build appbundle --release --no-pub --dart-define=API_BASE_URL=https://phase6.invalid` with the four upload settings supplied for that process. The reserved test hostname prevents this test bundle from addressing a live backend. For normal release signing, use the actual upload certificate and service URL.
