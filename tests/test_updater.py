"""Updater safety tests: published endpoints are never used by this suite."""

import hashlib, json, os, struct, sys, threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_crypto as crypto, update_feed as network, update_install as install
from app_version import EXE, LEGACY_EXE, LEGACY_PRODUCT, LEGACY_REPOSITORY, PRODUCT, REPOSITORY, VERSION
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
            "product": PRODUCT,
            "repository": REPOSITORY,
            "channel": "stable",
            "platform": "windows-x64",
            "version": "2.0.0",
            "asset": EXE,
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


def test_public_latest_verifies_at_fixed_tag(signed, monkeypatch):
    raw, sig = signed()
    paths = []
    parts = {network.LATEST: raw, "download/v2.0.0/frontstage-update.sig": sig}

    def query(path, limit):
        paths.append((path, limit))
        return parts[path]

    monkeypatch.setattr(network, "query", query)
    assert network.Feed().latest()[-1] == "v2.0.0" and paths == [
        (network.LATEST, crypto.MANIFEST_LIMIT), ("download/v2.0.0/frontstage-update.sig", crypto.SIG_BYTES),
    ]
    paths.clear()
    parts[network.LATEST] = b'{"version":"../../external.invalid/file"}'
    with pytest.raises(Problem):
        network.Feed().latest()
    assert paths == [(network.LATEST, crypto.MANIFEST_LIMIT)]
    parts[network.LATEST] = raw + b" "
    with pytest.raises(Problem):
        network.Feed().latest()


def test_anonymous_transport_does_not_attach_credentials(monkeypatch):
    import io
    for key in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR"):
        monkeypatch.setenv(key, "test-only")
    called = []

    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": "3"}

        def geturl(self):
            return "https://release-assets.githubusercontent.com/fixture"

    def open_response(req, timeout):
        called.append((req.full_url, {k.lower(): v for k, v in req.header_items()}, timeout))
        return Response(b"abc")

    def opener(handler):
        assert isinstance(handler, network.GitHubRedirect)
        return SimpleNamespace(open=open_response)

    monkeypatch.setattr(network, "build_opener", opener)
    for path in (network.LATEST, "download/v2.0.0/frontstage-update.sig"):
        assert network.query(path, 3) == b"abc"
    assert [link for link,_,_ in called] == [
        f"https://github.com/{REPOSITORY}/releases/{network.LATEST}",
        f"https://github.com/{REPOSITORY}/releases/download/v2.0.0/frontstage-update.sig",
    ]
    for _,headers,timeout in called:
        assert set(headers) == {"user-agent", "accept", "accept-encoding"}
        assert headers["accept"] == "application/octet-stream" and "test-only" not in headers.values()
        assert timeout == 20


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
        has_activity=lambda: case == "busy",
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


@pytest.mark.parametrize("url", [
    "https://release-assets.githubusercontent.com.invalid/download",
    "http://github.com/unsafe",
    "https://release-assets.githubusercontent.com:8443/download",
    "https://github.com@example.invalid/asset",
    "https://user@github.com/asset",
])
def test_public_release_redirects_refuse_non_github_targets(url):
    from urllib.request import Request
    import io
    req = Request(f"https://github.com/{REPOSITORY}/releases/{network.LATEST}")
    fp = io.BytesIO()
    handler = network.GitHubRedirect()
    with pytest.raises(Problem):
        handler.redirect_request(req, fp, 302, "", {}, url)
    assert fp.closed
    good = handler.redirect_request(req, io.BytesIO(), 302, "", {}, "https://release-assets.githubusercontent.com/fixture")
    assert good.host == "release-assets.githubusercontent.com"


