# TransactAI deployment guide

For encrypted installations, follow the [key custody and restore guide](PHASE10_RECOVERY.md) before startup. The current API image installs both `requirements-runtime.txt` and `requirements-crypto.txt`.

## Verify before deploying

Run these commands from the repository root with Docker Compose v2, the Docker engine and Python with httpx. The verification script creates a random project, uses PostgreSQL 14 in temporary memory-backed storage, sends synthetic transactions and removes its own stack. It accepts no external database address. The development tests require the project's Python test environment and a resolved Flutter package configuration for the Dart integration check.

```powershell
python scripts/verify_phase4.py
python -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase4_deployment.py
```

The [verification report](audit/PHASE4_VERIFICATION.md) describes the tested configuration and release limits.

## Bring up a new, dedicated installation

The default project is `transactai-production`. It uses a persistent project-scoped volume. Keep this project separate from existing installations. The commands in this section initialize a real deployment, so use the verification script above for a test run.

1. Provide Docker Compose with secret files named `db_owner`, `db_api`, `jwt` and `data_keys`. The optional admin profile also uses `pgadmin`. Mount each file only into the services that need it. See [Docker's Compose secrets guide](https://docs.docker.com/compose/how-tos/use-secrets/).
2. For a new installation, `python scripts/init_secrets.py` generates separate random values under `.secrets/` and preserves existing files. The parent directory must be private. Restrict its Windows ACL to the deployment account or use mode 0700 on Linux. Keep an encrypted backup in your secret manager. For a different location set `TRANSACTAI_SECRETS_DIR` in the shell for both Python and Compose. The script reads the shell environment directly.
3. Configure the public HTTPS endpoint and any browser origins at your reverse proxy. Set `ALLOWED_ORIGINS` to explicit comma-separated origins if browser access is required. The backend binds to 127.0.0.1 on port 8000 by default. PostgreSQL has no published host port. The pgAdmin profile is off by default.
4. Build the API once and start its dependencies. The image targets Linux x86-64, Python 3.12 and CPU inference. The trained classifier files must be present under `backend/models/classifier` when you build.

```powershell
docker compose config --quiet
docker compose build backend
docker compose up --no-build -d --wait backend
docker compose ps --all
docker compose logs migrate
Invoke-RestMethod http://127.0.0.1:8000/ready
```

Compose waits for PostgreSQL to be healthy and the migration job to finish successfully before the API starts. See [Compose startup ordering](https://docs.docker.com/compose/how-tos/startup-order/). The migration container exits after success. The API runs as UID 10001 on a read-only filesystem and has a separate PostgreSQL login without schema creation privileges. No development environment file, local database, training data, Android signing material or owner password goes into the API image.

The image includes the rule engine, tokenizer and DistilBERT weights. It omits training dependencies, automatic retraining and the optional sentence-embedding assets. Low-confidence cases can require manual review. Feedback remains available for a separate training workflow. Change model files by rebuilding the image.

## Migrations and recovery

The migration job uses `python -m api.migrate`. It serializes upgrades with a PostgreSQL advisory lock. Only an empty public schema gets [000_initial.sql](../backend/migrations/000_initial.sql), which contains no sample rows. The job applies 001 for ownership and refresh tokens, then 002 for deduplication, ledger direction and feedback links. Each version has its own transaction. A retry rechecks the version history and constraints. The API never creates PostgreSQL tables.

Before upgrading a populated installation, back it up, verify restoration on a separate host, and rehearse the migration on an isolated copy. For a previous deployment, verify the actual schema matches the audited baseline or recorded versions and provision the matching owner credentials. Do not point a newly generated secret directory at an existing cluster. A changed secret file does not change a stored PostgreSQL password. Rotate previously exposed credentials separately. Rotating the JWT secret invalidates signed sessions.

If migration fails, inspect the migration logs and schema history before retrying. A committed earlier version may already be present. Never force the down scripts on a populated ledger. Recover from the tested backup if a rollback would discard data. Keep the persistent volume when stopping the production project.

| Endpoint | Meaning |
| --- | --- |
| `/health`, `/health/live` | Process is serving HTTP |
| `/ready`, `/api/health` | Database responds, expected schema and uniqueness checks pass, and the classifier and tokenizer are loaded |

A failed readiness check returns HTTP 503. An invalid production configuration or missing classifier also prevents successful startup. Use readiness for traffic routing. Liveness alone does not validate a deployment.

## Android upload signing

Install the full Flutter and Android toolchains. Use the application's registered upload key for an existing Play listing. Keep its private keystore outside the project. See [Flutter's signing instructions](https://docs.flutter.dev/deployment/android#sign-the-app) and [Android app signing](https://developer.android.com/studio/publish/app-signing).

Use one complete configuration source. In local builds copy [key.properties.example](../frontend/transact_ai_mobile/android/key.properties.example) to the ignored `android/key.properties` and fill it in privately. The store path is absolute or relative to the Android project root. In CI configure these four masked variables. If any is supplied, the script expects all four and ignores the properties file.

- `ANDROID_UPLOAD_STORE_FILE`
- `ANDROID_UPLOAD_STORE_PASSWORD`
- `ANDROID_UPLOAD_KEY_ALIAS`
- `ANDROID_UPLOAD_KEY_PASSWORD`

From `frontend/transact_ai_mobile`, use the approved HTTPS API origin.

```powershell
flutter pub get
flutter build appbundle --release --dart-define=API_BASE_URL=https://api.example.com
jarsigner -verify build/app/outputs/bundle/release/app-release.aab
keytool -printcert -jarfile build/app/outputs/bundle/release/app-release.aab
```

Replace the example origin before building. Compare the certificate fingerprint with the registered upload certificate. The signing script checks the private key, alias, certificate validity and common debug credentials. The release manifest disables cleartext requests. Debug builds can continue using the emulator configuration. Test the signed app on a physical Android device before rollout and complete the required SMS permission review.
