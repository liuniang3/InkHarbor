"""Synthetic routing only. Browser/CLI integration uses a loopback fixture, not any account."""

import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.error import HTTPError

import pytest
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import NOW_PROVIDER, RouteGuard
from offline_lab import Lab


@pytest.fixture
def route(tmp_path, monkeypatch):
    cfg, cc = tmp_path / ".claude", tmp_path / ".cc-switch"
    cfg.mkdir()
    cc.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    for k in (
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_MANTLE",
    ):
        monkeypatch.delenv(k, raising=False)
    (cfg / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9999"}}), "utf-8"
    )
    dev = cc / "settings.json"
    dev.write_text(json.dumps({"currentProviderClaude": "active"}), "utf-8")
    db = sqlite3.connect(cc / "cc-switch.db", isolation_level=None)
    db.executescript(
        "create table proxy_config(app_type,listen_address,listen_port,auto_failover_enabled,enabled,proxy_enabled);create table providers(id,app_type,is_current,name,website_url,settings_config,meta);create table provider_endpoints(provider_id,app_type,url);insert into proxy_config values('claude','127.0.0.1',9999,0,1,1);"
    )
    for id_, selected in [("duplicate", 0), ("active", 1)]:
        db.execute(
            "insert into providers values(?,'claude',?,?,?,?,'{}')",
            (
                id_,
                selected,
                NOW_PROVIDER,
                "https://nowcoding.ai",
                json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://nowcoding.ai/"}}),
            ),
        )
    yield RouteGuard(True), db, dev, cfg
    db.close()


@pytest.mark.parametrize(
    "mismatch",
    [
        "failover",
        "proxy-disabled",
        "takeover-disabled",
        "different-port",
        "different-address",
        "label",
        "website",
        "host-lookalike",
        "path",
        "user-info",
        "native-format",
        "alternate-endpoint",
        "duplicate-current",
        "device-disagrees",
        "device-missing",
        "direct-now",
        "direct-ping",
        "no-current",
        "env-conflict",
        "other-cloud",
        "old-schema",
    ],
)
def test_verification_fails_closed(route, monkeypatch, mismatch):
    guard, db, dev, cfg = route
    assert guard.check()["ready"] and not RouteGuard().check()["ready"]
    sql = {
        "failover": "update proxy_config set auto_failover_enabled=1",
        "proxy-disabled": "update proxy_config set proxy_enabled=0",
        "takeover-disabled": "update proxy_config set enabled=0",
        "different-port": "update proxy_config set listen_port=9998",
        "different-address": "update proxy_config set listen_address='::1'",
        "label": "update providers set name='another provider'",
        "website": "update providers set website_url='https://example.invalid'",
        "native-format": 'update providers set meta=\'{"apiFormat":"openai_chat"}\'',
        "alternate-endpoint": "insert into provider_endpoints values('active','claude','https://elsewhere.invalid')",
        "duplicate-current": "update providers set is_current=1",
        "no-current": "update providers set is_current=0",
        "old-schema": "drop table provider_endpoints",
    }
    if mismatch in sql:
        db.execute(sql[mismatch])
    elif mismatch in ("host-lookalike", "path", "user-info"):
        bad = {
            "host-lookalike": "https://nowcoding.ai.x.invalid",
            "path": "https://nowcoding.ai/else",
            "user-info": "https://@nowcoding.ai",
        }[mismatch]
        db.execute(
            "update providers set settings_config=?",
            (json.dumps({"env": {"ANTHROPIC_BASE_URL": bad}}),),
        )
    elif mismatch.startswith("device-"):
        dev.write_text(
            json.dumps(
                {}
                if mismatch == "device-missing"
                else {"currentProviderClaude": "duplicate"}
            ),
            "utf-8",
        )
    elif mismatch.startswith("direct-"):
        (cfg / "settings.json").write_text(
            json.dumps(
                {
                    "env": {
                        "ANTHROPIC_BASE_URL": (
                            "https://nowcoding.ai"
                            if mismatch == "direct-now"
                            else "https://api.pingcodes.cc"
                        )
                    }
                }
            ),
            "utf-8",
        )
    elif mismatch == "env-conflict":
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:2111")
    elif mismatch == "other-cloud":
        monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "1")
    else:
        assert False, mismatch
    assert not guard.check()["ready"]


def test_pin_exact_current_duplicate_per_instance(route):
    guard, db, dev, _ = route
    assert guard.check()["route"] == "CC Switch → Now Coding 全球加速"
    db.execute("update providers set is_current=(id='duplicate')")
    dev.write_text('{"currentProviderClaude":"duplicate"}')
    assert not guard.check()["ready"]
    assert RouteGuard(True).check()["ready"]
    db.execute("update providers set is_current=(id='active')")
    dev.write_text('{"currentProviderClaude":"active"}')
    assert guard.check()["ready"]


def test_verification_ui_rechecks_and_history_is_separate(tmp_path):
    lab = Lab(tmp_path, os.getenv("PINGDESK_TEST_EXE"), verify_nowcoding=True)
    try:
        h = lab.api("health")
        assert h["ready"] and h["verification"] and h["provider"] == NOW_PROVIDER
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="msedge", headless=True)
            pg = b.new_page(locale="zh-CN")
            pg.goto(lab.origin + "/#key=" + lab.key)
            expect(
                pg.get_by_role("button", name="Now Coding 验证模式", exact=True)
            ).to_be_visible()
            expect(pg.get_by_role("button", name="PingCodes 已配置")).to_have_count(0)
            pg.get_by_role("button", name="连接与设置", exact=True).click()
            expect(
                pg.get_by_text("CC Switch → Now Coding 全球加速", exact=True)
            ).to_be_visible()
            expect(
                pg.get_by_role("heading", name="Now Coding 独立验证")
            ).to_be_visible()
            pg.get_by_role("button", name="重新检测", exact=True).click()
            expect(
                pg.get_by_role("status").filter(
                    has_text="已识别 Now Coding 全球加速 配置"
                )
            ).to_be_visible()
            b.close()
        assert not lab.mock.calls
        cid = lab.api("chats", "POST", {})["id"]
        # A cached ready banner is not a send authorization.
        with sqlite3.connect(lab.cc / "cc-switch.db") as db:
            db.execute("update proxy_config set auto_failover_enabled=1")
        with pytest.raises(HTTPError) as err:
            lab.turn(cid, "never submit")
        assert (
            err.value.code == 412
            and not lab.mock.calls
            and not lab.api("chats/" + cid)["messages"]
        )
        with sqlite3.connect(lab.cc / "cc-switch.db") as db:
            db.execute("update proxy_config set auto_failover_enabled=0")
        s, _ = lab.finish(lab.turn(cid, "MOCK_429"))
        assert (
            s["state"] == "error"
            and "限流" in s["note"]
            and "PingCodes" not in s["note"]
            and len(lab.mock.calls) == 1
        )
        lab.halt()
        lab.verification = False
        lab.start()
        assert not lab.api("health")["ready"] and not lab.api("chats")["chats"]
        with pytest.raises(HTTPError) as err:
            lab.api("preferences", "PATCH", {"verification": True})
        assert err.value.code == 400 and not lab.api("health")["verification"]
        with pytest.raises(HTTPError) as err:
            lab.api("chats/" + cid)
        assert err.value.code == 404 and len(lab.mock.calls) == 1
        other = lab.api("chats", "POST", {})["id"]
        lab.halt()
        lab.verification = True
        lab.start()
        assert (
            lab.api("health")["ready"]
            and {c["id"] for c in lab.api("chats")["chats"]} == {cid}
            and other != cid
        )
    finally:
        lab.close()
