"""Real frontend and CLI; no remote account or model in these tests."""

import json
import re
import threading
import time
from datetime import datetime

from playwright.sync_api import sync_playwright, expect
from test_dsh_sessions import lab, new, run
from test_dsh_browser import browser, window, btn, item, emit
from quota import plans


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
        q.hover()
        expect(pg.locator(".quotaPreview")).to_have_count(0)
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
        expect(go).to_be_enabled()
        go.click()
        expect(panel.locator(".xterm")).to_be_visible(timeout=18000)
        expect(panel.get_by_text("结束终端连接")).to_be_visible()
        expect(pg.get_by_text("通过原生终端 · 点击查看")).to_be_visible()
        lease = lab.api(f"chats/{cid}/terminal")["lease"]
        pg.get_by_role("tab", name="详情", exact=True).click()
        expect(pg.get_by_text("通过原生终端 · 点击查看")).to_be_visible()
        assert lab.api(f"chats/{cid}/terminal")["lease"] == lease
        btn(pg, "新建对话").click()
        expect(pg.get_by_role("textbox", name="消息", exact=True)).to_be_enabled()
        assert lab.api("health")["terminalChats"] == [cid]
        btn(pg, "计量验收").click()
        pg.get_by_role("tab", name="原生终端").click()
        expect(panel.locator(".xterm")).to_be_visible(timeout=12000)
        assert lab.api(f"chats/{cid}/terminal")["lease"] == lease
        btn(panel, "结束终端连接").click()
        expect(pg.get_by_text("通过原生终端 · 点击查看")).to_have_count(0, timeout=12000)
        assert not lab.api("health")["terminalChats"]
        assert not errors
        br.close()


