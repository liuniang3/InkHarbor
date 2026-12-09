"""Counters, privacy, scope and synchronization using synthetic data only."""

import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
import pytest
from engine import Problem, official_cli, cli_args
from metrics import Meter
from native_history import long_path, records
from quota import Quota, plans, SUBS, RENEW, NoRedirect
from test_dsh_sessions import lab, new, run, reject


def test_counters_idempotent_main_context_cumulative_cost():
    meter = Meter()
    usage = {
        "input_tokens": 30,
        "output_tokens": 4,
        "cache_read_input_tokens": 60,
        "cache_creation_input_tokens": 10,
    }
    for name in ["a", "b"]:
        msg = {"id": name, "model": "main", "usage": usage}
        meter.observe(
            {"type": "stream_event", "event": {"type": "message_start", "message": msg}}
        )
        meter.observe(
            {
                "type": "stream_event",
                "event": {"type": "message_delta", "usage": {"output_tokens": 9}},
            }
        )
        meter.observe({"type": "stream_event", "event": {"type": "message_stop"}})
        meter.observe({"type": "assistant", "message": msg})
        meter.observe({"type": "assistant", "message": msg})
    meter.observe(
        {
            "type": "assistant",
            "parent_tool_use_id": "child",
            "message": {"id": "sub", "model": "small", "usage": {"input_tokens": 8000}},
        }
    )
    assert (
        meter.snapshot()["steps"] == 2
        and meter.snapshot()["output"] == 18
        and meter.snapshot()["contextUsed"] == 100
    )
    meter.observe(
        {
            "type": "result",
            "duration_ms": 990,
            "duration_api_ms": 3100,
            "total_cost_usd": 0.012,
            "modelUsage": {
                "main": {"contextWindow": 1000},
                "small": {"contextWindow": 10},
            },
            "usage": {"output_tokens": 82},
        }
    )
    data = meter.snapshot()
    assert (
        data["output"] == 82
        and data["contextWindow"] == 1000
        and data["reportedTotals"]["costUsd"] == 0.012
    )
    meter.final = {
        "modelUsage": {"small": {"contextWindow": 10}},
        "usage": {"output_tokens": -1},
        "total_cost_usd": float("nan"),
    }
    assert (
        "contextWindow" not in meter.snapshot()
        and "reportedTotals" not in meter.snapshot()
    )


def fake_plans():
    p = {
        "status": "active",
        "starts_at": "2020-01-01T00:00:00Z",
        "expires_at": "2099-12-30T00:00:00Z",
        "group": {
            "name": "合成 A",
            "platform": "anthropic",
            "daily_limit_usd": 10,
            "weekly_limit_usd": "50",
            "monthly_limit_usd": 200,
        },
        "daily_usage_usd": 3.2,
        "daily_window_start": "2026-12-07T03:40:00Z",
        "account_email": "NOT-FOR-UI",
    }
    return [
        p,
        {**p, "group": {**p["group"], "name": "合成 B", "platform": "claude"}},
        {**p, "group": {"platform": "gpt"}},
        {**p, "status": "archived"},
        {**p, "expires_at": "2021-01-01T00:00:00Z"},
    ]


def test_quota_per_user_windows_allowlist():
    now = 1796616000
    out = plans(fake_plans(), now)
    assert len(out) == 2 and "NOT-FOR-UI" not in json.dumps(out)
    daily = out[0]["windows"][0]
    assert (
        daily["used"] == 3.2
        and daily["limit"] == 10
        and daily["resetAt"] == 1796701200000
    )
    assert (
        out[0]["windows"][1]["used"] is None and out[0]["windows"][1]["resetAt"] is None
    )
    assert NoRedirect().redirect_request(None, None, None, None, None, None) is None


