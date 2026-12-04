"""Generic routing, binding and migration; all model-facing traffic here is a loopback fixture."""

import json, os, sqlite3, sys
from pathlib import Path
from urllib.error import HTTPError
import pytest
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from routes import RouteGuard, CLOUDS
from offline_lab import Lab
from inkharbor import default_data_root


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    p = tmp_path / "cli"
    p.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(p))
    for k in ("ANTHROPIC_BASE_URL", *CLOUDS):
        monkeypatch.delenv(k, raising=False)

    def write(env):
        (p / "settings.json").write_text(json.dumps({"env": env}), "utf-8")
        return RouteGuard().check()

    return write


@pytest.mark.parametrize(
    "value,label",
    [
        (None, "Claude Code 默认连接"),
        ("https://model-one.example/anthropic", "model-one.example"),
        ("https://unrelated.example:9443/v2", "unrelated.example"),
        ("http://localhost:8787/proxy", "本机代理 · localhost:8787"),
        ("http://[::1]:3456", "本机代理 · [::1]:3456"),
    ],
)
def test_independent_supported_routes(cfg, value, label):
    h = cfg({"ANTHROPIC_BASE_URL": value} if value else {})
    assert h["ready"] and h["route"] == label and len(h["routeId"]) == 64


@pytest.mark.parametrize("flag,label", CLOUDS.items())
def test_cloud_native_configuration(cfg, flag, label):
    assert cfg({flag: "1"})["route"] == label
    assert not cfg({flag: "1", "ANTHROPIC_BASE_URL": "https://custom.example"})["ready"]


@pytest.mark.parametrize(
    "bad",
    [
        "http://remote.example",
        "https://" + "user:pass" + "@remote.example",
        "https://a.example/?key=hidden",
        "https://a.example/#fragment",
        "bad route",
        "https://a.example:0",
        "https://a.example:99999",
        "file:///tmp/demo",
    ],
)
def test_unusable_or_secret_bearing_routes_never_echo(cfg, bad):
    h = cfg({"ANTHROPIC_BASE_URL": bad})
    assert not h["ready"] and bad not in json.dumps(h, ensure_ascii=False)


def test_endpoint_path_bound_but_never_displayed(cfg):
    a = cfg(
        {
            "ANTHROPIC_BASE_URL": "https://gateway.example/client-one",
            "ANTHROPIC_AUTH_TOKEN": "test-only",
        }
    )
    b = cfg({"ANTHROPIC_BASE_URL": "https://gateway.example/client-two"})
    assert (
        a["route"] == b["route"]
        and a["routeId"] != b["routeId"]
        and "client-one" not in json.dumps(a)
        and "test-only" not in json.dumps(a)
    )


def test_exact_data_location_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_data_root() == tmp_path / "InkHarbor"
    old = tmp_path / "PingDesk"
    old.mkdir()
    (old / "history.sqlite3").touch()
    assert default_data_root() == old
    new = tmp_path / "InkHarbor"
    new.mkdir()
    (new / "history.sqlite3").touch()
    assert default_data_root() == new


def test_general_cc_switch_routing_and_no_cross_provider_context(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        h = lab.api("health")
        assert h["route"] == "CC Switch → 示例供应商"
        cid = lab.api("chats", "POST", {})["id"]
        assert lab.finish(lab.turn(cid, "Remember PINE-27"))[0]["state"] == "done"
        before = len(lab.mock.calls)
        with sqlite3.connect(lab.cc / "cc-switch.db") as db:
            db.execute(
                "update providers set id='another',name='另一供应商',settings_config=?",
                (
                    json.dumps(
                        {
                            "env": {
                                "ANTHROPIC_BASE_URL": "https://other.example/custom/base"
                            }
                        }
                    ),
                ),
            )
        (lab.cc / "settings.json").write_text('{"currentProviderClaude":"another"}')
        now = lab.api("health")
        assert (
            now["ready"]
            and now["route"] == "CC Switch → 另一供应商"
            and h["routeId"] != now["routeId"]
        )
        with pytest.raises(HTTPError) as e:
            lab.turn(cid, "do not share old history")
        assert e.value.code == 409
        new = lab.api("chats", "POST", {})["id"]
        with pytest.raises(HTTPError) as e:
            lab.api(
                "chats/" + new + "/turn",
                "POST",
                {"text": "stale selection", "expectedRoute": h["routeId"]},
            )
        assert (
            e.value.code == 409
            and len(lab.mock.calls) == before
            and not lab.api("chats/" + new)["messages"]
        )
        assert (
            lab.finish(lab.turn(new, "RECALL_MARKER"))[0]["state"] == "done"
            and not lab.mock.calls[-1]["prior_marker"]
        )
        assert len(lab.api("chats/" + cid)["messages"]) == 2
    finally:
        lab.close()


def test_old_chat_requires_consent_before_actual_resume(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        c = lab.api("chats", "POST", {})["id"]
        lab.finish(lab.turn(c, "Remember PINE-27"))
        count = len(lab.mock.calls)
        with sqlite3.connect(lab.data / "history.sqlite3") as db:
            db.execute("update chats set route_key=null where id=?", (c,))
        with pytest.raises(HTTPError) as e:
            lab.turn(c, "RECALL_MARKER")
        assert e.value.code == 409 and len(lab.mock.calls) == count
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge", headless=True)
            pg = br.new_page(locale="zh-CN")
            pg.goto(lab.origin + "/#key=" + lab.key)
            box = pg.get_by_role("textbox", name="消息", exact=True)
            box.fill("RECALL_MARKER")
            pg.get_by_role("button", name="发送", exact=True).click()
            expect(
                pg.get_by_role("dialog", name="用当前连接继续旧对话？")
            ).to_be_visible()
            pg.get_by_role("button", name="取消", exact=True).click()
            assert len(lab.mock.calls) == count
            pg.get_by_role("button", name="发送", exact=True).click()
            pg.get_by_role("button", name="确认连接并发送").click()
            expect(pg.get_by_text("记得：PINE-27。", exact=True)).to_be_visible(
                timeout=25000
            )
            br.close()
        assert not lab.api("chats/" + c)["needsRouteConfirmation"]
    finally:
        lab.close()
