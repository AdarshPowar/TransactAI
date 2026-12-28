# TransactAI backup and recovery

## Rehearse without using an installed database

From the project root with the project Python environment, a resolved Flutter package configuration and a local Docker engine, run `python scripts/verify_phase10.py --build`. Set `PHASE2_DART` to the Dart executable if it is missing from PATH. Windows also needs PowerShell 7.

This command uses a random Compose project, PostgreSQL 14 in memory, temporary secrets and a random loopback HTTPS port. It checks the production API image, the Dart client, two accounts and an encrypted restore. It removes only its temporary stack. It does not use the localhost installation, its CA, any staged deployment vault or the application database. The test image tag is `transactai-phase10-api:check`.

## Prepare keys for a new installation

On this PC the initial vault is `%LOCALAPPDATA%\TransactAI\deployment-v1`. It has no connection to Docker or the Android signing key. Check it from the same Windows account in PowerShell 7.

```powershell
$vault = Join-Path $env:LOCALAPPDATA 'TransactAI\deployment-v1'
.\scripts\DeploymentKeys.ps1 -Action Check -Vault $vault
```

Use `-Action Initialize` with a **new** vault path only when creating another independent installation. It refuses to replace a directory. Six files are protected individually with Windows DPAPI and a private ACL. For an existing deployment recover its original credentials and keyring. Generating new material cannot unlock older rows.

`-Action Export -Vault $vault -Destination $newPrivatePath` writes **plaintext secret files** under a fresh, account-only directory. Use an approved encrypted staging location only during transfer. Import the material into the deployment secret manager, verify recovery from a second authorized machine, then remove the transfer copy. The local DPAPI files alone cannot recover a lost machine or Windows profile. Do not put secrets in an image, a repository, a chat, a database dump or the Android application.

| File | Consumer |
| --- | --- |
| `secrets/data_keys` | Backend and migrator. Contains the data and lookup keys. Retain the matching version for each backup. |
| `secrets/db_owner` | PostgreSQL and migrator only |
| `secrets/db_api` | Migrator and restricted API role |
| `secrets/jwt` | Backend only. Replace for a restored environment before exposing it. |
| `secrets/pgadmin` | Optional administration profile. Keep the profile off during normal operation. |
| `backup.key` | Backup and recovery operator only. Never mount this file into Compose services. |

Use separate access controls for the backup key, application keyring and archive storage. Keep independent off-device copies of both keys and the Android upload key. The [OWASP storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html) covers separation of keys and encrypted data. A production secret manager and off-device recovery location still need to be selected.

## Back up an authorized encrypted project

The following commands are for an explicitly chosen deployment. They are **not part of the disposable rehearsal**. Supply a local Compose project named `transactai-...` and absolute private paths outside the repository. Use a separate directory for archives. The operator must have local Docker access. Run the utility on the trusted Docker host.

```powershell
$arguments = @('--project', $project, '--backup-key', $backupKeyFile, '--keyring', $dataKeysFile, '--archive', $newArchive)
python scripts/pg_backup.py create @arguments
```

The source is the project's single `postgres:14` service, database `transactai`, through its Unix socket. The command requires a matching Phase 9 key check before and after [pg_dump](https://www.postgresql.org/docs/14/app-pgdump.html). Pause schema and key rotation during backup. The logical archive contains the schema and data, excludes refresh token rows and omits cluster roles, grants, service credentials, TLS certificates and application files.

Version 1 uses [AES-256-GCM](https://cryptography.io/en/latest/hazmat/primitives/aead/) with a fresh random 12-byte nonce and authenticated format header. The tool pipes the custom PostgreSQL dump through memory, writes ciphertext only and refuses to overwrite an archive. A compressed dump over **128 MiB** fails. Allow several times the dump size in free RAM. Monitor size and failed jobs. Use a reviewed streaming backup system before reaching this limit. The keyring check detects a version mismatch, but does not replace an application restore test.

Record each archive's creation time, application revision, key versions and deletion history in a separate, access-controlled inventory. Enforce an approved expiry policy and off-site storage permissions. A valid archive can be old. The tool cannot detect a rollback to an older valid backup. No backup schedule or retention period has been configured.

## Recover in isolation

1. Start a separate PostgreSQL 14 recovery project without public traffic. Use an independent JWT secret. Restore the matching application keyring from escrow. Only restore trusted archives because database dumps can contain executable SQL.
2. Use the same arguments with the recovery project as `--project` and the chosen existing archive. Run `python scripts/pg_backup.py restore @arguments`. The command authenticates the entire archive and validates the data key before creating a new random `recovery_...` database. It cannot overwrite, drop or switch a running database. [pg_restore runs in one transaction](https://www.postgresql.org/docs/14/app-pgrestore.html). If it fails, quarantine the newly created database for investigation.
3. Point only the isolated migrator and API at the printed database by overriding `DB_NAME` on **both** services. Run the normal migrator to validate the version and reapply restricted grants. Verify readiness, account isolation, budgets, ledger totals, corrections and newly issued sessions. Confirm that pre-recovery access and refresh tokens fail.
4. Reapply deletions since the backup using an independent deletion record before exposing any data. If a reliable record is unavailable, keep the recovery offline. Reconcile later transactions and assess any data loss. Record recovery time and the recovery point.
5. A reviewed cutover and backup plan for the recovered database are separate operations. This utility always backs up the canonical `transactai` database. Do not direct backups at the previous source after a switch.

The utility requires an already encrypted source. It cannot create a pre-conversion legacy backup. See [Phase 9](audit/PHASE9_ENCRYPTION.md) for the separate legacy migration and offline rotation procedure. Never enable either operation automatically on startup.
