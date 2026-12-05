"""Persistent sidebar state, local API boundaries, and the rendered project tree."""

import os, uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path
import pytest
from playwright.sync_api import expect, sync_playwright
from offline_lab import Lab


@pytest.fixture
def lab(tmp_path):
    server = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        yield server
    finally:
        server.close()


def add_project(lab, name):
    p = lab.root / name
    p.mkdir()
    return lab.api("projects", "POST", {"path": str(p)})["project"]


def add_chat(lab, title, pid=None):
    cid = lab.api("chats", "POST", {"project": pid})["id"]
    lab.api("chats/" + cid, "PATCH", {"title": title})
    return cid


def test_sidebar_persistence_and_cascade(lab):
    a, b = [add_project(lab, title)["id"] for title in ("甲", "乙")]
    ca, cb = add_chat(lab, "甲的消息", a), add_chat(lab, "乙的消息", b)
    before = lab.api("chats")["chats"]
    before_prefs = lab.api("preferences")
    assert lab.api("sidebar") == {
        "projects": {},
        "chats": {},
        "personalCollapsed": False,
    }
    a_path, b_path = "sidebar/projects/" + a, "sidebar/projects/" + b
    ca_path, cb_path = "sidebar/chats/" + ca, "sidebar/chats/" + cb
    pinned_a = lab.api(a_path, "PATCH", {"pinned": True})["pinnedAt"]
    pinned_ca = lab.api(ca_path, "PATCH", {"pinned": True})["pinnedAt"]
    assert pinned_a > 0 and pinned_ca > 0
    assert lab.api(a_path, "PATCH", {"collapsed": True}) == {
        "pinnedAt": pinned_a,
        "collapsed": True,
    }
    assert lab.api(a_path, "PATCH", {"pinned": True})["pinnedAt"] == pinned_a
    assert lab.api(ca_path, "PATCH", {"pinned": True})["pinnedAt"] == pinned_ca
    assert lab.api(b_path, "PATCH", {"collapsed": True}) == {
        "pinnedAt": None,
        "collapsed": True,
    }
    assert lab.api("sidebar/personal", "PATCH", {"collapsed": True}) == {
        "collapsed": True
    }
    assert (
        not lab.mock.calls
        and lab.api("chats")["chats"] == before
        and lab.api("preferences") == before_prefs
    )
    previous = lab.api("sidebar")
    lab.halt()
    lab.start()
    assert lab.api("sidebar") == previous
    assert lab.api(a_path, "PATCH", {"pinned": False}) == {
        "pinnedAt": None,
        "collapsed": True,
    }
    pinned_cb = lab.api(cb_path, "PATCH", {"pinned": True})["pinnedAt"]
    lab.api("chats/" + ca, "DELETE", {})
    assert lab.api("sidebar")["chats"] == {cb: pinned_cb}
    lab.api(cb_path, "PATCH", {"pinned": False})
    lab.api(a_path, "PATCH", {"collapsed": False})
    lab.api("sidebar/personal", "PATCH", {"collapsed": False})
    assert lab.api("sidebar") == {
        "projects": {b: {"pinnedAt": None, "collapsed": True}},
        "chats": {},
        "personalCollapsed": False,
    }
    assert lab.api("chats/" + cb)["project"] == b


