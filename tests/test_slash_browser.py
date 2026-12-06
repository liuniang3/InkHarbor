import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from offline_lab import Lab


def test_composer_slash_keyboard_mouse_drafts_and_native_result(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        project = tmp_path / "斜杠命令项目"
        project.mkdir()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge" if os.name == "nt" else "chromium",
                                         headless=True, args=["--disable-background-networking", "--no-first-run"])
            page = browser.new_page(locale="zh-CN", viewport={"width": 1240, "height": 850}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(lab.origin + "/#key=" + lab.key)
            expect(page.get_by_role("button", name="CLI 已就绪")).to_be_visible()
            page.get_by_role("button", name="切换项目", exact=True).click()
            page.get_by_label("项目文件夹完整路径", exact=True).fill(str(project))
            page.get_by_role("button", name="使用此目录", exact=True).click()
            expect(page.locator(".projectCrumb")).to_have_text(project.name)
            box = page.get_by_role("textbox", name="消息", exact=True)
            trigger = page.get_by_role("button", name="斜杠命令", exact=True)
            menu = page.get_by_role("listbox", name="斜杠命令", exact=True)
            trigger.click()
            expect(box).to_be_focused()
            expect(box).to_have_value("/")
            expect(menu.get_by_role("option", name="/context", exact=False)).to_have_attribute("aria-disabled", "true")
            expect(menu.get_by_role("option", name="/new", exact=False)).to_be_visible()

            box.fill("/mo")
            option = menu.get_by_role("option", name="/model", exact=False)
            expect(option).to_be_visible()
            box.dispatch_event("compositionstart")
            expect(menu).to_have_count(0)
            box.dispatch_event("keydown", {"key": "Enter", "code": "Enter", "isComposing": True, "keyCode": 229})
            expect(box).to_have_value("/mo")
            box.dispatch_event("compositionend")
            expect(option).to_be_visible()
            box.press("Tab")
            expect(box).to_have_value("/model ")
            menu.get_by_role("option", name="sonnet", exact=False).click()
            expect(box).to_have_value("/model sonnet")
            expect(box).to_be_focused()
            expect(menu).to_have_count(0)
            assert not lab.api("chats")["chats"]
            box.press("Enter")
            expect(page.get_by_role("combobox", name="模型", exact=True)).to_have_value("sonnet")
            expect(box).to_have_value("")
            box.fill("/effort high")
            box.press("Enter")
            expect(page.get_by_role("combobox", name="思考深度", exact=True)).to_have_value("high")
            box.fill("/help")
            box.press("Enter")
            expect(menu).to_be_visible()
            box.press("Escape")
            expect(menu).to_have_count(0)
            expect(box).to_have_value("/")
            assert not lab.mock.calls and not lab.api("chats")["chats"]

            box.fill("正常中文首轮")
            trigger.click()  # Discoverability must not replace an existing draft.
            expect(box).to_have_value("正常中文首轮")
            expect(menu).to_have_count(0)
            box.press("Enter")
            expect(page.get_by_role("button", name="复制回答", exact=True)).to_be_visible(timeout=20000)
            assert lab.mock.calls[-1]["effort"] == "high"
            assert "sonnet" in lab.mock.calls[-1]["model"]
            rows = lab.api("chats")["chats"]
            assert len(rows) == 1 and rows[0]["project"]
            cid = rows[0]["id"]
            sent = len(lab.mock.calls)

            box.fill("/co")
            expect(menu.get_by_role("option", name="/compact", exact=False)).to_be_visible()
            expect(menu.get_by_role("option", name="/code-review", exact=False)).to_be_visible()
            expect(menu.get_by_role("option", name="/context", exact=False)).to_have_attribute("aria-selected", "true")
            box.press("ArrowDown")
            expect(menu.get_by_role("option", name="/compact", exact=False)).to_have_attribute("aria-selected", "true")
            box.press("Enter")
            expect(box).to_have_value("/compact ")
            expect(page.get_by_text("可选：在命令后写要保留的重点。", exact=False)).to_be_visible()
            assert len(lab.mock.calls) == sent

            page.get_by_label("选择图片或文件").set_input_files(
                {"name": "草稿.txt", "mimeType": "text/plain", "buffer": "不应附上原生命令".encode()})
            expect(page.get_by_role("button", name="移除 草稿.txt")).to_be_visible()
            page.get_by_role("button", name="执行命令", exact=True).click()
            expect(page.locator(".toast")).to_contain_text("草稿已保留")
            expect(box).to_have_value("/compact ")
            assert len(lab.mock.calls) == sent and len(lab.api("chats/" + cid)["messages"]) == 2
            page.get_by_role("button", name="移除 草稿.txt").click()

            box.fill("/context")
            box.press("Enter")
            expect(page.get_by_role("heading", name="Context Usage")).to_be_visible(timeout=20000)
            expect(page.get_by_text("Claude Code · /context", exact=True)).to_be_visible()
            assert len(lab.mock.calls) == sent

            box.fill("/not-a-command")
            expect(menu.get_by_role("option")).to_have_count(0)
            box.press("Enter")
            expect(page.locator(".toast")).to_contain_text("此命令未适配")
            expect(box).to_have_value("/not-a-command")
            assert len(lab.mock.calls) == sent and len(lab.api("chats/" + cid)["messages"]) == 4
            box.fill(" /compact SLASH_LITERAL_QA")
            expect(menu).to_have_count(0)
            box.press("Enter")
            expect(page.get_by_text("收到字面斜杠。", exact=True)).to_be_visible(timeout=20000)

            box.fill("SLOW_REQUEST")
            box.press("Enter")
            stop = page.get_by_role("button", name="停止", exact=True)
            expect(stop).to_be_visible(timeout=20000)
            expect(trigger).to_be_disabled()
            box.fill("/new")
            box.press("Enter")
            expect(box).to_have_value("/new")
            expect(page.locator(".toast")).to_contain_text("当前仍有任务在运行，草稿已保留")
            stop.click()
            expect(page.get_by_text("已停止。本轮可能只保存了部分回答。", exact=True)).to_be_visible(timeout=16000)
            expect(trigger).to_be_enabled()
            box.click()
            box.press("Enter")
            expect(page.get_by_role("heading", name="今天，想从哪里开始？")).to_be_visible()
            assert len(lab.api("chats")["chats"]) == 1

            expect(page.locator(".projectCrumb")).to_have_text(project.name)
            page.set_viewport_size({"width": 390, "height": 720})
            expect(page.locator("aside.side")).not_to_be_in_viewport()
            expect(page.locator(".toast")).to_have_count(0, timeout=6500)
            trigger.click()
            expect(menu).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert menu.bounding_box()["y"] >= 0
            if screenshots := os.getenv("INKHARBOR_SLASH_SCREENSHOTS"):
                page.screenshot(path=str(Path(screenshots) / "slash-mobile.png"))
            page.set_viewport_size({"width": 1240, "height": 850})
            if screenshots:
                page.screenshot(path=str(Path(screenshots) / "slash-desktop.png"))
            box.press("Escape")
            page.get_by_role("navigation", name="对话记录").get_by_role("button", name="正常中文首轮", exact=True).click()
            expect(box).to_have_value("")
            lab.api("chats/" + cid, "PATCH", {"archived": True})
            page.reload()
            expect(page.get_by_text("此会话已归档 · 只读")).to_be_visible()
            expect(trigger).to_have_count(0)
            assert not errors, errors
            browser.close()
    finally:
        lab.close()


def test_slash_completion_follows_caret_without_sending_or_replacing_text(tmp_path):
    from offline_lab import INLINE_SLASH_DRAFT
    from test_skills import fixture_skill

    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        fixture_skill(lab.cfg, "cursor-skill-qa", "", "Synthetic cursor skill fixture")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge" if os.name == "nt" else "chromium", headless=True,
                                         args=["--disable-background-networking", "--no-first-run"])
            page = browser.new_page(locale="zh-CN")
            page.goto(lab.origin + "/#key=" + lab.key)
            box = page.get_by_role("textbox", name="消息", exact=True)
            menu = page.get_by_role("listbox", name="斜杠命令", exact=True)
            option = lambda name: menu.get_by_role("option", name=name, exact=False)
            expect(box).to_be_enabled()

            for before in ("正文 ", " ", "正文　", "正文\n"):
                box.fill(before)
                box.press("/")
                expect(box).to_have_value(before + "/")
                expect(option("/new")).to_be_visible()
                box.press("Escape")
                expect(menu).to_have_count(0)
                expect(box).to_have_value(before + "/")

            box.fill("多个段落")
            box.press("Shift+Enter")
            box.press("/")
            box.press_sequentially("cursor-")
            expect(option("/cursor-skill-qa")).to_be_visible(timeout=20000)
            box.press("Tab")
            expect(box).to_have_value("多个段落\n/cursor-skill-qa ")
            expect(menu).to_have_count(0)
            assert not lab.mock.calls and not lab.api("chats")["chats"]

            # Use the current caret rather than the last slash in the draft.
            mixed = "甲😀 /mo  /eff\n尾部"
            box.fill(mixed)
            box.evaluate("el => { const p = el.value.indexOf('/mo') + 3; el.setSelectionRange(p, p); }")
            expect(option("/model")).to_be_visible()
            box.press("Escape")
            expect(menu).to_have_count(0)
            box.press("End")
            expect(option("/effort")).to_be_visible()
            expect(option("/model")).to_have_count(0)
            box.press("Shift+ArrowLeft")
            expect(menu).to_have_count(0)
            box.press("ArrowRight")
            expect(option("/effort")).to_be_visible()
            box.press("Enter")
            expect(box).to_have_value("甲😀 /mo  /effort\n尾部")
            expect(menu).to_have_count(0)
            assert box.evaluate("el => el.selectionStart === el.value.indexOf('\\n') && el.selectionEnd === el.selectionStart")

            for plain in ("路径 docs/", "https://example.invalid/docs", "C:/documents/report", "打开 /usr/local/bin", "//server/share"):
                box.fill(plain)
                expect(menu).to_have_count(0)
                expect(box).to_have_value(plain)

            # Insert ahead of existing text, even when it starts immediately
            # with a path. Only the typed prefix left of the caret is replaced.
            box.fill("保留前文 C:/tail/path\nINK_INLINE_SLASH_QA")
            box.evaluate("el => { const p = el.value.indexOf('C:/'); el.setSelectionRange(p, p); }")
            box.press("/")
            expect(option("/skills")).to_be_visible()
            box.press_sequentially("ski")
            option("/skills").click()
            expect(box).to_have_value(INLINE_SLASH_DRAFT)
            expect(box).to_be_focused()
            expect(menu).to_have_count(0)
            assert not lab.mock.calls and not lab.api("chats")["chats"]
            assert box.evaluate("el => el.selectionStart === el.value.indexOf('C:/')")

            box.press("Enter")
            expect(page.get_by_text("行内斜杠验收：正文原样收到。", exact=True)).to_be_visible(timeout=20000)
            assert len(lab.mock.calls) == 1 and lab.mock.calls[0]["inline_slash_exact"]
            cid = lab.api("chats")["chats"][0]["id"]
            assert lab.api("chats/" + cid)["messages"][0]["text"] == INLINE_SLASH_DRAFT
            browser.close()
    finally:
        lab.close()
