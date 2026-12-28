# Phase 9 database encryption

Local implementation and verification · 24 December 2026

## Results

[Selected test output](phase9-verification.txt) includes the PostgreSQL version, all twelve isolation cases, all seven encryption cases, test totals and Dart analysis.

| Verification | Outcome |
| --- | --- |
| Original PostgreSQL-backed regression selection | 165 passed, including all 12 isolation tests, failed-write recovery, two-account mobile HTTP, token rotation and account deletion |
| Original Flutter tests | 14 passed with simulated permissions, synthetic alerts, mocked storage and HTTP |
| New Phase 9 checks | 7 passed |
| Combined | **186 passed, 0 failed, 0 skipped** |
| Backend run | 172 passed in 184.15 seconds. The 48 warnings were related to dependency deprecations. |
| Static analysis | `dart analyze lib test` found no issues |
| Additional checks | Temporary key creation, non-overwrite, rotation staging and current-only export passed. Compose config exposed the data keyring only to the migrator and API. |
| Cleanup | Removal of the final temporary container was independently verified. A separate Linux Docker check found zero labeled test containers remaining. |

The seven encryption tests cover missing and malformed key files, randomized authenticated ciphertext and row binding, database content and lookup isolation, duplicate signup and financial filters, tamper handling, legacy conversion with key rotation and retirement, and atomic rollback after a forced rotation failure. They use the real cryptography library. Authentication and ledger fixtures use synthetic accounts. Classification-dependent tests use the existing controlled model fixtures.

## What is protected

The backend seals one JSON payload per record before issuing SQL. Each write uses AES-256-GCM, a fresh random 96-bit nonce and authenticated metadata. The authenticated context includes the table, UUID and the applicable owner, related transaction, version and lookup information. An altered payload or an ownership swap fails verification. Private field access in the API returns a generic error on authentication failure. The server still handles cleartext for authorized requests.

| Storage | Encrypted values | Visible to the database |
| --- | --- | --- |
| Users | Name, email, phone, gender | UUID, creation time, keyed lookup tags, Argon2id password hash |
| Transactions | Amount, direction, transaction time, category, sender and receiver details, source, confidence, event digest and historical message fields | Record and owner IDs, insertion time, owner-specific event tag |
| Feedback, including the legacy writer | Category selections, amount and merchant where applicable, scores and historical text | IDs, ownership, transaction links and insertion time |
| Budgets | Amount and category | IDs, owner, year and month, creation time, scoped category tag |
| Refresh sessions | Existing one-way Argon2id token verifiers remain in place | Session ID, owner, active status, expiry and creation time |

The current app continues to minimize messages on the device. The API stores a placeholder and no cleaned copy on new ledger and feedback writes. Legacy text present during an approved conversion is preserved inside the encrypted payload. A migration cannot retract earlier exports, WAL, snapshots or backups.

HMAC-SHA-256 lookup tags use a key independent of the AES key. Email and phone have separate lookup domains. Event tags include the account, and budget tags include the account and period. Equality and record counts can still be inferred within the applicable scope. Receipt time is encrypted, although the database insertion time may approximate it.

PostgreSQL restricts reads to the requested account before decryption. The backend filters, sorts and aggregates decrypted values with Python Decimal arithmetic. Large accounts may require more application memory and CPU. Load-test realistic histories before rollout.

## Key custody

- Supply a versioned file using the absolute path in `TRANSACTAI_KEYRING_FILE`. Docker Compose mounts `/run/secrets/data_keys` only into the API and migration services. PostgreSQL, pgAdmin and the mobile app receive no encryption keys. Only the file path goes into configuration. Use `TRANSACTAI_KEYRING_PATH` for an externally provisioned file or the `data_keys` file in `TRANSACTAI_SECRETS_DIR`.
- The isolated run used fresh temporary keys. No production key was issued, printed or added to source control. For production, keep the secret outside the repository, in a managed secret store or encrypted host storage, with an independent protected recovery copy. A mounted file is the application interface. A cloud KMS or HSM has not been provisioned.
- The generator uses OS randomness and exclusive creation. Never replace a missing key by rerunning setup for an encrypted database. Restore the matching keyring. Restrict the host directory before generating a key. On Windows restrict the parent ACL to the service identity and authorized administrators. On Linux use a private directory, and ensure that the secret mount is readable by the container UID 10001 only as needed. Local Compose uses file mounts. Its source files require separate protection.
- On new installations `scripts/init_secrets.py` creates separate database, JWT and encryption secrets. It stops when other secrets exist but the keyring is absent. A legacy deployment needs deliberate key provisioning before the one-time conversion. The backend fails readiness if the active version, encryption key or lookup key does not match the database check record.
- A private keyring is required even for development. Do not pass keys as CLI arguments, store keys with database backups, put them in Flutter assets or reuse JWT signing material. Keyring files are cached for the life of the process. Restart the API after changing the mounted file.

## Conversion and rotation runbook

These are operator procedures for a separately approved deployment. No existing database was migrated or rotated during Phase 9.