def test_quota_weekly_reset_is_independent_of_package_expiration():
    reset = datetime(2026, 12, 13, 16, 30, tzinfo=timezone.utc).timestamp()
    expiry = datetime(2026, 12, 20, 4, 15, 16, tzinfo=timezone.utc).timestamp()
    p = {
        **fake_plans()[0],
        "weekly_window_start": "2026-12-06T18:30:00+02:00",
        "expires_at": "2026-12-20T05:15:16+01:00",
    }
    now = reset - 3600

    def weekly(plan):
        return next(w for w in plan["windows"] if w["scope"] == "weekly")

    active = plans([p], now)[0]
    assert weekly(active)["resetAt"] == int(reset * 1000)
    assert active["expiresAt"] == int(expiry * 1000)
    assert weekly(plans([p], reset)[0])["resetAt"] is None
    ends_first = {**p, "expires_at": "2026-12-13T16:30:00Z"}
    last_window = plans([ends_first], now)[0]
    assert weekly(last_window)["resetAt"] is None
    assert last_window["expiresAt"] == int(reset * 1000)
    assert plans([ends_first], reset) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows account encryption")
def test_quota_dpapi_renew_and_revoke(tmp_path):
    calls = []
    a = uuid.uuid4().hex
    b = uuid.uuid4().hex
    next_a = uuid.uuid4().hex
    next_b = uuid.uuid4().hex
    expired = False

    def transport(path, credential):
        calls.append(path)
        if path == RENEW:
            assert credential == b
            return {"access_token": next_a, "refresh_token": next_b}
        assert path == SUBS
        if expired and credential == a:
            raise Problem("expired", 401)
        assert credential in (a, next_a)
        return fake_plans()

    q = Quota(tmp_path, transport)
    assert not q.status()["bound"] and not calls
    with pytest.raises(Problem):
        q.bind({"access": "sk-" + a})
    obj = q.bind({"access": a, "refresh": b})
    assert obj["bound"] and len(obj["plans"]) == 2
    assert all(x.encode() not in q.path.read_bytes() for x in (a, b))
    assert a not in json.dumps(obj) and b not in json.dumps(obj)
    expired = True
    q = Quota(tmp_path, transport)
    assert q.status()["bound"] and calls == [SUBS, SUBS, RENEW, SUBS]
    q.status()
    assert len(calls) == 4
    q.transport = lambda *x: (_ for _ in ()).throw(Problem("offline", 502))
    q.last = 0
    stale = q.status()
    assert stale["at"] and stale["note"] and len(stale["plans"]) == 2
    with pytest.raises(Problem):
        q.bind({"access": uuid.uuid4().hex})
    q.forget()
    assert not q.path.exists() and q.status() == {
        "bound": False,
        "note": "",
        "plans": [],
        "at": None,
    }


def seed(cfg, folder, *, alias=None, archived=False, child=False):
    sid = str(uuid.uuid4())
    d = long_path(cfg / "projects") / re.sub("[^a-zA-Z0-9]", "-", str(alias or folder))
    d.mkdir(parents=True, exist_ok=True)
    a, b, c = [str(uuid.uuid4()) for _ in range(3)]
    shared = {
        "sessionId": sid,
        "cwd": str(folder),
        "timestamp": "2026-01-30T00:00:00Z",
        "isSidechain": child,
    }
    rows = [
        dict(shared, type="api-request-route", env="DO-NOT-IMPORT"),
        dict(
            shared,
            uuid=a,
            parentUuid=None,
            type="user",
            message={"role": "user", "content": "测试原生记录"},
        ),
        dict(
            shared, type="attachment", uuid=b, parentUuid=a, attachment="DO-NOT-IMPORT"
        ),
        dict(
            shared,
            uuid=c,
            parentUuid=b,
            type="assistant",
            message={
                "role": "assistant",
                "id": "msg",
                "model": "test",
                "content": [
                    {"type": "thinking", "thinking": "DO-NOT-IMPORT"},
                    {"type": "tool_use", "input": {"text": "DO-NOT-IMPORT"}},
                    {"type": "text", "text": "可见答复"},
                ],
            },
        ),
        dict(shared, type="custom-title", customTitle="原生记录"),
    ]
    if archived:
        rows.append(dict(shared, type="archived"))
    (d / (sid + ".jsonl")).write_text("\n".join(map(json.dumps, rows)) + "\n", "utf-8")
    return sid


