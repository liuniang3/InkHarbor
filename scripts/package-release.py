"""Create a distribution from four fixed assets; never archive a user's working directory."""

import json, sys, zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app_version import VERSION
from update_crypto import manifest, sha_file


def package(d):
    m = manifest(
        (d / "update.json").read_bytes(), (d / "update.sig").read_bytes(), "v" + VERSION
    )
    exe = d / "PingDesk.exe"
    if exe.stat().st_size != m["bytes"] or sha_file(exe) != m["sha256"]:
        raise ValueError("Unsigned or mismatching EXE")
    p = d / f"PingDesk-{VERSION}-Windows.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.write(exe, "PingDesk.exe")
        z.write(root / "packaging/NowCoding-验证.cmd", "NowCoding-验证.cmd")
        z.write(root / "README.md", "使用说明.md")
        z.write(root / "web/notices.txt", "第三方许可.txt")
    return p


if __name__ == "__main__":
    print(package(Path(sys.argv[1]).resolve()).name)
