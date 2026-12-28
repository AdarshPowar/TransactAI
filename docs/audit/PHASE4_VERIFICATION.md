# Phase 4 deployment verification

The deployment configuration passed isolated backend and signing checks on 22 December 2026. No public deployment, production signing or change to an existing PostgreSQL database was performed.

## Results

| Check | Outcome |
| --- | --- |
| [PostgreSQL regression suite](phase4-regression14.txt) | 134 passed, zero skipped, zero failed, 38 warnings. The passing IDs include all 111 original checks, 12 Phase 3 additions and 11 new deployment checks. |
| [Docker Compose stack](phase4-docker14.txt) | PostgreSQL 14.20, migration job, non-root API, model loading and health checks passed. |
| [Runtime configuration](phase4-secrets.txt) | Both Docker entry points built. The root image rejected seven invalid production configurations and accepted separate valid secrets. Repeated secret initialization preserved four distinct temporary values. |
| [Android signing](phase4-android-signing.txt) | A temporary Android application using the project's signing script and release overlays built a verified APK and AAB. Gradle rejected incomplete credentials and a debug key alias. |

## What the verification exercised

- The Docker API used a real CPU DistilBERT classifier and rule engine. Two synthetic accounts each signed up, rotated a refresh token, received HTTP 401 for the old token, classified a payment, retried it without double counting, submitted manual corrections and feedback, set a budget, and signed out. Both accounts used the same bank reference. Each summary returned only that account's amount.
- The API user lacked superuser and schema creation privileges. This exposed an old import-time budget table creation attempt during the first startup. The fix limits that code to SQLite. PostgreSQL schema changes now run through the migration job.
- New database initialization produced zero sample transactions. The migration tests separately covered a synthetic legacy schema, repeat upgrades, rejection of a partial schema, and loss of a required uniqueness constraint. Repeating the Compose migration after both users had saved transactions preserved both rows.
- During a simulated schema outage on the disposable instance, readiness returned 503 and liveness stayed at 200. Restoring the migration table restored readiness to 200. Missing model readiness was also tested.
- The backend ran as UID 10001 with a read-only application directory. Its mounted secrets were limited to its PostgreSQL login and JWT key. The image contained neither the development environment files nor the training dataset. The image omits optional sentence-embedding assets and does not expose model retraining. These tests establish model integration on synthetic examples, not accuracy across banks.
- The Android check used Gradle 8.14, Android Gradle Plugin 8.11.1, Java 21 and a disposable signing certificate. The APK and bundle certificates matched. The merged release manifest disallowed cleartext traffic. The temporary app was a signing fixture, not a release of the complete Flutter application.

## Remaining release work

No full Flutter CLI, project upload key configuration or upload environment credentials were available. Build the complete Flutter bundle with the owner's registered upload key, verify its fingerprint and run handset checks against the intended HTTPS host. A live TLS endpoint, deployment-specific secrets, production backup restoration and store review are outside this isolated run. Historical credentials from older Compose configurations should be rotated separately before reuse.

## Reproduction and cleanup

See the [deployment guide](../PHASE4_DEPLOYMENT.md) and [isolated Docker check](../../scripts/verify_phase4.py). The regression command from the repository root used a configured Dart executable and the resolved Flutter packages.

```powershell
python -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py -v --tb=short
```

Every database used a separate Docker PostgreSQL 14 instance or database in its test cluster. No host database storage was mounted. The disposable Compose services, two temporary image tags, signing keystore and test credentials were removed. Docker reported zero remaining verification containers and zero volumes for the temporary project.