def test_exact_project_discovery_archive_delete_and_refresh(lab):
    folder = lab.root / "A 研究"
    folder.mkdir()
    child = folder / "nested"
    child.mkdir()
    other = lab.root / "A!研究"
    other.mkdir()
    a = seed(lab.cfg, folder)
    seed(lab.cfg, other, alias=folder)
    seed(lab.cfg, child)
    seed(lab.cfg, folder, child=True)
    seed(lab.cfg, folder, archived=True)
    hidden = seed(lab.cfg, folder)
    idx = (
        next(long_path(lab.cfg / "projects").glob("*/" + hidden + ".jsonl")).parent
        / "sessions-index.json"
    )
    idx.write_text(
        json.dumps({"entries": [{"sessionId": hidden, "isArchived": True}]}), "utf8"
    )
    result = lab.api("projects", "POST", {"path": str(folder)})
    p = result["project"]
    assert result["scan"]["added"] == 1
    path = f"projects/{p['id']}/refresh"
    chats = lab.api("chats")["chats"]
    assert len(chats) == 1
    cid = chats[0]["id"]
    d = lab.api("chats/" + cid)
    assert (
        d["routeChanged"]
        and [m["text"] for m in d["messages"]] == ["测试原生记录", "可见答复"]
        and "DO-NOT-IMPORT" not in json.dumps(d)
    )
    lab.api("chats/" + cid, "PATCH", {"title": "保留的标题"})
    lab.api("sidebar/chats/" + cid, "PATCH", {"pinned": True})
    assert lab.api(path, "POST", {})["added"] == 0
    assert lab.api("chats/" + cid)["title"] == "保留的标题"
    assert lab.api("chats/" + cid + "/identity")["id"] == a
    lab.api("chats/" + cid, "PATCH", {"archived": True})
    assert lab.api(path, "POST", {})["added"] == 0
    assert lab.api("chats/" + cid)["archived"]
    lab.api("chats/" + cid, "DELETE", {})
    seed(lab.cfg, folder)
    assert (
        lab.api(path, "POST", {})["added"] == 1 and len(lab.api("chats")["chats"]) == 1
    )
    reject(400, lambda: lab.api(path, "POST", {"path": str(other)}))
    assert not lab.mock.calls


def native_turn(lab, folder):
    sid = str(uuid.uuid4())
    args = [*official_cli(), "--print", "--session-id", sid]
    p = subprocess.run(
        args, cwd=folder, env=lab.env, input=b"PINE-27", capture_output=True, timeout=30
    )
    assert p.returncode == 0
    return sid


def test_detect_real_cli_and_resume_in_place(lab):
    folder = lab.root / "direct"
    folder.mkdir()
    sid = native_turn(lab, folder)
    result = lab.api("projects", "POST", {"path": str(folder)})
    p = result["project"]
    assert result["scan"]["added"] == 1
    c = lab.api("chats")["chats"][0]["id"]
    assert lab.api("chats/" + c + "/identity")["id"] == sid
    route = lab.api("health")["routeId"]
    r = lab.api(
        "chats/" + c + "/turn",
        "POST",
        {"text": "RECALL_MARKER", "confirmLegacyRoute": route},
    )["run"]
    done, frames = lab.finish(r)
    assert (
        done["state"] == "done"
        and "PINE-27" in done["text"]
        and done["meta"]["steps"] >= 1
    )
    assert (
        lab.api("chats/" + c + "/identity")["id"] == sid
        and not lab.api("chats/" + c)["routeChanged"]
    )
    lab.api("projects/" + p["id"] + "/refresh", "POST", {})
    assert len(lab.api("chats/" + c)["messages"]) == 4


