# TransactAI on AWS without buying a domain

The Phase 11 release is staged on this PC. No AWS stack has been created. The first deployment is intended for a **new isolated environment with synthetic data**. Keep the current installation separate.

## Which service does what?

| Service | Role |
| --- | --- |
| Amplify Hosting | Serves the public privacy page and redirects the deletion link to the API. The site gets an [AWS-provided domain](https://docs.aws.amazon.com/amplify/hosting/userguide/custom-domains.html). |
| API Gateway HTTP API | Gives Android an [HTTPS endpoint](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-publish.html). Use the stack's `ApiOrigin` value as the Android API base URL. |
| VPC link and AWS Cloud Map | Route requests to a private EC2 address and port 8080. [AWS private integration documentation](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-private.html). |
| EC2 | One x86-64 Amazon Linux 2023 t3.medium runs Caddy, the migration job, the API with the bundled classifier and PostgreSQL 14.25. The host uses a public IP for outbound connectivity. Its security group allows inbound traffic only from the VPC link group on 8080. |
| Secrets Manager | Generates five independent secrets for this new environment. Database owner, API role, signing secret and two key seeds stay separate. The server derives the application keyring from the seeds on initial boot. |
| EBS and S3 | The new 40 GiB encrypted disk holds the Docker data volume. A private S3 bucket holds the installation archive. S3 does not hold a database backup. |

The app remains an Android app. The Amplify URL is for a browser. Google Play receives a signed public app bundle built against the actual API URL after deployment.

## Before creating anything

- **PostgreSQL 14 is out of upstream support.** The template pins the requested final patch 14.25. Move to a supported major release in a separately tested migration before taking real banking data. [PostgreSQL support dates](https://www.postgresql.org/support/versioning/).
- Review the template and your AWS budget. EC2, IPv4, disk, secrets, deployment storage, API calls, hosting and network usage can incur charges. No free tier is assumed. The template creates a single host in one availability zone. It provides no automatic failover. API Gateway terminates HTTPS. The private VPC hop uses HTTP.
- Use a current AWS CLI v2 installation with a signed-in deployment identity, preferably a short-lived IAM Identity Center session. The identity needs permission to create the CloudFormation resources, including the EC2 IAM role and instance profile. Do not share credentials or put them in the repo.
- Select an AWS region, verify VPC link support in the first two chosen availability zones and create a new private general purpose S3 bucket in the same region and account. Enable all four Block Public Access controls. The template uses S3-managed server-side encryption. Review data residency before selecting a region. [AWS VPC link support](https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-vpc-links-v2.html).
- The public policy currently references the Play listing support address. Confirm that address and the approved backup retention period before publication. Keep the mobile and server policy texts identical. Rebuild the package if either changes.

## Local files

| Under `dist/phase11` | Handling |
| --- | --- |
| `backend.tgz` | Private. Includes the Linux API Docker image, model and installer. Upload only to the private artifact bucket. |
| `stack.yaml` | CloudFormation template for the new account resources. |
| `amplify.zip` | Public HTML only. This is the only ZIP intended for Amplify Hosting. The stack configures the web deletion redirect. |
| `SHA256SUMS` | Local integrity manifest. Keep the original hashes separately for comparison. |

The launcher verifies the files offline by default. Run from the repository root in PowerShell.

```powershell
.venv\Scripts\python.exe -m scripts.launch_aws plan
```

If rebuilding, run `python scripts/package_aws.py` first with a local Linux Docker engine. It packages the image tagged `transactai-aws-api:phase11`. Run `python scripts/verify_phase11.py` with `PHASE2_DART` set to the Dart executable to rehearse that image. Rehearsal never needs an AWS account.

## When ready to incur AWS charges

The following command is a **live deployment**. Set the environment values in a local PowerShell session. Use the expected 12-digit AWS account ID and confirm it against your signed-in CLI account. The launcher refuses a different account and refuses a bucket missing its public access controls.

```powershell
$region = Read-Host 'AWS region'
$account = Read-Host 'Expected AWS account ID'
$bucket = Read-Host 'Private S3 bucket in that region'
.venv\Scripts\python.exe -m scripts.launch_aws create --region $region --account $account --bucket $bucket
```

The launcher creates a new stack named `transactai-phase11` by default. It cannot update or delete a stack. It verifies the archive against its SHA-256 digest, starts the server, waits for the bootstrap signal, checks the public API and publishes the Amplify ZIP. It then checks the site and deletion redirect. The stack outputs include `ApiOrigin`, `PrivacyUrl`, `DeleteAccountUrl`, `Website` and `ServerId`.

If a creation attempt fails, inspect CloudFormation Events before retrying. Account quotas, permissions, S3 policy, Amazon Linux package installation, external image availability, network access and service availability all need live validation. Do not retry against a different stack name without checking for retained resources and duplicate costs.

If the stack reached CREATE_COMPLETE but web publication failed, the following command verifies the matching backend and retries the site upload without creating another server.

```powershell
.venv\Scripts\python.exe -m scripts.launch_aws publish-site --region $region --account $account
```

Hosting `amplify.zip` by itself does not run the API or database. If uploading manually, use the stack-created app and its `main` branch so the deletion rule is in place. [Amplify manual deployment](https://docs.aws.amazon.com/amplify/hosting/userguide/manual-deploys.html).

## Android and operational acceptance

1. Confirm public readiness and the privacy and deletion links from another network. Exercise two synthetic accounts through the public gateway before a real rollout. Verify the second user cannot see the first user's transactions. Exercise duplicate SMS, background import, logout and deletion.
2. Use only the verified `ApiOrigin` with `scripts/AndroidRelease.ps1 -Action Build -ApiOrigin $origin`. The previous APK and AAB are local tests. Follow the [Play release checklist](PHASE10_PLAY_RELEASE.md) for physical-device testing, SMS approval and Data safety.
3. Configure monitored backups, tested recovery on a different host, off-device key escrow, deletion reconciliation, failure alerts and incident response. The [logical backup workflow](PHASE10_RECOVERY.md) supports the pinned AWS Postgres image. It requires the trusted operator environment, matching data keyring and separate backup key. The EC2 installer does not install a scheduler or send database contents anywhere. Never rotate the key seeds or replace the instance without a migration and restore plan.
4. Review the instance role, admin access, throttling, per-account abuse controls, private-hop encryption and the single-host availability risk before handling live users. File-based service secrets reside on the encrypted host disk. A host administrator can read them.
5. This is a first-install template. A replacement instance boots an empty volume. Do not use stack replacement as an upgrade procedure. Deleting or rolling back the stack can leave encrypted EBS storage, Secrets Manager material and artifacts in S3. Check these separately for custody and costs. Never delete the only recoverable copy.
