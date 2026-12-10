import os
from pathlib import Path
import subprocess

from playwright.sync_api import expect, sync_playwright

from offline_lab import Lab, LITERAL_SKILL_DRAFT, SKILL_MULTILINE_ARGUMENT
from test_skills import fixture_skill


def test_skills_and_permission_modes_in_browser(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        project = tmp_path / "workspace"
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True, stdin=subprocess.DEVNULL)
        fixture_skill(lab.cfg, "personal-skill-qa", "disable-model-invocation: true\n")
        fixture_skill(project / ".claude", "project-skill-qa")
        pid = lab.api("projects", "POST", {"path": str(project)})["project"]["id"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge" if os.name == "nt" else "chromium", headless=True,
                                         args=["--disable-background-networking", "--no-first-run"])
            page = browser.new_page(locale="zh-CN", viewport={"width": 1240, "height": 850}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(lab.origin + "/#key=" + lab.key)
            expect(page.get_by_role("button", name="CLI 已就绪")).to_be_visible()
            page.get_by_role("button", name="切换项目", exact=True).click()
            page.locator(".projectList button").filter(has_text=project.name).click()
            expect(page.locator(".projectCrumb")).to_have_text(project.name)
            box = page.get_by_role("textbox", name="消息", exact=True)
            access = page.get_by_role("combobox", name="工具权限", exact=True)
            menu = page.get_by_role("listbox", name="斜杠命令", exact=True)
            trigger = page.get_by_role("button", name="斜杠命令", exact=True)
            expect(access).to_have_value("manual")
            trigger.click()
            personal = menu.get_by_role("option", name="/personal-skill-qa", exact=False)
            project_skill = menu.get_by_role("option", name="/project-skill-qa", exact=False)
            expect(personal).to_contain_text("个人 Skill", timeout=18000)
            expect(project_skill).to_contain_text("项目 Skill")
            assert not lab.mock.calls and not lab.api("chats")["chats"]
            box.fill("/project-skill")
            expect(project_skill).to_be_visible()
            box.press("Tab")
            expect(box).to_have_value("/project-skill-qa ")
            expect(page.get_by_text("参数：[arguments]", exact=False)).to_be_visible()
            box.fill("/project-skill-qa ARG_VALUE_17")
            box.press("Enter")
            expect(page.get_by_text("原生技能验收：已加载技能。", exact=True)).to_be_visible(timeout=22000)
            expect(page.get_by_text("Claude Code · /project-skill-qa", exact=True)).to_be_visible()
            assert lab.mock.calls[-1]["native_skill_expanded"] and lab.mock.calls[-1]["skill_argument"]
            row = lab.api("chats")["chats"][0]
            assert row["project"] == pid
            # The final text can arrive before the CLI exits; wait until the
            # current native turn really finished, not merely until text appeared.
            expect(access).to_be_enabled(timeout=18000)
            from test_turn_recovery import wait_for
            wait_for(lambda: not lab.api("health")["busy"], 15)

            # Direct typing before any catalogue has loaded also dispatches natively.
            page.reload()
            expect(access).to_have_value("manual")
            expect(access).to_be_enabled(timeout=18000)
            expect(page.locator(".projectCrumb")).to_have_text(project.name)
            box.fill("/personal-skill-qa\n" + SKILL_MULTILINE_ARGUMENT)
            box.press("Enter")
            # Without the catalogue, the visual label is generic; the wire result
            # still proves that the CLI handled the native skill and its arguments.
            expect(page.get_by_text("原生技能验收：已加载技能。", exact=True)).to_have_count(2, timeout=24000)
            expect(access).to_be_enabled(timeout=18000)
            assert lab.mock.calls[-1]["native_skill_expanded"] and lab.mock.calls[-1]["skill_multiline_argument"]
            assert [chat["id"] for chat in lab.api("chats")["chats"]] == [row["id"]]

            access.select_option("manual")
            expect(access).to_have_value("manual")
            box.fill("PERMISSION_QA_WRITE=denied.txt")
            box.press("Enter")
            dialog = page.get_by_role("dialog", name="Claude Code 请求工具权限", exact=True)
            expect(dialog).to_be_visible(timeout=20000)
            expect(dialog.get_by_label("工具调用参数")).to_contain_text("denied.txt")
            assert not (project / "denied.txt").exists()
            page.reload()  # Pending request belongs to the native job, not a React closure.
            expect(dialog).to_be_visible(timeout=20000)
            expect(access).to_have_value("manual")
            expect(dialog.get_by_label("工具调用参数")).to_contain_text("permission test marker")
            if screenshots := os.getenv("INKHARBOR_SKILL_SCREENSHOTS"):
                page.screenshot(path=str(Path(screenshots) / "approval-desktop.png"))
            dialog.get_by_role("button", name="拒绝", exact=True).click()
            expect(page.get_by_text("权限验收：CLI 未执行。", exact=True)).to_be_visible(timeout=20000)
            expect(dialog).to_have_count(0)
            expect(access).to_be_enabled()
            assert not (project / "denied.txt").exists()
            expect(access).to_have_value("manual")
            access.select_option("manual")
            box.fill("PERMISSION_QA_WRITE=approved.txt")
            box.press("Enter")
            expect(dialog).to_be_visible(timeout=20000)
            assert not (project / "approved.txt").exists()
            dialog.get_by_role("button", name="仅允许此次", exact=True).click()
            expect(page.get_by_text("权限验收：CLI 已执行。", exact=True)).to_be_visible(timeout=20000)
            expect(access).to_be_enabled()
            assert (project / "approved.txt").is_file()

            access.select_option("bypassPermissions")
            confirm = page.get_by_role("dialog", name="启用完全访问权限？", exact=True)
            expect(confirm).to_be_visible()
            confirm.get_by_role("button", name="取消", exact=True).click()
            expect(access).to_have_value("manual")
            access.select_option("bypassPermissions")
            confirm.get_by_role("button", name="确认完全访问", exact=True).click()
            expect(access).to_have_value("bypassPermissions")
            box.fill("PERMISSION_QA_WRITE=full.txt")
            box.press("Enter")
            expect(page.get_by_text("权限验收：CLI 已执行。", exact=True)).to_have_count(2, timeout=20000)
            expect(access).to_be_enabled()
            assert (project / "full.txt").is_file()
            expect(dialog).to_have_count(0)

            wait_for(lambda: not lab.api("health")["busy"], 15)
            # A pasted command with the screenshot's two leading spaces must
            # not be sent as ordinary chat (or executed without a choice).
            before = len(lab.mock.calls)
            pasted = "  /project-skill-qa\n" + SKILL_MULTILINE_ARGUMENT + "  \n"
            box.fill(pasted)
            run_skill = page.get_by_role("button", name="执行 Skill", exact=True)
            plain = page.get_by_role("button", name="按原文发送", exact=True)
            expect(plain).to_be_visible()
            box.press("Enter")
            expect(page.locator(".toast")).to_contain_text("请选择「执行 Skill」或「按原文发送」")
            expect(box).to_have_value(pasted)
            assert len(lab.mock.calls) == before
            run_skill.click()
            expect(page.get_by_text("Claude Code · /project-skill-qa", exact=True)).to_have_count(2, timeout=24000)
            expect(page.get_by_text("原生技能验收：已加载技能。", exact=True)).to_have_count(3, timeout=24000)
            expect(access).to_be_enabled(timeout=18000)
            assert len(lab.mock.calls) == before + 1 and lab.mock.calls[-1]["skill_multiline_argument"]
            assert lab.api("chats/" + row["id"])["messages"][-1]["meta"]["access"] == "bypassPermissions"

            wait_for(lambda: not lab.api("health")["busy"], 15)
            box.fill(LITERAL_SKILL_DRAFT)
            plain.click()
            expect(page.get_by_text("字面 Skill 验收：仅按原文发送。", exact=True)).to_be_visible(timeout=20000)
            expect(access).to_be_enabled(timeout=18000)
            assert lab.mock.calls[-1]["literal_skill_exact"] and not lab.mock.calls[-1].get("native_skill_expanded")
            assert lab.api("chats/" + row["id"])["messages"][-2]["text"] == LITERAL_SKILL_DRAFT

            page.get_by_role("button", name="新建对话", exact=True).click()
            expect(access).to_have_value("bypassPermissions")  # Most recent choice, already confirmed globally.
            expect(box).to_have_value("")
            fixture_skill(project / ".claude", "new-skill-qa")
            box.fill("/reload-skills")
            box.press("Enter")
            expect(box).to_have_value("/")
            expect(page.get_by_role("button", name="仅显示 Skills")).to_have_attribute("aria-pressed", "true")
            expect(menu.get_by_role("option", name="/new-skill-qa", exact=False)).to_be_visible(timeout=20000)
            expect(menu.get_by_role("option", name="/context", exact=False)).to_have_count(0)
            if screenshots:
                page.screenshot(path=str(Path(screenshots) / "skills-desktop.png"))
            box.press("Escape")
            box.fill("")
            page.set_viewport_size({"width": 390, "height": 844})
            more = page.get_by_role("button", name="更多输入选项", exact=True)
            if more.is_visible():
                more.click()
                expect(access).to_be_in_viewport()
                expect(access).to_have_value("bypassPermissions")
                page.keyboard.press("Escape")
            else:
                expect(access).to_be_in_viewport()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            trigger.click()
            expect(menu).to_be_visible()
            assert menu.bounding_box()["y"] >= 0
            if screenshots:
                page.screenshot(path=str(Path(screenshots) / "skills-mobile.png"))
            assert not errors, errors
            browser.close()
    finally:
        lab.close()
