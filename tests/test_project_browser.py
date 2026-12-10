"""Verify real project, effort, independent histories/drafts, and restart behavior via the rendered UI."""

import os, pathlib, uuid
from playwright.sync_api import sync_playwright, expect
from offline_lab import Lab


def test_projects_and_effort_in_browser(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    snap = os.getenv("INKHARBOR_QA_DIR")
    try:
        pa = tmp_path / "写作项目 A"
        pb = tmp_path / "资料项目 B"
        pa.mkdir()
        pb.mkdir()
        tag = "CONTENT-PINE-" + uuid.uuid4().hex[:12]
        (pa / "note.txt").write_text(tag, "utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                channel="msedge" if os.name == "nt" else "chromium", headless=True
            )
            ctx = browser.new_context(
                viewport={"width": 1366, "height": 844},
                locale="zh-CN",
                reduced_motion="reduce",
            )
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(lab.origin + "/#key=" + lab.key)
            button = lambda name: pg.get_by_role("button", name=name, exact=True)
            proj = lambda: button("切换项目").click()
            field = pg.get_by_label("项目文件夹完整路径", exact=True)
            msg = pg.get_by_role("textbox", name="消息", exact=True)
            eff = pg.get_by_label("思考深度", exact=True)
            expect(eff).to_have_value("auto")
            expect(eff.locator("option")).to_have_count(6)
            assert len(lab.mock.calls) == 0
            proj()
            expect(button("浏览本机文件夹…")).to_be_visible()
            field.fill("not-absolute")
            button("使用此目录").click()
            expect(pg.get_by_role("alert")).to_be_visible()
            field.fill(str(pa))
            button("使用此目录").click()
            expect(pg.locator(".projectCrumb")).to_have_text("写作项目 A")
            pg.get_by_label("模型", exact=True).select_option("opus")
            eff.select_option("xhigh")
            msg.fill("NATIVE_READ_TARGET=note.txt")
            msg.press("Enter")
            expect(pg.get_by_text("原生读取：" + tag, exact=True)).to_be_visible(
                timeout=23000
            )
            expect(button("复制回答")).to_be_visible()
            assert lab.mock.calls[-1]["effort"] == "xhigh"
            assert lab.mock.calls[-1]["file_result"]
            a_title = pg.locator(".crumb b").inner_text()
            pg.reload()
            expect(eff).to_have_value("xhigh")
            expect(pg.locator(".projectCrumb")).to_have_text("写作项目 A")
            expect(pg.get_by_text("原生读取：" + tag, exact=True)).to_be_visible()
            if snap:
                pg.screenshot(path=str(pathlib.Path(snap) / "project-turn.png"))
            proj()
            field.fill(str(pb))
            button("使用此目录").click()
            expect(pg.locator(".projectCrumb")).to_have_text("资料项目 B")
            nav = pg.get_by_role("navigation", name="对话记录")
            expect(nav.locator('[data-row-key^="session:"]')).to_have_count(1)
            expect(nav.get_by_role("button", name=a_title, exact=True)).to_be_visible()
            expect(nav.get_by_text("还没有对话", exact=True).first).to_be_visible()
            expect(msg).to_have_value("")
            expect(eff).to_have_value("auto")
            msg.fill("B 未发送草稿")
            eff.select_option("low")
            proj()
            pg.locator(".projectList button").filter(has_text="写作项目 A").click()
            expect(pg.locator(".crumb b")).to_have_text(a_title)
            expect(eff).to_have_value("xhigh")
            expect(msg).to_have_value("")
            proj()
            pg.locator(".projectList button").filter(has_text="资料项目 B").click()
            expect(msg).to_have_value("B 未发送草稿")
            expect(eff).to_have_value("low")
            proj()
            pg.locator(".projectList button").filter(has_text="普通对话").click()
            expect(pg.locator(".projectCrumb")).to_have_text("普通对话")
            expect(msg).to_have_value("")
            pg.set_viewport_size({"width": 390, "height": 844})
            expect(button("切换项目")).to_be_visible()
            more = button("更多输入选项")
            if more.is_visible():
                more.click()
                expect(eff).to_be_visible()
                pg.keyboard.press("Escape")
            else:
                expect(eff).to_be_visible()
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
            proj()
            expect(field).to_be_visible()
            assert not errors, errors
            ctx.close()
            browser.close()
    finally:
        lab.close()
