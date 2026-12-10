import json
import os
import time
from urllib.error import HTTPError

import pytest

from cli_control import approval_preview
from offline_lab import Lab


@pytest.fixture
def desk(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        project = tmp_path / "workspace"
        project.mkdir()
        pid = lab.api("projects", "POST", {"path": str(project)})["project"]["id"]
        cid = lab.api("chats", "POST", {"project": pid})["id"]
        yield lab, project, cid
    finally:
        lab.close()


def await_approval(lab, rid):
    rev = -1
    for _ in range(6):
        snap = lab.api(f"runs/{rid}?after={rev}")
        assert snap["state"] == "running", snap
        if snap["approvals"]:
            return snap["approvals"][0]
        rev = snap["rev"]
    raise AssertionError("Claude Code did not request a tool approval")


def test_native_permissions_manual_deny_allow_then_full_and_default_manual(desk):
    lab, project, cid = desk
    # Native manual mode prompts when no matching allow rule exists.
    cfg = lab.cfg / "settings.json"
    config = json.loads(cfg.read_text("utf-8"))
    config["permissions"] = {"ask": ["Read", "Bash"]}
    config["env"]["ENABLE_TOOL_SEARCH"] = "true"
    cfg.write_text(json.dumps(config), "utf-8")
    settings = lab.api("health")
    assert settings["permissionModes"] == list(settings["nativePermissionModes"])
    assert {"manual", "acceptEdits", "plan", "dontAsk", "bypassPermissions"} <= set(settings["nativePermissionModes"])
    turn = f"chats/{cid}/turn"

    def submit(text, access, **more):
        return lab.api(turn, "POST", {"text": text, "access": access, "expectedRoute": settings["routeId"], **more})["run"]

    for allow, name in [(False, "deny.txt"), (True, "allow.txt")]:
        rid = submit("PERMISSION_QA_WRITE=" + name, "manual")
        assert lab.api("health")["activeRun"] == rid
        approval = await_approval(lab, rid)
        assert approval["tool"] == "Write" and name in approval["input"] and "permission test marker" in approval["input"]
        assert not (project / name).exists()
        approval_api = f"runs/{rid}/approval/{approval['id']}"
        with pytest.raises(HTTPError) as bad:
            lab.api(approval_api, "POST", {"decision": "allow", "updatedInput": {"file_path": "wrong"}})
        assert bad.value.code == 400
        lab.api(approval_api, "POST", {"decision": "allow" if allow else "deny"})
        with pytest.raises(HTTPError) as stale:
            lab.api(approval_api, "POST", {"decision": "allow"})
        assert stale.value.code == 409
        s, _ = lab.finish(rid)
        assert s["state"] == "done" and s["approvals"] == []
        assert (project / name).exists() == allow
        assert ("CLI 已执行" if allow else "CLI 未执行") in s["text"]
        assert all("permission test marker" not in m["text"] and "permission test marker" not in str(m["meta"])
                   for m in lab.api(f"chats/{cid}")["messages"])

    (project / "read.txt").write_text("test existing", "utf-8")
    rid = submit("PERMISSION_QA_READ=read.txt", "manual")
    approval = await_approval(lab, rid)
    assert approval["tool"] == "Read"  # Explicit native 'ask' rule covers otherwise auto-approved reads.
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "deny"})
    assert "CLI 未执行" in lab.finish(rid)[0]["text"]
    rid = submit("PERMISSION_QA_BASH=echo", "manual")
    approval = await_approval(lab, rid)
    assert approval["tool"] == "Bash" and "echo inkharbor_permission_fixture" in approval["input"]
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "deny"})
    assert "CLI 未执行" in lab.finish(rid)[0]["text"]

    with pytest.raises(HTTPError) as denied:
        submit("PERMISSION_QA_WRITE=unconfirmed.txt", "bypassPermissions")
    assert denied.value.code == 409 and not (project / "unconfirmed.txt").exists()
    rid = submit("PERMISSION_QA_WRITE=full.txt", "bypassPermissions", confirmFullAccess=True)
    s, frames = lab.finish(rid)
    assert s["state"] == "done" and s["access"] == "bypassPermissions" and all(not f["approvals"] for f in frames)
    assert (project / "full.txt").read_text("utf-8") == "permission test marker\n"
    rid = lab.turn(cid, "PERMISSION_QA_WRITE=readonly.txt")
    approval = await_approval(lab, rid)
    assert approval["tool"] == "Write"
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "deny"})
    s, _ = lab.finish(rid)
    assert s["state"] == "done" and s["access"] == "manual" and not (project / "readonly.txt").exists()
    again = submit("PERMISSION_QA_WRITE=full-again.txt", "bypassPermissions")
    assert lab.finish(again)[0]["state"] == "done" and (project / "full-again.txt").exists()
    assert lab.finish(submit("old removed option", "read"))[0]["state"] == "error"



