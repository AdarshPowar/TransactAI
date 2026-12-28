"""Build a private deployment archive and a separate, public Amplify ZIP. No AWS calls."""
from hashlib import sha256
from html import escape
import io
import json
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist/phase11"
IMAGE = "transactai-aws-api:phase11"
FILES = ("docker-compose.yml", "deploy/aws/compose.yml", "deploy/aws/Caddyfile",
         "deploy/aws/stage.py", "deploy/aws/install.sh")


def website():
    policy = (ROOT / "backend/api/privacy.txt").read_text(encoding="utf-8")
    if policy != (ROOT / "frontend/transact_ai_mobile/assets/privacy.txt").read_text(encoding="utf-8"):
        raise RuntimeError("App and API policies differ")
    _, date, *parts = policy.strip().split("\n\n")
    links, content = [], []
    for part in parts:
        value = escape(part)
        if len(part) < 55:
            anchor = "section-" + str(len(links) + 1)
            links.append(f'<a href="#{anchor}">{value}</a>')
            content.append(f'<h2 id="{anchor}">{value}</h2>')
        else:
            value = value.replace("/delete-account", '<a href="/delete-account">/delete-account</a>')
            content.append(f"<p>{value}</p>")
    template = (ROOT / "deploy/aws/privacy.html").read_text(encoding="utf-8")
    return template.replace("{{date}}", escape(date)).replace(
        "{{links}}", "\n".join(links)).replace("{{content}}", "\n".join(content))


def digest(path):
    result = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main():
    endpoint = subprocess.check_output(["docker", "context", "inspect", "--format",
                                        "{{.Endpoints.docker.Host}}"], text=True).strip()
    if not endpoint.startswith(("npipe://", "unix://")):
        raise RuntimeError("Use a local Docker engine")
    subprocess.run(["docker", "build", "--platform", "linux/amd64", "-t", IMAGE, "backend"],
                   cwd=ROOT, check=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OUT) as temp:
        work = Path(temp)
        image = work / "image.tar"
        subprocess.run(["docker", "image", "save", "--platform", "linux/amd64", "-o", str(image), IMAGE],
                       check=True)
        with tarfile.open(image) as docker:
            manifest = json.load(docker.extractfile("manifest.json"))
            if len(manifest) != 1 or IMAGE not in manifest[0]["RepoTags"]:
                raise RuntimeError("Unexpected image archive")
        release = work / "backend.tgz"
        with tarfile.open(release, "w:gz", compresslevel=2) as output:
            output.add(image, arcname="image.tar", recursive=False)
            for name in FILES:
                path = ROOT / name
                if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                    raise RuntimeError("Refusing linked deployment input")
                body = path.read_text(encoding="utf-8").encode()
                entry = tarfile.TarInfo(name)
                entry.mode, entry.size = 0o644, len(body)
                output.addfile(entry, io.BytesIO(body))
        html = website()
        with ZipFile(work / "amplify.zip", "w", compression=ZIP_DEFLATED) as zipfile:
            for name in ("index.html", "privacy/index.html"):
                zipfile.writestr(name, html)
        (work / "stack.yaml").write_bytes((ROOT / "deploy/aws/stack.yaml").read_bytes())
        checks = {name: digest(work / name) for name in ("backend.tgz", "amplify.zip", "stack.yaml")}
        (work / "SHA256SUMS").write_text("".join(f"{value}  {name}\n" for name, value in checks.items()),
                                         encoding="ascii")
        for name in (*checks, "SHA256SUMS"):
            (work / name).replace(OUT / name)
        print("Private backend and public web artifacts in", OUT)
        print("ReleaseSha256", checks["backend.tgz"])


if __name__ == "__main__":
    main()
