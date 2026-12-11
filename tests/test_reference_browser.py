"""Exercise stable internal references in rendered Edge with the original CLI and a local fixture."""

import os, re, sqlite3, time, uuid
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from offline_lab import Lab


def add_rows(lab, cid, rows):
    with sqlite3.connect(lab.data / "history.sqlite3") as db:
        db.executemany(
            "insert into messages(id,chat,role,text,files,state,note,created) values(?,?,?,?,'[]','done','',?)",
            [
                (mid, cid, role, text, int(time.time() * 1000))
                for mid, role, text in rows
            ],
        )


def test_message_links_across_chats_and_selected_context(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    uid = lambda: str(uuid.uuid4())
    try:
        pa = tmp_path / "写作计划"
        pb = tmp_path / "验收笔记"
        pa.mkdir()
        pb.mkdir()
        ap, bp = [
            lab.api("projects", "POST", {"path": str(path)})["project"]["id"]
            for path in (pa, pb)
        ]
        ca, cb = [lab.api("chats", "POST", {"project": pid})["id"] for pid in (ap, bp)]
        for c, t in [(ca, "设计讨论"), (cb, "发布清单")]:
            lab.api("chats/" + c, "PATCH", {"title": t})
        mid = uid()
        uri = f"inkharbor://chat/{ca}/message/{mid}"
        text = "🌿 NEVER_INCLUDE_HEAD\r\n唯一允许的引文\r\nNEVER_INCLUDE_TAIL"
        origin_user = uid()
        origin_md = uid()
        second = uid()
        self_uri = f"inkharbor://chat/{ca}/message/{second}"
        add_rows(
            lab,
            ca,
            [
                (uid(), "user", "NEVER_INCLUDE_NEIGHBOR"),
                (mid, "assistant", text + "\n\n延伸阅读：" + self_uri),
                *[(uid(), "assistant", "填充较长的讨论。" * 15) for _ in range(22)],
                (second, "user", "核对结束。"),
            ],
        )
        add_rows(
            lab,
            cb,
            [
                (origin_user, "user", "参见（" + uri + "）。"),
                (
                    origin_md,
                    "assistant",
                    "[当时的结论]("
                    + uri
                    + ")，也可直接看 "
                    + uri
                    + "。\n\n`"
                    + uri
                    + "`\n\n```text\n"
                    + uri
                    + "\n```\n\n[无效](javascript:never)",
                ),
            ],
        )
        lab.api("preferences", "PATCH", {"lastProject": ap})
        with sync_playwright() as pw:
            br = pw.chromium.launch(
                channel="msedge" if os.name == "nt" else "chromium", headless=True
            )
            ctx = br.new_context(
                locale="zh-CN",
                viewport={"width": 1240, "height": 820},
                permissions=["clipboard-read", "clipboard-write"],
                reduced_motion="reduce",
            )
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(lab.origin + "/#key=" + lab.key)
            button = lambda label: pg.get_by_role("button", name=label, exact=True)
            msg = pg.get_by_role("textbox", name="消息", exact=True)
            crumb = pg.locator(".projectCrumb")
            title = pg.locator(".crumb b")
            row = lambda mid: pg.locator(f'[data-message-id="{mid}"]')

            def at(mid):
                el = row(mid)
                expect(el).to_have_class(re.compile(r"\brefTarget\b"))
                expect(el).to_be_focused()
                assert el.evaluate(
                    '(e)=>{const a=e.getBoundingClientRect(),b=e.closest(".stream").getBoundingClientRect();return a.top < b.bottom && a.bottom > b.top}'
                )

            def switch(name):
                button("切换项目").click()
                pg.locator(".projectList button").filter(has_text=name).click()
                expect(crumb).to_have_text(name)

            expect(title).to_have_text("设计讨论")
            row(mid).get_by_role("button", name="复制消息链接").click()
            assert pg.evaluate("navigator.clipboard.readText()") == uri.replace("inkharbor:", "ccfrontstage:")
            # No address, auth fragment, raw content, CLI native ID, or path on the clipboard.
            assert (
                len(uri.split("/")) == 6 and lab.key not in uri and str(pa) not in uri
            )
            row(second).get_by_role("button", name="复制消息链接").click()
            assert pg.evaluate("navigator.clipboard.readText()") == self_uri.replace("inkharbor:", "ccfrontstage:")
            row(mid).get_by_role("button", name="复制消息链接").click()
            switch("验收笔记")
            expect(title).to_have_text("发布清单")
            ast = row(origin_md)
            expect(ast.locator(".messageRef")).to_have_count(2)
            expect(
                ast.locator(
                    'code .messageRef, a[href^="javascript:"], a[href^="inkharbor:"]'
                )
            ).to_have_count(0)
            ast.get_by_role("button", name="当时的结论", exact=True).focus()
            pg.keyboard.press("Enter")
            expect(crumb).to_have_text("写作计划")
            at(mid)
            # Nested same-chat reference; return first to the source message, then to the citing message.
            row(mid).locator(".messageRef").click()
            at(second)
            button("返回引用处").click()
            at(mid)
            button("返回引用处").click()
            at(origin_md)
            expect(crumb).to_have_text("验收笔记")
            expect(button("返回引用处")).to_have_count(0)
            button("新建对话").click()
            draft = "CHECK_LOCAL_REFERENCE 草稿：\n" + uri
            msg.fill(draft)
            pg.get_by_label("思考深度", exact=True).select_option("low")
            pg.get_by_label("模型", exact=True).select_option("sonnet")
            tray = pg.get_by_role("region", name="本轮内部引用")
            expect(tray.locator(".draftRef")).to_have_count(1)
            button("定位原文").click()
            expect(title).to_have_text("设计讨论")
            at(mid)
            # A background render must not immediately scroll a long transcript back to its last turn.
            pg.evaluate(
                "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
            )
            at(mid)
            screenshot = os.getenv("INKHARBOR_REF_SCREENSHOT")
            if screenshot:
                pg.screenshot(path=str(Path(screenshot)))
            assert not lab.mock.calls
            button("返回引用处").click()
            expect(crumb).to_have_text("验收笔记")
            expect(msg).to_have_value(draft)
            expect(msg).to_be_focused()
            expect(pg.get_by_label("思考深度", exact=True)).to_have_value("low")
            expect(pg.get_by_label("模型", exact=True)).to_have_value("sonnet")
            button("预览并附上原文").click()
            expect(pg.get_by_role("dialog")).to_contain_text("示例供应商")
            button("取消").click()
            assert not lab.mock.calls
            button("发送").click()
            expect(
                pg.get_by_text("引用验收：只有定位标记。", exact=True)
            ).to_be_visible(timeout=35000)
            dest = pg.evaluate('sessionStorage.getItem("inkharbor-chat")')
            d = lab.api("chats/" + dest)
            assert (
                d["project"] == bp
                and d["messages"][0]["text"] == draft
                and not d["messages"][0]["quotes"]
            )
            msg.fill("CHECK_LOCAL_REFERENCE 讨论这里：" + uri)
            button("预览并附上原文").click()
            box = pg.get_by_label("引用原文（可选中其中一段）")
            box.focus()

            def select_excerpt():
                box.evaluate(
                    'e=>{const s="唯一允许的引文", i=e.value.indexOf(s);e.setSelectionRange(i,i+s.length);e.dispatchEvent(new Event("select",{bubbles:true}));document.dispatchEvent(new Event("selectionchange"));}'
                )

            select_excerpt()
            expect(pg.locator(".quoteCount")).to_have_text("已选 7 字")
            button("附到本轮草稿").click()
            expect(button("取消附文（7 字）")).to_be_visible()
            # Removing the URI must revoke consent even when the same URI is pasted again.
            msg.fill("")
            msg.fill("CHECK_LOCAL_REFERENCE 讨论这里：" + uri)
            expect(button("预览并附上原文")).to_be_visible()
            button("预览并附上原文").click()
            box.focus()
            select_excerpt()
            expect(pg.locator(".quoteCount")).to_have_text("已选 7 字")
            button("附到本轮草稿").click()
            button("发送").click()
            expect(
                pg.get_by_text("引用验收：仅收到选定原文。", exact=True)
            ).to_be_visible(timeout=35000)
            expect(
                pg.get_by_text("发送时附上了 1 段引用原文", exact=True)
            ).to_be_visible()
            q = lab.api("chats/" + dest)["messages"][2]["quotes"]
            assert (
                len(q) == 1 and q[0]["uri"] == uri and q[0]["end"] - q[0]["start"] == 7
            )
            # A streamed text delta is not a terminal CLI turn. Wait as a real
            # user must before quitting, then simulate a fresh application page.
            expect(button("停止")).to_have_count(0, timeout=20000)
            from test_turn_recovery import wait_for
            wait_for(lambda: not lab.api("health")["busy"], 15)
            pg.goto("about:blank")
            count = len(lab.mock.calls)
            lab.api("chats/" + ca, "PATCH", {"title": "已更名的设计讨论"})
            lab.halt()
            lab.start()
            pg.goto(lab.origin + "/#key=" + lab.key)
            switch("验收笔记")
            pg.get_by_role("navigation", name="对话记录").get_by_role(
                "button", name="发布清单", exact=True
            ).click()
            expect(title).to_have_text("发布清单")
            row(origin_user).locator(".messageRef").click()
            at(mid)
            expect(title).to_have_text("已更名的设计讨论")
            button("返回引用处").click()
            at(origin_user)
            # Missing source, wrong message/chat pairing, and malformed variants do not move or overwrite the draft.
            pg.set_viewport_size({"width": 390, "height": 844})
            wrong = f"inkharbor://chat/{cb}/message/{mid}"
            msg.fill(wrong)
            button("定位原文").click()
            expect(pg.get_by_role("status")).to_contain_text("找不到引用的消息")
            expect(msg).to_have_value(wrong)
            for suffix in ("?token=invalid", "#fragment", "/other", ".invalid"):
                msg.fill(uri + suffix)
                expect(tray).to_have_count(0)
            lab.api("chats/" + ca, "DELETE", {})
            msg.fill(draft)
            button("定位原文").click()
            expect(pg.get_by_role("status")).to_contain_text("找不到引用的消息")
            expect(title).to_have_text("发布清单")
            expect(msg).to_have_value(draft)
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert (
                pg.url == lab.origin + "/"
                and len(lab.mock.calls) == count
                and not errors
            ), errors
            ctx.close()
            br.close()
    finally:
        lab.close()


def test_manual_copy_slow_navigation_and_pending_attachment(tmp_path):
    """A delayed read/navigation cannot hijack the selected chat or silently send without a file."""
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        ca, cb = [lab.api("chats", "POST", {})["id"] for _ in range(2)]
        mid = str(uuid.uuid4())
        link = f"inkharbor://chat/{ca}/message/{mid}"
        add_rows(lab, ca, [(mid, "assistant", "很" * 6100)])
        lab.api("chats/" + ca, "PATCH", {"title": "长文"})
        lab.api("chats/" + cb, "PATCH", {"title": "普通笔记"})
        with sync_playwright() as pw:
            br = pw.chromium.launch(
                channel="msedge" if os.name == "nt" else "chromium", headless=True
            )
            pg = br.new_page(locale="zh-CN")
            pg.add_init_script(
                """Object.defineProperty(navigator, "clipboard", { value: {writeText:() => Promise.reject(Error("denied"))} });
              const nativeFetch = window.fetch; window.fetch = async (...args) => {
                if (window.delayPath && args[0] === window.delayPath) {
                  window.delayPath = null; await new Promise(r => window.releaseVisit = r);
                }
                return nativeFetch(...args);
              };
              const read = FileReader.prototype.readAsDataURL; FileReader.prototype.readAsDataURL = function(file) {
                window.finishRead = () => read.call(this, file);
              };"""
            )
            pg.goto(lab.origin + "/#key=" + lab.key)
            button = lambda n: pg.get_by_role("button", name=n, exact=True)
            msg = pg.get_by_role("textbox", name="消息", exact=True)
            button("长文").click()
            button("复制消息链接").click()
            expect(pg.get_by_label("内部消息链接")).to_have_value(link.replace("inkharbor:", "ccfrontstage:"))
            button("关闭弹窗").click()
            button("普通笔记").click()
            msg.fill(link)
            button("预览并附上原文").click()
            expect(button("附到本轮草稿")).to_be_enabled()
            expect(pg.locator(".quoteCount")).to_contain_text("6100 字")
            button("取消").click()
            pg.evaluate('(id)=>window.delayPath="/api/chats/"+id', ca)
            button("定位原文").click()
            pg.wait_for_function("!!window.releaseVisit")
            button("新建对话").click()
            msg.fill("新的独立草稿")
            with pg.expect_event("requestfinished", predicate=lambda r: r.url.endswith("/api/chats/" + ca)):
                pg.evaluate("window.releaseVisit()")
            pg.evaluate("new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))")
            expect(msg).to_have_value("新的独立草稿")
            expect(button("返回引用处")).to_have_count(0)
            button("普通笔记").click()
            expect(msg).to_have_value(link)
            pg.get_by_label("选择图片或文件").set_input_files(
                {
                    "name": "资料.md",
                    "mimeType": "text/plain",
                    "buffer": "南山样本".encode(),
                }
            )
            pg.wait_for_function("!!window.finishRead")
            msg.fill("FILE_MARKER")
            msg.press("Enter")
            expect(button("发送")).to_be_disabled()
            assert not lab.mock.calls
            pg.evaluate("window.finishRead()")
            expect(button("移除 资料.md")).to_be_visible()
            button("发送").click()
            expect(pg.get_by_text("材料摘要：南山样本。", exact=True)).to_be_visible(
                timeout=30000
            )
            br.close()
    finally:
        lab.close()