def test_stopping_retires_pending_approval(desk):
    lab, folder, cid = desk
    rid = lab.api(f"chats/{cid}/turn", "POST", {"text": "PERMISSION_QA_WRITE=stopped.txt", "access": "manual"})["run"]
    approval = await_approval(lab, rid)
    lab.api(f"runs/{rid}/stop", "POST", {})
    with pytest.raises(HTTPError) as err:
        lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "allow"})
    assert err.value.code == 409
    snap, _ = lab.finish(rid)
    assert snap["state"] == "stopped" and not snap["approvals"] and not (folder / "stopped.txt").exists()


def test_tool_approval_preview_never_truncates_and_exposes_invisible_characters():
    assert approval_preview("Write", {"path": "tool\u202eread"}) == '{\n  "path": "tool\\u202eread"\n}'
    assert json.loads(approval_preview("Write", {"content": "x" * 33000}))["content"] == "x" * 33000
    assert approval_preview("Write", ["not an object"]) is None


def test_approval_applies_to_running_process_after_route_change(desk):
    lab, folder, cid = desk
    rid = lab.api(f"chats/{cid}/turn", "POST", {"text": "PERMISSION_QA_WRITE=route.txt", "access": "manual"})["run"]
    approval = await_approval(lab, rid)
    lab.setroute(False)
    try:
        lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "allow"})
        snap, _ = lab.finish(rid)
        assert snap["state"] == "done" and not snap["approvals"] and (folder / "route.txt").exists()
    finally:
        lab.setroute(True)


def test_cli_cancel_retires_approval_without_grant_or_reuse():
    import io
    from types import SimpleNamespace
    from service import Job

    job = Job("fixture-chat", "fixture-row", "manual")
    sink = io.BytesIO()
    job.proc = SimpleNamespace(stdin=sink)
    job.control({"type": "control_request", "request_id": "fixture-request", "request": {
        "subtype": "can_use_tool", "tool_name": "Write", "input": {"file_path": "fixture.txt", "content": "fixture"},
    }})
    approval = job.snapshot()["approvals"][0]
    job.control({"type": "control_cancel_request", "request_id": "fixture-request"})
    assert not sink.getvalue() and not job.snapshot()["approvals"]
    from engine import Problem
    with pytest.raises(Problem):
        job.decide(approval["id"], "allow")



def test_cli_help_supports_current_and_legacy_manual_alias():
    from cli_control import confirmed_mode, discover_permissions

    current = '''  --permission-mode <mode>     Permission mode
                         (choices: "acceptEdits", "auto",
                         "bypassPermissions", "manual", "dontAsk", "plan")
    --setting-sources <sources>  Other choices (user, project, local)
'''
    legacy = current.replace('"manual"', '"default"')
    assert discover_permissions(current) == {mode: mode for mode in
        ['manual', 'acceptEdits', 'plan', 'auto', 'dontAsk', 'bypassPermissions']}
    assert discover_permissions(legacy)['manual'] == 'default'
    assert discover_permissions(current.replace('"plan"', '"futureMode"'))['futureMode'] == 'futureMode'
    assert confirmed_mode('manual', 'default') and not confirmed_mode('read', 'dontAsk')
    assert not confirmed_mode('plan', 'default') and not confirmed_mode('auto', None)