def test_quota_timing_details_and_hover(lab):
    now = datetime.fromisoformat("2026-12-09T08:00:00Z").timestamp()
    base = {
        "status": "active",
        "starts_at": "2026-12-01T00:00:00Z",
        "group": {
            "name": "测试套餐 A",
            "platform": "anthropic",
            "daily_limit_usd": 10,
            "weekly_limit_usd": 50,
            "monthly_limit_usd": 200,
        },
        "expires_at": "2026-12-20T04:15:16Z",
        "daily_usage_usd": 2,
        "daily_window_start": "2026-12-09T01:30:00Z",
        "weekly_usage_usd": 15,
        "weekly_window_start": "2026-12-06T16:30:00Z",
        "monthly_usage_usd": 25,
    }
    data = {
        "bound": True,
        "note": "",
        "at": int(now * 1000),
        "plans": plans([
            base,
            {**base, "group": {**base["group"], "name": "测试套餐 B"},
             "weekly_window_start": None, "expires_at": "2026-12-29T07:20:30Z"},
            {**base, "group": {**base["group"], "name": "测试套餐 C", "weekly_limit_usd": None},
             "expires_at": "2027-01-10T00:00:00Z"},
        ], now),
    }
    calls, errors = [], []
    week = "2026-12-14 00:30:00 GMT+08:00"
    ends = ["2026-12-20 12:15:16 GMT+08:00", "2026-12-29 15:20:30 GMT+08:00",
            "2027-01-10 08:00:00 GMT+08:00"]

    def status(route):
        calls.append(route.request.method)
        route.fulfill(json=data)

    def check_times(rows):
        expect(rows).to_have_count(3)
        for i, (name, reset, end) in enumerate(zip(
            ("测试套餐 A", "测试套餐 B", "测试套餐 C"),
            (week, "未报告有效刷新时间", "该套餐未设置周额度"), ends,
        )):
            row = rows.nth(i)
            expect(row.locator("strong")).to_have_text(name)
            expect(row.locator(".quotaTimes dt")).to_have_text(["周额度下次刷新", "套餐到期时间"])
            expect(row.locator(".quotaTimes dd")).to_have_text([reset, end])
        first = rows.first.locator(".quotaTimes time")
        expect(first.nth(0)).to_have_attribute("datetime", "2026-12-13T16:30:00.000Z")
        expect(first.nth(1)).to_have_attribute("datetime", "2026-12-20T04:15:16.000Z")

    with sync_playwright() as pw:
        br = browser(pw)
        ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                             viewport={"width": 1440, "height": 880}, reduced_motion="reduce")
        ctx.route("**/api/quota", status)
        ctx.route("**/api/quota/refresh", lambda route: route.fulfill(
            json={**data, "note": "额度服务暂时不可用。"}))
        pg = ctx.new_page()
        pg.set_default_timeout(7000)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(lab.origin + "/#key=" + lab.key)
        q = btn(pg, "PingCodes Claude 额度")
        preview = pg.get_by_role("tooltip").and_(pg.locator(".quotaPreview"))
        settings = btn(pg, "连接与设置")
        expect(q).to_contain_text("测试套餐 A")
        expect(q).to_contain_text("另有 2 个套餐")
        expect(q.locator("[title]")).to_have_count(0)
        expect(preview).to_have_count(0)
        before = q.bounding_box()
        q.get_by_text("周额度", exact=True).hover()
        expect(preview).to_be_visible()
        check_times(preview.locator(".quotaPreviewPlan"))
        expect(preview.get_by_text(ends[-1], exact=True)).to_be_in_viewport(ratio=1)
        assert q.bounding_box() == before
        emit(pg, "quota-timing-desktop-hover.png")
        # Must stay open when the mouse moves from the compact card to the preview.
        preview.hover()
        expect(preview).to_be_visible()
        pg.keyboard.press("Escape")
        expect(preview).to_have_count(0)
        assert calls == ["GET"]
        pg.mouse.move(1000, 100)
        settings.focus()
        pg.keyboard.press("Shift+Tab")
        expect(q).to_be_focused()
        expect(preview).to_be_visible()
        expect(q).to_have_accessible_description(re.compile("周额度下次刷新.*套餐到期时间"))
        pg.keyboard.press("Escape")
        expect(preview).to_have_count(0)
        expect(q).to_be_focused()
        pg.keyboard.press("Enter")
        dlg = pg.get_by_role("dialog", name="PingCodes Claude 额度")
        expect(dlg).to_be_visible()
        expect(preview).to_have_count(0)
        check_times(dlg.locator(".quotaPlan"))
        expect(dlg.get_by_text(week, exact=True)).to_be_in_viewport(ratio=1)
        expect(dlg.get_by_text(ends[-1], exact=True)).to_be_in_viewport(ratio=1)
        emit(pg, "quota-timing-desktop-details.png")
        btn(dlg, "刷新额度").click()
        expect(dlg.get_by_text("上次数据", exact=False)).to_be_visible()
        btn(dlg, "关闭弹窗").click()
        pg.set_viewport_size({"width": 360, "height": 410})
        btn(pg, "打开侧栏").click()
        q.hover()
        expect(preview.get_by_text("上次数据 · 额度服务暂时不可用。", exact=True)).to_be_visible()
        box = preview.bounding_box()
        assert 0 <= box["x"] and box["x"] + box["width"] <= 360 and 0 <= box["y"]
        expect(preview.get_by_text(week, exact=True)).to_be_in_viewport(ratio=1)
        emit(pg, "quota-timing-narrow-hover.png")
        preview.hover()
        pg.mouse.wheel(0, 500)
        expect(preview.get_by_text(ends[-1], exact=True)).to_be_in_viewport(ratio=1)
        pg.mouse.move(357, 405)
        expect(preview).to_have_count(0)
        q.click()
        expect(dlg).to_be_visible()
        expiry = dlg.get_by_text(ends[-1], exact=True)
        expiry.scroll_into_view_if_needed()
        expect(expiry).to_be_in_viewport(ratio=1)
        assert calls == ["GET"] and not errors and not lab.mock.calls
        br.close()


def test_stream_footer_reports_partial_tokens_and_estimate_before_result(lab):
    cid = new(lab, "实时计量验收")
    run(lab, cid, "PINE-27")
    gate = lab.mock.meter_continue = threading.Event()
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        try:
            btn(pg, "实时计量验收").click()
            box = pg.get_by_role("textbox", name="消息", exact=True)
            box.fill("LIVE_METER_QA")
            box.press("Enter")
            meter = pg.get_by_label("会话用量")
            expect(meter).to_contain_text("API ≈$", timeout=12000)
            expect(meter).to_contain_text(re.compile(r"[0-9]+(?:\.[0-9]+)? tok/s"))
            expect(meter).to_contain_text("缓存命中 69.2%")
            expect(meter.locator('.contextBadge')).to_have_text("13%")
            meter.locator('.contextBadge').hover()
            expect(meter.get_by_role("tooltip")).to_contain_text("已用 130,030 tokens")
            expect(btn(pg, "停止")).to_be_visible()
            btn(meter, "用量明细").click()
            expect(meter).to_contain_text("输出 48")
            gate.set()
            expect(btn(pg, "停止")).to_have_count(0, timeout=15000)
            expect(meter).not_to_contain_text("API ≈$")
            cost = lab.api(f"chats/{cid}")["messages"][-1]["meta"]["reportedTotals"]["costUsd"]
            expect(meter).to_contain_text(f"API ${cost:.6f}".rstrip("0").rstrip("."))
            assert not errors
        finally:
            gate.set()
            br.close()


