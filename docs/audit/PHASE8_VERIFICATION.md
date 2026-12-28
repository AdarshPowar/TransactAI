# Phase 8 privacy and deletion verification

24 December 2026 · Local verification with synthetic accounts

## What changed

- SMS import starts off, including when an older app already had Android permission. SMS Feed and Profile show an optional control. A disclosure explains background access and the information sent before Android permission is requested. Declining leaves manual entry available. The consent record includes the account ID, disclosure version and grant time. Turning import off, signing out or changing accounts clears the record and local message IDs.
- The Android foreground and headless paths share a native query. It checks permission and the stored grant, requests only the row ID, date and body of inbox candidates newer than the grant, and returns at most 100 recent candidates. It does not request sender addresses. Android grants broad SMS permission, so the app still processes candidate bodies locally. The feed keeps a generated transaction description and a digest. Original messages in Android's inbox are unchanged.
- The mobile client recognizes supported INR postings on the device, skips unsupported or ambiguous alerts, and projects the amount, direction and any recognized catalog merchant into a generated description. Receipt time and a digest support calendar totals and deduplication. Bank references use distinct posting and refund identities. Python still validates amounts and computes totals. Newly unsupported message formats and unknown merchant names may require manual entry or category review.
- The app checks consent before automatic upload and again on a retry after token rotation. Turning import off does not recall a request already sent. A build without an explicit API origin now defaults to localhost HTTPS. Local testing still requires the correct CA and endpoint configuration.
- Profile → Delete account requires the current password and the exact confirmation DELETE. The web page at `/delete-account` uses the same authenticated operation, `POST /auth/auth/delete-account`. It uses the bearer identity and rejects an extra user ID. One transaction removes the user's feedback, legacy feedback, budgets, refresh sessions, transactions and profile. In-app deletion signs out locally and clears preferences and notifications. A web deletion cannot erase offline copies on another device or the Android inbox.
- [Privacy policy draft](../../backend/api/privacy.txt) is served as HTML at `/privacy`. The same text is available offline from signup and Profile. A test compares the two copies.

## Storage findings

| Information | Observed protection in the tested build |
| --- | --- |
| Passwords and refresh tokens | Argon2id hashes in PostgreSQL. These are one-way verifiers. |
| Name, phone and email | Readable columns. The test read synthetic values directly. |
| Amounts, dates, merchants, categories, budgets and corrections | Readable columns. No application-level encryption. |
| New transaction and feedback message bodies | Required legacy text fields contain `[not retained]`. Cleaned copies are null. The API masks legacy message bodies on reads. Older clients may still send full text to the server for processing. |
| Duplicate detection | One-way SHA-256 digest. Digests may still link matching events. |
| Existing rows, volume encryption and backup encryption | No inspection or modification of any existing database. Old message bodies may still be present. Infrastructure encryption and retention have not been verified. |
| Device data | Session pair in Flutter secure storage. Import settings, processing IDs and the optional app PIN remain in local preferences. Android backup is disabled in the manifest. The PIN is not encrypted by that preference store. |

## Verification

The pytest session used `--phase2-postgres --postgres-major 14` against a new Docker Desktop PostgreSQL 14.20 container. The fixture verifies the disposable server identity, uses a temporary filesystem, limits API connections to an isolated per-test database and removes the container and storage after testing. The final run confirmed cleanup. No previous service or database was used. The API ran on the host for this suite.

| Check | Result |
| --- | --- |
| Existing 157 checks plus eight Phase 8 checks | 165 passed with 45 warnings, including all 12 isolation checks, refresh rotation, retry handling, migrations and ledger calculations. |
| Actual storage and API responses | Verified redaction for new automatic, corrected and legacy feedback writes and low-confidence responses. Preloaded unowned fixture rows were preserved. |
| Deletion and recovery | Incorrect credentials, absent authentication, wrong confirmation and attempted user selection rejected. Two-user deletion, old token rejection, clean re-registration and rollback on a forced failure passed. The restricted production API role had the needed DELETE grants and no schema creation or table truncation privileges. |
| Mobile and web API paths | Real Dart client against loopback HTTP passed. The web deletion JavaScript ran in a Node form harness against the live isolated API. No browser rendering or public HTTPS was tested here. |
| Flutter | 14 tests passed with synthetic SMS, simulated Android permission decisions, mocked storage and HTTP, including revocation during refresh. |
| Dart | `dart analyze lib test` passed. |
| Native Android | The Java inbox, worker, receiver and Kotlin activity compiled against Android 36 and the cached Flutter embedding. This source compile did not package or install a new APK or AAB. |

### Test files

- [Phase 8 PostgreSQL tests](../../backend/tests/test_phase8_privacy.py)
- [Flutter privacy tests](../../frontend/transact_ai_mobile/test/phase8_privacy_test.dart)
- [Live two-user Dart probe](../../frontend/transact_ai_mobile/test/probes/phase2_http.dart)

## Before public release

1. Confirm the operating entity, monitored support address, hosting arrangements, service log handling, retention and backup deletion periods. Replace the draft's reference to a future store listing with an active contact. Review field encryption, separately managed keys, device PIN storage and any historical data cleanup as separate deployment decisions.
2. Deploy the updated API and mobile client together on the intended HTTPS origin. The existing migration provisioner grants the API role the required deletion rights. There is no new schema migration. No provisioner was run against an existing database in this phase.
3. Publish and test the policy and deletion URLs from outside the app. Complete the store's Data safety and account-deletion disclosures. See [Google Play User Data](https://support.google.com/googleplay/android-developer/answer/10144311?hl=en).
4. Obtain review of SMS access for the core budgeting functionality. See [Google Play SMS permissions](https://support.google.com/googleplay/android-developer/answer/10208820?hl=en) and the [permissions declaration](https://support.google.com/googleplay/android-developer/answer/9214102?hl=en).
5. Build fresh signed artifacts. Verify the system prompt, initial refusal, turning access off, two users on the same phone, real provider filtering, background delivery after closing the app, classification and deletion on Android. Confirm that nonfinancial messages never leave the device. Test browser deletion on the final domain. Prior Phase 7 builds do not contain these changes.
