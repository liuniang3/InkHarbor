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


def live_state(sid="fixture", **extra):
    return {"version": 1, "apps": {
        "claude": {"mode": "proxy", "attached": True, "proxy_route": sid, **extra},
        "claude-desktop": {"mode": "proxy", "attached": True, "proxy_route": "desktop"},
    }}


def write_live(cc, state):
    stage = cc / "live-stage.json"
    stage.write_text(json.dumps(state), encoding="utf-8")
    stage.replace(cc / "live-state.json")


@pytest.fixture
def cc_proxy(cfg, tmp_path):
    cc = tmp_path / ".cc-switch"
    cc.mkdir()
    (cc / "settings.json").write_text('{"currentProviderClaude":"fixture"}')
    with sqlite3.connect(cc / "cc-switch.db") as db:
        db.executescript("""
            create table providers(id,app_type,name,settings_config,is_current);
            create table proxy_config(app_type,listen_address,listen_port,auto_failover_enabled,enabled,proxy_enabled);
            insert into proxy_config values('claude','127.0.0.1',8082,0,1,1);
            insert into providers values('fixture','claude','Direct A','{}',1),
                ('other','claude','Provider · B','{}',0), ('desktop','claude-desktop','Other app','{}',1);
            pragma user_version=27;
        """)
    return cc, lambda: cfg({"ANTHROPIC_BASE_URL": "http://127.0.0.1:8082"})


@pytest.mark.parametrize("state", [
    None, "malformed", {}, {"version": 2}, {**live_state(), "version": True},
    {"version": 1, "apps": {"claude-desktop": live_state()["apps"]["claude"]}},
    live_state("desktop"), live_state("unknown"), live_state(None), live_state("  "),
    live_state(mode="direct"), live_state(attached=False), live_state(attached=1),
    live_state(pending={"op": "route"}), live_state(stack={"enabled": True}),
    live_state(stack=None),
])
def test_unconfirmed_live_state_never_uses_direct_or_other_app(cc_proxy, state):
    cc, check = cc_proxy
    if state == "malformed":
        (cc / "live-state.json").write_text("{")
    elif state is not None:
        write_live(cc, state)
    h = check()
    assert not h["ready"] and h["routeId"] is None and h["route"] == "未确认"
    assert "Direct A" not in str(h) and "Other app" not in str(h)


def test_live_label_not_identity_and_listener_still_checked(cc_proxy):
    cc, check = cc_proxy
    write_live(cc, live_state("other", contract={"key": "not-for-display"}))
    h = check()
    assert h["route"] == "CC Switch → Provider · B" and "not-for-display" not in str(h)
    with sqlite3.connect(cc / "cc-switch.db") as db:
        db.execute("update providers set name='A secret · label' where id='other'")
    renamed = check()
    assert renamed["routeId"] == h["routeId"] and "secret" not in renamed["route"]
    with sqlite3.connect(cc / "cc-switch.db") as db:
        db.execute("update proxy_config set auto_failover_enabled=1")
    assert not check()["ready"]
    with sqlite3.connect(cc / "cc-switch.db") as db:
        db.execute("update proxy_config set auto_failover_enabled=0, proxy_enabled=0")
    assert not check()["ready"]
    with sqlite3.connect(cc / "cc-switch.db") as db:
        db.execute("update proxy_config set proxy_enabled=1, listen_port=9999")
    assert check()["route"] == "本机代理 · 127.0.0.1:8082"


def test_live_switch_updates_foreground_ui_and_protects_native_history(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        # Old InkHarbor used this single-pointer hash even on a dual-pointer installation.
        legacy = lab.api("health")["routeId"]
        legacy_chat = lab.api("chats", "POST", {})["id"]
        lab.finish(lab.turn(legacy_chat, "legacy marker"))
        with sqlite3.connect(lab.cc / "cc-switch.db") as db:
            db.execute("insert into providers(id,app_type,name,settings_config,is_current) "
                       "select 'other',app_type,'线路 · B',settings_config,0 from providers")
            db.execute("pragma user_version=27")
        write_live(lab.cc, live_state())
        first = lab.api("health")
        assert first["ready"] and first["routeId"] != legacy
        count = len(lab.mock.calls)
        with pytest.raises(HTTPError) as err:
            lab.turn(legacy_chat, "do not silently trust an old binding")
        assert err.value.code == 409 and len(lab.mock.calls) == count
        old = lab.api("chats", "POST", {})["id"]
        assert lab.finish(lab.turn(old, "Remember PINE-27"))[0]["state"] == "done"
        before, token_counts = len(lab.mock.calls), lab.mock.token_counts
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            pg = browser.new_page(locale="zh-CN")
            paths = []
            pg.on("request", lambda req: paths.append(req.url.split("/api/")[-1]))
            pg.clock.install(time="2030-01-01T00:00:00Z")
            pg.clock.pause_at("2030-01-01T00:00:01Z")
            pg.goto(lab.origin + "/#key=" + lab.key)
            label = pg.get_by_role("button", name="查看当前 CLI 连接")
            expect(label).to_contain_text(first["route"])
            # Hold an old health response. Restore/focus must read fresh even
            # while this request is pending, and its late reply cannot undo B.
            held = []
            pg.route("**/api/health", lambda route: held.append(route) if not held else route.continue_())
            with pg.expect_event("request", predicate=lambda r: r.url.endswith("/api/health")):
                pg.clock.fast_forward(3050)
            write_live(lab.cc, live_state("other"))  # both direct pointers remain fixed on A
            paths.clear()
            pg.evaluate("window.dispatchEvent(new Event('focus'))")
            pg.clock.fast_forward(100)
            expect(label).to_contain_text("CC Switch → 线路 · B")
            assert held
            with pg.expect_event("requestfinished", predicate=lambda r: r.url.endswith("/api/health")):
                held[0].fulfill(json=first)
            # Two animation frames give React a render turn even with the paused clock.
            pg.clock.run_for(50)
            expect(label).to_contain_text("线路 · B")
            second = lab.api("health"); assert second["routeId"] != first["routeId"]
            for cid, suffix, payload in [
                (old, "turn", {"text": "must stay local", "expectedRoute": second["routeId"]}),
                (old, "terminal", {"confirmNative": True, "expectedRoute": second["routeId"]}),
                (old, "context-usage", {"model": "default", "expectedRoute": second["routeId"]}),
            ]:
                with pytest.raises(HTTPError) as err:
                    lab.api(f"chats/{cid}/{suffix}", "POST", payload)
                assert err.value.code == 409
            new = lab.api("chats", "POST", {})["id"]
            with pytest.raises(HTTPError) as err:
                lab.api(f"chats/{new}/turn", "POST", {"text": "stale screen", "expectedRoute": first["routeId"]})
            assert err.value.code == 409 and not lab.api(f"chats/{new}")["messages"]
            assert len(lab.mock.calls) == before and lab.mock.token_counts == token_counts
            assert lab.finish(lab.turn(new, "RECALL_MARKER"))[0]["state"] == "done"
            assert not lab.mock.calls[-1]["prior_marker"]
            write_live(lab.cc, live_state())
            pg.clock.fast_forward(3050)  # visible idle polling, no focus event
            expect(label).to_contain_text(first["route"])
            assert lab.api("health")["routeId"] == first["routeId"]
            assert "check" not in paths and "chats" not in paths
            browser.close()
        assert lab.finish(lab.turn(old, "RECALL_MARKER"))[0]["state"] == "done"
        assert lab.mock.calls[-1]["prior_marker"]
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
