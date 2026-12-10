import os
from playwright.sync_api import expect, sync_playwright

from offline_lab import Lab
from test_dsh_sessions import lab


def test_recovery_activity_locator_terminal_and_autosizing(tmp_path):
    lab = Lab(tmp_path, os.getenv('INKHARBOR_TEST_EXE'))
    try:
        folder = tmp_path / "含空格 '项目"
        folder.mkdir()
        pid = lab.api('projects', 'POST', {'path': str(folder)})['project']['id']
        lab.api('preferences', 'PATCH', {'lastProject': pid})
        a = lab.api('chats', 'POST', {'project': pid})['id']
        lab.finish(lab.turn(a, 'NEVER_INCLUDE_BODY PINE-27'))
        lab.api(f'chats/{a}', 'PATCH', {'title': '来源会话'})
        source = lab.api(f'chats/{a}')
        native_id = source['nativeId']
        link = 'inkharbor://session/' + a
        msg = f'inkharbor://chat/{a}/message/{source["messages"][-1]["id"]}'
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge' if os.name == 'nt' else 'chromium', headless=True,
                                         args=['--disable-background-networking', '--no-first-run'])
            page = browser.new_page(viewport={'width': 1250, 'height': 900}, permissions=['clipboard-read', 'clipboard-write'])
            page.goto(lab.origin + '/#key=' + lab.key)
            box = page.get_by_role('textbox', name='消息', exact=True)
            expect(box).to_be_enabled()
            assert page.evaluate("document.querySelector('textarea[aria-label=消息]').value") == ''
            collapsed = box.bounding_box()['height']
            page.get_by_role('button', name='会话详情', exact=True).click()
            expect(page.get_by_text(native_id, exact=True)).to_be_visible()
            page.get_by_role('button', name='复制终端续聊命令').click()
            expect(page.get_by_text('已复制 PowerShell 续聊命令。', exact=True)).to_be_visible()
            clip = page.evaluate('navigator.clipboard.readText()')
            assert "''项目" in clip and clip.endswith(f'claude --resume {native_id}')
            box.focus()
            page.keyboard.insert_text('粘贴中文\n' * 6)
            grown = box.bounding_box()['height']
            assert grown > collapsed + 40
            box.dispatch_event('compositionstart')
            box.dispatch_event('keydown', {'key': 'Enter', 'code': 'Enter', 'isComposing': True, 'keyCode': 229})
            expect(box).to_have_value('粘贴中文\n' * 6)
            box.dispatch_event('compositionend')
            box.fill('长文本自动换行 ' * 130)
            page.set_viewport_size({'width': 970, 'height': 640})
            assert box.bounding_box()['height'] <= 257
            assert box.evaluate('(e) => e.scrollHeight > e.clientHeight')
            box.fill('')
            expect(box).to_have_value('')
            assert box.bounding_box()['height'] <= collapsed + 2
            page.get_by_role('button', name='会话详情', exact=True).click()
            box.fill('/context')
            menu = page.get_by_role('listbox', name='斜杠命令', exact=True)
            expect(menu).to_be_visible()
            assert 0 <= menu.bounding_box()['y'] < box.bounding_box()['y']
            box.fill('')
            page.set_viewport_size({'width': 1250, 'height': 900})
            b = lab.api('chats', 'POST', {'project': pid})['id']
            lab.api(f'chats/{b}', 'PATCH', {'title': '链接验收'})
            page.reload()
            page.get_by_role('button', name='链接验收', exact=True).click()
            box.fill('CHECK_LOCAL_REFERENCE ' + link + '\n' + msg)
            box.press('Enter')
            expect(page.get_by_text('引用验收：只有定位标记。', exact=True)).to_be_visible(timeout=20000)
            expect(box).to_have_value('')
            receipt = page.get_by_text('发送回执 · 查看附加给 CLI 的内容', exact=True)
            receipt.click()
            pre = receipt.locator('..').locator('pre')
            expect(pre).to_have_count(2)
            assert link in pre.first.inner_text() and native_id in pre.first.inner_text()
            assert msg in pre.last.inner_text() and 'native_anchor' in pre.last.inner_text()
            assert 'NEVER_INCLUDE_BODY' not in '\n'.join(pre.all_inner_texts())
            expect(page.get_by_role('button', name='停止', exact=True)).to_have_count(0, timeout=15000)
            box.fill('PERMISSION_QA_WRITE=activity.txt')
            box.press('Enter')
            approval = page.get_by_role('dialog', name='Claude Code 请求工具权限')
            expect(approval).to_be_visible(timeout=20000)
            expect(page.locator('details.turnActivity[open]').last).to_contain_text('Write')
            approval.get_by_role('button', name='仅允许此次').click()
            expect(page.get_by_text('权限验收：CLI 已执行。', exact=True)).to_be_visible(timeout=20000)
            expect(page.get_by_role('button', name='停止', exact=True)).to_have_count(0, timeout=15000)
            page.reload()
            details = page.locator('details.turnActivity').last
            expect(details).to_be_visible()
            assert details.get_attribute('open') is None
            details.locator('summary').first.click()
            expect(details).to_contain_text('Write')
            expect(details).to_contain_text('activity.txt')
            expect(details).to_contain_text('成功')
            browser.close()
    finally:
        lab.close()