def test_terminal_same_process_with_live_journal_and_resize(lab):
    cwd = lab.data / "workspace"
    (lab.cfg / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True,
        "projects":{cwd.as_posix(): {"hasTrustDialogAccepted": True}}}),"utf-8")
    cid = new(lab, "共享原生终端")
    run(lab, cid, "PINE-27")
    native = lab.api(f"chats/{cid}/identity")["id"]
    term = f"chats/{cid}/terminal"
    gate = lab.mock.markdown_continue = threading.Event()
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        try:
            btn(pg, "共享原生终端").click()
            btn(pg, "会话详情").click()
            pg.get_by_role("tab", name="原生终端").click()
            panel = pg.get_by_label("会话详情面板")
            handle = pg.get_by_role("separator", name="调整右侧面板宽度")
            default = panel.bounding_box()["width"]
            btn(pg, "打开原生终端").click()
            send = btn(pg, "发送到原生终端")
            expect(send).to_have_attribute("data-terminal-ready", "true", timeout=15000)
            lease = lab.api(term)["lease"]
            before = lab.api(term)["cols"]
            drag = handle.bounding_box()
            x, y = drag['x']+drag['width']/2, drag['y']+10
            pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x-103, y, steps=10); pg.mouse.up()
            pg.wait_for_function("document.querySelector('.dshDetails').getBoundingClientRect().width > "+str(default+80))
            width = panel.bounding_box()["width"]
            for _ in range(30):
                if lab.api(term)["cols"] > before:
                    break
                time.sleep(.08)
            assert lab.api(term)["cols"] > before
            pg.reload()
            expect(send).to_have_attribute("data-terminal-ready", "true", timeout=15000)
            assert abs(panel.bounding_box()["width"]-width) < 3 and lab.api(term)["lease"] == lease
            handle.dblclick()
            pg.wait_for_function("Math.abs(document.querySelector('.dshDetails').getBoundingClientRect().width-"+str(default)+") < 3")
            pg.wait_for_function("document.querySelector('.xterm').getBoundingClientRect().width > 0")
            for _ in range(30):
                if lab.api(term)["cols"] <= before:
                    break
                time.sleep(.08)
            assert lab.api(term)["cols"] <= before
            box = pg.get_by_role('textbox', name='消息', exact=True)
            text = "  MARKDOWN_STREAM_QA 原生同一输入\n中文第二行"
            box.fill(text)
            send.click()
            expect(pg.locator("article .userbody").last).to_contain_text("中文第二行")
            expect(btn(pg, "停止")).to_be_visible()
            assert lab.api('runs')['runs'] == []
            live = lab.api(f"chats/{cid}")["messages"]
            assert live[-2]['text'] == text and live[-1]['state'] == 'running'
            pty = term+'/'+lease
            trace = lab.api(pty+'/poll','POST',{'after':0})['data']
            assert 'MARKDOWN_STREAM_QA' in trace
            gate.set()
            expect(pg.locator("article").last.get_by_text("排版完成。", exact=True)).to_be_visible(timeout=15000)
            expect(send).to_have_attribute("data-terminal-ready", "true", timeout=12000)
            assert lab.api(f"chats/{cid}/identity")["id"] == native
            assert lab.api(f"chats/{cid}")["messages"][-1]["meta"]["source"] == "terminal"
            # The native terminal window is not the earlier print result's 1M.
            meter = pg.get_by_label("会话用量")
            expect(meter.locator(".contextBadge")).to_have_text(re.compile(r"ctx$"))
            box.fill("/context"); send.click()
            expect(pg.locator("article .userbody").last).to_have_text("/context", timeout=12000)
            expect(meter.locator(".contextBadge")).to_have_text(re.compile(r"%$"), timeout=12000)
            meter.locator(".contextBadge").hover()
            expect(meter.get_by_role("tooltip")).to_contain_text("上限 400,000 tokens")
            expect(send).to_have_attribute("data-terminal-ready", "true", timeout=15000)
            btn(pg, "结束终端连接").click()
            expect(btn(pg, "发送")).to_be_visible(timeout=15000)
            box.fill("RECALL_MARKER"); btn(pg, "发送").click()
            expect(pg.get_by_text("记得：PINE-27。", exact=True)).to_be_visible(timeout=15000)
            assert lab.api(f"chats/{cid}/identity")["id"] == native and not errors
            emit(pg, "terminal-bridge-rejoin.png")
        finally:
            gate.set()
            br.close()