def test_native_accept_edits_plan_dont_ask_and_auto(desk):
    lab, project, _ = desk
    settings = lab.api('health')
    pid = lab.api('projects', 'POST', {'path': str(project)})['project']['id']

    def submit(mode, text, success):
        cid = lab.api('chats', 'POST', {'project': pid})['id']
        path = f'chats/{cid}'
        rid = lab.api(path + '/turn', 'POST', {'text': text, 'access': mode, 'expectedRoute': settings['routeId']})['run']
        rev = -1
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            frame = lab.api(f'runs/{rid}?after={rev}')
            rev = frame['rev']
            if frame['approvals']:
                assert mode == 'plan' and not success
                for req in frame['approvals']:
                    lab.api(f'runs/{rid}/approval/{req["id"]}', 'POST', {'decision': 'deny'})
            if frame['state'] != 'running':
                break
        assert frame['state'] == 'done', frame
        assert frame['access'] == mode and lab.api(path)['messages'][-1]['meta']['access'] == mode
        if text.startswith('PERMISSION_QA_WRITE='):
            assert (project / text.split('=', 1)[1]).exists() is success
            assert ('CLI 已执行' if success else 'CLI 未执行') in frame['text']

    submit('acceptEdits', 'PERMISSION_QA_WRITE=accepted-edit.txt', True)
    submit('plan', 'PERMISSION_QA_WRITE=plan-must-not-write.txt', False)
    submit('dontAsk', 'PERMISSION_QA_WRITE=dont-ask-denied.txt', False)
    path = lab.cfg / 'settings.json'
    config = json.loads(path.read_text('utf-8'))
    config['permissions'] = {'allow': ['Write']}
    path.write_text(json.dumps(config), 'utf-8')
    submit('dontAsk', 'PERMISSION_QA_WRITE=dont-ask-rule-allows.txt', True)
    submit('manual', 'PERMISSION_QA_WRITE=manual-native-rule-allows.txt', True)
    if 'auto' in settings['nativePermissionModes']:
        submit('auto', 'Simple offline automatic-mode connection check', True)



def test_chat_permission_persists_independently_and_is_used_for_native_launch(desk):
    lab, workspace, first = desk
    # Simulate a pre-schema chat that still has an old WebView choice.
    import sqlite3
    with sqlite3.connect(lab.data / 'history.sqlite3') as db:
        db.execute('update chats set access=NULL where id=?', (first,))
    path = f"chats/{first}"
    choose = lambda path, value, **more: lab.api(path + '/options', 'POST', {'key': 'access', 'value': value, **more})
    assert choose(path, 'plan', migrate=True)['access'] == 'plan'
    assert choose(path, 'manual', migrate=True)['access'] == 'plan'
    assert lab.api('preferences').get('defaultAccess', 'manual') == 'manual'
    with pytest.raises(HTTPError) as denied:
        choose(path, 'bypassPermissions')
    assert denied.value.code == 409 and lab.api(path)['access'] == 'plan'
    lab.api('preferences', 'PATCH', {'fullAccessConfirmed': True})
    assert choose(path, 'bypassPermissions')['access'] == 'bypassPermissions'
    second = 'chats/' + lab.api('chats', 'POST', {})['id']
    assert lab.api(second)['access'] == 'bypassPermissions'
    assert choose(second, 'acceptEdits')['access'] == 'acceptEdits'
    lab.halt(); lab.start()
    assert lab.api(path)['access'] == 'bypassPermissions' and lab.api(second)['access'] == 'acceptEdits'
    assert lab.api('chats/'+lab.api('chats','POST',{})['id'])['access'] == 'acceptEdits'
    assert lab.finish(lab.api(path+'/turn', 'POST', {'text':'存储的完全访问测试'})['run'])[0]['access'] == 'bypassPermissions'
    assert lab.finish(lab.api(second+'/turn', 'POST', {'text':'另一个会话的权限测试'})['run'])[0]['access'] == 'acceptEdits'
    if os.name == 'nt':
        native = {'hasCompletedOnboarding': True, 'projects': {workspace.as_posix(): {'hasTrustDialogAccepted': True}}}
        (lab.cfg / '.claude.json').write_text(json.dumps(native), 'utf-8')
        term = path + '/terminal'
        lease = lab.api(term, 'POST', {})['lease']
        try:
            from test_turn_recovery import wait_for
            import psutil
            # Inspect only the owned fixture session's command line and permission flag.
            def native_launch():
                for child in psutil.Process(lab.proc.pid).children(recursive=True):
                    try: line = child.cmdline()
                    except psutil.NoSuchProcess: continue
                    if '--permission-mode' in line:
                        return line
            line = wait_for(native_launch, 12)
            assert line[line.index('--permission-mode')+1] == 'bypassPermissions'
        finally:
            lab.api(f'{term}/{lease}/close', 'POST', {})