def test_parallel_navigation_and_approval_queue(lab):
    import json
    from test_dsh_browser import browser as edge, window, btn
    from test_dsh_sessions import new

    cfg = lab.cfg / 'settings.json'
    settings = json.loads(cfg.read_text('utf-8'))
    cfg.write_text(json.dumps({**settings, 'permissions': {'ask': ['Write']}}), 'utf-8')
    a, b = new(lab, '并行甲'), new(lab, '并行乙')
    with sync_playwright() as pw:
        br = edge(pw)
        page, errors = window(br, lab)
        box = page.get_by_role('textbox', name='消息', exact=True)
        modal = page.get_by_role('dialog', name='Claude Code 请求工具权限')
        btn(page, '并行甲').click()
        box.fill('PERMISSION_QA_WRITE=parallel-a.txt')
        box.press('Enter')
        expect(modal).to_contain_text('parallel-a.txt', timeout=15000)
        btn(modal, '稍后处理').click()
        expect(btn(page, '待审批 1')).to_be_visible()
        btn(page, '并行乙').click()
        expect(box).to_be_enabled()
        box.fill('PERMISSION_QA_WRITE=parallel-b.txt')
        box.press('Enter')
        expect(modal).to_contain_text('parallel-b.txt', timeout=15000)
        expect(modal).to_contain_text('另有 1 项待审批')
        assert {r['chat'] for r in lab.api('runs')['runs']} == {a, b}
        btn(modal, '拒绝').click()
        expect(btn(page, '待审批 1')).to_be_visible()
        expect(page.get_by_text('权限验收：CLI 未执行。', exact=True)).to_be_visible(timeout=15000)
        btn(page, '待审批 1').click()
        expect(modal).to_contain_text('并行甲')
        expect(modal).to_contain_text('parallel-a.txt')
        btn(modal, '仅允许此次').click()
        expect(modal).to_have_count(0)
        btn(page, '并行甲').click()
        expect(page.get_by_text('权限验收：CLI 已执行。', exact=True)).to_be_visible(timeout=15000)
        assert not errors
        assert (lab.root / 'workspace' / 'parallel-a.txt').is_file()
        assert not (lab.root / 'workspace' / 'parallel-b.txt').exists()
        br.close()


def test_real_background_agent_activity_and_notification_approval(lab):
    import json
    import threading
    from test_dsh_browser import browser as edge, window, btn
    from test_dsh_sessions import new

    cfg = lab.cfg / 'settings.json'
    settings = json.loads(cfg.read_text('utf-8'))
    cfg.write_text(json.dumps({**settings, 'permissions': {'ask': ['Write'], 'allow': ['Agent']}}), 'utf-8')
    cid = new(lab, '后台任务验收')
    gate = lab.mock.background_continue = threading.Event()
    lab.mock.background_approval = True
    try:
        with sync_playwright() as pw:
            br = edge(pw)
            page, errors = window(br, lab)
            btn(page, '后台任务验收').click()
            box = page.get_by_role('textbox', name='消息', exact=True)
            box.fill('INK_BG_AGENT_QA')
            box.press('Enter')
            activity = page.locator('details.turnActivity').first
            expect(page.locator('.backgroundStatus summary')).to_have_text('后台任务 1 项运行中', timeout=18000)
            expect(page.locator('article .typing')).to_have_count(0)
            expect(btn(page, '发送')).to_be_visible()
            expect(page.get_by_text('主回复已产生，后台任务仍在执行。', exact=True)).to_be_visible()
            # Keep the genuine Agent alive past the old two-second kill window.
            assert not gate.wait(2.2)
            assert lab.api('runs')['runs'][0]['phase'] == 'background'
            gate.set()
            modal = page.get_by_role('dialog', name='Claude Code 请求工具权限')
            expect(modal).to_contain_text('after-child.txt', timeout=16000)
            btn(modal, '仅允许此次').click()
            expect(btn(page, '停止')).to_have_count(0, timeout=18000)
            expect(page.get_by_text('主会话收到原生后台任务通知。', exact=False).first).to_be_visible()
            activity.locator('summary').first.click()
            expect(activity).to_contain_text('子代理结果：BLUE-19。')
            assert (lab.root / 'after-child.txt').is_file()
            reply = lab.api(f'chats/{cid}')["messages"][-1]
            assert reply["state"] == "done" and reply["meta"]["nativeResults"] == 2
            assert '子代理结果' not in reply["text"] and not errors
            br.close()
    finally:
        gate.set()
