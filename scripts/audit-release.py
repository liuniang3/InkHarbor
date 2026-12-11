"""Pre-publish fail-closed audit. Never prints matched text or reads account configuration.
Requires Python 3.12, PyInstaller (publisher/build only), git and the public verifier.
"""

import argparse, hashlib, io, json, marshal, os, re, shutil, subprocess, sys, types, zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app_version import EXE, LEGACY_EXE, PRODUCT, REPOSITORY, UPDATE_STEM, VERSION
from update_crypto import manifest, sha_file, verified_signature

# Explicit formats, plus credential literals around common model configuration keys.
PATTERNS = {
    "private-key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "git-credential": rb"\b(?:gh[pousr]_[A-Za-z0-9]{28,}|github_pat_[A-Za-z0-9_]{40,})\b",
    "provider-credential": rb"\b(?:sk-[A-Za-z0-9_-]{26,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{24,})\b",
    "literal-auth": rb"""(?i)(?:ANTHROPIC_AUTH_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY|GITHUB_TOKEN|GH_TOKEN)["']?\s*[:=]\s*["'](?!offline-invalid-fixture["']|test-only["'])[a-z0-9._~+/=-]{18,}["']""",
    "secret-link": rb"(?i)(?:cc-?switch://[a-z0-9]|(?:feishu\.cn|larksuite\.com)/(?:base|wiki|docx)/[a-z0-9]{10,}|https?://[^/\s<>:]+:[^/\s<>@]+@|(?:x-amz-signature|x-goog-signature|access_token|api_key)=[a-z0-9%_-]{20,})",
    "bearer": rb"(?i)\bBearer [a-z0-9_.~-]{26,}",
}
RULES = {k: re.compile(v) for k, v in PATTERNS.items()}
HOME = str(Path.home())
HOME_BYTES = (
    [HOME.encode(), HOME.replace("\\", "/").encode(), HOME.encode("utf-16le")]
    if len(HOME) > 5
    else []
)


def fail(reason):
    raise RuntimeError(reason)


def scan(name, raw):
    for k, rx in RULES.items():
        if rx.search(raw):
            fail(f"Secret-like pattern {k} in {name}; content redacted.")
    if any(x.lower() in raw.lower() for x in HOME_BYTES):
        fail(f"Private local path in {name}; content redacted.")


def source_audit(src):
    allowed = set((src / "PUBLISH_FILES.txt").read_text("utf-8-sig").splitlines())
    tracked = set(
        filter(
            None,
            subprocess.check_output(["git", "-C", str(src), "ls-files", "-z"])
            .decode("utf-8")
            .split("\0"),
        )
    )
    if not allowed or tracked != allowed:
        fail("Index differs from the explicit publication allowlist.")
    # Release script additionally insists on a clean commit. Audit actual staged blobs as well as disk.
    for path in sorted(allowed):
        f = src / path
        if (
            Path(path).is_absolute()
            or ".." in Path(path).parts
            or f.is_symlink()
            or not f.resolve().is_relative_to(src.resolve())
            or not f.is_file()
        ):
            fail("Unexpected source path.")
        scan(path, f.read_bytes())
        scan(
            "index:" + path,
            subprocess.check_output(["git", "-C", str(src), "show", ":" + path]),
        )
    print(
        "Source allowlist and both working/staged contents checked:",
        len(allowed),
        "files.",
    )


def bundle_audit(d):
    raw = (d / "downloads.json").read_bytes()
    sig = (d / "downloads.sig").read_bytes()
    if not verified_signature(raw, sig):
        fail("Download package signature failed.")
    found = json.loads(raw)
    names = {f"{PRODUCT}-Setup-{VERSION}-x64.exe", f"{PRODUCT}-{VERSION}-Windows.zip"}
    expected = {"schema": 1, "product": PRODUCT, "repository": REPOSITORY,
                "platform": "windows-x64", "version": VERSION,
                "assets": {n: {"bytes": (d/n).stat().st_size, "sha256": sha_file(d/n)} for n in names}}
    if found != expected:
        fail("Installer or portable ZIP differs from the signed download manifest.")
    scan("downloads.json", raw)


