# Phase 7 local HTTPS and Android signing

The owner selected local HTTPS until a public host is available. The Android application ID is `com.transactai.app`. This run did not publish an app or contact a public TransactAI API.

## Results on 23 December 2026

| Check | Observed result |
| --- | --- |
| First Docker verification | Passed on disposable PostgreSQL 14.20 with temporary storage. The stack and its volumes were removed. |
| HTTPS through Caddy | TLS 1.3 with verified localhost hostname and root, readiness, model loading, liveness, cache prevention, hidden API documentation, disabled retraining and anonymous rejection all passed. |
| Synthetic API accounts | Both accounts rotated refresh tokens and rejected reuse. Their separate totals, duplicate handling, private categories, feedback, budgets and logout passed. |
| Dart HTTP client | A third synthetic account signed up, restored its session, classified a 75.25 Uber transaction as transport, ignored a replay, reported a single transaction and logged out. This ran on the host. |
| Persistent local stack | [Initial startup](phase7-first-start.txt) passed. Migration exited successfully. A read-only check on the verified new volume returned PostgreSQL 14.20, zero users and zero transactions. No existing database was queried or migrated. |
| Additional TLS checks | A standalone loopback test with a temporary certificate passed after adding the negative checks. The Dart client accepted the intended root and rejected an empty trust store, a different root, a cleartext origin and a non-local origin. |
| Android signing | [Bundle verification](phase7-arm64-bundle.txt) and [APK verification](phase7-apk-signature.txt) passed with the same upload certificate. Repeating initialization kept the original key. Public build validation rejected loopback, cleartext, invalid test domains and embedded credentials. |
| Static and package checks | Dart analysis passed for the three Phase 7 files. Both ZIPs passed integrity checks. The ARM64 Flutter engine and app binaries matched across both files. The compiled code contained the exact loopback URL and local CA. The old Render URL was absent. The APK passed ZIP alignment, disabled cleartext, included network and SMS permissions and contained BankingSmsReceiver and BankingSmsJob. |
| Physical device | ADB and Windows device checks found no phone. Installation, real SMS delivery, notifications and background processing on hardware remain unverified. |

**Docker availability.** The new API was temporarily stopped during Android compilation to save memory. Later both local Docker API connections returned HTTP 500 even though Desktop reported running. The repeat verification stopped before creating another project. A final connection to the gateway timed out. The local stack is currently unavailable. A Docker Desktop restart could interrupt existing containers, including PostgreSQL, so it awaits owner approval. The earlier two-user checks passed before this failure. The full Phase 6 regression suite was not rerun here.

## Local Android artifacts

The application version is 1.0.0+1. Use an ARM64 phone. Only the arm64-v8a directory contains the Flutter engine and compiled app. Other library directories contain plugin helpers alone.

| Output under frontend/transact_ai_mobile/build/app/outputs | SHA-256 |
| --- | --- |
| bundle/release/transactai-local-https-arm64.aab | `07AD68EA032A202001F02121CB0410FA33A2AE21052BC5F7ADFFA16E82C94866` |
| flutter-apk/transactai-local-https-arm64.apk | `2ADD9CE437BF868EF32368A123D026E43EC8060EBF5A2DA40D810B4BA8D75FBD` |

The first full build ran out of memory in two parallel Dart snapshot generators. The ARM64 retry used two JVM processors and serial garbage collection. Gradle completed in 1,224.7 seconds. Jarsigner verified the bundle and warned about the self-signed certificate, missing public trust chain, absent timestamp and unprotected ZIP file attributes. The Flutter build also warned about future Kotlin plugin compatibility.

To limit disk usage, Android Bundletool 1.18.1 generated the test APK from that verified bundle. Android SDK apksigner replaced the intermediate debug signature with the dedicated upload signature. The final APK has exactly one signer, CN=TransactAI Upload, with v2 and v3 signatures. The intermediate APK was removed. The direct Flutter APK command below is available for future builds.

Windows expanded its paging file during compilation. Free disk space briefly dropped below 100 MB. Reversible NTFS compression was used on generated Flutter and Gradle files, Android SDK and NDK binaries, emulator program files and Python packages in the project virtual environments. The extra compression job was stopped when free space recovered to 6.93 GiB. No Docker data or virtual devices were deleted. Free more disk space before another multi-architecture build.

## Local installation

The [startup script](../../scripts/local_https.py) uses the [HTTPS overlay](../../docker-compose.https.yml) and [Caddy configuration](../../deploy/Caddyfile). It pins the project name, ignores the repository environment file and checks for a local Docker engine, private database storage and a loopback listener before starting services. Migration runs against the new project's PostgreSQL 14 service. The API and PostgreSQL have no published ports. Only the gateway publishes a port, on 127.0.0.1.