1. Confirm the destination, free space, maintenance window and database owner access. Prove restoration of a recent backup in isolation. Save its matching keys separately. Stop API and job writers during conversion or rotation. The operation takes exclusive locks and may require space for table rewrites and WAL.
2. For an unencrypted legacy installation only, generate a new file at a protected destination with `python -m backend.api.keyring init <new-file>` from the repository root. Supply it to the migration service. For a normal fresh install the standard startup migration creates the encrypted schema.
3. The one-time legacy conversion is `python -m api.migrate --encrypt-existing` in the migration container. The default deployment command refuses implicit conversion of an existing legacy schema. Do not execute the SQL fragment on its own. The Python migrator loads and seals legacy rows in batches, verifies the values, drops cleartext fields, rewrites the tables and commits the key check and schema version. A duplicate normalized phone or another failure rolls the encryption step back.
4. To rotate an encrypted deployment, run `python -m backend.api.keyring stage-rotation <staged-file> --source <current-file>` on the secured host. Mount the staged file into the maintenance job and run `python -m api.migrate --rotate`. Both encryption and lookup keys change. The transaction authenticates each old row, seals it again and rebuilds its lookup tags. An active-version constraint rejects old writers. Keep the pre-rotation recovery key while its backups are retained.
5. After a successful rotation, use `python -m backend.api.keyring current-only <release-file> --source <staged-file>`. Mount the release file for the API and normal migration service, then restart and verify readiness, login, duplicate detection, totals, two-user isolation and deletion. Retire staging copies according to the key custody policy. If a rotation fails before commit, restore the original mount and verify the previous state. After commit, rollback requires a matching database and key backup.

## Verification boundary

The tests used temporary keys, synthetic records and Docker Desktop’s PostgreSQL 14.20 image. Docker Desktop's Windows control path became unresponsive after the system drive filled up. The first run found an obsolete plaintext rollback fixture and a container cleanup timeout. The rollback test now forces a real database constraint violation independently of the encrypted category. The timed-out test container was identified by ID, name, label and temporary mount and removed separately.

With the owner's approval, the pip HTTP cache cleanup reclaimed 19.71 GiB. Locally built wheels and installed dependencies were preserved. Disposable Gradle intermediates were cleared. APKs, signed bundles, signing material, existing databases and their volumes were left alone. The Docker Desktop restart request timed out. The Windows Docker version check still timed out after testing. No factory reset or forced WSL shutdown was performed.

An initial WSL relay attempt used the wrong process namespace. Its disposable container was removed and the container identity mapping was corrected before retrying. The final run used Docker Desktop's Linux CLI and a temporary WSL relay bound to Windows loopback. The PostgreSQL container used a temporary filesystem, no host data mounts, no published database port and no external networking. The fixture checked server version, randomly generated identity and per-test connection destinations. The API ran on the host. The production Compose configuration and temporary key tooling were checked separately. No production image rollout, public endpoint change or change to a previous database was performed.

## Repeating the checks

Use a functioning local Docker engine with the project virtual environment and a resolved Flutter package configuration. Set `PYTHON_DOTENV_DISABLED=1`, `PHASE2_DART` to the Dart executable and `PHASE2_DART_PACKAGES` to the mobile package configuration. The normal pytest fixture creates a new instance and checks its identity. The WSL transport used for local recovery was temporary and did not replace the normal fixture.

From the repository root, use the following selection with a healthy Docker CLI.

```text
python -m pytest --phase2-postgres --postgres-major 14 backend/tests/test_phase9_encryption.py backend/tests/test_phase8_privacy.py backend/tests/test_phase3_amounts.py backend/tests/test_phase3_ledger.py backend/tests/test_classify_field_parsing.py backend/tests/test_feedback_cleanup.py backend/tests/test_phase2_migrations.py backend/tests/test_phase2_mobile.py backend/tests/test_auth.py::TestRefreshTokenRotation test_isolation.py backend/tests/test_phase3_cleanup.py backend/tests/test_phase4_deployment.py backend/tests/test_phase5_merchants.py
```

From `frontend/transact_ai_mobile`, run `flutter test --no-pub` and `dart analyze lib test`. Review the actual pass and skip counts. No new mobile release was packaged.

## Outstanding deployment work

The existing deployment is unchanged. Resolve the Windows Docker control issue before relying on the normal Compose workflow on this machine. Build and validate the updated API image in staging, provision the production keyring, verify backup recovery and explicitly schedule the legacy conversion. Review the public privacy policy against the actual hosting and retention settings before publication.

The storage design follows the [cryptography authenticated encryption API](https://cryptography.io/en/latest/hazmat/primitives/aead/) and [OWASP guidance on keeping keys separate from data](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html). The implementation protects application fields. Disk encryption, encrypted backups, infrastructure access policy and secrets in a compromised application process remain separate concerns.

See [the encryption tests](../../backend/tests/test_phase9_encryption.py), [the keyring tool](../../backend/api/keyring.py), [the migration code](../../backend/api/encrypt_migration.py) and [the updated privacy policy](../../backend/api/privacy.txt).
