"""Verify a fixed ECDSA P-256 public key via Windows CNG. No signing ability in the app."""

import base64, ctypes as c, hashlib, json, os, re
from app_version import EXE, LEGACY_EXE, LEGACY_PRODUCT, LEGACY_REPOSITORY, PRODUCT, REPOSITORY
from update_pin import PUBLIC_BLOB
from engine import Problem

MAX_EXE = 128 * 1024 * 1024
SIG_BYTES = 64
MANIFEST_LIMIT = 4096


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", value
    ):
        raise Problem("发布版本号无效，未更新。", 422)
    return tuple(map(int, value.split(".")))


def sha_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verified_signature(raw, sig, public=PUBLIC_BLOB):
    if os.name != "nt" or len(sig) != 64 or not 0 < len(raw) <= MANIFEST_LIMIT:
        return False
    blob = base64.b64decode(public, validate=True)
    if len(blob) != 72 or blob[:8] != b"ECS1\x20\0\0\0":
        return False
    lib = c.WinDLL("bcrypt.dll", winmode=0x800)
    handle = c.c_void_p
    u = c.c_ulong
    p = c.c_void_p
    ws = c.c_wchar_p

    def fn(n, *args):
        f = getattr(lib, n)
        f.argtypes = args
        f.restype = c.c_long
        return f

    op = fn("BCryptOpenAlgorithmProvider", c.POINTER(handle), ws, ws, u)
    imp = fn("BCryptImportKeyPair", handle, handle, ws, c.POINTER(handle), p, u, u)
    verify = fn("BCryptVerifySignature", handle, p, p, u, p, u, u)
    destroy = fn("BCryptDestroyKey", handle)
    close = fn("BCryptCloseAlgorithmProvider", handle, u)
    alg = handle()
    key = handle()
    try:
        return (
            op(c.byref(alg), "ECDSA_P256", None, 0) == 0
            and imp(alg, None, "ECCPUBLICBLOB", c.byref(key), blob, len(blob), 0) == 0
            and verify(key, None, hashlib.sha256(raw).digest(), 32, sig, len(sig), 0)
            == 0
        )
    finally:
        if key:
            destroy(key)
        if alg:
            close(alg, 0)


def manifest(raw, sig, tag=None, *, legacy=False):
    if not verified_signature(raw, sig):
        raise Problem("更新签名无效，已拒绝安装。", 422)
    try:
        d = json.loads(raw)
        expected = {
            "schema": 1,
            "product": LEGACY_PRODUCT if legacy else PRODUCT,
            "repository": LEGACY_REPOSITORY if legacy else REPOSITORY,
            "channel": "stable",
            "platform": "windows-x64",
            "asset": LEGACY_EXE if legacy else EXE,
        }
        if (
            not isinstance(d, dict)
            or set(d) != set(expected) | {"version", "bytes", "sha256"}
            or any(d[k] != v or type(d[k]) is not type(v) for k, v in expected.items())
        ):
            raise ValueError()
        version_key(d["version"])
        if tag is not None and tag != "v" + d["version"]:
            raise ValueError()
        if (
            type(d["bytes"]) is not int
            or not 0 < d["bytes"] <= MAX_EXE
            or not re.fullmatch("[a-f0-9]{64}", d["sha256"])
        ):
            raise ValueError()
        return d
    except (KeyError, ValueError, TypeError):
        raise Problem("签名清单与此安装包或发布标签不一致。", 422)