| Item | Value |
| --- | --- |
| Readiness | https://localhost:18443/ready |
| Docker project | transactai-https-local |
| New PostgreSQL volume | transactai-https-local_postgres_data |
| Caddy storage | transactai-https-local_caddy_data |
| Local public root | %LOCALAPPDATA%\TransactAI\https\localhost-ca.crt |
| Service credentials | %LOCALAPPDATA%\TransactAI\https\secrets |

The local root is scoped to the client. Ordinary browsers can warn about the certificate because system trust was left unchanged. Keep the Caddy volume and service credentials private. The script rejects an unexpected change of the root certificate. The local signed application would need rebuilding after an intentional root rotation.

From the repository root in PowerShell 7 with Docker Desktop running, Python dependencies installed in .venv, Flutter 3.44.0 and JDK 21 on PATH, and the Android SDK configured, use the commands below. The first startup on another PC requires the build flag. Ordinary restarts use the existing image.

```powershell
.venv\Scripts\python.exe scripts\local_https.py start --build
.venv\Scripts\python.exe scripts\local_https.py start
```

Check an already running installation with the Flutter client's trust rules and a read-only readiness request. The probe refuses synthetic signups on the persistent port.

```powershell
dart frontend\transact_ai_mobile\test\probes\phase7_https.dart https://localhost:18443 "$env:LOCALAPPDATA\TransactAI\https\localhost-ca.crt" --tls-only
```

To repeat the tests, resolve the locked Flutter packages first. Verification creates a different randomly named Compose project, temporary secrets and an in-memory PostgreSQL data directory. Its cleanup removes only that temporary project and its volumes.

```powershell
$env:FLUTTER_WINDOWS = 'false'
Push-Location frontend\transact_ai_mobile
flutter pub get --enforce-lockfile
Pop-Location
.venv\Scripts\python.exe scripts\local_https.py verify
```

## Signing and key custody

The [signing script](../../scripts/AndroidRelease.ps1) created a dedicated RSA 4096 upload key with alias transactai-upload. The directory %LOCALAPPDATA%\TransactAI\signing is restricted to the current Windows account. The PKCS#12 file and its DPAPI-protected password remain there. Only upload-certificate.pem is public. The certificate SHA-256 is `53B710FC49D3ECD6F52833E22946BA7225C34C2D5FAF3B46D379EFF94D66B46C`.

Use the same Windows account. Initialize checks the existing key on later runs. Keep the key for future updates. Make an independent encrypted backup on private offline storage before publishing. The Backup action asks for a separate destination password. Replace the example drive with the actual backup location and keep that password separately. Do not send the private key, DPAPI file or passwords in chat.

```powershell
.\scripts\AndroidRelease.ps1 -Action Initialize
.\scripts\AndroidRelease.ps1 -Action Backup -BackupFile 'E:\TransactAI-upload-backup.p12'
```

## Local Android verification

BuildLocal supplies the loopback HTTPS origin and the public local root. The local TLS client validates the certificate and hostname without changing the phone's system trust settings. The APK is for installation. The local AAB is for signing verification. Keep both out of the Play production track. Flutter clean removes generated packages. The optional ARM64 flag limits concurrent Dart snapshot work. Omit it on a machine with enough memory to test other architectures.

```powershell
$env:JAVA_TOOL_OPTIONS = '-XX:ActiveProcessorCount=2 -XX:+UseSerialGC'
.\scripts\AndroidRelease.ps1 -Action BuildLocal -Arm64Only
.\scripts\AndroidRelease.ps1 -Action BuildLocal -Arm64Only -Apk
adb devices -l
```

For a connected, authorized test phone, select its serial. Use a clean test device or profile. If the package is already installed, check its signer and data before changing anything. Confirm the ABI list includes arm64-v8a before installing.

```powershell
$serial = Read-Host 'Android device serial'
adb -s $serial reverse tcp:18443 tcp:18443
adb -s $serial shell getprop ro.product.cpu.abilist
adb -s $serial install frontend\transact_ai_mobile\build\app\outputs\flutter-apk\transactai-local-https-arm64.apk
```

Open TransactAI with USB connected. Use synthetic accounts and test messages. Check two accounts, refresh and logout, then SMS delivery in foreground and background, duplicate prevention, and dashboard totals. Remove the port mapping afterward with `adb -s $serial reverse --remove tcp:18443`. The local app needs that mapping on each connected device.

## Public rollout

Choose a host, DNS name and a dedicated database deployment before enabling public ingress. Configure a publicly trusted certificate and verify readiness, isolation and token rotation on that deployment. Build the public bundle with `-Action Build -ApiOrigin` and the confirmed HTTPS origin. That action omits the local CA. Verify the signer and complete Play enrollment with the owner. No independent key backup, Play enrollment or upload was performed here.
