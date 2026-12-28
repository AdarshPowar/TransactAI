# Phase 11 verification

**27 December 2026.** The local AWS deployment rehearsal passed. No AWS resources were created, no archive was uploaded and no public hostname, live certificate or Android production build was issued. The AWS account and public endpoint remain unverified.

## Verified

| Check | Result |
| --- | --- |
| Python | 198 passed in 67.25 seconds, zero failures and skips, 48 warnings. Includes the previous 187 checks and 11 new AWS tests. The fixture reported PostgreSQL 14.25. |
| Flutter | 14 passed. Dart analysis of lib and test reported no issues. |
| Production image | Linux amd64 image built locally. Caddy validated the private origin configuration. The Linux installer passed Bash syntax validation. |
| Deployment rehearsal | Passed twice with separately generated Docker project names and fresh named PostgreSQL 14.25 volumes. Only the test TLS listener was published on loopback. No database or API port was published. |
| Application | Fresh empty schema, all three migrations, restricted API role, readiness, classifier, HTTPS, HSTS, no-store, privacy and account deletion resources passed. API docs and anonymous summary requests were denied. |
| User isolation | Two synthetic accounts rotated refresh tokens and rejected replay. They retained separate totals of 350.25 and 149.75, handled duplicates and kept categories private. Feedback, budgets and logout passed. |
| Dart client | The host client rejected an untrusted root, restored a session and counted a 75.25 Uber expense once despite a duplicate. This was not a device test. |
| Backup and persistence | Encrypted backup restored three transactions into a new database in the test cluster. After recreating the service containers on the original disposable volume, both users signed in and recovered their own totals. |
| AWS checks | CloudFormation cfn-lint 1.64.0 passed for ap-south-1 and us-east-1. Offline tests covered key preparation, account and bucket guards, archive integrity, upload restrictions and mocked deployment calls. The plan command made no AWS requests. |
| Packaging | Inspected the backend tar archive, image tag and exact installer/configuration files. Amplify ZIP contains only two HTML files. The stack copy matches the validated source. |
| Cleanup | Final Docker queries found no rehearsal or regression containers and no Phase 11 volumes. The pre-existing postgres:14 image identifier was unchanged. The existing database was never queried or modified. |
| Hardware | ADB and Windows both returned zero Android devices. No app installation, real SMS, device TLS or background processing was tested on hardware. |

## Release artifacts

The private archive, web ZIP, template and checksums are under `dist/phase11`. The backend release SHA-256 is `ad39602b5c3ac1163544d52ac9325d09089df57c90c3a2d094927e31ac02e200`.

The AWS template provisions API Gateway HTTPS, an HTTP VPC link to an EC2 Docker origin, encrypted EBS, five Secrets Manager values and an Amplify Hosting app. A local TLS proxy stood in for API Gateway during testing. No live AWS routing, instance bootstrap, Secrets Manager access, IAM policy evaluation, Amplify redirect or AWS billing was tested.

## Remaining work

Use the [AWS launch guide](../PHASE11_AWS.md). A domain purchase is unnecessary. A signed-in AWS account, region, private S3 bucket and approval of costs are required for live deployment. Rehearse a supported PostgreSQL upgrade before handling real data. The requested PostgreSQL 14.25 is the [last upstream release of an unsupported major version](https://www.postgresql.org/support/versioning/). Review the single-host design, internal HTTP hop, access controls, alerts and backup schedule. Confirm the privacy contact and retention policy, then build Android against the verified public API and complete the [device and Play checks](../PHASE10_PLAY_RELEASE.md).

## Repeat locally

Use the [Phase 10 test selection](PHASE10_VERIFICATION.md) with `backend/tests/test_phase11_aws.py` added to the same pytest invocation. The PostgreSQL 14 test fixture now uses the 14.25 tag. Run the following from the repository root in the project environment with Docker Desktop and the Dart executable configured.

```powershell
python scripts/package_aws.py
python -m scripts.launch_aws plan
python scripts/verify_phase11.py
cfn-lint --template deploy/aws/stack.yaml --regions ap-south-1 us-east-1
```
