"""Plan locally, or explicitly launch a NEW AWS stack and publish its Amplify site."""
import argparse
import base64
import http.client
import json
import re
import subprocess
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

from scripts.package_aws import OUT, digest


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def validate(folder):
    checks = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        expected, name = line.split("  ")
        require(name in ("backend.tgz", "amplify.zip", "stack.yaml") and name not in checks, "Unexpected artifact")
        require(expected == digest(folder / name), f"Checksum failed for {name}")
        checks[name] = expected
    require(len(checks) == 3, "Incomplete release")
    with ZipFile(folder / "amplify.zip") as site:
        require(sorted(site.namelist()) == ["index.html", "privacy/index.html"] and not site.testzip(),
                "Only the two static pages may go to Amplify")
    return checks["backend.tgz"]


def send_site(url, data):
    address = urlsplit(url)
    require(address.scheme == "https" and address.hostname and address.hostname.endswith(".amazonaws.com")
            and not address.username and not address.password and not address.fragment,
            "Unexpected signed upload location")
    # Keep the signed URL out of logs, subprocess arguments and redirect handlers.
    conn = http.client.HTTPSConnection(address.hostname, timeout=60)
    try:
        conn.request("PUT", address.path + "?" + address.query, body=data)
        require(conn.getresponse().status in (200, 204), "Amplify ZIP upload failed")
    finally:
        conn.close()


def check_api(origin):
    address = urlsplit(origin)
    require(address.scheme == "https" and address.hostname and re.fullmatch(
        r"[a-z0-9]+\.execute-api\.[a-z0-9-]+\.amazonaws\.com", address.hostname), "Unexpected API Gateway URL")
    for path, status in [("/ready", 200), ("/privacy", 200), ("/delete-account", 200),
                         ("/delete-account.js", 200), ("/docs", 404), ("/summary", 401)]:
        conn = http.client.HTTPSConnection(address.hostname, timeout=15)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            require(response.status == status, f"{path} returned HTTP {response.status}")
            if path == "/ready":
                require(json.loads(response.read())["model_loaded"] is True, "Classifier unavailable")
                require(response.getheader("cache-control") == "no-store", "Unexpected cache policy")
        finally:
            conn.close()


def check_website(website, origin):
    host = urlsplit(website).hostname
    require(host and host.endswith(".amplifyapp.com"), "Unexpected Amplify host")
    for path in ("/", "/delete-account"):
        conn = http.client.HTTPSConnection(host, timeout=15)
        try:
            conn.request("GET", path)
            reply = conn.getresponse()
            if path == "/":
                require(reply.status == 200 and b"TransactAI" in reply.read(), "Privacy site unavailable")
            else:
                require(reply.status == 302 and reply.getheader("location") == origin + path,
                        "Unexpected account deletion destination")
        finally:
            conn.close()


def deploy(args, aws, release):
    account = aws("sts", "get-caller-identity")["Account"]
    require(account == args.account, "AWS CLI is using a different account")
    if args.action == "create":
        controls = aws("s3api", "get-public-access-block", "--bucket", args.bucket,
                       "--expected-bucket-owner", account)["PublicAccessBlockConfiguration"]
        require(all(controls.get(k) is True for k in ("BlockPublicAcls", "IgnorePublicAcls",
                                                     "BlockPublicPolicy", "RestrictPublicBuckets")),
                "Enable all four S3 Block Public Access controls")
        key = ("--bucket", args.bucket, "--key", f"phase11/{release}.tgz", "--expected-bucket-owner", account)
        checksum = base64.b64encode(bytes.fromhex(release)).decode("ascii")
        try:
            aws("s3api", "put-object", *key, "--body", str(OUT / "backend.tgz"),
                "--checksum-sha256", checksum, "--server-side-encryption", "AES256", "--if-none-match", "*")
        except subprocess.CalledProcessError:
            obj = aws("s3api", "head-object", *key, "--checksum-mode", "ENABLED")
            require(obj.get("ChecksumSHA256") == checksum, "Existing S3 object differs from local release")
        aws("cloudformation", "create-stack", "--stack-name", args.stack,
            "--template-body", "file://" + str(OUT / "stack.yaml"),
            "--capabilities", "CAPABILITY_IAM", "--parameters",
            f"ParameterKey=ArtifactBucket,ParameterValue={args.bucket}",
            f"ParameterKey=ReleaseSha256,ParameterValue={release}")
        print("Stack creation requested. Waiting for the new installation.", flush=True)
        aws("cloudformation", "wait", "stack-create-complete", "--stack-name", args.stack)
    stack = aws("cloudformation", "describe-stacks", "--stack-name", args.stack)["Stacks"][0]
    params = {p["ParameterKey"]: p["ParameterValue"] for p in stack["Parameters"]}
    require(stack["StackStatus"] == "CREATE_COMPLETE" and params.get("ReleaseSha256") == release,
            "Require the matching completed release stack")
    outputs = {p["OutputKey"]: p["OutputValue"] for p in stack["Outputs"]}
    origin = outputs["ApiOrigin"]
    print("API origin", origin, flush=True)
    for attempt in range(12):
        try:
            check_api(origin)
            break
        except (OSError, RuntimeError):
            if attempt == 11:
                raise
            time.sleep(10)
    print("Verified HTTPS, model readiness, web pages, hidden docs and anonymous rejection")
    branch = ("--app-id", outputs["AmplifyAppId"], "--branch-name", "main")
    job = aws("amplify", "create-deployment", *branch)
    send_site(job["zipUploadUrl"], (OUT / "amplify.zip").read_bytes())
    aws("amplify", "start-deployment", *branch, "--job-id", job["jobId"])
    for _ in range(60):
        status = aws("amplify", "get-job", *branch, "--job-id", job["jobId"])["job"]["summary"]["status"]
        if status == "SUCCEED":
            for attempt in range(12):
                try:
                    check_website(outputs["Website"], origin)
                    break
                except (OSError, RuntimeError):
                    if attempt == 11:
                        raise
                    time.sleep(10)
            print("Verified Amplify site and deletion redirect", outputs["Website"])
            return
        require(status not in ("FAILED", "CANCELLED"), "Amplify deployment failed")
        time.sleep(10)
    raise RuntimeError("Check Amplify for the final status before retrying")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="plan", choices=("plan", "create", "publish-site"))
    parser.add_argument("--region")
    parser.add_argument("--account")
    parser.add_argument("--bucket")
    parser.add_argument("--stack", default="transactai-phase11")
    args = parser.parse_args()
    release = validate(OUT)
    print("Backend release", release)
    if args.action == "plan":
        print("Local integrity checks passed. No AWS calls. Creation provisions billable AWS services.")
        return
    if not args.region or not re.fullmatch(r"\d{12}", args.account or ""):
        parser.error("Specify --region and the expected 12-digit --account")
    if args.action == "create" and not args.bucket:
        parser.error("Supply a private --bucket in the same region")

    def aws(*cmd):
        result = subprocess.run(["aws", "--no-cli-pager", "--region", args.region, "--output", "json", *cmd],
                                check=True, stdout=subprocess.PIPE)
        return json.loads(result.stdout or b"{}")

    deploy(args, aws, release)


if __name__ == "__main__":
    main()
