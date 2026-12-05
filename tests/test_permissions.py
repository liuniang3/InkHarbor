import json
import os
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


def test_native_permissions_manual_deny_allow_then_full_and_readonly(desk):
    lab, project, cid = desk
    # Existing CLI allow rules cannot silently approve manual-mode requests.
    cfg = lab.cfg / "settings.json"
    config = json.loads(cfg.read_text("utf-8"))
    config["permissions"] = {"allow": ["Read", "Write", "Bash"]}
    cfg.write_text(json.dumps(config), "utf-8")
    settings = lab.api("health")
    assert settings["permissionModes"] == ["read", "manual", "full"]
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
    assert approval["tool"] == "Read"  # CLI's '*' ask rule also covers normally auto-approved reads.
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "deny"})
    assert "CLI 未执行" in lab.finish(rid)[0]["text"]
    rid = submit("PERMISSION_QA_BASH=echo", "manual")
    approval = await_approval(lab, rid)
    assert approval["tool"] == "Bash" and "echo inkharbor_permission_fixture" in approval["input"]
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "deny"})
    assert "CLI 未执行" in lab.finish(rid)[0]["text"]

    with pytest.raises(HTTPError) as denied:
        submit("PERMISSION_QA_WRITE=unconfirmed.txt", "full")
    assert denied.value.code == 409 and not (project / "unconfirmed.txt").exists()
    rid = submit("PERMISSION_QA_WRITE=full.txt", "full", confirmFullAccess=True)
    s, frames = lab.finish(rid)
    assert s["state"] == "done" and s["access"] == "full" and all(not f["approvals"] for f in frames)
    assert (project / "full.txt").read_text("utf-8") == "permission test marker\n"
    rid = lab.turn(cid, "PERMISSION_QA_WRITE=readonly.txt")
    s, _ = lab.finish(rid)
    assert s["access"] == "read" and not (project / "readonly.txt").exists()
    assert not any(tool == "Write" for tool in lab.mock.calls[-1]["tools"])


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
    assert approval_preview("Write", {"content": "x" * 33000}) is None
    assert approval_preview("Write", ["not an object"]) is None


def test_approval_rechecks_provider_and_stops_stale_run(desk):
    lab, folder, cid = desk
    rid = lab.api(f"chats/{cid}/turn", "POST", {"text": "PERMISSION_QA_WRITE=route.txt", "access": "manual"})["run"]
    approval = await_approval(lab, rid)
    lab.setroute(False)
    try:
        with pytest.raises(HTTPError) as err:
            lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "allow"})
        assert err.value.code == 409
        snap, _ = lab.finish(rid)
        assert snap["state"] == "stopped" and not snap["approvals"] and not (folder / "route.txt").exists()
    finally:
        lab.setroute(True)


def test_expired_approval_is_denied_not_reused():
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
    job.expire(approval["id"])
    frame = json.loads(sink.getvalue())
    assert frame["response"]["response"]["behavior"] == "deny" and frame["response"]["response"]["interrupt"] is True
    assert not job.snapshot()["approvals"]
