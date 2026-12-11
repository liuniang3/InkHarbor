"""Browser acceptance for the ported DSH session display (also exercised against the EXE)."""
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from test_dsh_sessions import lab, new, run


def browser(pw):
    return pw.chromium.launch(channel="msedge" if os.name == "nt" else "chromium",
                              headless=True, args=["--disable-background-networking", "--no-first-run"])


def window(br, lab, viewport=None):
    ctx = br.new_context(locale="zh-CN", viewport=viewport or {"width": 1440, "height": 880},
                         permissions=["clipboard-read", "clipboard-write"], reduced_motion="reduce")
    pg = ctx.new_page()
    pg.set_default_timeout(7000)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(lab.origin + "/#key=" + lab.key)
    return pg, errors


def btn(page, name):
    return page.get_by_role("button", name=name, exact=True)


def item(page, name, radio=False):
    return page.get_by_role("menuitemradio" if radio else "menuitem", name=name, exact=True)


def mode(pg, choice):
    btn(pg, "会话列表选项").click()
    item(pg, choice, True).click()


def sidrow(pg, value):
    return pg.locator(f'[data-row-key="session:{value}"]')


def emit(pg, name):
    folder = os.getenv("INKHARBOR_DSH_SHOTS")
    if folder:
        pg.screenshot(path=str(Path(folder) / name))


def test_session_whole_link_copy_open_return_and_removed_target(lab):
    a = new(lab, "要引用的会话")
    b = new(lab, "继续写作的会话")
    run(lab, a, "这是目标会话的开头")
    run(lab, a, "这是目标会话的结尾")
    run(lab, b, "普通内容")
    baseline = len(lab.mock.calls)
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        title = pg.locator(".crumb b")
        box = pg.get_by_role("textbox", name="消息", exact=True)
        btn(pg, "要引用的会话").click()
        btn(pg, "对话选项").click()
        item(pg, "复制会话 ID").click()
        expect(pg.locator(".toast")).to_contain_text("原生 Claude Code Session ID")
        native = pg.evaluate("navigator.clipboard.readText()")
        assert native == lab.api(f"chats/{a}/identity")["id"] and native != a
        btn(pg, "会话选项：要引用的会话").click()
        item(pg, "复制会话链接").click()
        expect(pg.locator(".toast")).to_contain_text("已复制会话链接")
        link = pg.evaluate("navigator.clipboard.readText()")
        assert link == f"ccfrontstage://session/{a}" and native not in link and lab.key not in link
        btn(pg, "继续写作的会话").click()
        box.fill("这份草稿不要丢失：" + link)
        expect(btn(pg, "预览并附上原文")).to_have_count(0)
        btn(pg, "打开会话").click()
        expect(title).to_have_text("要引用的会话")
        expect(pg.get_by_text("这是目标会话的开头", exact=True)).to_be_visible()
        expect(pg.get_by_text("这是目标会话的结尾", exact=True)).to_be_visible()
        expect(pg.locator(".refTarget")).to_have_count(0)
        btn(pg, "返回引用处").click()
        expect(title).to_have_text("继续写作的会话")
        expect(box).to_have_value("这份草稿不要丢失：" + link)
        btn(pg, "打开 CC Frontstage 链接").click()
        dlg = pg.get_by_role("dialog", name="打开 CC Frontstage 链接")
        field = dlg.get_by_role("textbox", name="会话或消息链接")
        field.fill("https://example.invalid/#key=invalid")
        btn(dlg, "打开链接").click()
        expect(dlg.get_by_role("alert")).to_be_visible()
        field.fill(link)
        btn(dlg, "打开链接").click()
        expect(dlg).to_have_count(0)
        expect(title).to_have_text("要引用的会话")
        btn(pg, "返回引用处").click()
        expect(title).to_have_text("继续写作的会话")
        assert len(lab.mock.calls) == baseline
        # Once sent, the local link is still an in-app control in history, but the wire is redacted.
        box.fill("CHECK_LOCAL_REFERENCE " + link)
        btn(pg, "发送").click()
        expect(pg.get_by_text("引用验收：只有定位标记。", exact=True)).to_be_visible(timeout=14000)
        expect(pg.locator('[data-ref-kind="session"]')).to_have_count(1)
        pg.locator('[data-ref-kind="session"]').click()
        expect(title).to_have_text("要引用的会话")
        btn(pg, "返回引用处").click()
        expect(title).to_have_text("继续写作的会话")
        lab.api(f"chats/{a}", "DELETE", {})
        before = len(lab.mock.calls)
        pg.locator('[data-ref-kind="session"]').click()
        expect(pg.locator(".toast")).to_contain_text("找不到链接对应的会话")
        expect(title).to_have_text("继续写作的会话")
        assert len(lab.mock.calls) == before and not errors
        br.close()


