"""No cloud account, real database, secret material or network access is used."""
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from deploy.aws.stage import stage
from backend.api.keyring import read_ring
from scripts import launch_aws as launch
from scripts.package_aws import digest, website


def test_stage_stable_recovery_and_no_overwrite(tmp_path):
    seeds = {k: str(i) * 64 for i, k in enumerate(("db_owner", "db_api", "jwt", "data", "lookup"))}
    for path in (tmp_path / "a", tmp_path / "b"):
        stage(path, seeds.get)
        assert {p.name for p in path.iterdir()} == {"db_owner", "db_api", "jwt", "data_keys"}
    first = read_ring(tmp_path / "a/data_keys")
    assert first == read_ring(tmp_path / "b/data_keys")
    with pytest.raises(FileExistsError):
        stage(tmp_path / "a", seeds.get)
    assert first == read_ring(tmp_path / "a/data_keys")


@pytest.mark.parametrize("bad", ["short", "1" * 64, "/" * 64])
def test_stage_rejects_bad_secrets_before_writing(tmp_path, bad):
    with pytest.raises(ValueError):
        stage(tmp_path / "private", lambda name: bad)
    assert not (tmp_path / "private").exists()


def test_amplify_is_static_and_links_to_server():
    rendered = website()
    assert "{{" not in rendered and 'href="/delete-account"' in rendered
    assert "Optional SMS access" in rendered and "does not send the original SMS" in rendered
    assert all(s not in rendered for s in ("<script", "<form", "localhost", "onrender.com"))


def test_release_rejects_extra_public_file_and_modified_backend(tmp_path):
    for name in ("stack.yaml", "backend.tgz"):
        (tmp_path / name).write_text(name)
    for private in (False, True):
        with ZipFile(tmp_path / "amplify.zip", "w") as site:
            site.writestr("index.html", website())
            site.writestr("privacy/index.html", website())
            if private:
                site.writestr("backend.tgz", b"private")
        (tmp_path / "SHA256SUMS").write_text("".join(
            f"{digest(tmp_path / file)}  {file}\n" for file in ("stack.yaml", "backend.tgz", "amplify.zip")))
        if private:
            with pytest.raises(RuntimeError, match="static pages"):
                launch.validate(tmp_path)
        else:
            assert launch.validate(tmp_path) == digest(tmp_path / "backend.tgz")
    (tmp_path / "backend.tgz").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="Checksum"):
        launch.validate(tmp_path)


@pytest.mark.parametrize("url", ["http://bucket.s3.amazonaws.com/", "https://example.invalid/"])
def test_no_upload_to_foreign_or_plaintext_origin(url):
    with pytest.raises(RuntimeError, match="Unexpected signed"):
        launch.send_site(url, b"data")


def test_wrong_aws_account_stops_before_writes():
    aws = Mock(return_value={"Account": "000000000000"})
    with pytest.raises(RuntimeError, match="different account"):
        launch.deploy(SimpleNamespace(account="111111111111", action="create"), aws, "ab" * 32)
    aws.assert_called_once_with("sts", "get-caller-identity")


def test_bucket_must_block_public_access():
    aws = Mock(side_effect=[{"Account": "000000000000"}, {"PublicAccessBlockConfiguration": {}}])
    with pytest.raises(RuntimeError, match="Block Public"):
        launch.deploy(SimpleNamespace(account="000000000000", action="create", bucket="test"), aws, "ab" * 32)
    assert aws.call_count == 2


def test_creation_and_publishing_are_separate(monkeypatch, tmp_path):
    release = "ab" * 32
    args = SimpleNamespace(account="111111111111", action="create", bucket="private", stack="new")
    outputs = {"ApiOrigin": "https://unit.execute-api.ap-south-1.amazonaws.com",
               "Website": "https://main.unit.amplifyapp.com", "AmplifyAppId": "unit"}
    controls = {k: True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")}
    responses = {
        "get-caller-identity": {"Account": args.account},
        "get-public-access-block": {"PublicAccessBlockConfiguration": controls},
        "describe-stacks": {"Stacks": [{"StackStatus": "CREATE_COMPLETE",
            "Parameters": [{"ParameterKey": "ReleaseSha256", "ParameterValue": release}],
            "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items()]}]},
        "create-deployment": {"jobId": "1", "zipUploadUrl": "mock"},
        "get-job": {"job": {"summary": {"status": "SUCCEED"}}},
    }
    aws = Mock(side_effect=lambda service, action, *rest: responses.get(action, {}))
    monkeypatch.setattr(launch, "OUT", tmp_path)
    (tmp_path / "amplify.zip").write_bytes(b"public only")
    for fn in ("check_api", "check_website", "send_site"):
        monkeypatch.setattr(launch, fn, Mock())
    launch.deploy(args, aws, release)
    launch.check_api.assert_called_once_with(outputs["ApiOrigin"])
    launch.send_site.assert_called_once_with("mock", b"public only")
    launch.check_website.assert_called_once_with(outputs["Website"], outputs["ApiOrigin"])
    actions = [c.args[1] for c in aws.call_args_list]
    assert "create-stack" in actions and "update-stack" not in actions
    aws.reset_mock()
    args.action = "publish-site"
    launch.deploy(args, aws, release)
    assert not any(call.args[0] == "s3api" or call.args[1] == "create-stack" for call in aws.call_args_list)
