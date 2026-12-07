import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from playwright.sync_api import expect, sync_playwright

from offline_lab import Lab
from output_files import OutputTracker, checked_file, snapshot


def _tool(tracker, file, error=False):
    tracker.feed({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': 'fixture', 'name': 'Write', 'input': {'file_path': str(file)}}]}})
    tracker.feed({'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'fixture', 'is_error': error}]}})


def test_requires_native_evidence_and_revalidates_path(tmp_path):
    folder = tmp_path / 'project'
    folder.mkdir()
    report = folder / 'report.txt'
    report.write_text('preexisting')
    tracker = OutputTracker(folder, True, snapshot(folder))
    assert not tracker.finish('[report](report.txt)')
    _tool(tracker, report, error=True)
    assert not tracker.finish('[report](report.txt)')
    outside = tmp_path / 'outside.txt'
    outside.write_text('outside')
    _tool(tracker, outside)
    _tool(tracker, report)
    assert [f['name'] for f in tracker.finish('[report](report.txt)')] == ['report.txt']
    assert checked_file(folder, 'report.txt') is not None
    assert all(checked_file(folder, invalid) is None for invalid in (
        '../outside.txt', '.git/config', str(outside), 'con.txt', 'report.txt:stream', 'report.txt.'))
    report.unlink()
    os.link(outside, report)
    assert checked_file(folder, 'report.txt') is None


def test_small_shell_generated_outputs_are_detected_without_markdown(tmp_path):
    (tmp_path / 'preexisting.docx').write_bytes(b'preexisting fixture')
    tracker = OutputTracker(tmp_path, True, snapshot(tmp_path))
    (tmp_path / 'new film.mp4').write_bytes(b'new fixture')
    assert not tracker.finish('Plain response')
    tracker.feed({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': 'shell', 'name': 'Bash', 'input': {'command': 'fixture'}}]}})
    tracker.feed({'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'shell'}]}})
    output, = tracker.finish('Plain response')
    assert output['name'] == 'new film.mp4' and output['detected']


@pytest.mark.skipif(os.name != 'nt', reason='Windows shell actions')
def test_true_cli_output_cards_and_dsh_actions(tmp_path):
    lab = Lab(tmp_path, os.getenv('INKHARBOR_TEST_EXE'))
    try:
        folder = tmp_path / 'workspace'
        folder.mkdir()
        (folder / 'preexisting.txt').write_text('fixture')
        project = lab.api('projects', 'POST', {'path': str(folder)})['project']['id']
        cid = lab.api('chats', 'POST', {'project': project})['id']
        chat = f'chats/{cid}'

        def submit(text):
            rid = lab.api(chat + '/turn', 'POST', {'text': text, 'access': 'bypassPermissions', 'confirmFullAccess': True, 'expectedRoute': lab.api('health')['routeId']})['run']
            assert lab.finish(rid)[0]['state'] == 'done'
            return lab.api(chat)['messages'][-1]

        m = submit('OUTPUT_SHELL_QA')
        assert (folder / 'qa artifact.txt').read_text() == 'output fixture'
        (file,) = m['meta']['outputs']
        assert file['name'] == 'qa artifact.txt' and file['canOpen'] is True
        route = f'{chat}/messages/{m["id"]}/outputs/'
        with pytest.raises(HTTPError) as unauthenticated:
            urlopen(Request(lab.origin + '/api/' + route + file['id'] + '/open', data=b'{}', method='POST'), timeout=5)
        assert unauthenticated.value.code == 401
        with pytest.raises(HTTPError) as unknown:
            lab.api(route + str(uuid4()) + '/open', 'POST', {})
        assert unknown.value.code == 404
        with pytest.raises(HTTPError) as raw_input:
            lab.api(route + file['id'] + '/open', 'POST', {'path': str(folder / 'preexisting.txt')})
        assert raw_input.value.code == 400

        m_script = submit('PERMISSION_QA_WRITE=script.ps1')
        (script,) = m_script['meta']['outputs']
        assert script['name'] == 'script.ps1' and not script['canOpen']
        with pytest.raises(HTTPError) as unsafe:
            lab.api(f'{chat}/messages/{m_script["id"]}/outputs/{script["id"]}/open', 'POST', {})
        assert unsafe.value.code == 403

        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True,
                                         args=['--disable-background-networking', '--no-first-run'])
            page = browser.new_page()
            opened = []

            def intercept(req):
                opened.append((req.request.url.rsplit('/', 1)[1], req.request.post_data_json))
                req.fulfill(json={'ok': True})

            pattern = '**/api/' + route + file['id'] + '/*'
            page.route(pattern, intercept)
            page.goto(lab.origin + '/#key=' + lab.key + '&chat=' + cid)
            # The initial launch URL is for unlocking; select the chat via the sidebar.
            row = page.locator('[data-row-key="session:' + cid + '"]')
            if not page.get_by_role('button', name='工作成果', exact=True).count():
                row.click()
            link = page.get_by_role('button', name='工作成果', exact=True)
            expect(link).to_be_visible()
            expect(page.get_by_role('button', name='不打开', exact=True)).to_have_count(0)
            with page.expect_response(pattern):
                link.click()
            card = page.get_by_role('button', name='qa artifact.txt', exact=True)
            card.click(button='right')
            menu = page.get_by_role('menu', name='输出文件选项', exact=True)
            expect(menu).to_be_visible()
            with page.expect_response(pattern):
                menu.get_by_role('menuitem', name='在文件资源管理器中显示').click()
            assert opened == [('open', {}), ('reveal', {})]
            page.unroute(pattern)
            (folder / 'qa artifact.txt').unlink()
            link.click()
            expect(page.locator('.toast')).to_contain_text('文件已移动、删除')
            browser.close()
    finally:
        lab.close()
