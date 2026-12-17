"""Downloads DJI's Guidance SDK files into vendor/.

DJI's repository (github.com/dji-sdk/Guidance-SDK) has no license file, so
the files are not part of this repository. This script downloads them from a
pinned commit and checks SHA-256, so they are exactly the files the code was
written against.

    .venv\\Scripts\\python tools\\fetch_sdk.py
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "9f666b4338ea37f7ce62dd1292d531918b37c18c"  # master, 2016-11-14
BASE = f"https://raw.githubusercontent.com/dji-sdk/Guidance-SDK/{COMMIT}/"
FILES = {
    # file in vendor/: (path in DJI's repository, sha256)
    "DJI_guidance.dll": ("lib/2010/x64/DJI_guidance.dll", "e4d5e5a73d01ec02c580b559071f65009e77d3ff6336b78b3e7db8a73393f400"),
    "DJI_guidance.h": ("include/DJI_guidance.h", "6985fa8fddef5920473e4945ea38302b2a87cf91484c5ea603ea13356bd9932f"),
}
VENDOR = Path(__file__).resolve().parent.parent / "vendor"


def main() -> int:
    VENDOR.mkdir(exist_ok=True)
    for name, (src, sha) in FILES.items():
        dst = VENDOR / name
        if dst.exists() and (sha is None or hashlib.sha256(dst.read_bytes()).hexdigest() == sha):
            print(f"{name}: already present")
            continue
        print(f"Downloading {src} ...")
        with urllib.request.urlopen(BASE + src, timeout=60) as r:
            data = r.read()
        if sha and hashlib.sha256(data).hexdigest() != sha:
            print(f"{name}: checksum mismatch, not saved", file=sys.stderr)
            return 1
        dst.write_bytes(data)
        print(f"{name}: saved ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
