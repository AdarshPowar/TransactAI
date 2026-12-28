# Google Play preparation for TransactAI

**Status on 27 December 2026** — Local release verification passed. The local bundle and APK trust a private localhost certificate and point to the PC. Do not submit them to Play. No store listing, public API, review credentials or publication have been created.

## Store listing draft

**App name** — TransactAI

**Short description** — Track spending, income and refunds with optional bank SMS import.

**Description**

Track income and spending in one place. Review purchases by category, set monthly budgets and correct a category when a transaction is misclassified.

Enter a transaction manually or choose to import supported bank messages. Automatic import is optional. When enabled, the app checks recent SMS on your device for completed transactions and tries to skip codes and failed payments. It sends a reduced transaction description, receipt time and duplicate detection identifier to the service. Review the amounts and categories before relying on a total.

Manage SMS access and request account deletion from your profile.

Use only synthetic transactions in screenshots, preview videos and reviewer accounts. Verify every claim against a fresh install of the public release. Fill in the real developer identity, monitored support email, countries, store category, artwork, rating questionnaire and app access instructions in Play Console.

## Before building for distribution

1. Deploy the API behind a public HTTPS origin. Verify DNS, certificate renewal, readiness, access controls, privacy and deletion pages from a device outside the host network. Give the policy a real support contact and specify the approved backup retention and deletion process. The privacy policy must be publicly accessible and the web deletion option must work without reinstalling the app. [User data policy](https://support.google.com/googleplay/android-developer/answer/10144311?hl=en) and [account deletion guidance](https://support.google.com/googleplay/android-developer/answer/13327111?hl=en).
2. Review the data inventory below. Include any off-device transfers made by bundled SDKs. Complete the [Data safety form](https://support.google.com/googleplay/android-developer/answer/10787469?hl=en) and the [Financial features declaration](https://support.google.com/googleplay/android-developer/answer/13849271?hl=en). A budgeting app should accurately describe its actual services.
3. Prepare the SMS permission declaration. Google lists SMS-based money management as a use case subject to review. Explain why `READ_SMS` and `RECEIVE_SMS` are needed. Demonstrate initial disclosure, consent, denial, manual entry, foreground and background import, disengagement and deletion. Do not assume approval. If rejected, review the permission scope or prepare a manual-only build. [SMS permissions policy](https://support.google.com/googleplay/android-developer/answer/10208820?hl=en).
4. Confirm the application ID `com.transactai.app`, an unused version code and the registered upload certificate. Arrange an independent protected copy of the upload key and configure Play App Signing. The tested APK targets API 36. Repeat [target API](https://support.google.com/googleplay/android-developer/answer/11926878?hl=en) and [16 KB page size](https://developer.android.com/guide/practices/page-sizes) checks on the final public build.
5. Test on physical Android hardware using the intended distribution channel. Check permission denial, banking SMS, OTP and failed payment exclusion, duplicate delivery, locked-screen notifications, offline reconnection, logout, switching users, deletion, reinstall and cold start. Keep Play Protect enabled. If the developer has a personal account created after 13 November 2023, check the applicable requirement for 12 testers continuously opted in for 14 days before requesting production access. [Testing requirements](https://support.google.com/googleplay/android-developer/answer/14151465?hl=en).

## Data inventory for review

| Feature | What to verify before answering Play Console |
| --- | --- |
| Account | Name, email, phone, user ID, password handling and session records. Check other optional profile fields. |
| Transaction entry and SMS | Amount, transaction direction, merchant if recognized, receipt time, duplicate identifier and generated description. Inspect actual network requests. Confirm whether any message content or metadata falls within the SMS category. |
| Ledger | Financial history, corrections, feedback, budgets, categories and stored transaction metadata. The server can read the protected fields during normal operation. |
| Device | SMS permission state, local secure session storage, biometric unlock, notification contents and Android backup rules. Distinguish on-device processing from off-device collection. |
| Third parties | Review the Firebase dependencies still in the package, native SDK initialization, infrastructure providers, access logs, diagnostics and retention. Do not assume that an unused Dart authentication flow proves no SDK traffic. |

## Build once a real public origin is available

From PowerShell 7 with the existing signing account and the approved public origin in `$origin`, run the following commands. The release script validates HTTPS, rejects loopback and verifies the upload certificate. Keep signing passwords out of the command line.

```powershell
.\scripts\AndroidRelease.ps1 -Action Build -ApiOrigin $origin
$bundle = 'frontend\transact_ai_mobile\build\app\outputs\bundle\release\app-release.aab'
python scripts/verify_android_release.py --origin $origin --bundle $bundle
```

Inspect the final Play-generated APKs and network behavior. A successful local build alone cannot establish Play eligibility or device compatibility.
