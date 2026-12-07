"""Real frontend and CLI; no remote account or model in these tests."""

import json
from playwright.sync_api import sync_playwright, expect
from test_dsh_sessions import lab, new, run
from test_dsh_browser import browser, window, btn, item


def test_meter_sidebar_quota_and_terminal_panel(lab):
    p = lab.api("projects", "POST", {"path": str(lab.root)})["project"]["id"]
    cid = new(lab, "计量验收", p)
    run(lab, cid, "PINE-27")
    run(lab, cid, "RECALL_MARKER")
    d = lab.api("chats/" + cid)
    cost = d["messages"][-1]["meta"]["reportedTotals"]["costUsd"]
    (lab.cfg / ".claude.json").write_text(
        json.dumps({"hasCompletedOnboarding": True}), "utf-8"
    )
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        btn(pg, "计量验收").click()
        meter = pg.get_by_label("会话用量")
        assert meter.locator(".contextBadge svg circle").count() >= 1
        expect(meter).to_contain_text(f"API ${cost:g}")
        expect(meter).to_contain_text("缓存命中 0%")
        btn(meter, "用量明细").click()
        expect(meter).to_contain_text("2 轮 · 2 步")
        expect(meter).to_contain_text("输入 68")
        expect(meter).to_contain_text("输出 36")
        btn(meter, "用量明细").click()
        q = btn(pg, "PingCodes Claude 额度")
        assert q.bounding_box()["y"] < btn(pg, "连接与设置").bounding_box()["y"]
        q.click()
        dlg = pg.get_by_role("dialog", name="PingCodes Claude 额度")
        expect(dlg.get_by_text("打开官方订阅页，获取自己的凭证 ↗")).to_be_visible()
        assert dlg.locator("input[type=password]").count() == 2
        expect(dlg.get_by_role("button", name="验证并绑定")).to_be_visible()
        btn(dlg, "关闭弹窗").click()
        btn(pg, "打开侧栏").click()
        expect(btn(pg, "展开会话侧栏")).to_be_focused()
        expect(btn(pg, "打开侧栏")).to_have_count(0)
        pg.set_viewport_size({"width": 540, "height": 800})
        expect(btn(pg, "打开侧栏")).to_be_visible()
        expect(btn(pg, "展开会话侧栏")).to_have_count(0)
        btn(pg, "打开侧栏").click()
        expect(q).to_be_visible()
        pg.set_viewport_size({"width": 1400, "height": 900})
        btn(pg, "展开会话侧栏").click()
        expect(btn(pg, "打开侧栏")).to_be_focused()
        btn(pg, "项目选项：" + lab.root.name).click()
        item(pg, "刷新原生 CLI 会话").click()
        expect(pg.locator(".toast")).to_contain_text("刷新完成")
        btn(pg, "会话详情").click()
        pg.get_by_role("tab", name="原生终端").click()
        panel = pg.get_by_role("region", name="原生终端")
        expect(panel).to_contain_text("会话空闲")
        go = btn(panel, "打开原生终端")
        expect(go).to_be_disabled()
        panel.get_by_role("checkbox").check()
        go.click()
        expect(panel.locator(".xterm")).to_be_visible(timeout=18000)
        expect(panel.get_by_text("结束终端连接")).to_be_visible()
        expect(pg.get_by_text("原生终端已接管 · 图形输入已锁定")).to_be_visible()
        pg.get_by_role("tab", name="详情", exact=True).click()
        expect(pg.get_by_text("原生终端已接管 · 图形输入已锁定")).to_have_count(
            0, timeout=12000
        )
        assert not lab.api("health")["terminalChat"]
        assert not errors
        br.close()