def test_sidebar_validation_and_empty_attachment_does_not_reach_cli(lab):
    p = add_project(lab, "侧栏项目")["id"]
    c = add_chat(lab, "本机", p)
    for path, patch, code in (
        (f"sidebar/projects/{p}", {"collapsed": 1}, 400),
        (f"sidebar/projects/{p}", {"pinned": True, "name": "bad"}, 400),
        (f"sidebar/projects/{p}", {}, 400),
        (f"sidebar/chats/{c}", {"collapsed": True}, 400),
        (f"sidebar/chats/{c}", {"pinned": "false"}, 400),
        (f"sidebar/chats/{p}", {"pinned": True}, 404),
        (f"sidebar/projects/{uuid.uuid4()}", {"collapsed": True}, 404),
        ("sidebar/personal", {"pinned": True}, 400),
        (
            f"chats/{c}/turn",
            {"text": "　  ", "files": [{"name": "样例.txt", "text": "条件"}]},
            400,
        ),
    ):
        with pytest.raises(HTTPError) as e:
            lab.api(path, "POST" if path.endswith("/turn") else "PATCH", patch)
        assert e.value.code == code
    for rq, code in (
        (Request(lab.origin + "/api/sidebar"), 401),
        (
            Request(
                lab.origin + "/api/sidebar/personal",
                method="PATCH",
                data=b'{"collapsed":true}',
                headers={
                    "Authorization": "Bearer " + lab.key,
                    "Origin": "https://foreign.invalid",
                    "Content-Type": "application/json",
                },
            ),
            403,
        ),
    ):
        with pytest.raises(HTTPError) as e:
            urlopen(rq, timeout=5)
        assert e.value.code == code
    assert not lab.mock.calls and not lab.api("chats/" + c)["messages"]
    assert lab.api("sidebar") == {
        "projects": {},
        "chats": {},
        "personalCollapsed": False,
    }