def test_terminal_print_exclusion_and_real_native_ui(lab):
    folder = lab.root / "project"
    folder.mkdir()
    p = lab.api("projects", "POST", {"path": str(folder)})["project"]["id"]
    c = new(lab, "PTY", p)
    path = "chats/" + c + "/terminal"
    confirm = {"confirmNative": True, "expectedRoute": lab.api("health")["routeId"]}
    assert lab.api(path)["kind"] == "empty"
    reject(412, lambda: lab.api(path, "POST", confirm))
    rid = lab.turn(c, "SLOW_REQUEST")
    assert lab.api(path)["kind"] == "print"
    reject(409, lambda: lab.api(path, "POST", confirm))
    lab.api("runs/" + rid + "/stop", "POST", {})
    lab.finish(rid)
    # Native onboarding is independent of directory trust. Skip theme selection only in this isolated test profile.
    (lab.cfg / ".claude.json").write_text(
        json.dumps({"hasCompletedOnboarding": True}), encoding="utf-8"
    )
    run(lab, c, "PINE-27")
    sid = lab.api("chats/" + c + "/identity")["id"]
    other = new(lab, "与终端并行的会话", p)
    other_run = lab.turn(other, "SLOW_REQUEST")
    r = lab.api(path, "POST", {})  # A different live print session does not block a terminal.
    term = path + "/" + r["lease"]
    assert r["mode"] == "resume"
    try:
        assert lab.api("health")["terminalChats"] == [c]
        assert {entry["id"] for entry in lab.api("runs")["runs"]} == {other_run}
        lab.api(f"runs/{other_run}/stop", "POST", {})
        assert lab.finish(other_run)[0]["state"] == "stopped"
        assert lab.finish(lab.turn(other, "并行终端测试"))[0]["state"] == "done"
        assert lab.api(path)["kind"] == "owned"
        reject(409, lambda: lab.turn(c, "NEVER_SENT"))
        reject(409, lambda: lab.api("chats/" + c, "PATCH", {"archived": True}))
        reject(400, lambda: lab.api(term + "/input", "POST", {"cols": 1, "rows": 9}))
        lab.api(term + "/input", "POST", {"cols": 100, "rows": 27})
        rev = 0
        raw = ""
        accepted = False
        end = time.monotonic() + 22
        while time.monotonic() < end:
            chunk = lab.api(term + "/poll", "POST", {"after": rev})
            rev = chunk["rev"]
            raw += chunk["data"]
            time.sleep(0.1)
            if not accepted and "trust" in raw.lower():
                # Trust ONLY the freshly created synthetic test directory in the real CLI dialog.
                lab.api(term + "/input", "POST", {"text": "\x1b[B"})
                time.sleep(0.25)
                lab.api(term + "/input", "POST", {"text": "\r"})
                accepted = True
            if "PINE-27" in raw:
                break
        assert "\x1b[" in raw and "PINE-27" in raw
        assert (
            lab.api(path)["kind"] == "owned"
            and lab.api("chats/" + c + "/identity")["id"] == sid
        )
        # Type into the real CLI, not the GUI: check the on-disk turn before closing it.
        time.sleep(0.7)
        lab.api(term + "/input", "POST", {"text": "RECALL_MARKER_FROM_TUI"})
        time.sleep(0.3)
        lab.api(term + "/input", "POST", {"text": "\r"})
        logfile = next(long_path(lab.cfg / "projects").glob("*/" + sid + ".jsonl"))
        end = time.monotonic() + 18
        while time.monotonic() < end:
            rows = records(logfile, folder)[1]
            if (
                any(r[2] == "RECALL_MARKER_FROM_TUI" for r in rows)
                and rows[-1][1] == "assistant"
                and "PINE-27" in rows[-1][2]
            ):
                break
            time.sleep(0.2)
        else:
            pytest.fail("native round did not settle")
    finally:
        lab.api(term + "/close", "POST", {})
    assert not lab.api("health")["terminalChat"]
    assert lab.api(path)["kind"] == "idle"
    assert len(lab.api("chats/" + c)["messages"]) == 6
    assert lab.api("chats/" + c)["messages"][-2]["text"] == "RECALL_MARKER_FROM_TUI"


