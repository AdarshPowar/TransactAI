"""Check signed Android release contents after AndroidRelease.ps1 verifies the signer."""
import argparse
import base64
from hashlib import sha256
from pathlib import Path
import ssl
import struct
import subprocess
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ABIS = ("armeabi-v7a", "arm64-v8a", "x86_64")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_elf(name, data):
    # ELF64 little-endian program header table. Every PT_LOAD needs 16 KiB alignment.
    require(data[:6] == b"\x7fELF\x02\x01", f"Unexpected ELF type in {name}")
    offset, = struct.unpack_from("<Q", data, 32)
    size, count = struct.unpack_from("<HH", data, 54)
    loads = [struct.unpack_from("<IIQQQQQQ", data, offset + i * size) for i in range(count)]
    loads = [header for header in loads if header[0] == 1]
    require(loads and all(h[7] >= 16384 and (h[3] - h[2]) % 16384 == 0 for h in loads),
            f"16 KiB load alignment failed in {name}")


def inspect(path, prefix, origin, ca):
    fingerprints = {}
    with ZipFile(path) as package:
        require(package.testzip() is None, f"Corrupt ZIP in {path.name}")
        policy = package.read(prefix + "assets/flutter_assets/assets/privacy.txt").decode("utf-8")
        expected = (ROOT / "backend/api/privacy.txt").read_text(encoding="utf-8")
        require(policy.replace("\r\n", "\n") == expected, "Mobile and backend privacy policies differ")
        for entry in package.namelist():
            if not entry.startswith(prefix + "lib/") or not entry.endswith(".so"):
                continue
            name = entry[len(prefix):]
            data = package.read(entry)
            if name.split("/")[1] in ("arm64-v8a", "x86_64"):
                check_elf(name, data)
            if name.endswith("/libapp.so"):
                require(origin.encode("ascii") in data, f"Missing configured origin in {name}")
                if ca:
                    require(ca in data, "Unexpected local trust root")
                else:
                    require(b"https://localhost:18443" not in data, "Local URL in public release")
            fingerprints[name] = sha256(data).digest()
    for abi in ABIS:
        for file in ("libapp.so", "libflutter.so"):
            require(f"lib/{abi}/{file}" in fingerprints, f"Missing {abi}/{file}")
    print("PASS", path.name, "ZIP, policy, API origin, ABIs, 64-bit ELF alignment")
    return fingerprints


def check_apk(apk, tools):
    def sdk(tool, *args):
        return subprocess.check_output([str(tools / tool), *args], text=True, errors="replace")

    sdk("zipalign", "-c", "-P", "16", "4", str(apk))
    info = sdk("aapt2", "dump", "badging", str(apk))
    for value in ("package: name='com.transactai.app'", "application-label:'TransactAI'",
                  "android.permission.READ_SMS", "android.permission.RECEIVE_SMS"):
        require(value in info, f"Missing {value}")
    target = next(line for line in info.splitlines() if line.startswith("targetSdkVersion:"))
    require(int(target.split("'")[1]) >= 36 and "application-debuggable" not in info,
            "Target SDK below 36 or debuggable APK")
    tree = sdk("aapt2", "dump", "xmltree", str(apk), "--file", "AndroidManifest.xml")
    for attr in ("usesCleartextTraffic", "allowBackup"):
        line = next(line for line in tree.splitlines() if f"android:{attr}(" in line)
        require(line.strip().endswith(("=false", "=0x0", ")0x0")), f"Unexpected {attr}")
    require("BankingSmsReceiver" in tree and "BankingSmsJob" in tree, "Missing SMS components")
    print("PASS APK ZIP alignment, label, app ID, SMS permissions and components, release protections,", target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--apk", type=Path)
    parser.add_argument("--build-tools", type=Path)
    parser.add_argument("--local-ca", type=Path)
    args = parser.parse_args()
    url = urlsplit(args.origin)
    require(url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.path and not url.fragment and not url.query, "Expected an HTTPS origin")
    require(bool(args.local_ca) == (url.hostname == "localhost"), "Local trust requires localhost")
    ca = None
    if args.local_ca:
        der = ssl.PEM_cert_to_DER_cert(args.local_ca.read_text(encoding="ascii"))
        pem = ssl.DER_cert_to_PEM_cert(der).strip()
        ca = base64.b64encode(pem.encode("ascii"))
    libs = inspect(args.bundle, "base/", args.origin, ca)
    if args.apk:
        require(args.build_tools, "Specify the SDK build tools directory")
        check_apk(args.apk, args.build_tools)
        require(inspect(args.apk, "", args.origin, ca) == libs, "Bundle and APK native code differ")
        print("PASS identical native libraries in both outputs")


if __name__ == "__main__":
    main()