def test_project_tree_pins_fold_search_and_drafts(lab):
    a, b, c = [
        add_project(lab, title)["id"] for title in ("实验记录", "产品设计", "空白项目")
    ]
    c_first = add_chat(lab, "光学布置", a)
    c_other = add_chat(lab, "离线校准", a)
    c_pin = add_chat(lab, "发布清单", b)
    add_chat(lab, "UI 验收", b)
    add_chat(lab, "个人随记")
    lab.api("preferences", "PATCH", {"lastProject": a})
    app = lambda: lab.origin + "/#key=" + lab.key
    with sync_playwright() as pw:
        br = pw.chromium.launch(
            channel="msedge" if os.name == "nt" else "chromium", headless=True
        )
        ctx = br.new_context(
            locale="zh-CN",
            viewport={"width": 1240, "height": 850},
            reduced_motion="reduce",
        )
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(app())
        nav = pg.get_by_role("navigation", name="对话记录")
        btn = lambda label, area=nav: area.get_by_role("button", name=label, exact=True)
        pinned = nav.get_by_role("region", name="置顶", exact=True)
        regular = nav.get_by_role("region", name="项目", exact=True)
        box = pg.get_by_role("textbox", name="消息", exact=True)
        find = pg.get_by_role("textbox", name="搜索对话", exact=True)
        header = pg.locator(".projectCrumb")
        chat_title = pg.locator(".crumb b")
        fold_a, fold_b = [btn(x) for x in ("实验记录", "产品设计")]
        for label in ("实验记录", "产品设计", "空白项目"):
            expect(btn(label, regular)).to_be_visible()
        expect(btn("普通对话")).to_be_visible()
        expect(btn("个人随记")).to_be_visible()
        expect(nav.locator(f"#side-children-{c}")).to_have_text("还没有对话")
        expect(btn("光学布置", regular)).to_be_visible()
        expect(btn("发布清单", regular)).to_be_visible()
        btn("光学布置").click()
        expect(header).to_have_text("实验记录")
        expect(box).to_have_value("")
        box.fill("实验对话中的草稿")
        pg.get_by_label("思考深度", exact=True).select_option("low")
        btn("发布清单").click()
        expect(header).to_have_text("产品设计")
        expect(box).to_have_value("")
        box.fill("设计对话中的草稿")
        # The pin action is reachable by keyboard and does not select another chat.
        btn("置顶对话：发布清单", regular).focus()
        pg.keyboard.press("Enter")
        expect(btn("取消置顶对话：发布清单", pinned)).to_be_focused()
        expect(btn("发布清单", pinned)).to_be_visible()
        expect(btn("发布清单")).to_have_count(1)
        expect(btn("发布清单", pinned)).to_have_attribute(
            "title", "发布清单 · 产品设计"
        )
        expect(box).to_have_value("设计对话中的草稿")
        fold_b.click()
        expect(fold_b).to_have_attribute("aria-expanded", "false")
        expect(btn("UI 验收")).to_have_count(0)
        expect(btn("发布清单", pinned)).to_be_visible()
        expect(fold_a).to_have_attribute("aria-expanded", "true")
        btn("置顶项目：产品设计").click()
        expect(btn("产品设计", pinned)).to_have_attribute("aria-expanded", "false")
        expect(btn("产品设计", regular)).to_have_count(0)
        fold_a.click()
        expect(fold_a).to_have_attribute("aria-expanded", "false")
        expect(btn("离线校准")).to_have_count(0)
        # Search all groups and only temporarily override their individual collapse states.
        find.fill("　离线校准 ")
        expect(fold_a).to_have_attribute("aria-expanded", "true")
        expect(btn("离线校准")).to_be_visible()
        expect(btn("光学布置")).to_have_count(0)
        expect(btn("产品设计")).to_have_count(0)
        pg.get_by_role("button", name="清空搜索", exact=True).click()
        expect(find).to_be_focused()
        expect(fold_a).to_have_attribute("aria-expanded", "false")
        expect(btn("产品设计", pinned)).to_have_attribute("aria-expanded", "false")
        btn("在「实验记录」中新建对话").click()
        expect(header).to_have_text("实验记录")
        expect(chat_title).to_have_text("新对话")
        expect(box).to_be_focused()
        expect(box).to_have_value("")
        box.fill("实验项目未发送的新草稿")
        btn("在「空白项目」中新建对话").click()
        expect(header).to_have_text("空白项目")
        expect(box).to_have_value("")
        btn("在「实验记录」中新建对话").click()
        expect(box).to_have_value("实验项目未发送的新草稿")
        fold_a.click()
        btn("光学布置", regular).click()
        expect(box).to_have_value("实验对话中的草稿")
        expect(pg.get_by_label("思考深度", exact=True)).to_have_value("low")
        btn("发布清单", pinned).click()
        expect(box).to_have_value("设计对话中的草稿")
        expect(header).to_have_text("产品设计")
        fold_a.click()
        expect(fold_a).to_have_attribute("aria-expanded", "false")
        shot = os.getenv("INKHARBOR_SIDEBAR_SCREENSHOT")
        if shot:
            pg.screenshot(path=str(Path(shot)))
        assert not lab.mock.calls
        assert {row["id"] for row in lab.api("chats")["chats"]} >= {
            c_first,
            c_other,
            c_pin,
        }
        pg.goto("about:blank")
        lab.halt()
        lab.start()
        pg.goto(app())
        expect(fold_a).to_have_attribute("aria-expanded", "false")
        expect(btn("产品设计", pinned)).to_have_attribute("aria-expanded", "false")
        expect(btn("发布清单", pinned)).to_be_visible()
        btn("发布清单", pinned).click()
        expect(header).to_have_text("产品设计")
        expect(chat_title).to_have_text("发布清单")
        btn("取消置顶对话：发布清单", pinned).click()
        expect(btn("发布清单")).to_have_count(0)
        btn("取消置顶项目：产品设计", pinned).click()
        expect(pinned).to_have_count(0)
        expect(btn("产品设计", regular)).to_have_attribute("aria-expanded", "false")
        btn("产品设计", regular).click()
        expect(btn("发布清单", regular)).to_be_visible()
        expect(btn("UI 验收", regular)).to_be_visible()
        pg.set_viewport_size({"width": 390, "height": 844})
        expect(nav).not_to_be_visible()
        pg.get_by_role("button", name="打开侧栏").click()
        expect(nav).to_be_visible()
        expect(btn("实验记录", regular)).to_have_attribute("aria-expanded", "false")
        expect(btn("光学布置")).to_have_count(0)
        btn("实验记录", regular).click()
        btn("光学布置", regular).click()
        expect(nav).not_to_be_visible()
        expect(header).to_have_text("实验记录")
        expect(chat_title).to_have_text("光学布置")
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors and not lab.mock.calls
        ctx.close()
        br.close()