def test_attach_existing_background_without_stopping_worker(lab):
    folder = lab.root / "background"
    folder.mkdir()
    (lab.cfg / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "projects": {folder.as_posix(): {"hasTrustDialogAccepted": True}},
            }
        ),
        "utf-8",
    )
    cmd = official_cli()
    opts = {"cwd": folder, "env": lab.env, "capture_output": True, "timeout": 18}
    r = subprocess.run([*cmd, "--bg", "PINE-27"], **opts)
    assert r.returncode == 0
    short = (
        re.search(rb"(?<![0-9a-f])[0-9a-f]{8}(?![0-9a-f])", r.stdout).group().decode()
    )
    term = None
    try:
        end = time.monotonic() + 16
        while time.monotonic() < end:
            arr = json.loads(
                subprocess.run(
                    [*cmd, "agents", "--json", "--cwd", str(folder)], **opts
                ).stdout
            )
            matches = [
                x
                for x in arr
                if x.get("id") == short
                and x.get("kind") == "background"
                and x.get("status") == "idle"
            ]
            # CLI can report idle before its first JSONL flush. Wait for the
            # record so this checks discovery rather than writer timing.
            if matches:
                logs = list(long_path(lab.cfg / "projects").glob("*/" + matches[0]["sessionId"] + ".jsonl"))
                if logs and records(logs[0], folder):
                    break
            time.sleep(0.25)
        else:
            pytest.fail("fixture background session not ready")
        sid = matches[0]["sessionId"]
        result = lab.api("projects", "POST", {"path": str(folder)})
        p = result["project"]
        assert result["scan"]["added"] == 1
        c = lab.api("chats")["chats"][0]["id"]
        path = "chats/" + c + "/terminal"
        assert lab.api(path)["kind"] == "background"
        reject(409, lambda: lab.turn(c, "NOT_SENT"))
        route = lab.api("health")["routeId"]
        r = lab.api(
            path,
            "POST",
            {
                "confirmNative": True,
                "expectedRoute": route,
                "confirmLegacyRoute": route,
            },
        )
        term = path + "/" + r["lease"]
        assert r["mode"] == "attach"
        raw = ""
        rev = 0
        end = time.monotonic() + 14
        while time.monotonic() < end:
            chunk = lab.api(term + "/poll", "POST", {"after": rev})
            rev = chunk["rev"]
            raw += chunk["data"]
            time.sleep(0.15)
            if "PINE-27" in raw:
                break
        assert "\x1b[" in raw and "PINE-27" in raw
        lab.api(term + "/close", "POST", {})
        term = None
        assert lab.api(path)["kind"] == "background"
        assert lab.api("chats/" + c + "/identity")["id"] == sid
    finally:
        if term:
            lab.api(term + "/close", "POST", {})
        subprocess.run([*cmd, "stop", short], **opts)


def test_existing_project_refresh_on_startup_and_missing_folder(lab):
    live = lab.root / "existing"
    live.mkdir()
    gone = lab.root / "disconnected"
    gone.mkdir()
    for folder in (live, gone):
        lab.api("projects", "POST", {"path": str(folder)})
    gone.rmdir()
    sid = seed(lab.cfg, live)
    lab.halt()
    lab.start()
    res = lab.api("projects/refresh-known", "POST", {})
    assert res["added"] == 1 and res["skipped"] == 1
    cid = lab.api("chats")["chats"][0]["id"]
    assert lab.api("chats/" + cid + "/identity")["id"] == sid
    assert lab.api("projects/refresh-known", "POST", {}) == {
        "added": 0,
        "updated": 0,
        "skipped": 0,
    }