def test_sidebar_tree_manual_order_search_read_archive_restore_and_projects(lab):
    parent = lab.root / "母项目"; parent.mkdir()
    child = parent / "子项目"; child.mkdir()
    p, q = (lab.api("projects", "POST", {"path": str(x)})["project"]["id"] for x in (parent, child))
    a, b, c = (new(lab, name, pid) for name, pid in (("光路", p), ("变更", p), ("子会话", q)))
    run(lab, a, "只在正文中出现：样本鸢尾检索")
    base = len(lab.mock.calls)
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        nav = pg.get_by_role("navigation", name="对话记录")
        f = btn(nav, "母项目")
        title = pg.locator(".crumb b")
        childs = nav.locator(f"#side-children-{p}")
        expect(btn(nav, "子项目")).to_be_visible()
        expect(btn(childs, "子项目")).to_have_count(0)
        mode(pg, "项目树")
        expect(btn(childs, "子项目")).to_be_visible()
        f.click()
        expect(f).to_have_attribute("aria-expanded", "false")
        expect(btn(nav, "子项目")).to_have_count(0)
        f.click()
        expect(btn(nav, "子项目")).to_be_visible()
        first = sidrow(pg, b); after = sidrow(pg, a)
        first.drag_to(after, target_position={"x": 30, "y": 25})
        expect(childs.locator('[data-row-key^="session:"]').filter(has=btn(pg, "光路")).first).to_be_visible()
        pg.wait_for_function("""([a,b]) => { const x=document.querySelector(a), y=document.querySelector(b); return x && y && !!(x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING) }""",
                             arg=[f'[data-row-key="session:{a}"]', f'[data-row-key="session:{b}"]'])
        mode(pg, "单一列表")
        expect(btn(nav, "母项目")).to_have_count(0)
        expect(btn(nav, "子会话")).to_be_visible()
        pg.reload()
        expect(btn(nav, "子会话")).to_be_visible()
        expect(btn(nav, "母项目")).to_have_count(0)
        mode(pg, "最近更新")
        assert lab.api("sidebar/view")["order"] == "updated"
        pg.get_by_role("textbox", name="搜索对话").fill("样本鸢尾检索")
        expect(btn(nav, "光路")).to_be_visible()
        expect(nav.get_by_text("只在正文中出现：样本鸢尾检索")).to_be_visible()
        expect(btn(nav, "变更")).to_have_count(0)
        btn(pg, "清空搜索").click()
        btn(nav, "光路").click()
        expect(title).to_have_text("光路")
        btn(nav, "光路").click(button="right")
        item(pg, "标记为未读").click()
        expect(sidrow(pg, a)).to_have_attribute("data-unread", "true")
        pg.reload()
        expect(sidrow(pg, a)).to_have_attribute("data-unread", "true")
        btn(nav, "变更").click()
        btn(nav, "光路").click()
        expect(sidrow(pg, a)).not_to_have_attribute("data-unread", "true")
        btn(pg, "对话选项").click()
        item(pg, "归档会话").click()
        expect(btn(nav, "光路")).to_have_count(0)
        mode(pg, "仅归档")
        expect(btn(nav, "光路")).to_be_visible()
        expect(btn(nav, "变更")).to_have_count(0)
        btn(nav, "光路").click()
        expect(pg.get_by_text("已归档 · 发送消息时恢复")).to_be_visible()
        expect(pg.get_by_role("textbox", name="消息", exact=True)).to_be_enabled()
        btn(pg, "恢复会话").click()
        expect(pg.get_by_role("textbox", name="消息", exact=True)).to_be_visible()
        mode(pg, "全部会话（含已归档）")
        mode(pg, "按项目分组")
        btn(nav, "项目选项：母项目").click()
        item(pg, "重命名").click()
        pg.get_by_role("textbox", name="项目名称").fill("母项目（重命名）")
        btn(pg, "保存项目名称").click()
        expect(btn(nav, "母项目（重命名）")).to_be_visible()
        btn(nav, "母项目（重命名）").click(button="right")
        expect(item(pg, "在资源管理器中显示")).to_be_enabled()
        item(pg, "移除项目").click()
        btn(pg, "移除项目登记").click()
        expect(btn(nav, "母项目（重命名）")).to_have_count(0)
        expect(btn(nav, "光路")).to_be_visible()
        assert parent.is_dir() and lab.api(f"chats/{a}")["project"] == p
        assert base == len(lab.mock.calls) and not errors
        br.close()


