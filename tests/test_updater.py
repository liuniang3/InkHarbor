"""Updater safety tests: published endpoints are never used by this suite."""

import hashlib, json, os, struct, sys, threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_crypto as crypto, update_feed as network, update_install as install
from app_version import REPOSITORY, VERSION
from engine import Problem
from offline_lab import Lab


@pytest.fixture
def signed(monkeypatch):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    import base64

    sk = ec.generate_private_key(ec.SECP256R1())
    pub = sk.public_key().public_numbers()
    blob = base64.b64encode(
        struct.pack("<II", 0x31534345, 32)
        + pub.x.to_bytes(32, "big")
        + pub.y.to_bytes(32, "big")
    ).decode()
    verify = crypto.verified_signature
    monkeypatch.setattr(crypto, "verified_signature", lambda b, s: verify(b, s, blob))

    def make(**kw):
        d = {
            "schema": 1,
            "product": "InkHarbor",
            "repository": REPOSITORY,
            "channel": "stable",
            "platform": "windows-x64",
            "version": "2.0.0",
            "asset": "InkHarbor.exe",
            "bytes": 4,
            "sha256": hashlib.sha256(b"good").hexdigest(),
            **kw,
        }
        b = json.dumps(d).encode()
        r, s = utils.decode_dss_signature(sk.sign(b, ec.ECDSA(hashes.SHA256())))
        return b, r.to_bytes(32, "big") + s.to_bytes(32, "big")

    return make


@pytest.mark.skipif(os.name != "nt", reason="Windows CNG")
def test_cng_signed_manifest_and_tamper(signed):
    raw, sig = signed()
    assert crypto.manifest(raw, sig, "v2.0.0")["bytes"] == 4
    for b, s, t in (
        (raw + b" ", sig, "v2.0.0"),
        (raw, sig[:-1], "v2.0.0"),
        (raw, b"0" * 64, "v2.0.0"),
        (raw, sig, "v2.1.0"),
    ):
        with pytest.raises(Problem):
            crypto.manifest(b, s, t)


@pytest.mark.parametrize(
    "fields",
    [
        {"schema": True},
        {"repository": "elsewhere/app"},
        {"platform": "linux"},
        {"asset": "../bad.exe"},
        {"bytes": True},
        {"bytes": crypto.MAX_EXE + 1},
        {"sha256": "xyz"},
        {"channel": "beta"},
        {"version": "1.02.3"},
        {"url": "https://example.invalid"},
    ],
)
def test_even_signed_invalid_metadata_rejected(signed, fields):
    with pytest.raises(Problem):
        crypto.manifest(*signed(**fields))


def test_latest_asset_ids_and_length(signed, monkeypatch):
    raw, sig = signed()
    metadata = {
        "tag_name": "v2.0.0",
        "draft": False,
        "prerelease": False,
        "assets": [
            {"id": 1, "name": "update.json", "state": "uploaded", "size": len(raw)},
            {"id": 2, "name": "update.sig", "state": "uploaded", "size": 64},
            {"id": 3, "name": "InkHarbor.exe", "state": "uploaded", "size": 4},
        ],
    }
    paths = []

    def query(path, limit):
        paths.append(path)
        return {
            "latest": json.dumps(metadata).encode(),
            "assets/1": raw,
            "assets/2": sig,
        }[path]

    monkeypatch.setattr(network, "query", query)
    assert network.Feed().latest()[-1] == 3 and paths == [
        "latest",
        "assets/1",
        "assets/2",
    ]
    metadata["assets"][2]["size"] = 5
    with pytest.raises(Problem):
        network.Feed().latest()
    metadata["prerelease"] = True
    with pytest.raises(Problem):
        network.Feed().latest()


def test_github_child_does_not_receive_model_or_ci_credentials(monkeypatch):
    for k in (
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_API_KEY",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_DEBUG",
        "CLAUDE_CONFIG_DIR",
        "CC_SWITCH_PASSWORD",
        "GIT_TRACE_CURL",
    ):
        monkeypatch.setenv(k, "test-only")
    filtered = network.gh_environment()
    assert "test-only" not in filtered.values() and filtered["GH_HOST"] == "github.com"


@pytest.mark.parametrize("case", ["hash", "short", "stale", "same", "older", "busy"])
def test_preinstall_validation_preserves_old_exe_and_data(
    tmp_path, monkeypatch, signed, case
):
    target = tmp_path / "InkHarbor.exe"
    target.write_bytes(b"original")
    root = tmp_path / "data"
    root.mkdir()
    history = root / "history.sqlite3"
    history.write_bytes(b"not touched")
    up = install.Updater(root, [])
    desk = SimpleNamespace(
        closing=False,
        active=SimpleNamespace(state="running") if case == "busy" else None,
        lock=threading.RLock(),
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(target))
    ver = VERSION if case == "same" else "1.0.0" if case == "older" else "2.0.0"
    raw, sig = signed(version=ver)
    m = crypto.manifest(raw, sig)
    up.feed.latest = Mock(return_value=(m, raw, sig, 1))
    up.feed.download = lambda a, s, f: f.write(b"x" if case == "short" else b"fail")
    monkeypatch.setattr(
        install, "start_app", lambda *args: pytest.fail("must not launch")
    )
    with pytest.raises(Problem):
        up.install("3.0.0" if case == "stale" else ver, desk)
    assert (
        target.read_bytes() == b"original"
        and history.read_bytes() == b"not touched"
        and not list(tmp_path.glob(".inkharbor-update-*"))
        and not desk.closing
    )
    if case == "busy":
        up.feed.latest.assert_not_called()