def test_terminal_attachment_skill_and_background_meter(lab):
    from test_skills import fixture_skill

    cwd = lab.data / "workspace"
    (lab.cfg / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True,
        "projects": {cwd.as_posix(): {"hasTrustDialogAccepted": True}}}), "utf-8")
    settings = lab.cfg / "settings.json"
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "permissions": {"allow": ["Agent"]}}), "utf-8")
    fixture_skill(lab.cfg, "terminal-skill-qa")
    cid = new(lab, "终端附件和后台")
    prior = run(lab, cid, "PINE-27")["meta"]["reportedTotals"]
    conversations = f"chats/{cid}"
    gate = lab.mock.background_continue = threading.Event()
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        try:
            btn(pg, "终端附件和后台").click()
            pg.get_by_label("工具权限").select_option("acceptEdits")
            btn(pg, "会话详情").click()
            pg.get_by_role("tab", name="原生终端").click()
            btn(pg, "打开原生终端").click()
            send = btn(pg, "发送到原生终端")
            box = pg.get_by_role("textbox", name="消息", exact=True)
            meter = pg.get_by_label("会话用量")
            ready = lambda: expect(send).to_have_attribute("data-terminal-ready", "true", timeout=15000)
            ready()
            box.fill("ATTACH_WIRE_QA")
            pg.locator("input[type=file]").set_input_files({"name": "项目 验收 data.txt", "mimeType": "text/plain",
                "buffer": b"NATIVE-ONLY-ATTACH-FIXTURE"})
            expect(box).to_have_value("ATTACH_WIRE_QA")
            expect(btn(pg, "移除 项目 验收 data.txt")).to_be_visible()
            send.click()
            expect(pg.locator("article").last.get_by_text("已收到原生附件验收请求。", exact=True)).to_be_visible(timeout=15000)
            wire = next(c for c in reversed(lab.mock.calls) if "attachment_native_read" in c)
            assert wire["attachment_native_read"] and not wire["attachment_app_instruction"]
            visible_input = lab.api(conversations)["messages"][-2]["text"]
            assert re.fullmatch(r'^ATTACH_WIRE_QA\n@".+/项目 验收 data\.txt"$', visible_input)
            ready()
            box.fill("/terminal-sk")
            pg.get_by_role("option", name=re.compile("terminal-skill-qa")).click(timeout=15000)
            expect(box).to_have_value("/terminal-skill-qa ")
            box.fill("/terminal-skill-qa ARG_VALUE_17"); send.click()
            expect(pg.locator("article").last.get_by_text("原生技能验收：已加载技能。", exact=True)).to_be_visible(timeout=15000)
            assert lab.mock.calls[-1]["skill_argument"] and lab.mock.calls[-1]["native_skill_expanded"]
            ready()
            box.fill("INK_BG_AGENT_QA"); send.click()
            expect(pg.locator("article").last.get_by_text("主回复已产生，后台任务仍在执行。", exact=True)).to_be_visible(timeout=18000)
            expect(pg.get_by_role("region", name="原生终端")).to_contain_text("后台任务运行中")
            expect(meter).to_contain_text("API ≈$")
            meta = lab.api(conversations)["messages"][-1]["meta"]
            assert meta["activity"]["backgroundTasks"] == 1 and meta["output"] == 36
            gate.set()
            expect(pg.locator("article").last.get_by_text("主会话收到原生后台任务通知。", exact=True)).to_be_visible(timeout=18000)
            ready()
            meta = lab.api(conversations)["messages"][-1]["meta"]
            assert meta["output"] == 72 and meta["activity"]["backgroundTasks"] == 0
            assert any("BLUE-19" in event.get("preview", "") for event in meta["activity"]["events"])
            btn(pg, "结束终端连接").click()
            expect(btn(pg, "发送")).to_be_visible(timeout=15000)
            after = lab.api(conversations)["messages"][-1]["meta"]["reportedTotals"]
            assert after["output"] == prior["output"] + 108
            expect(meter).not_to_contain_text("API ≈$")
            assert not errors
        finally:
            gate.set()
            br.close()