def test_dsh_trajectory_details_native_fork_and_settings_feedback(lab):
    cid = new(lab, "查看轨迹与详情")
    run(lab, cid, "轨迹第一轮")
    rid = lab.turn(cid, "给这段文字作个记录", [{"name": "本机资料.txt", "text": "只给本轮"}])
    assert lab.finish(rid)[0]["state"] == "done"
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        title = pg.locator(".crumb b")
        expect(title).to_have_text("查看轨迹与详情")
        assert btn(pg, "新建对话").bounding_box()["height"] <= 44
        btn(pg, "打开侧栏").click()
        expect(btn(pg, "快速搜索会话")).to_be_visible()
        btn(pg, "展开会话侧栏").click()
        expect(btn(pg, "新建对话")).to_be_visible()
        rail = pg.get_by_label("回合导航")
        rail.get_by_role("button", name=re.compile(r"第 1 轮：")).click()
        first = lab.api(f"chats/{cid}")["messages"][0]["id"]
        expect(pg.locator(f'[data-message-id="{first}"]')).to_be_focused()
        traj = pg.get_by_role("tab", name="轨迹", exact=True)
        traj.click()
        expect(traj).to_have_attribute("aria-selected", "true")
        pg.get_by_role("searchbox", name="搜索轨迹").fill("第一轮")
        expect(pg.get_by_role("button", name=re.compile("第 2 轮"))).to_have_count(0)
        btn(pg, "全部展开").click()
        expect(pg.get_by_text("用户消息", exact=True)).to_be_visible()
        btn(pg.get_by_role("tabpanel"), "定位到对话").first.click()
        expect(pg.get_by_role("tab", name="对话", exact=True)).to_have_attribute("aria-selected", "true")
        expect(pg.locator(f'[data-message-id="{first}"]')).to_be_focused()
        btn(pg, "会话详情").click()
        panel = pg.get_by_role("complementary", name="会话详情面板")
        expect(panel).to_contain_text("输入")
        emit(pg, "session-details.png")
        btn(panel, "全屏查看详情").click()
        expect(panel).to_have_class(re.compile("dshDetailsFull"))
        panel.get_by_role("tab", name="附件").click()
        btn(panel, "本机资料.txt").click()
        btn(panel, "退出全屏详情").click()
        btn(panel, "关闭会话详情").click()
        expect(panel).to_have_count(0)
        before = len(lab.mock.calls)
        btn(pg, "对话选项").click()
        item(pg, "分叉会话").click()
        btn(pg, "创建分叉").click()
        expect(title).to_have_text("查看轨迹与详情（分叉）")
        expect(pg.get_by_text(re.compile("分叉待续聊"))).to_be_visible()
        assert len(lab.mock.calls) == before
        # The alert paints inside the modal's browser top layer, over any background cards.
        btn(pg, "连接与设置").click()
        dlg = pg.get_by_role("dialog", name="连接与设置")
        btn(dlg, "重新检测").click()
        status = dlg.locator(".modalFeedback")
        expect(status).to_contain_text("已识别")
        expect(pg.locator(".toast")).to_have_count(0)
        assert status.evaluate("""el=>{const r=el.getBoundingClientRect(); return r.height>0 && r.top>=0 && r.bottom<=innerHeight && el.closest('dialog').matches(':modal')}""")
        emit(pg, "settings-feedback.png")
        btn(dlg, "关闭弹窗").click()
        pg.set_viewport_size({"width": 390, "height": 744})
        btn(pg, "打开侧栏").click()
        expect(btn(pg, "会话列表选项")).to_be_in_viewport()
        emit(pg, "mobile-sessions.png")
        assert not errors
        br.close()