def test_failed_start_restores_previous_executable(tmp_path, monkeypatch):
    target = tmp_path / "InkHarbor.exe"
    target.write_bytes(b"OLD")
    stage = install.new_stage(tmp_path)
    (stage / "InkHarbor.exe").write_bytes(b"NEW")
    (stage / "from.sha256").write_text(crypto.sha_file(target))
    root = tmp_path / "history"
    root.mkdir()
    (root / "untouched").write_bytes(b"history")
    seen = []

    def launch(t, args):
        seen.append((t.read_bytes(), list(args)))
        return SimpleNamespace(poll=lambda: 1)

    monkeypatch.setattr(install, "start_app", launch)
    mode = ["--no-browser", "--data-dir", str(root)]
    result = install.swap_and_restart(
        stage,
        target,
        {"sha256": crypto.sha_file(stage / "InkHarbor.exe"), "version": "2.0.0"},
        mode,
        root,
    )
    assert (
        result == "restored"
        and target.read_bytes() == b"OLD"
        and seen[0][0] == b"NEW"
        and seen[1] == (b"OLD", mode)
        and (root / "untouched").read_bytes() == b"history"
        and "恢复旧版" in install.status_file(root)
    )


def test_safe_cleanup_does_not_remove_unknown_files(tmp_path):
    stage = install.new_stage(tmp_path)
    (stage / "other.txt").write_text("keep")
    assert not install.cleanup(stage) and (stage / "other.txt").exists()
    assert not install.cleanup(tmp_path)


def test_browser_update_error_and_authenticated_control(tmp_path):
    from playwright.sync_api import sync_playwright, expect
    from urllib.error import HTTPError

    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        for action, obj in [
            ("check", {"url": "https://example.invalid"}),
            ("install", {"version": "2.0.0", "asset": "foo"}),
        ]:
            with pytest.raises(HTTPError) as ex:
                lab.api("updates/" + action, "POST", obj)
            assert ex.value.code == 400
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge", headless=True)
            pg = br.new_page(locale="zh-CN")
            pg.goto(lab.origin + "/#key=" + lab.key)
            pg.get_by_role("button", name="连接与设置", exact=True).click()
            sect = pg.get_by_role("region", name="软件更新")
            expect(sect).to_be_visible()
            pg.get_by_role("button", name="检查更新", exact=True).click()
            expect(sect.locator(".updateNote")).to_contain_text("GitHub", timeout=18000)
            expect(
                sect.get_by_role("button", name="下载并安装", exact=False)
            ).to_have_count(0)
            br.close()
        assert not lab.mock.calls
    finally:
        lab.close()


@pytest.mark.parametrize(
    "path,accept",
    [
        ("latest", "application/vnd.github+json"),
        ("assets/1", "application/octet-stream"),
    ],
)
def test_gh_asset_transport_uses_binary_media_type(tmp_path, monkeypatch, path, accept):
    import io

    monkeypatch.setattr(network, "gh_binary", lambda: tmp_path / "gh.exe")
    calls = []

    class Process:
        def __init__(self, args, **kw):
            calls.append(args)
            self.stdout = io.BytesIO(b"abc")

        def wait(self):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(network.subprocess, "Popen", Process)
    assert network.query(path, 3) == b"abc"
    assert (
        calls[0][calls[0].index("-H") + 1] == "Accept: " + accept
        and calls[0][-1] == "repos/" + REPOSITORY + "/releases/" + path
    )


def test_segmented_downloader_preserves_order_and_bounds(monkeypatch):
    import io, threading

    size = 3 * 1024 * 1024 + 17
    data = os.urandom(size)
    seen = set()
    lock = threading.Lock()

    def chunk(path, cap, **kw):
        a, b = kw["byte_range"]
        assert path == "assets/42" and b - a + 1 == cap <= 512 * 1024
        with lock:
            seen.add(a)
        return data[a : b + 1]

    monkeypatch.setattr(network, "query", chunk)
    out = io.BytesIO()
    assert (
        network.Feed().download(42, size, out) == size
        and out.getvalue() == data
        and len(seen) == 7
    )


def test_segmented_downloader_protocol_fallback_and_short(monkeypatch):
    import io

    size = 512 * 1024 + 10
    out = io.BytesIO()

    def fallback(path, cap, **kw):
        if kw.get("byte_range"):
            raise network.RangeUnsupported()
        return kw["output"].write(b"a" * cap)

    monkeypatch.setattr(network, "query", fallback)
    assert network.Feed().download(5, size, out) == size
    monkeypatch.setattr(network, "query", lambda *a, **kw: b"")
    with pytest.raises(Problem):
        network.Feed().download(5, size, io.BytesIO())