@pytest.mark.parametrize("kind", ["good", "too_big", "wrong_range", "unsupported"])
def test_public_binary_response_is_bounded_and_range_checked(monkeypatch, kind):
    import io
    class Response(io.BytesIO):
        status = 200 if kind == "unsupported" else 206
        headers = {"Content-Range": "bytes 1-3/9" if kind == "wrong_range" else "bytes 2-4/9"}

        def geturl(self):
            return "https://release-assets.githubusercontent.com/fixture"

    def open_response(req, timeout):
        assert req.get_header("Range") == "bytes=2-4"
        return Response(b"abcd" if kind == "too_big" else b"abc")

    monkeypatch.setattr(network, "build_opener", lambda *_: SimpleNamespace(open=open_response))
    path = "download/v2.0.0/CCFrontstage.exe"
    if kind == "good":
        assert network.query(path, 3, byte_range=(2,4)) == b"abc"
    else:
        with pytest.raises(network.RangeUnsupported if kind == "unsupported" else Problem):
            network.query(path, 3, byte_range=(2,4))


def test_segmented_downloader_preserves_order_and_bounds(monkeypatch):
    import io, threading

    size = 3 * 1024 * 1024 + 17
    data = os.urandom(size)
    seen = set()
    lock = threading.Lock()

    def chunk(path, cap, **kw):
        a, b = kw["byte_range"]
        assert path == "download/v2.0.0/CCFrontstage.exe" and b - a + 1 == cap <= 512 * 1024
        with lock:
            seen.add(a)
        return data[a : b + 1]

    monkeypatch.setattr(network, "query", chunk)
    out = io.BytesIO()
    assert (
        network.Feed().download("v2.0.0", size, out) == size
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
    assert network.Feed().download("v2.0.0", size, out) == size
    monkeypatch.setattr(network, "query", lambda *a, **kw: b"")
    with pytest.raises(Problem):
        network.Feed().download("v2.0.0", size, io.BytesIO())


@pytest.mark.skipif(os.name != "nt", reason="Windows CNG")
def test_old_identity_only_at_legacy_handoff(signed):
    old = signed(product=LEGACY_PRODUCT, repository=LEGACY_REPOSITORY, asset=LEGACY_EXE, version=VERSION)
    canonical = signed(version=VERSION)
    assert crypto.manifest(*old, "v" + VERSION, legacy=True)["asset"] == LEGACY_EXE
    assert crypto.manifest(*canonical, "v" + VERSION)["asset"] == EXE
    with pytest.raises(Problem): crypto.manifest(*old, "v" + VERSION)
    with pytest.raises(Problem): crypto.manifest(*canonical, "v" + VERSION, legacy=True)
    assert "/liuniang3/cc-frontstage/releases/latest/download/frontstage-update.json" in network.target(network.LATEST, None)
    with pytest.raises(ValueError): network.asset_path("v" + VERSION, LEGACY_EXE)


def test_only_transient_failed_segment_is_retried(monkeypatch):
    import io
    from collections import Counter
    calls=Counter(); sleeps=[]; chunk=512*1024; payload=b'A'*chunk+b'B'*chunk+b'C'
    def read(path,n,*,timeout,byte_range):
        a,b=byte_range; calls[a]+=1
        if a==chunk and calls[a]==1: raise Problem('transient',503)
        return payload[a:b+1]
    monkeypatch.setattr(network,'query',read); monkeypatch.setattr(network.time,'sleep',sleeps.append)
    out=io.BytesIO(); assert network.Feed().download('v2.0.0',len(payload),out)==len(payload)
    assert out.getvalue()==payload and calls=={0:1,chunk:2,2*chunk:1} and len(sleeps)==1


def test_update_transport_keeps_stdlib_system_proxy_resolution(monkeypatch):
    import io,urllib.request
    host='http://127.0.0.1:3128';monkeypatch.setattr(urllib.request,'getproxies',lambda:{'https':host})
    class Response(io.BytesIO):
        status=200;headers={'Content-Length':'2'}
        def geturl(self):return 'https://github.com/example'
    def opener(*handlers):
        op=urllib.request.build_opener(*handlers);assert any(isinstance(h,urllib.request.ProxyHandler) and h.proxies.get('https')==host for h in op.handlers)
        return SimpleNamespace(open=lambda *a,**kw: Response(b'ok'))
    monkeypatch.setattr(network,'build_opener',opener); assert network.query(network.LATEST,100)==b'ok'