def asset_audit(d):
    from PyInstaller.archive.readers import CArchiveReader

    bundle_audit(d)
    exe = d / EXE
    raw, sig = (d / (UPDATE_STEM + ".json")).read_bytes(), (d / (UPDATE_STEM + ".sig")).read_bytes()
    old_raw, old_sig = (d / "update.json").read_bytes(), (d / "update.sig").read_bytes()
    old = manifest(old_raw, old_sig, "v" + VERSION, legacy=True)
    old_exe = d / LEGACY_EXE
    if old_exe.stat().st_size != old["bytes"] or sha_file(old_exe) != old["sha256"] or old["sha256"] != sha_file(exe):
        fail("Legacy alias differs from the canonical executable.")
    scan("legacy manifest", old_raw)
    m = manifest(raw, sig, "v" + VERSION)
    if sha_file(exe) != m["sha256"] or exe.stat().st_size != m["bytes"]:
        fail("Wrong signed executable.")
    scan("manifest", raw)
    scan("exe", exe.read_bytes())
    car = CArchiveReader(str(exe))
    z = car.open_embedded_archive("PYZ.pyz")
    for mod in z.toc:
        scan("PYZ:" + mod, z.extract(mod, raw=True) or b"")
    expected_web = {
        n for n in (root / "PUBLISH_FILES.txt").read_text("utf-8-sig").splitlines()
        if n.startswith("web/")
    }
    actual_web = {n.replace("\\", "/") for n in car.toc if n.startswith(("web\\", "web/"))}
    if actual_web != expected_web:
        fail("Packed web assets differ from the publication allowlist.")
    if any(n not in car.toc or not car.extract(n).startswith(b"MZ") for n in ("CCFrontstageNative.dll", "LegacyShell.exe")):
        fail("Signed executable is missing its desktop host or registration bridge.")
    terminal_bins = {n.replace("\\", "/") for n in car.toc}
    if not {"winpty/OpenConsole.exe", "winpty/conpty.dll", "winpty/winpty.dll"} <= terminal_bins or not any(n.startswith("winpty/_winpty.") and n.endswith(".pyd") for n in terminal_bins):
        fail("Packaged native terminal is incomplete.")
    for name in car.toc:
        if name == "PYZ.pyz":
            continue
        body = car.extract(name)
        scan("archive:" + name, body)
        if name == "base_library.zip":
            with zipfile.ZipFile(io.BytesIO(body)) as sub:
                for part in sub.namelist():
                    scan("base:" + part, sub.read(part))
        if name.startswith("web\\") or name.startswith("web/"):
            rel = name.replace("\\", "/")
            expected = (root / rel).read_bytes()
            if body != expected and body.replace(b"\r\n", b"\n") != expected.replace(
                b"\r\n", b"\n"
            ):
                fail("Bundled web asset differs from source.")
    installer = d / f"{PRODUCT}-Setup-{VERSION}-x64.exe"
    seven = shutil.which("7z") or str(Path(os.getenv("ProgramFiles", "")) / "7-Zip/7z.exe")
    names = subprocess.check_output([seven, "l", "-slt", "-ba", "-sccUTF-8", str(installer)]).decode("utf-8")
    packed = {line[7:].replace("\\", "/") for line in names.splitlines() if line.startswith("Path = ")}
    icon = root / 'packaging/ccfrontstage.ico'
    icon_name = 'ccfrontstage-' + sha_file(icon)[:16] + '.ico'
    ico_entry = next((n for n in car.toc if n.replace("\\", "/") == "packaging/ccfrontstage.ico"), None)
    if not ico_entry or car.extract(ico_entry) != icon.read_bytes():
        fail("Bundled taskbar icon differs from source.")
    if packed != {icon_name, "$PLUGINSDIR/modern-wizard.bmp", "$PLUGINSDIR/nsDialogs.dll", "$PLUGINSDIR/System.dll", "CCFrontstage-install.tmp", "Uninstall.exe"}:
        fail("Unexpected NSIS installer contents.")
    scan("setup", installer.read_bytes())
    for n in sorted(packed):
        body = subprocess.check_output([seven, "x", "-so", str(installer), n])
        if not body or n == "CCFrontstage-install.tmp" and hashlib.sha256(body).hexdigest() != m["sha256"]:
            fail("Installer payload is not the signed application.")
        if n == icon_name and body != icon.read_bytes():
            fail("Installer taskbar icon differs from source.")
        scan("setup:" + n, body)
    with zipfile.ZipFile(d / f"{PRODUCT}-{VERSION}-Windows.zip") as kit:
        expected = {
            EXE,
            "使用说明.md",
            "第三方许可.txt",
        }
        if (
            len(kit.namelist()) != len(expected)
            or set(kit.namelist()) != expected
            or kit.testzip() is not None
        ):
            fail("Unexpected portable ZIP contents.")
        if hashlib.sha256(kit.read(EXE)).hexdigest() != m["sha256"]:
            fail("Wrong EXE in portable ZIP.")
        for n in expected - {EXE}:
            scan(n, kit.read(n))
    print(
        "Release signature, sha256, desktop ZIP,",
        len(car.toc),
        "PyInstaller entries and",
        len(z.toc),
        "decompressed Python modules checked.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    a = parser.parse_args()
    try:
        source_audit(a.source)
        asset_audit(a.assets)
    except Exception as e:
        print("PUBLISH AUDIT BLOCKED:", str(e), file=sys.stderr)
        sys.exit(1)