def test_print_accepts_multiple_verbatim_supplements_in_same_native_run(lab):
    from test_turn_recovery import wait_for

    cid = new(lab, "打印期间补充")
    chat = f"chats/{cid}"
    gate = lab.mock.meter_continue = threading.Event()
    try:
        rid = lab.turn(cid, "LIVE_METER_QA PINE-27")
        wait_for(lambda: (r := lab.api(f"runs/{rid}"))["text"] and r["state"] == "running", 12)
        second = "  RECALL_MARKER native supplemental\n中文  第二行  "
        third = " THIRD-QUEUE "
        assert lab.turn(cid, second) == rid
        assert lab.turn(cid, third) == rid
        rows = lab.api(chat)["messages"]
        assert [(m["text"], m["state"]) for m in rows[-2:]] == [(second, "queued"), (third, "queued")]
        assert len(lab.api("runs")["runs"]) == 1
        assert not any("THIRD-QUEUE" in c["prompt"] for c in lab.mock.calls)
        gate.set()
        done, _ = lab.finish(rid)
        assert done["state"] == "done" and done["meta"]["nativeResults"] == 2
        rows = lab.api(chat)["messages"]
        assert [m["role"] for m in rows] == ["user", "assistant", "user", "user", "assistant"]
        assert [m["text"] for m in rows[2:4]] == [second, third] and all(m["state"] == "done" for m in rows)
        assert "第一段实时计量" in rows[1]["text"] and rows[-1]["text"] == "记得：PINE-27。"
        wire = next(c for c in lab.mock.calls if "THIRD-QUEUE" in c["prompt"])
        assert second in wire["prompt"] and third in wire["prompt"] and "墨港定位信息" not in wire["prompt"]
        sid = lab.api(f"{chat}/identity")["id"]
        assert rows[1]["meta"]["nativeSession"] == rows[-1]["meta"]["nativeSession"] == sid
    finally:
        gate.set()


def test_terminal_hidden_send_busy_queue_and_native_prompts(lab):
    cwd = lab.data / "workspace"
    (lab.cfg / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True,
        "projects": {cwd.as_posix(): {"hasTrustDialogAccepted": True}}}), "utf-8")
    gate = lab.mock.meter_continue = threading.Event()
    cid = new(lab, "终端原生排队")
    chat = f"chats/{cid}"
    term = chat + "/terminal"
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        try:
            btn(pg, "终端原生排队").click()
            btn(pg, "会话详情").click()
            tab = pg.get_by_role("tab", name="原生终端")
            tab.click(); btn(pg, "打开原生终端").click()
            send = btn(pg, "发送到原生终端")
            box = pg.get_by_role("textbox", name="消息", exact=True)
            panel = pg.get_by_role("region", name="原生终端")
            def ready(value="true"):
                expect(send).to_have_attribute("data-terminal-ready", value, timeout=15000)
            ready()
            lease = lab.api(term)["lease"]
            endpoint = f"{term}/{lease}"
            box.fill("LIVE_METER_QA PINE-27"); send.click()
            expect(btn(pg, "停止")).to_be_visible(timeout=15000)
            pg.get_by_role("tab", name="详情", exact=True).click()
            expect(panel).to_have_count(0)
            queued = "RECALL_MARKER 提前发送\n中文第二行"
            box.fill(queued)
            send.click()  # A single click both reveals the terminal and delivers the raw draft.
            expect(tab).to_have_attribute("aria-selected", "true")
            expect(box).to_have_value("")
            expect(panel.locator(".xterm-rows")).to_contain_text("Queued", timeout=10000)
            assert not lab.api("runs")["runs"] and lab.api(term)["lease"] == lease
            gate.set()
            expect(pg.locator("article").last.get_by_text("记得：PINE-27。", exact=True)).to_be_visible(timeout=15000)
            assert lab.api(chat)["messages"][-2]["text"] == queued
            ready()
            box.fill("/model"); send.click()
            expect(panel.locator(".xterm-rows")).to_contain_text("Enter to save", timeout=10000)
            ready("false")
            box.fill("DO NOT SELECT MODEL"); send.click()
            expect(box).to_have_value("DO NOT SELECT MODEL")
            expect(pg.locator(".toast")).to_contain_text("先处理右侧终端")
            lab.api(endpoint + "/input", "POST", {"text": "\x1b"})
            ready()
            box.fill("PERMISSION_QA_WRITE=not-approved.txt"); send.click()
            expect(panel.locator(".xterm-rows")).to_contain_text("Do you want to create", timeout=12500)
            ready("false")
            box.fill("DO NOT APPROVE FILE"); send.click()
            expect(box).to_have_value("DO NOT APPROVE FILE")
            expect(pg.locator(".toast")).to_contain_text("先处理右侧终端")
            assert not (cwd / "not-approved.txt").exists()
            assert not any("DO NOT" in c["prompt"] for c in lab.mock.calls)
            lab.api(endpoint + "/input", "POST", {"text": "\x1b"})
            ready()
            btn(pg, "结束终端连接").click()
            expect(btn(pg, "发送")).to_be_visible(timeout=15000)
            assert not errors
        finally:
            gate.set()
            # Release only this fixture's isolated terminal if an assertion failed.
            info = lab.api(term)
            if info.get("lease"):
                lab.api(f"{term}/{info['lease']}/close", "POST", {})
            br.close()


def test_print_browser_can_send_during_foreground_then_stop_only_background_task(lab):
    settings = lab.cfg / "settings.json"
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "permissions": {"allow": ["Agent"]}}), "utf-8")
    cid = new(lab, "前后台独立")
    chat = f"chats/{cid}"
    gate = lab.mock.background_continue = threading.Event()
    foreground_gate = lab.mock.meter_continue = threading.Event()
    with sync_playwright() as pw:
        br = browser(pw)
        pg, errors = window(br, lab)
        try:
            btn(pg, "前后台独立").click()
            box = pg.get_by_role("textbox", name="消息", exact=True)
            send = btn(pg, "发送")
            box.fill("INK_BG_AGENT_QA PINE-27"); send.click()
            badge = pg.locator(".backgroundStatus summary")
            expect(badge).to_have_text("后台任务 1 项运行中", timeout=15000)
            expect(pg.locator("article .typing")).to_have_count(0)
            expect(btn(pg, "停止")).to_have_count(0)
            original = lab.api("runs")["runs"][0]["id"]
            box.fill("LIVE_METER_QA next main"); send.click()
            expect(pg.locator("article .typing")).to_have_count(1, timeout=15000)
            expect(btn(pg, "停止")).to_be_visible()
            box.fill("RECALL_MARKER after background stop"); send.click()
            expect(pg.get_by_text("已送至 CLI · 排队中", exact=True)).to_be_visible()
            assert lab.api("runs")["runs"][0]["id"] == original
            badge.click()
            pg.get_by_role("button", name=re.compile("^停止后台任务：")).click()
            expect(badge).to_have_count(0, timeout=12000)
            expect(btn(pg, "停止")).to_be_visible()  # Do not interrupt the blocked foreground fixture.
            foreground_gate.set()
            final, _ = lab.finish(original)
            assert final["state"] == "done"
            assert len(lab.api(chat)["messages"]) >= 6
            expect(pg.get_by_text("第一段实时计量。第二段实时计量。", exact=True)).to_be_visible(timeout=15000)
            # CLI owns scheduling the notification relative to the queued user message.
            replies = [m for m in lab.api(chat)["messages"] if m["role"] == "assistant"]
            assert all(m["state"] == "done" for m in replies)
            assert any(e.get("status") == "已停止" for e in replies[0]["meta"]["activity"]["events"])
            assert any("after background stop" in c["prompt"] for c in lab.mock.calls) and not errors
        finally:
            foreground_gate.set(); gate.set()
            br.close()
